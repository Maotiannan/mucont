"""Shipment-owned images, exact PI images, then exact product fallback."""

from typing import Any

from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from mu_contract_api.core.database import session_scope
from mu_contract_api.modules.file_storage.repository import (
    claim_confirmed_upload_reference,
    soft_delete_matching_links,
    validate_confirmed_upload_reference,
)
from mu_contract_api.modules.file_storage.schemas import DurableFileReference
from mu_contract_api.modules.orders.models import PurchaseOrderLineRecord, PurchaseOrderRecord
from mu_contract_api.modules.products.models import ProductPhoto
from mu_contract_api.modules.real_flow.models import BusinessPiRecord
from mu_contract_api.modules.shipments.models import (
    ShipmentAllocationRecord,
    ShipmentRecord,
    ShipmentWorklistRowRecord,
)
from mu_contract_api.modules.shipments.shipment_orders import (
    ShipmentOrderNotFoundError,
    ShipmentOrderConflictError,
    ShipmentOrderValidationError,
)
from mu_contract_api.modules.shipments.workflow_locks import lock_shipment
from mu_contract_api.modules.shipments.workflow_state import ShipmentOrderStatus
from mu_contract_api.modules.shipments.workflow_audit import (
    audit_workflow_change,
    workflow_snapshot,
)


class ShipmentLineImagesRequest(BaseModel):
    shipment_line_id: str = Field(min_length=1, max_length=64)


class ShipmentLineImagesOutput(ShipmentLineImagesRequest):
    source_pi_id: str | None = None
    source_pi_line_id: str | None = None
    image_paths: list[str] = Field(default_factory=list)
    reason: str | None = None
    image_source: str = "none"
    image_revision: int = 0
    uploaded_images: list[DurableFileReference] = Field(default_factory=list)


class ShipmentLineImagesSave(ShipmentLineImagesRequest):
    expected_revision: int = Field(ge=0)
    images: list[DurableFileReference] = Field(default_factory=list, max_length=100)


def _validate_images(
    session: Session,
    allocation: ShipmentAllocationRecord,
    payload: ShipmentLineImagesSave,
    actor_account_id: str,
) -> list[DurableFileReference]:
    if session.info.get("staff"):
        from ..accounts.attachment_access import check_upload_target
        check_upload_target(session, "shipment_image", "shipment_line", allocation.id, "image")
        session.info["shipment_image_line"] = allocation.id
    shipment = session.get(ShipmentRecord, allocation.shipment_id)
    if shipment is None or shipment.status != ShipmentOrderStatus.SHIPPING.value:
        raise ShipmentOrderConflictError("这张出货单已锁定，不能修改出货行图片")
    state = (allocation.source_snapshot or {}).get("shipment_images") or {}
    if state.get("revision", 0) != payload.expected_revision:
        raise ShipmentOrderConflictError(
            "该行图片已被更新，请刷新图片后重试；本次上传仍保留，可重新保存"
        )
    old = {ref["version_id"]: ref for ref in state.get("images", [])}
    refs = list({ref.version_id: ref for ref in payload.images}.values())
    for ref in refs:
        if old.get(ref.version_id) == ref.model_dump():
            continue
        validated = validate_confirmed_upload_reference(
            session,
            reference=ref,
            actor_account_id=actor_account_id,
            expected_owner_type="shipment_line",
            expected_owner_ids={allocation.id},
            allowed_upload_kinds={"shipment_image"},
            allowed_owner_roles={"image"},
        )
        if validated.version.content_type not in {
            "image/png",
            "image/jpeg",
            "image/webp",
            "image/svg+xml",
        }:
            raise ShipmentOrderValidationError("仅支持产品图片")
    return refs


def preview_shipment_line_images(
    payload: ShipmentLineImagesSave,
    *,
    actor_account_id: str,
    session_factory: sessionmaker[Session],
) -> ShipmentLineImagesSave:
    # Pure validation: no file claims, links, audit, commits or write locks.
    with session_factory() as session:
        allocation = session.get(ShipmentAllocationRecord, payload.shipment_line_id)
        if allocation is None:
            raise ShipmentOrderNotFoundError("出货明细不存在，请刷新出货单")
        refs = _validate_images(session, allocation, payload, actor_account_id)
        return payload.model_copy(update={"images": refs})


def save_shipment_line_images(
    payload: ShipmentLineImagesSave,
    *,
    actor_account_id: str,
    session_factory: sessionmaker[Session],
) -> ShipmentLineImagesOutput:
    with session_scope(session_factory) as session:
        shipment_id = session.scalar(
            select(ShipmentAllocationRecord.shipment_id).where(
                ShipmentAllocationRecord.id == payload.shipment_line_id
            )
        )
        if shipment_id is None or lock_shipment(session, shipment_id) is None:
            raise ShipmentOrderNotFoundError("出货明细不存在，请刷新出货单")
        allocation = session.scalar(
            select(ShipmentAllocationRecord)
            .where(ShipmentAllocationRecord.id == payload.shipment_line_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if allocation is None:
            raise ShipmentOrderNotFoundError("出货明细不存在，请刷新出货单")
        saved = dict(allocation.source_snapshot or {})
        state = saved.get("shipment_images") or {}
        old = {ref["version_id"]: ref for ref in state.get("images", [])}
        refs = _validate_images(session, allocation, payload, actor_account_id)
        for ref in refs:
            # Existing references may belong to another operator; they remain unchanged.
            if old.get(ref.version_id) == ref.model_dump():
                continue
            claim_confirmed_upload_reference(
                session,
                reference=ref,
                actor_account_id=actor_account_id,
                expected_owner_type="shipment_line",
                expected_owner_ids={allocation.id},
                allowed_upload_kinds={"shipment_image"},
                allowed_owner_roles={"image"},
            )
        new = [ref.model_dump() for ref in refs]
        if new != state.get("images", []):
            soft_delete_matching_links(
                session,
                owner_type="shipment_line",
                owner_id=allocation.id,
                roles={"image"},
                version_ids=set(old) - {ref.version_id for ref in refs},
            )
            before = workflow_snapshot(allocation)
            saved["shipment_images"] = {"revision": payload.expected_revision + 1, "images": new}
            allocation.source_snapshot = saved
            audit_workflow_change(
                session,
                action="shipment.line.images_saved",
                record=allocation,
                object_type="shipment_line",
                before=before,
                actor_account_id=actor_account_id,
                source="shipment_images",
                metadata={"before_images": list(old.values()), "after_images": new},
            )
    return get_shipment_line_images(payload, session_factory=session_factory)


def get_shipment_line_images(
    payload: ShipmentLineImagesRequest, *, session_factory: sessionmaker[Session]
) -> ShipmentLineImagesOutput:
    result = ShipmentLineImagesOutput(shipment_line_id=payload.shipment_line_id)
    # No commits or upstream enrichment: an image preview never changes business facts.
    with session_factory() as session:
        allocation = session.get(ShipmentAllocationRecord, payload.shipment_line_id)
        if allocation is None:
            raise ShipmentOrderNotFoundError("出货明细不存在，请刷新出货单")
        row = (
            session.get(ShipmentWorklistRowRecord, allocation.worklist_row_id)
            if allocation.worklist_row_id
            else None
        )
        saved = allocation.source_snapshot if isinstance(allocation.source_snapshot, dict) else {}
        state = saved.get("shipment_images") or {}
        result.image_revision = state.get("revision", 0)
        result.uploaded_images = [
            DurableFileReference.model_validate(ref) for ref in state.get("images", [])
        ]
        if result.uploaded_images:
            result.image_paths = list(
                dict.fromkeys(ref.logical_path for ref in result.uploaded_images)
            )
            result.image_source = "shipment"
            return result

        if session.info.get("staff") and saved.get("shared_source"):
            result.reason = "共享行仅展示本次出货上传的图片"
            return result

        def product_fallback(reason: str) -> ShipmentLineImagesOutput:
            # Never guess from item number/name, nor borrow a different PI line.
            if allocation.product_id:
                photos = session.scalars(
                    select(ProductPhoto)
                    .where(ProductPhoto.product_id == allocation.product_id)
                    .order_by(ProductPhoto.sort_order, ProductPhoto.id)
                ).all()
                paths = [photo.storage_path for photo in photos]
                result.image_paths = list(dict.fromkeys(path for path in paths if path))
            result.reason = "该行暂无 PI 图片，默认显示产品库图片" if result.image_paths else reason
            result.image_source = "product" if result.image_paths else "none"
            return result

        source = (
            session.get(PurchaseOrderLineRecord, row.source_purchase_order_line_id)
            if row and row.source_purchase_order_line_id
            else None
        )
        order_ids = _identities(
            source.purchase_order_id if source else None,
            row.purchase_order_id if row else None,
            saved.get("purchase_order_id"),
        )
        line_ids = _identities(
            source.source_pi_line_id if source else None,
            row.source_pi_line_id if row else None,
            saved.get("source_pi_line_id"),
        )
        if len(order_ids) != 1 or len(line_ids) != 1:
            return product_fallback("当前行无法唯一关联到来源 PI 行，产品库也暂无图片")
        order = session.get(PurchaseOrderRecord, next(iter(order_ids)))
        pi_id = order.source_pi_id if order else None
        result.source_pi_id = pi_id
        result.source_pi_line_id = next(iter(line_ids))
        pi = session.get(BusinessPiRecord, pi_id) if pi_id else None
        if pi is None:
            return product_fallback("来源 PI 不存在或尚未关联，产品库也暂无图片")
        matches = [
            line for line in _pi_lines(pi.pi_payload) if _line_id(line) == result.source_pi_line_id
        ]
        if len(matches) != 1:
            return product_fallback("来源 PI 行已删除或身份不唯一，产品库也暂无图片")
        paths = matches[0].get("image_paths")
        result.image_paths = (
            list(
                dict.fromkeys(
                    path.strip() for path in paths if isinstance(path, str) and path.strip()
                )
            )
            if isinstance(paths, list)
            else []
        )
        if not result.image_paths:
            return product_fallback("该 PI 行与产品库均暂无图片")
        result.image_source = "pi"
        return result


def _identities(*values: Any) -> set[str]:
    return {value.strip() for value in values if isinstance(value, str) and value.strip()}


def _line_id(line: dict[str, Any]) -> str:
    return next(
        (
            line[key].strip()
            for key in ("line_id", "lineId", "id")
            if isinstance(line.get(key), str) and line[key].strip()
        ),
        "",
    )


def _pi_lines(payload: Any) -> list[dict[str, Any]]:
    if not isinstance(payload, dict):
        return []
    for key in ("lines", "items"):
        if isinstance(payload.get(key), list):
            return [line for line in payload[key] if isinstance(line, dict)]
    for key in ("pi", "source_pi"):
        if isinstance(payload.get(key), dict):
            return _pi_lines(payload[key])
    return []
