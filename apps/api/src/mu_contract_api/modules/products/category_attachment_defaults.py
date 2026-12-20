from __future__ import annotations

from datetime import datetime
from pathlib import PurePosixPath
from typing import Any

from sqlalchemy.orm import Session, sessionmaker

from mu_contract_api.core.database import session_scope
from mu_contract_api.modules.file_storage.repository import claim_confirmed_upload_reference
from mu_contract_api.modules.orders.models import ContractAttachmentCategoryDefaultRecord
from mu_contract_api.modules.products.models import ProductCategoryDisplayPreference
from mu_contract_api.modules.products.schemas import (
    ProductCategoryAttachmentDefaultInput,
    ProductCategoryAttachmentDefaultOutput,
    ProductCategoryDisplayPreferenceInput,
    ProductCategoryDisplayPreferenceOutput,
)


ALLOWED_ATTACHMENT_STORAGE_ROOTS = {"generated", "products"}
ALLOWED_REQUIREMENT_ALIGNMENTS = {"left", "center", "right"}


def get_category_attachment_default(
    *,
    session_factory: sessionmaker[Session],
    category: str,
) -> ProductCategoryAttachmentDefaultOutput:
    with session_factory() as session:
        return category_attachment_default_output(session, category)


def save_category_attachment_default(
    *,
    session_factory: sessionmaker[Session],
    category: str,
    payload: ProductCategoryAttachmentDefaultInput,
) -> ProductCategoryAttachmentDefaultOutput:
    normalized_category = _required_category(category)
    normalized = normalize_category_attachment_payload(payload)
    updated_at = _clean_text(payload.updated_at) or datetime.now().isoformat()
    with session_scope(session_factory) as session:
        allowed_paths = set(normalized.packing_image_paths)
        if normalized.side_mark_image_path:
            allowed_paths.add(normalized.side_mark_image_path)
        if session.info.get("staff"):
            from fastapi import HTTPException
            from .standards import current
            original = current(session,normalized_category)
            prior = category_attachment_default_output(session, normalized_category)
            existing = {*prior.packing_image_paths, prior.side_mark_image_path}
            if allowed_paths - existing - {ref.logical_path for ref in normalized.durable_file_refs}:
                raise HTTPException(403, "请先上传该品类的图片")
            updated_at = datetime.now().isoformat()
            session.info["attachment_image_versions"] = {ref.version_id for ref in normalized.durable_file_refs}
        for reference in normalized.durable_file_refs:
            if reference.logical_path not in allowed_paths:
                raise ValueError("durable file reference is not present in category image paths")
            claim_confirmed_upload_reference(
                session,
                reference=reference,
                actor_account_id=session.info.get("actor_id"),
                expected_owner_type="product_category",
                expected_owner_ids={normalized_category},
                allowed_upload_kinds={"contract_attachment_image"},
                allowed_owner_roles={"packing_image", "side_mark_image"},
            )
        from .standards import for_save
        record = for_save(session, normalized_category, updated_at)
        _apply_category_attachment_default(record, normalized, updated_at=updated_at)
        if session.info.get("staff"):
            from .standard_images import bind
            bind(session, record, normalized.durable_file_refs, [original])
        session.flush()
        return _category_attachment_default_output(record)


def category_attachment_default_output(
    session: Session,
    category: str | None,
) -> ProductCategoryAttachmentDefaultOutput:
    normalized_category = _clean_text(category)
    if not normalized_category:
        return ProductCategoryAttachmentDefaultOutput(category="")
    from .standards import current
    record = current(session, normalized_category)
    if record is None:
        return ProductCategoryAttachmentDefaultOutput(category=normalized_category)
    return _category_attachment_default_output(record)


def get_category_display_preference(
    *,
    session_factory: sessionmaker[Session],
    category: str,
) -> ProductCategoryDisplayPreferenceOutput:
    with session_factory() as session:
        return category_display_preference_output(session, category)


def save_category_display_preference(
    *,
    session_factory: sessionmaker[Session],
    category: str,
    payload: ProductCategoryDisplayPreferenceInput,
) -> ProductCategoryDisplayPreferenceOutput:
    normalized_category = _required_category(category)
    updated_at = _clean_text(payload.updated_at) or datetime.now().isoformat()
    with session_scope(session_factory) as session:
        if session.info.get("staff"):
            updated_at = datetime.now().isoformat()
        record = session.get(ProductCategoryDisplayPreference, normalized_category)
        if record is None:
            record = ProductCategoryDisplayPreference(
                category=normalized_category,
                pi_large_image_default=bool(payload.pi_large_image_default),
                updated_by_account_id=_clean_text(payload.updated_by_account_id) or None,
                created_at=updated_at,
                updated_at=updated_at,
            )
            session.add(record)
        else:
            record.pi_large_image_default = bool(payload.pi_large_image_default)
            record.updated_by_account_id = _clean_text(payload.updated_by_account_id) or None
            record.updated_at = updated_at
        session.flush()
        return _category_display_preference_output(record)


def category_display_preference_output(
    session: Session,
    category: str | None,
) -> ProductCategoryDisplayPreferenceOutput:
    normalized_category = _clean_text(category)
    if not normalized_category:
        return ProductCategoryDisplayPreferenceOutput(category="")
    record = session.get(ProductCategoryDisplayPreference, normalized_category)
    if record is None:
        return ProductCategoryDisplayPreferenceOutput(category=normalized_category)
    return _category_display_preference_output(record)


def normalize_category_attachment_payload(
    payload: ProductCategoryAttachmentDefaultInput,
) -> ProductCategoryAttachmentDefaultInput:
    packing_image_paths = validate_attachment_storage_paths(payload.packing_image_paths)
    side_mark_image_path = validate_attachment_storage_path(payload.side_mark_image_path)
    return payload.model_copy(
        update={
            "delivery_place": _clean_text(payload.delivery_place) or None,
            "color_quantity_note": _clean_text(payload.color_quantity_note) or None,
            "packing_text": _clean_text(payload.packing_text) or None,
            "packing_image_paths": packing_image_paths,
            "quality_text": _clean_text(payload.quality_text) or None,
            "other_requirements": normalize_requirement_rows(payload.other_requirements),
            "side_mark_text": _clean_text(payload.side_mark_text) or None,
            "side_mark_image_path": side_mark_image_path,
            "updated_by_account_id": _clean_text(payload.updated_by_account_id) or None,
        }
    )


def validate_attachment_storage_paths(paths: list[str] | None) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for value in paths or []:
        path = validate_attachment_storage_path(value)
        if not path or path in seen:
            continue
        seen.add(path)
        result.append(path)
    return result


def validate_attachment_storage_path(value: str | None) -> str | None:
    normalized = _clean_text(value).replace("\\", "/")
    if not normalized:
        return None
    path = PurePosixPath(normalized)
    if path.is_absolute() or ".." in path.parts:
        raise ValueError("合同附页图片路径必须位于系统存储目录内")
    if not path.parts or path.parts[0].casefold() not in ALLOWED_ATTACHMENT_STORAGE_ROOTS:
        raise ValueError("合同附页图片路径只允许使用 generated 或 PRODUCTS 存储目录")
    return path.as_posix()


def normalize_requirement_rows(rows: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for row in rows or []:
        text = _clean_text(row.get("text"))
        if not text:
            continue
        try:
            font_size = int(row.get("font_size", 10))
        except (TypeError, ValueError) as exc:
            raise ValueError("合同附页要求行字号必须是 6 到 72 的整数") from exc
        if not 6 <= font_size <= 72:
            raise ValueError("合同附页要求行字号必须是 6 到 72 的整数")
        alignment = _clean_text(row.get("alignment")) or "left"
        if alignment not in ALLOWED_REQUIREMENT_ALIGNMENTS:
            raise ValueError("合同附页要求行对齐方式只能是 left、center 或 right")
        normalized: dict[str, Any] = {"text": text}
        if "font_size" in row:
            normalized["font_size"] = font_size
        if "bold" in row:
            normalized["bold"] = bool(row.get("bold"))
        if "alignment" in row:
            normalized["alignment"] = alignment
        result.append(normalized)
    return result


def _apply_category_attachment_default(
    record: ContractAttachmentCategoryDefaultRecord,
    payload: ProductCategoryAttachmentDefaultInput,
    *,
    updated_at: str,
) -> None:
    record.delivery_place = payload.delivery_place
    record.color_quantity_note = payload.color_quantity_note
    record.show_color_quantity_note = bool(payload.show_color_quantity_note)
    record.packing_text = payload.packing_text
    record.packing_image_paths = list(payload.packing_image_paths)
    record.quality_text = payload.quality_text
    record.other_requirements = list(payload.other_requirements)
    record.side_mark_text = payload.side_mark_text
    record.side_mark_image_path = payload.side_mark_image_path
    record.show_purchase_contract_no_in_header = bool(payload.show_purchase_contract_no_in_header)
    record.updated_by_account_id = payload.updated_by_account_id
    record.updated_at = updated_at


def _category_attachment_default_output(
    record: ContractAttachmentCategoryDefaultRecord,
) -> ProductCategoryAttachmentDefaultOutput:
    return ProductCategoryAttachmentDefaultOutput(
        category=record.category,
        delivery_place=record.delivery_place,
        color_quantity_note=record.color_quantity_note,
        show_color_quantity_note=bool(record.show_color_quantity_note),
        packing_text=record.packing_text,
        packing_image_paths=list(record.packing_image_paths or []),
        quality_text=record.quality_text,
        other_requirements=list(record.other_requirements or []),
        side_mark_text=record.side_mark_text,
        side_mark_image_path=record.side_mark_image_path,
        show_purchase_contract_no_in_header=bool(record.show_purchase_contract_no_in_header),
        updated_by_account_id=record.updated_by_account_id,
        created_at=record.created_at,
        updated_at=record.updated_at,
    )


def _category_display_preference_output(
    record: ProductCategoryDisplayPreference,
) -> ProductCategoryDisplayPreferenceOutput:
    return ProductCategoryDisplayPreferenceOutput(
        category=record.category,
        pi_large_image_default=bool(record.pi_large_image_default),
        updated_by_account_id=record.updated_by_account_id,
        created_at=record.created_at,
        updated_at=record.updated_at,
    )


def _required_category(value: str | None) -> str:
    category = _clean_text(value)
    if not category:
        raise ValueError("产品品类不能为空")
    return category


def _clean_text(value: Any) -> str:
    text = str(value or "").strip()
    return "" if text.casefold() == "null" else text
