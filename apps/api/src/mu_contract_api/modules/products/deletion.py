from copy import deepcopy
from datetime import datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from mu_contract_api.core.database import session_scope
from mu_contract_api.core.ids import new_compact_id
from mu_contract_api.modules.customers.models import ProductVisibilityRuleRecord
from mu_contract_api.modules.file_storage.models import StorageObjectLinkRecord
from mu_contract_api.modules.file_storage.repository import link_version, soft_delete_matching_links
from mu_contract_api.modules.file_storage.schemas import FileOwner
from mu_contract_api.modules.orders.models import (
    ContractAttachmentFileLineRecord,
    PurchaseOrderLineRecord,
    PurchaseOrderRecord,
)
from mu_contract_api.modules.products.models import (
    ContractAttachmentTemplate,
    ContractGraphicAsset,
    PiProductFieldMemory,
    Product,
    ProductAttachmentDefault,
    ProductCustomerQuotePrice,
    ProductDeletionMarker,
    ProductImportRecord,
    ProductOverride,
    ProductPhoto,
    ProductTemplateRule,
)
from mu_contract_api.modules.products.deletion_policy import DOWNSTREAM_DELETED_PRODUCT_MESSAGE
from mu_contract_api.modules.products.schemas import (
    ProductDeleteImpact,
    ProductDeletePreview,
    ProductDeleteResult,
)
from mu_contract_api.modules.platform.models import StorageObjectRecord
from mu_contract_api.modules.real_flow.models import BusinessPiRecord
from mu_contract_api.modules.real_flow.pi_status import derive_and_store_pi_status
from mu_contract_api.modules.sales.models import ContractItem, InquiryItem, QuoteItem
from mu_contract_api.modules.shipments.models import (
    DetailRecord,
    PackingSchemeRecord,
    ShipmentAllocationRecord,
    ShipmentWorklistRowRecord,
)


DOWNSTREAM_PRODUCT_MODELS = [
    InquiryItem,
    QuoteItem,
    ContractItem,
    PackingSchemeRecord,
    DetailRecord,
    ShipmentAllocationRecord,
]


def preview_product_deletion(
    product_ids: list[str],
    session_factory: sessionmaker[Session],
) -> ProductDeletePreview:
    with session_factory() as session:
        products = _validated_products(session, product_ids)
        return ProductDeletePreview(
            impacts=[_product_delete_impact(session, product) for product in products]
        )


def execute_product_deletion(
    product_ids: list[str],
    session_factory: sessionmaker[Session],
    *,
    requested_by_account_id: str | None = None,
    recovery_days: int = 30,
) -> ProductDeleteResult:
    deleted_product_ids: list[str] = []
    released_item_nos: list[str] = []
    retained_photo_count = 0
    affected_pi_ids: set[str] = set()
    deleted_at_value = datetime.now()
    deleted_at = deleted_at_value.isoformat()

    with session_scope(session_factory) as session:
        products = _validated_products(session, product_ids)
        if session.info.get("staff"):
            requested_by_account_id = session.info["actor_id"]
        for product in products:
            purchase_line_ids = _purchase_line_ids_for_product(session, product.id)
            attachment_file_ids = _attachment_file_ids_for_purchase_lines(session, purchase_line_ids)
            session.add(
                ProductDeletionMarker(
                    id=new_compact_id("product-delete-marker"),
                    product_id=product.id,
                    source_record_id=product.source_record_id,
                    item_no=product.item_no,
                    deleted_by_account_id=requested_by_account_id,
                    deleted_at=deleted_at,
                )
            )
            _mark_worklist_rows_source_product_deleted(
                session,
                product,
                attachment_file_ids=attachment_file_ids,
            )
            affected_pi_ids.update(_detach_product_from_pi_records(session, product))
            affected_pi_ids.update(_detach_product_from_purchase_lines(session, product))
            _detach_downstream_product_rows(session, product.id)
            _preserve_product_photo_file_links(session, product)
            soft_delete_matching_links(
                session,
                owner_type="product",
                owner_id=product.id,
                now=deleted_at_value,
                recovery_days=recovery_days,
            )
            retained_photo_count += _detach_product_photos(session, product)
            _detach_import_records(session, product.id)
            _delete_product_owned_rows(session, product.id)
            _remove_graphic_asset_bindings(session, product)

            session.flush()
            session.delete(product)
            deleted_product_ids.append(product.id)
            released_item_nos.append(product.item_no)

        session.flush()
        for pi_id in sorted(affected_pi_ids):
            derive_and_store_pi_status(session, pi_id)

    return ProductDeleteResult(
        deleted_product_ids=deleted_product_ids,
        released_item_nos=released_item_nos,
        retained_photo_count=retained_photo_count,
    )


def _validated_products(session: Session, product_ids: list[str]) -> list[Product]:
    normalized_product_ids = _unique_texts(product_ids)
    if not normalized_product_ids:
        raise ValueError("请选择要删除的产品")
    products_by_id = {
        product.id: product
        for product in session.scalars(
            select(Product).where(Product.id.in_(normalized_product_ids))
        ).all()
    }
    missing_ids = [product_id for product_id in normalized_product_ids if product_id not in products_by_id]
    if missing_ids:
        raise LookupError(f"产品不存在，无法删除：{', '.join(missing_ids)}")

    if staff := session.info.get("staff"):
        from fastapi import HTTPException
        from ..accounts.models import BusinessOwnership, Account
        for product_id in sorted(normalized_product_ids):
            owner=session.get(BusinessOwnership,("products",product_id),with_for_update=True)
            if not owner or not staff.manages(session.get(Account,owner.owner_id).muledger_user_id):
                raise HTTPException(403,"无权删除该产品")
    source_record_ids = [products_by_id[product_id].source_record_id for product_id in normalized_product_ids]
    existing_markers = session.scalars(
        select(ProductDeletionMarker).where(ProductDeletionMarker.source_record_id.in_(source_record_ids))
    ).all()
    if existing_markers:
        existing_item_nos = ", ".join(sorted({marker.item_no for marker in existing_markers}))
        raise ValueError(f"产品来源已经被删除过，不能重复删除：{existing_item_nos}")

    return [products_by_id[product_id] for product_id in normalized_product_ids]


def _product_delete_impact(session: Session, product: Product) -> ProductDeleteImpact:
    purchase_line_ids = _purchase_line_ids_for_product(session, product.id)
    attachment_file_ids = _attachment_file_ids_for_purchase_lines(session, purchase_line_ids)
    return ProductDeleteImpact(
        product_id=product.id,
        item_no=product.item_no,
        pi_line_count=_pi_line_count(session, product.id),
        purchase_line_count=len(purchase_line_ids),
        attachment_file_count=len(attachment_file_ids),
        worklist_row_count=_worklist_row_count(session, product_id=product.id, file_ids=attachment_file_ids),
        downstream_row_count=_downstream_row_count(session, product.id),
        historical_photo_count=session.scalar(
            select(func.count()).select_from(ProductPhoto).where(ProductPhoto.product_id == product.id)
        )
        or 0,
    )


def _purchase_line_ids_for_product(session: Session, product_id: str) -> list[str]:
    return _unique_texts(
        session.scalars(
            select(PurchaseOrderLineRecord.id).where(PurchaseOrderLineRecord.product_id == product_id)
        ).all()
    )


def _attachment_file_ids_for_purchase_lines(session: Session, purchase_line_ids: list[str]) -> set[str]:
    if not purchase_line_ids:
        return set()
    return set(
        _unique_texts(
            session.scalars(
                select(ContractAttachmentFileLineRecord.file_id).where(
                    ContractAttachmentFileLineRecord.purchase_order_line_id.in_(purchase_line_ids)
                )
            ).all()
        )
    )


def _pi_line_count(session: Session, product_id: str) -> int:
    count = 0
    for record in session.scalars(select(BusinessPiRecord)).all():
        count += sum(1 for line in _record_source_lines(record) if _line_product_id(line) == product_id)
    return count


def _worklist_row_count(session: Session, *, product_id: str, file_ids: set[str]) -> int:
    row_ids: set[str] = set()
    for row in session.scalars(select(ShipmentWorklistRowRecord)).all():
        snapshot = row.snapshot if isinstance(row.snapshot, dict) else {}
        if row.source_attachment_file_id in file_ids or _snapshot_references_product(snapshot, product_id):
            row_ids.add(row.id)
    return len(row_ids)


def _mark_worklist_rows_source_product_deleted(
    session: Session,
    product: Product,
    *,
    attachment_file_ids: set[str],
) -> None:
    for row in session.scalars(select(ShipmentWorklistRowRecord)).all():
        snapshot = dict(row.snapshot or {})
        if (
            row.source_attachment_file_id not in attachment_file_ids
            and not _snapshot_references_product(snapshot, product.id)
        ):
            continue
        snapshot["source_product_deleted"] = True
        snapshot["deleted_product_id"] = product.id
        snapshot["deleted_product_item_no"] = product.item_no
        snapshot["source_product_deleted_message"] = DOWNSTREAM_DELETED_PRODUCT_MESSAGE
        row.snapshot = snapshot


def _downstream_row_count(session: Session, product_id: str) -> int:
    total = 0
    for model in DOWNSTREAM_PRODUCT_MODELS:
        total += session.scalar(
            select(func.count()).select_from(model).where(model.product_id == product_id)
        ) or 0
    return total


def _detach_product_from_pi_records(session: Session, product: Product) -> set[str]:
    affected_pi_ids: set[str] = set()
    for record in session.scalars(select(BusinessPiRecord)).all():
        pi_payload, changed_payload = _detach_product_from_payload(record.pi_payload, product)
        snapshot, changed_snapshot = _detach_product_from_payload(record.snapshot, product)
        if changed_payload:
            record.pi_payload = pi_payload
        if changed_snapshot:
            record.snapshot = snapshot
        if changed_payload or changed_snapshot:
            affected_pi_ids.add(record.id)
    return affected_pi_ids


def _detach_product_from_payload(payload: Any, product: Product) -> tuple[Any, bool]:
    if not isinstance(payload, dict):
        return payload, False
    result = deepcopy(payload)
    changed = False
    for line in _payload_source_lines(result):
        if _line_product_id(line) != product.id:
            continue
        line["product_id"] = None
        if "productId" in line:
            line["productId"] = None
        line["source_product_deleted"] = True
        line["deleted_product_id"] = product.id
        line["deleted_product_item_no"] = product.item_no
        changed = True
    return result, changed


def _record_source_lines(record: BusinessPiRecord) -> list[dict[str, Any]]:
    payload = record.pi_payload if isinstance(record.pi_payload, dict) else {}
    snapshot = record.snapshot if isinstance(record.snapshot, dict) else {}
    return _payload_source_lines(payload) or _payload_source_lines(snapshot)


def _payload_source_lines(payload: dict[str, Any]) -> list[dict[str, Any]]:
    for key in ("lines", "items"):
        values = payload.get(key)
        if isinstance(values, list):
            return [value for value in values if isinstance(value, dict)]
    source_pi = payload.get("source_pi")
    if isinstance(source_pi, dict):
        return _payload_source_lines(source_pi)
    pi = payload.get("pi")
    if isinstance(pi, dict):
        return _payload_source_lines(pi)
    return []


def _detach_product_from_purchase_lines(session: Session, product: Product) -> set[str]:
    affected_pi_ids: set[str] = set()
    lines = session.scalars(
        select(PurchaseOrderLineRecord).where(PurchaseOrderLineRecord.product_id == product.id)
    ).all()
    order_ids = _unique_texts(line.purchase_order_id for line in lines)
    orders_by_id = {
        order.id: order
        for order in session.scalars(select(PurchaseOrderRecord).where(PurchaseOrderRecord.id.in_(order_ids))).all()
    } if order_ids else {}
    for line in lines:
        line.product_id = None
        snapshot = dict(line.snapshot or {})
        snapshot["source_product_deleted"] = True
        snapshot["deleted_product_id"] = product.id
        snapshot["deleted_product_item_no"] = product.item_no
        line.snapshot = snapshot
        order = orders_by_id.get(line.purchase_order_id)
        if order and order.source_pi_id:
            affected_pi_ids.add(order.source_pi_id)
    return affected_pi_ids


def _detach_downstream_product_rows(session: Session, product_id: str) -> None:
    for model in DOWNSTREAM_PRODUCT_MODELS:
        rows = session.scalars(select(model).where(model.product_id == product_id)).all()
        for row in rows:
            row.product_id = None


def _detach_product_photos(session: Session, product: Product) -> int:
    photos = session.scalars(select(ProductPhoto).where(ProductPhoto.product_id == product.id)).all()
    for photo in photos:
        photo.product_id = None
        photo.deleted_product_id = product.id
    return len(photos)


def _preserve_product_photo_file_links(session: Session, product: Product) -> None:
    photos_by_path: dict[str, list[ProductPhoto]] = {}
    for photo in session.scalars(
        select(ProductPhoto).where(ProductPhoto.product_id == product.id)
    ).all():
        photos_by_path.setdefault(photo.storage_path, []).append(photo)
    if not photos_by_path:
        return
    links = session.scalars(
        select(StorageObjectLinkRecord)
        .join(
            StorageObjectRecord,
            StorageObjectRecord.id == StorageObjectLinkRecord.storage_object_id,
        )
        .where(
            StorageObjectLinkRecord.owner_type == "product",
            StorageObjectLinkRecord.owner_id == product.id,
            StorageObjectLinkRecord.deleted_at.is_(None),
            StorageObjectRecord.storage_path.in_(set(photos_by_path)),
        )
    ).all()
    for source_link in links:
        storage_path = session.get(StorageObjectRecord, source_link.storage_object_id).storage_path
        for photo in photos_by_path.get(storage_path, []):
            link_version(
                session,
                version_id=source_link.version_id,
                owner=FileOwner(
                    object_type="product_photo",
                    object_id=photo.id,
                    role=source_link.role,
                    link_key=source_link.link_key,
                    link_kind="snapshot",
                ),
            )


def _detach_import_records(session: Session, product_id: str) -> None:
    rows = session.scalars(select(ProductImportRecord).where(ProductImportRecord.product_id == product_id)).all()
    for row in rows:
        row.product_id = None


def _delete_product_owned_rows(session: Session, product_id: str) -> None:
    from sqlalchemy import delete, update
    from ..accounts.models import BusinessOwnership
    from ..file_storage.models import StorageObjectLinkRecord as Link
    from datetime import datetime, UTC
    table = ProductAttachmentDefault.__table__
    ids = select(table.c.id).where(table.c.product_id == product_id)
    # This is the already-authorized permanent product delete, including hidden child rows.
    connection = session.connection()
    connection.execute(update(Link.__table__).where(Link.owner_type=="personal_standard",
        Link.owner_id.in_(ids), Link.deleted_at.is_(None)).values(deleted_at=datetime.now(UTC)))
    connection.execute(delete(BusinessOwnership.__table__).where(
        BusinessOwnership.kind==table.name, BusinessOwnership.object_id.in_(ids)))
    connection.execute(delete(table).where(table.c.product_id == product_id))
    for model in [
        ProductOverride,
        ProductCustomerQuotePrice,
        ContractAttachmentTemplate,
        ProductTemplateRule,
        ProductVisibilityRuleRecord,
    ]:
        for row in session.scalars(select(model).where(model.product_id == product_id)).all():
            session.delete(row)
    memory = session.get(PiProductFieldMemory, product_id)
    if memory is not None:
        session.delete(memory)


def _remove_graphic_asset_bindings(session: Session, product: Product) -> None:
    assets = session.scalars(select(ContractGraphicAsset)).all()
    for asset in assets:
        next_product_ids = [
            product_id for product_id in asset.product_ids or [] if _text(product_id) != product.id
        ]
        next_item_nos = [
            item_no for item_no in asset.item_nos or [] if _normalize_key(item_no) != _normalize_key(product.item_no)
        ]
        if next_product_ids != list(asset.product_ids or []):
            asset.product_ids = next_product_ids
        if next_item_nos != list(asset.item_nos or []):
            asset.item_nos = next_item_nos


def _line_product_id(line: dict[str, Any]) -> str:
    return _text(line.get("product_id") or line.get("productId"))


def _unique_texts(values: Any) -> list[str]:
    result: list[str] = []
    for value in values or []:
        text = _text(value)
        if text and text not in result:
            result.append(text)
    return result


def _text(value: Any) -> str:
    return str(value).strip() if value is not None else ""


def _normalize_key(value: Any) -> str:
    return _text(value).casefold()


def _snapshot_references_product(value: Any, product_id: str) -> bool:
    if isinstance(value, dict):
        for key, nested in value.items():
            if key in {"product_id", "productId"} and _text(nested) == product_id:
                return True
            if _snapshot_references_product(nested, product_id):
                return True
    elif isinstance(value, list):
        return any(_snapshot_references_product(nested, product_id) for nested in value)
    return False
