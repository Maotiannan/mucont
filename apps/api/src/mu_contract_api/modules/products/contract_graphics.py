from __future__ import annotations

import base64
import hashlib
import re
import subprocess
from datetime import datetime
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from PIL import Image, ImageDraw, ImageFont, UnidentifiedImageError
from pydantic import BaseModel
from sqlalchemy import and_, func, select
from sqlalchemy.orm import Session, sessionmaker

from mu_contract_api.core.database import session_scope
from mu_contract_api.core.ids import new_compact_id
from mu_contract_api.modules.file_storage.repository import (
    claim_confirmed_upload_reference,
    link_version,
    soft_delete_matching_links,
)
from mu_contract_api.modules.file_storage.schemas import FileOwner, PublishRequest
from mu_contract_api.modules.file_storage.service import DurableFileService
from mu_contract_api.modules.platform.storage import LocalStorageService
from mu_contract_api.modules.products.models import (
    ContractAttachmentTemplate,
    ContractGraphicAsset,
    ContractGraphicAssetVersion,
)
from mu_contract_api.modules.products.schemas import (
    ContractAttachmentTemplateInput,
    ContractAttachmentTemplateOutput,
    ContractGraphicAssetListOutput,
    ContractGraphicCandidatesInput,
    ContractGraphicAssetOutput,
    ContractGraphicAssetUpsertInput,
    ContractGraphicAssetVersionOutput,
)


ASSET_TYPES = {"产品图", "商标图", "标签图", "纸盒图", "其它图"}
PACKING_ONLY_ASSET_TYPES = {"商标图", "标签图", "纸盒图"}
SUPPORTED_CONTRACT_ASSET_CONTENT_TYPES = {
    "image/png",
    "image/jpeg",
    "image/webp",
    "image/svg+xml",
    "application/pdf",
}
CONTRACT_GRAPHIC_ASSET_MAX_BYTES = 50 * 1024 * 1024
SLASH_REFERENCE_PATTERN = re.compile(r"(?m)(?<!\S)/([A-Za-z0-9_\-\u4e00-\u9fff]+)")


class ContractGraphicAssetError(ValueError):
    pass


class ContractGraphicAssetDeleteOutput(BaseModel):
    asset_id: str
    is_active: bool
    message: str


def _authorize_graphic_write(session, asset):
    staff = session.info.get("staff")
    if staff is None:
        return
    from fastapi import HTTPException
    from ..accounts.models import Account, BusinessOwnership

    owner = session.get(BusinessOwnership, ("contract_graphic_assets", asset.id), with_for_update=True)
    if not owner or not staff.manages(session.get(Account, owner.owner_id).muledger_user_id):
        raise HTTPException(403, "无权修改该图形资产")
    from ..accounts.deletion import allow_link_removal
    allow_link_removal(session, "contract_graphic_asset", asset.id, {"original"})


def upsert_contract_graphic_asset(
    payload: ContractGraphicAssetUpsertInput,
    *,
    session_factory: sessionmaker[Session],
    storage: LocalStorageService,
    file_service: DurableFileService | None = None,
    now: str | None = None,
) -> ContractGraphicAssetOutput:
    normalized_now = now or datetime.now().isoformat()
    reference_name = _normalize_reference_name(payload.reference_name)
    asset_type = _normalize_asset_type(payload.asset_type)
    categories = _unique_texts(payload.categories)
    if not categories:
        raise ContractGraphicAssetError("图形资产必须至少绑定一个品类")
    with session_scope(session_factory) as session:
        asset = session.get(ContractGraphicAsset, payload.asset_id) if payload.asset_id else None
        if payload.asset_id and asset is None:
            raise ContractGraphicAssetError("图形资产不存在，无法保存维护内容")
        if asset is not None and asset.reference_name != reference_name:
            existing = session.scalar(
                select(ContractGraphicAsset).where(
                    ContractGraphicAsset.reference_name == reference_name,
                    ContractGraphicAsset.id != asset.id,
                )
            )
            if existing is not None:
                raise ContractGraphicAssetError(f"图形资产引用名 /{reference_name} 已存在，不能重复使用")
            asset.reference_name = reference_name
        if asset is None:
            asset = session.scalar(select(ContractGraphicAsset).where(ContractGraphicAsset.reference_name == reference_name))
        if asset is None:
            asset = ContractGraphicAsset(
                id=new_compact_id("contract-graphic-asset"),
                reference_name=reference_name,
                display_name=_clean_text(payload.display_name) or reference_name,
                asset_type=asset_type,
                categories=categories,
                product_ids=_unique_texts(payload.product_ids),
                item_nos=_unique_texts(payload.item_nos),
                customer_keys=_unique_texts(payload.customer_keys),
                is_active=payload.is_active,
                notes=_clean_text(payload.notes),
                active_version_id=None,
                created_at=normalized_now,
                updated_at=normalized_now,
            )
            session.add(asset)
            session.flush()
        else:
            asset.display_name = _clean_text(payload.display_name) or reference_name
            asset.asset_type = asset_type
            asset.categories = categories
            asset.product_ids = _unique_texts(payload.product_ids)
            asset.item_nos = _unique_texts(payload.item_nos)
            asset.customer_keys = _unique_texts(payload.customer_keys)
            asset.is_active = payload.is_active
            asset.notes = _clean_text(payload.notes)
            asset.updated_at = normalized_now
        _authorize_graphic_write(session, asset)
        if session.info.get("staff") and payload.content_base64:
            raise ContractGraphicAssetError("请通过文件上传后绑定图形版本")
        if payload.durable_file_ref is not None:
            if file_service is None:
                raise ContractGraphicAssetError("图形资产持久文件服务不可用")
            _create_asset_version_from_upload(
                session,
                storage=storage,
                file_service=file_service,
                asset=asset,
                payload=payload,
                now=normalized_now,
            )
        elif payload.content_base64:
            if file_service is None:
                raise ContractGraphicAssetError("图形资产持久文件服务不可用")
            _create_asset_version(
                session,
                storage=storage,
                file_service=file_service,
                asset=asset,
                payload=payload,
                now=normalized_now,
            )
        session.flush()
        return _asset_output(session, asset)


def _graphic_versions(session, assets):
    pointers = {asset.active_version_id for asset in assets if asset.active_version_id}
    active = {version.id: version for version in session.scalars(
        select(ContractGraphicAssetVersion).where(ContractGraphicAssetVersion.id.in_(pointers))
    ).all()} if pointers else {}
    missing = [asset.id for asset in assets if asset.active_version_id not in active]
    fallback = {}
    if missing:
        latest = select(ContractGraphicAssetVersion.asset_id,
            func.max(ContractGraphicAssetVersion.version_no).label("latest_no")).where(
                ContractGraphicAssetVersion.asset_id.in_(missing)
            ).group_by(ContractGraphicAssetVersion.asset_id).subquery()
        fallback = {version.asset_id: version for version in session.scalars(
            select(ContractGraphicAssetVersion).join(latest, and_(
                ContractGraphicAssetVersion.asset_id == latest.c.asset_id,
                ContractGraphicAssetVersion.version_no == latest.c.latest_no,
            ))
        ).all()}
    return {asset.id: active.get(asset.active_version_id) or fallback.get(asset.id) for asset in assets}


def _graphic_share_counts(session, assets):
    from ..accounts.models import Account, BusinessOwnership, StaffGrant

    staff = session.info.get("staff")
    if not staff or not staff.allows("contract", "write") or not staff.allows("contract"):
        return {}
    ids = [asset.id for asset in assets if asset.is_active and not getattr(asset, "shared_read_only", False)]
    if not ids:
        return {}
    kind = "contract_graphic_assets"
    rows = session.execute(
        select(BusinessOwnership.object_id, Account.muledger_user_id, func.count(StaffGrant.recipient))
        .join(Account, Account.id == BusinessOwnership.owner_id)
        .outerjoin(StaffGrant, and_(StaffGrant.kind == kind,
                                   StaffGrant.object_id == BusinessOwnership.object_id))
        .where(BusinessOwnership.kind == kind, BusinessOwnership.object_id.in_(ids))
        .group_by(BusinessOwnership.object_id, Account.muledger_user_id)
    )
    return {asset_id: count for asset_id, owner, count in rows
            if staff.manages(owner) and staff.visible("contract", owner)}


def list_contract_graphic_assets(
    *,
    session_factory: sessionmaker[Session],
    query: str | None = None,
    customer_key: str | None = None,
    product_id: str | None = None,
    item_no: str | None = None,
    category: str | None = None,
    module: str | None = None,
    include_inactive: bool = False,
) -> ContractGraphicAssetListOutput:
    normalized_query = _clean_text(query).casefold()
    normalized_customer = _clean_text(customer_key)
    normalized_product = _clean_text(product_id)
    normalized_item = _clean_text(item_no)
    normalized_category = _clean_text(category)
    normalized_module = _normalize_module(module)
    with session_factory() as session:
        statement = select(ContractGraphicAsset)
        if not include_inactive:
            statement = statement.where(ContractGraphicAsset.is_active.is_(True))
        rows = session.scalars(statement.order_by(ContractGraphicAsset.reference_name.asc())).all()
        matched = _matched_assets(rows, normalized_query, normalized_customer, normalized_product,
                                  normalized_item, normalized_category, normalized_module)
        assets = [asset for _, asset, _ in matched]
        versions = _graphic_versions(session, assets)
        counts = _graphic_share_counts(session, assets)
        outputs = [
            _asset_output_with_version(asset, versions.get(asset.id), match_level=match_level,
                                       share_count=counts.get(asset.id))
            for _, asset, match_level in sorted(matched, key=lambda row: (row[0], row[1].reference_name))
        ]
        return ContractGraphicAssetListOutput(assets=outputs)


def _matched_assets(rows, normalized_query, normalized_customer, normalized_product,
                    normalized_item, normalized_category, normalized_module):
    matched: list[tuple[int, ContractGraphicAsset, str]] = []
    for asset in rows:
        if normalized_query and normalized_query not in _asset_search_text(asset).casefold():
            continue
        if normalized_module and not asset_type_allowed_in_module(asset.asset_type, normalized_module):
            continue
        match_level = _asset_match_level(
            asset,
            customer_key=normalized_customer,
            product_id=normalized_product,
            item_no=normalized_item,
            category=normalized_category,
        )
        if any([normalized_customer, normalized_product, normalized_item, normalized_category]) and not match_level:
            continue
        priority = {
            "客户+产品": 1,
            "客户+品类": 2,
            "通用+产品": 3,
            "通用品类": 4,
        }.get(match_level or "通用品类", 9)
        matched.append((priority, asset, match_level or ""))
    return sorted(matched, key=lambda row: (row[0], row[1].reference_name))


def batch_contract_graphic_candidates(*, session_factory, payload: ContractGraphicCandidatesInput) -> dict:
    with session_factory() as session:
        rows = session.scalars(select(ContractGraphicAsset).where(
            ContractGraphicAsset.is_active.is_(True)
        ).order_by(ContractGraphicAsset.reference_name.asc())).all()
        selected: dict[str, ContractGraphicAsset] = {}

        def matches(*, module, customer="", product="", item="", category="", query=""):
            matched = _matched_assets(rows, _clean_text(query).casefold(), _clean_text(customer),
                _clean_text(product), _clean_text(item), _clean_text(category), module)
            for _, asset, _ in matched:
                selected[asset.id] = asset
            return [{"asset_id": asset.id, "match_level": level} for _, asset, level in matched]

        contexts = {context.key: {module: matches(module=module,
            customer=context.customer_key, product=context.product_id,
            item=context.item_no, category=context.category)
            for module in payload.modules} for context in payload.contexts}
        globals_ = {module: {
            "all": matches(module=module),
            "otherGlobal": matches(module=module, category="全部品类", query="其它图"),
        } for module in payload.modules} if payload.include_globals else {}
        assets = list(selected.values())
        versions = _graphic_versions(session, assets)
        return {
            "assets": {asset.id: _asset_output_with_version(asset,
                versions.get(asset.id)).model_dump(mode="json")
                for asset in assets},
            "contexts": contexts, "globals": globals_,
        }


def soft_delete_contract_graphic_asset(
    *,
    session_factory: sessionmaker[Session],
    asset_id: str,
    recovery_days: int = 30,
) -> ContractGraphicAssetDeleteOutput:
    with session_scope(session_factory) as session:
        asset = session.get(ContractGraphicAsset, asset_id)
        if asset is None:
            raise LookupError("图形资产不存在，无法删除")
        _authorize_graphic_write(session, asset)
        deleted_at = datetime.now()
        asset.is_active = False
        asset.updated_at = deleted_at.isoformat()
        soft_delete_matching_links(
            session,
            owner_type="contract_graphic_asset",
            owner_id=asset_id,
            roles={"original"},
            now=deleted_at,
            recovery_days=recovery_days,
        )
        session.flush()
        return ContractGraphicAssetDeleteOutput(
            asset_id=asset.id,
            is_active=asset.is_active,
            message="图形资产已删除，历史文件引用不受影响",
        )


def get_contract_graphic_asset_reference_map(
    session: Session,
    references: set[str],
) -> dict[str, dict[str, Any]]:
    if not references:
        return {}
    rows = session.scalars(
        select(ContractGraphicAsset).where(
            ContractGraphicAsset.reference_name.in_(sorted(references)),
            ContractGraphicAsset.is_active.is_(True),
        )
    ).all()
    result: dict[str, dict[str, Any]] = {}
    for asset in rows:
        version = _active_version(session, asset)
        if version is None:
            continue
        result[asset.reference_name] = {
            "asset_id": asset.id,
            "reference_name": asset.reference_name,
            "display_name": asset.display_name,
            "asset_type": asset.asset_type,
            "version_id": version.id,
            "version_no": version.version_no,
            "preview_storage_path": version.preview_storage_path,
            "original_storage_path": version.original_storage_path,
            "conversion_status": version.conversion_status,
        }
    return result


def get_contract_graphic_asset_map_by_ids(
    session: Session,
    asset_ids: set[str],
) -> dict[str, dict[str, Any]]:
    if not asset_ids:
        return {}
    rows = session.scalars(
        select(ContractGraphicAsset).where(
            ContractGraphicAsset.id.in_(sorted(asset_ids)),
            ContractGraphicAsset.is_active.is_(True),
        )
    ).all()
    result: dict[str, dict[str, Any]] = {}
    for asset in rows:
        version = _active_version(session, asset)
        if version is None:
            continue
        result[asset.id] = {
            "asset_id": asset.id,
            "reference_name": asset.reference_name,
            "display_name": asset.display_name,
            "asset_type": asset.asset_type,
            "version_id": version.id,
            "version_no": version.version_no,
            "preview_storage_path": version.preview_storage_path,
            "original_storage_path": version.original_storage_path,
            "conversion_status": version.conversion_status,
        }
    return result


def extract_slash_asset_references(text: str | None) -> list[str]:
    if not text:
        return []
    return _unique_texts(match.group(1) for match in SLASH_REFERENCE_PATTERN.finditer(text))


def strip_slash_asset_references(text: str | None) -> str:
    if not text:
        return ""
    return SLASH_REFERENCE_PATTERN.sub("", text)


def asset_type_allowed_in_module(asset_type: str, module: str) -> bool:
    normalized_module = _normalize_module(module)
    if not normalized_module:
        return True
    if asset_type in PACKING_ONLY_ASSET_TYPES:
        return normalized_module == "packing"
    return asset_type in {"产品图", "其它图"}


def upsert_contract_attachment_template(
    payload: ContractAttachmentTemplateInput,
    *,
    session_factory: sessionmaker[Session],
) -> ContractAttachmentTemplateOutput:
    updated_at = _clean_text(payload.updated_at) or datetime.now().isoformat()
    category = _clean_text(payload.category)
    if not category:
        raise ContractGraphicAssetError("合同附页模板必须绑定品类")
    customer_key = _clean_text(payload.customer_key)
    product_id = _clean_text(payload.product_id)
    scope = _template_scope(customer_key=customer_key, product_id=product_id)
    with session_scope(session_factory) as session:
        record = session.scalar(
            select(ContractAttachmentTemplate).where(
                ContractAttachmentTemplate.scope == scope,
                ContractAttachmentTemplate.customer_key == (customer_key or None),
                ContractAttachmentTemplate.product_id == (product_id or None),
                ContractAttachmentTemplate.category == category,
            )
        )
        if record is None:
            record = ContractAttachmentTemplate(
                id=new_compact_id("contract-attachment-template"),
                scope=scope,
                customer_key=customer_key or None,
                product_id=product_id or None,
                category=category,
                show_color_quantity_note=payload.show_color_quantity_note,
                customer_exclusive=payload.customer_exclusive,
                is_active=payload.is_active,
                updated_at=updated_at,
            )
            session.add(record)
        _apply_contract_attachment_template(record, payload, updated_at=updated_at)
        session.flush()
        return _template_output(record)


def upsert_contract_attachment_template_from_maintenance(
    session: Session,
    *,
    product_id: str,
    category: str | None,
    customer_key: str | None,
    delivery_place: str | None,
    color_quantity_note: str | None,
    show_color_quantity_note: bool,
    packing_text: str | None,
    quality_text: str | None,
    other_requirements: list[dict[str, Any]],
    side_mark_text: str | None,
    updated_at: str,
) -> None:
    normalized_category = _clean_text(category)
    if not normalized_category:
        return
    normalized_customer = _clean_text(customer_key)
    scope = _template_scope(customer_key=normalized_customer, product_id="")
    record = session.scalar(
        select(ContractAttachmentTemplate).where(
            ContractAttachmentTemplate.scope == scope,
            ContractAttachmentTemplate.customer_key == (normalized_customer or None),
            ContractAttachmentTemplate.product_id.is_(None),
            ContractAttachmentTemplate.category == normalized_category,
        )
    )
    if record is None:
        record = ContractAttachmentTemplate(
            id=new_compact_id("contract-attachment-template"),
            scope=scope,
            customer_key=normalized_customer or None,
            product_id=None,
            category=normalized_category,
            customer_exclusive=bool(normalized_customer),
            is_active=True,
            updated_at=updated_at,
        )
        session.add(record)
    record.delivery_place = _clean_text(delivery_place)
    record.color_quantity_note = _clean_text(color_quantity_note)
    record.show_color_quantity_note = bool(show_color_quantity_note)
    record.packing_text = _clean_text(packing_text)
    record.quality_text = _clean_text(quality_text)
    record.other_requirements_text = _requirements_to_text(other_requirements)
    record.side_mark_text = _clean_text(side_mark_text)
    record.updated_at = updated_at


def resolve_contract_attachment_template_chain(
    session: Session,
    *,
    customer_key: str | None,
    product_id: str | None,
    category: str | None,
) -> list[ContractAttachmentTemplate]:
    normalized_customer = _clean_text(customer_key)
    normalized_product = _clean_text(product_id)
    normalized_category = _clean_text(category)
    if not normalized_category:
        return []
    candidates = [
        ("customer_product", normalized_customer, normalized_product),
        ("customer_category", normalized_customer, ""),
        ("product_general", "", normalized_product),
        ("category_general", "", ""),
    ]
    result: list[ContractAttachmentTemplate] = []
    for scope, customer, product in candidates:
        if scope.startswith("customer") and not customer:
            continue
        if scope.endswith("product") and not product:
            continue
        statement = select(ContractAttachmentTemplate).where(
            ContractAttachmentTemplate.scope == scope,
            ContractAttachmentTemplate.category == normalized_category,
            ContractAttachmentTemplate.is_active.is_(True),
        )
        if customer:
            statement = statement.where(ContractAttachmentTemplate.customer_key == customer)
        else:
            statement = statement.where(ContractAttachmentTemplate.customer_key.is_(None))
        if product:
            statement = statement.where(ContractAttachmentTemplate.product_id == product)
        else:
            statement = statement.where(ContractAttachmentTemplate.product_id.is_(None))
        record = session.scalar(statement.order_by(ContractAttachmentTemplate.updated_at.desc()))
        if record is not None:
            result.append(record)
    return result


def resolve_contract_attachment_template(
    session: Session,
    *,
    customer_key: str | None,
    product_id: str | None,
    category: str | None,
) -> ContractAttachmentTemplate | None:
    return next(
        iter(
            resolve_contract_attachment_template_chain(
                session,
                customer_key=customer_key,
                product_id=product_id,
                category=category,
            )
        ),
        None,
    )


def contract_attachment_template_field_value(
    record: ContractAttachmentTemplate,
    field: str,
) -> Any:
    """Expose one legacy template field for the per-field inheritance bridge."""

    if field == "other_requirements":
        return [
            {"text": line.strip(), "font_size": 10, "bold": False, "alignment": "left"}
            for line in (record.other_requirements_text or "").splitlines()
            if line.strip()
        ]
    if field in {
        "delivery_place",
        "color_quantity_note",
        "show_color_quantity_note",
        "packing_text",
        "quality_text",
        "side_mark_text",
    }:
        return getattr(record, field)
    return None


def _create_asset_version(
    session: Session,
    *,
    storage: LocalStorageService,
    file_service: DurableFileService,
    asset: ContractGraphicAsset,
    payload: ContractGraphicAssetUpsertInput,
    now: str,
) -> None:
    if not payload.file_name or not payload.content_type:
        raise ContractGraphicAssetError("上传图形资产版本必须提供文件名和文件类型")
    content_type = _normalize_content_type(payload.content_type)
    try:
        content = base64.b64decode(payload.content_base64 or "", validate=True)
    except ValueError as exc:
        raise ContractGraphicAssetError("图形资产文件内容不是有效的 base64") from exc
    if len(content) > CONTRACT_GRAPHIC_ASSET_MAX_BYTES:
        raise ContractGraphicAssetError("图形资产文件不能超过 50MB")
    next_version = _next_asset_version_no(session, asset.id)
    safe_name = _safe_asset_file_name(payload.file_name, content_type)
    original_path = (
        f"generated/contract-graphic-assets/{asset.id}/v{next_version}/original/{safe_name}"
    )
    published = file_service.publish_bytes(
        session,
        request=PublishRequest(
            logical_path=original_path,
            file_name=safe_name,
            content_type=content_type,
            operation_scope=f"compat-contract-graphic:{asset.id}",
            idempotency_key=hashlib.sha256(content).hexdigest(),
            owner=FileOwner(
                object_type="contract_graphic_asset",
                object_id=asset.id,
                role="original",
                link_key="current",
            ),
        ),
        content=content,
    )
    preview_content, conversion_status = _preview_png(content, content_type, display_name=asset.display_name)
    preview_name = f"{Path(safe_name).stem}.png"
    preview = storage.write_file(
        f"generated/contract-graphic-assets/{asset.id}/v{next_version}/preview/{preview_name}",
        preview_content,
        file_name=preview_name,
    )
    version = ContractGraphicAssetVersion(
        id=new_compact_id("contract-graphic-asset-version"),
        asset_id=asset.id,
        version_no=next_version,
        file_name=safe_name,
        content_type=content_type,
        original_storage_path=published.object.storage_path,
        preview_storage_path=preview.storage_path,
        file_size=published.version.byte_size,
        file_hash=published.version.sha256,
        conversion_status=conversion_status,
        created_at=now,
    )
    session.add(version)
    session.flush()
    asset.active_version_id = version.id
    asset.updated_at = now


def _create_asset_version_from_upload(
    session: Session,
    *,
    storage: LocalStorageService,
    file_service: DurableFileService,
    asset: ContractGraphicAsset,
    payload: ContractGraphicAssetUpsertInput,
    now: str,
) -> None:
    reference = payload.durable_file_ref
    if reference is None:
        raise ContractGraphicAssetError("图形资产上传版本引用缺失")
    if session.info.get("staff"):
        session.info["graphic_upload"] = (asset.id, asset.reference_name, payload.durable_file_ref.version_id)
    claimed = claim_confirmed_upload_reference(
        session,
        reference=reference,
        actor_account_id=session.info.get("actor_id"),
        expected_owner_type="contract_graphic_asset",
        expected_owner_ids={asset.id, asset.reference_name},
        allowed_upload_kinds={"contract_graphic"},
        allowed_owner_roles={"original"},
    )
    content_type = _normalize_content_type(claimed.version.content_type or "")
    safe_name = _safe_asset_file_name(claimed.version.file_name, content_type)
    with file_service.open_verified(session, claimed.version.id) as source:
        content = source.read(CONTRACT_GRAPHIC_ASSET_MAX_BYTES + 1)
    if len(content) != claimed.version.byte_size or len(content) > CONTRACT_GRAPHIC_ASSET_MAX_BYTES:
        raise ContractGraphicAssetError("图形资产文件大小校验失败")
    if hashlib.sha256(content).hexdigest() != claimed.version.sha256:
        raise ContractGraphicAssetError("图形资产文件摘要校验失败")

    next_version = _next_asset_version_no(session, asset.id)
    preview_content, conversion_status = _preview_png(
        content,
        content_type,
        display_name=asset.display_name,
    )
    preview_name = f"{Path(safe_name).stem}.png"
    preview = storage.write_file(
        f"generated/contract-graphic-assets/{asset.id}/v{next_version}/preview/{preview_name}",
        preview_content,
        file_name=preview_name,
    )
    version = ContractGraphicAssetVersion(
        id=new_compact_id("contract-graphic-asset-version"),
        asset_id=asset.id,
        version_no=next_version,
        file_name=safe_name,
        content_type=content_type,
        original_storage_path=claimed.object.storage_path,
        preview_storage_path=preview.storage_path,
        file_size=claimed.version.byte_size,
        file_hash=claimed.version.sha256,
        conversion_status=conversion_status,
        created_at=now,
    )
    session.add(version)
    link_version(
        session,
        version_id=claimed.version.id,
        owner=FileOwner(
            object_type="contract_graphic_asset",
            object_id=asset.id,
            role="original",
            link_key="current",
        ),
    )
    session.flush()
    asset.active_version_id = version.id
    asset.updated_at = now


def _preview_png(content: bytes, content_type: str, *, display_name: str) -> tuple[bytes, str]:
    if content_type in {"image/png", "image/jpeg", "image/webp"}:
        try:
            image = Image.open(BytesIO(content)).convert("RGBA")
            image.thumbnail((1200, 1200))
            buffer = BytesIO()
            image.save(buffer, format="PNG")
            return buffer.getvalue(), "converted"
        except UnidentifiedImageError:
            return _placeholder_png(display_name, "图片无法解析"), "placeholder"
    if content_type == "application/pdf":
        converted = _pdf_first_page_png(content)
        if converted is not None:
            return converted, "converted"
        return _placeholder_png(display_name, "PDF 预览转换失败"), "placeholder"
    if content_type == "image/svg+xml":
        return _placeholder_png(display_name, "SVG 已保存，预览待转换"), "placeholder"
    return _placeholder_png(display_name, "未知文件"), "placeholder"


def render_contract_graphic_preview_bytes(
    content: bytes,
    content_type: str,
    *,
    display_name: str,
) -> bytes:
    return _preview_png(content, content_type, display_name=display_name)[0]


def _pdf_first_page_png(content: bytes) -> bytes | None:
    with TemporaryDirectory() as directory:
        root = Path(directory)
        source = root / "source.pdf"
        output_prefix = root / "preview"
        source.write_bytes(content)
        try:
            subprocess.run(
                ["pdftoppm", "-png", "-singlefile", "-f", "1", "-l", "1", str(source), str(output_prefix)],
                check=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=15,
            )
        except (OSError, subprocess.CalledProcessError, subprocess.TimeoutExpired):
            return None
        preview = output_prefix.with_suffix(".png")
        return preview.read_bytes() if preview.exists() else None


def _placeholder_png(display_name: str, message: str) -> bytes:
    image = Image.new("RGB", (640, 360), "white")
    draw = ImageDraw.Draw(image)
    draw.rectangle((8, 8, 632, 352), outline="#1f2937", width=3)
    font = ImageFont.load_default()
    draw.text((32, 100), display_name[:80], fill="#111827", font=font)
    draw.text((32, 150), message, fill="#6b7280", font=font)
    buffer = BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def _asset_output(
    session: Session,
    asset: ContractGraphicAsset,
    *,
    match_level: str | None = None,
) -> ContractGraphicAssetOutput:
    return _asset_output_with_version(asset, _active_version(session, asset), match_level=match_level)


def _asset_output_with_version(asset, version, *, match_level=None, share_count=None) -> ContractGraphicAssetOutput:
    active_version = _version_output(version) if version else None
    return ContractGraphicAssetOutput(
        share_count=share_count,
        shared_read_only=getattr(asset, "shared_read_only", False),
        asset_id=asset.id,
        reference_name=asset.reference_name,
        display_name=asset.display_name,
        asset_type=asset.asset_type,
        categories=list(asset.categories or []),
        product_ids=list(asset.product_ids or []),
        item_nos=list(asset.item_nos or []),
        customer_keys=list(asset.customer_keys or []),
        is_active=asset.is_active,
        notes=asset.notes,
        match_level=match_level,
        created_at=asset.created_at,
        updated_at=asset.updated_at,
        active_version=active_version,
        conversion_status=active_version.conversion_status if active_version else "metadata-only",
    )


def _version_output(version: ContractGraphicAssetVersion) -> ContractGraphicAssetVersionOutput:
    return ContractGraphicAssetVersionOutput(
        version_id=version.id,
        version_no=version.version_no,
        file_name=version.file_name,
        content_type=version.content_type,
        original_storage_path=version.original_storage_path,
        preview_storage_path=version.preview_storage_path,
        file_size=version.file_size,
        file_hash=version.file_hash,
        conversion_status=version.conversion_status,
        created_at=version.created_at,
        preview_url=f"/products/contract-graphic-assets/file?storage_path={version.preview_storage_path}",
    )


def _active_version(session: Session, asset: ContractGraphicAsset) -> ContractGraphicAssetVersion | None:
    if asset.active_version_id:
        version = session.get(ContractGraphicAssetVersion, asset.active_version_id)
        if version is not None:
            return version
    return session.scalar(
        select(ContractGraphicAssetVersion)
        .where(ContractGraphicAssetVersion.asset_id == asset.id)
        .order_by(ContractGraphicAssetVersion.version_no.desc())
    )


def _next_asset_version_no(session: Session, asset_id: str) -> int:
    versions = session.scalars(
        select(ContractGraphicAssetVersion.version_no).where(ContractGraphicAssetVersion.asset_id == asset_id)
    ).all()
    return (max(versions) if versions else 0) + 1


def _asset_match_level(
    asset: ContractGraphicAsset,
    *,
    customer_key: str,
    product_id: str,
    item_no: str,
    category: str,
) -> str:
    categories = {_normalize_key(value) for value in asset.categories or []}
    category_matches = bool(category and _normalize_key(category) in categories)
    # 资产显式声明了品类、但与当前产品品类不符 → 排除；未声明品类的视为「通用」并保留。
    if category and categories and not category_matches:
        return ""
    customers = {_normalize_key(value) for value in asset.customer_keys or []}
    products = {_normalize_key(value) for value in asset.product_ids or []}
    item_nos = {_normalize_key(value) for value in asset.item_nos or []}
    customer_matches = bool(customer_key and _normalize_key(customer_key) in customers)
    product_matches = bool(
        (product_id and _normalize_key(product_id) in products)
        or (item_no and _normalize_key(item_no) in item_nos)
    )
    # 客户 / 产品不匹配不再排除资产——它们只用于抬高匹配级别（让最相关的排前面）。
    # 这样「同品类」的图片资产对该品类下的所有产品都能作为斜杠候选出现，而不是只有
    # 维护时显式勾选过的少数产品才能用（旧逻辑导致绝大多数产品看不到任何候选）。
    if customer_matches and product_matches:
        return "客户+产品"
    if customer_matches:
        return "客户+品类"
    if product_matches:
        return "通用+产品"
    if category_matches:
        return "通用品类"
    # 资产未声明品类（纯通用图，如 logo）时，对任何产品都作为通用候选保留。
    if not categories:
        return "通用"
    return ""


def _asset_search_text(asset: ContractGraphicAsset) -> str:
    parts = [
        asset.reference_name,
        asset.display_name,
        asset.asset_type,
        asset.notes,
        *(asset.categories or []),
        *(asset.product_ids or []),
        *(asset.item_nos or []),
        *(asset.customer_keys or []),
    ]
    return " ".join(str(part) for part in parts if part)


def _apply_contract_attachment_template(
    record: ContractAttachmentTemplate,
    payload: ContractAttachmentTemplateInput,
    *,
    updated_at: str,
) -> None:
    record.delivery_place = _clean_text(payload.delivery_place)
    record.color_quantity_note = _clean_text(payload.color_quantity_note)
    record.show_color_quantity_note = payload.show_color_quantity_note
    record.packing_text = _clean_text(payload.packing_text)
    record.quality_text = _clean_text(payload.quality_text)
    record.other_requirements_text = _clean_text(payload.other_requirements_text)
    record.side_mark_text = _clean_text(payload.side_mark_text)
    record.customer_exclusive = payload.customer_exclusive
    record.is_active = payload.is_active
    record.updated_at = updated_at


def _template_output(record: ContractAttachmentTemplate) -> ContractAttachmentTemplateOutput:
    return ContractAttachmentTemplateOutput(
        template_id=record.id,
        scope=record.scope,
        product_id=record.product_id,
        category=record.category,
        customer_key=record.customer_key,
        customer_exclusive=record.customer_exclusive,
        delivery_place=record.delivery_place,
        color_quantity_note=record.color_quantity_note,
        show_color_quantity_note=record.show_color_quantity_note,
        packing_text=record.packing_text,
        quality_text=record.quality_text,
        other_requirements_text=record.other_requirements_text,
        side_mark_text=record.side_mark_text,
        is_active=record.is_active,
        updated_at=record.updated_at,
    )


def _template_scope(*, customer_key: str, product_id: str) -> str:
    if customer_key and product_id:
        return "customer_product"
    if customer_key:
        return "customer_category"
    if product_id:
        return "product_general"
    return "category_general"


def _requirements_to_text(requirements: list[dict[str, Any]]) -> str:
    return "\n".join(
        text
        for text in (_clean_text(requirement.get("text")) for requirement in requirements or [])
        if text
    )


def _normalize_reference_name(value: str) -> str:
    normalized = _clean_text(value)
    if not normalized:
        raise ContractGraphicAssetError("图形资产引用名不能为空")
    if normalized.startswith("/"):
        normalized = normalized[1:].strip()
    if re.search(r"\s", normalized):
        raise ContractGraphicAssetError("图形资产引用名不能包含空格，请使用类似 包装图A 的短名称")
    if not re.fullmatch(r"[A-Za-z0-9_\-\u4e00-\u9fff]+", normalized):
        raise ContractGraphicAssetError("图形资产引用名只能包含中文、英文、数字、下划线或短横线")
    return normalized


def _normalize_asset_type(value: str) -> str:
    normalized = _clean_text(value)
    if normalized not in ASSET_TYPES:
        raise ContractGraphicAssetError("图形资产类型只能是：产品图、商标图、标签图、纸盒图、其它图")
    return normalized


def _normalize_content_type(value: str) -> str:
    normalized = _clean_text(value).lower()
    if normalized == "image/jpg":
        normalized = "image/jpeg"
    if normalized not in SUPPORTED_CONTRACT_ASSET_CONTENT_TYPES:
        raise ContractGraphicAssetError("图形资产只支持 PNG、JPG、WEBP、SVG、PDF")
    return normalized


def _normalize_module(value: str | None) -> str:
    normalized = _clean_text(value).casefold()
    aliases = {
        "包装": "packing",
        "packing": "packing",
        "品质": "quality",
        "quality": "quality",
        "其他要求": "other",
        "other": "other",
        "侧唛": "side_mark",
        "side_mark": "side_mark",
        "颜色数量": "color_quantity",
        "color_quantity": "color_quantity",
    }
    return aliases.get(normalized, normalized)


def _safe_asset_file_name(file_name: str, content_type: str) -> str:
    raw = Path(file_name.strip()).name
    suffix = Path(raw).suffix.lower()
    if suffix not in {".png", ".jpg", ".jpeg", ".webp", ".svg", ".pdf"}:
        suffix = {
            "image/png": ".png",
            "image/jpeg": ".jpg",
            "image/webp": ".webp",
            "image/svg+xml": ".svg",
            "application/pdf": ".pdf",
        }.get(content_type, ".bin")
    stem = re.sub(r"[^a-zA-Z0-9_.\-\u4e00-\u9fff]+", "-", Path(raw).stem or "asset").strip("-")[:80]
    return f"{stem or 'asset'}{suffix}"


def _unique_texts(values) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for value in values or []:
        text = _clean_text(value)
        key = _normalize_key(text)
        if not text or key in seen:
            continue
        seen.add(key)
        result.append(text)
    return result


def _normalize_key(value: str) -> str:
    return _clean_text(value).casefold()


def _clean_text(value: object) -> str:
    return str(value or "").strip()


def content_hash(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()
