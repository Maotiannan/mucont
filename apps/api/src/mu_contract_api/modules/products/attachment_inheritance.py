from __future__ import annotations

from dataclasses import dataclass, fields
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from mu_contract_api.modules.orders.models import ContractAttachmentCategoryDefaultRecord
from mu_contract_api.modules.products.contract_graphics import (
    contract_attachment_template_field_value,
    resolve_contract_attachment_template_chain,
)
from mu_contract_api.modules.products.models import Product, ProductAttachmentDefault, ProductOverride, ProductPhoto
from mu_contract_api.modules.products.schemas import SHARED_ATTACHMENT_FIELDS


@dataclass(frozen=True, slots=True)
class AttachmentFieldValue:
    value: Any
    source: str
    source_id: str | None
    source_updated_at: str | None


@dataclass(frozen=True, slots=True)
class EffectiveAttachmentDefaults:
    delivery_place: AttachmentFieldValue
    color_quantity_note: AttachmentFieldValue
    show_color_quantity_note: AttachmentFieldValue
    packing_text: AttachmentFieldValue
    packing_image_paths: AttachmentFieldValue
    quality_text: AttachmentFieldValue
    other_requirements: AttachmentFieldValue
    side_mark_text: AttachmentFieldValue
    side_mark_image_path: AttachmentFieldValue

    def as_dict(self) -> dict[str, dict[str, Any]]:
        return {
            field.name: {
                "value": resolved.value,
                "source": resolved.source,
                "source_id": resolved.source_id,
                "source_updated_at": resolved.source_updated_at,
            }
            for field in fields(self)
            for resolved in (getattr(self, field.name),)
        }


@dataclass(frozen=True, slots=True)
class ProductAttachmentContent:
    product_image_paths: list[str]
    product_requirements: list[dict[str, Any]]
    images_source_id: str | None
    requirements_source: str
    requirements_source_id: str | None
    source_updated_at: str | None


def resolve_effective_attachment_defaults(
    session: Session,
    *,
    product_id: str,
    category: str | None,
    customer_key: str | None,
) -> EffectiveAttachmentDefaults:
    normalized_product_id = _clean_text(product_id)
    normalized_customer = _clean_text(customer_key)
    normalized_category = _clean_text(category) or _category_for_product(session, normalized_product_id)

    rows = session.scalars(
        select(ProductAttachmentDefault).where(ProductAttachmentDefault.product_id == normalized_product_id)
    ).all()
    product_default = next((row for row in rows if not _clean_text(row.customer_key)), None)
    customer_default = next(
        (row for row in rows if normalized_customer and _clean_text(row.customer_key) == normalized_customer),
        None,
    )
    from .standards import current
    category_default = current(session, normalized_category)
    legacy_chain = [] if session.info.get("staff") else resolve_contract_attachment_template_chain(
        session, customer_key=normalized_customer, product_id=normalized_product_id, category=normalized_category,
    )

    resolved = {
        field: _resolve_field(
            field,
            customer_default=customer_default,
            product_default=product_default,
            category_default=category_default,
            legacy_chain=legacy_chain,
            allow_unflagged_legacy=category_default is None,
        )
        for field in SHARED_ATTACHMENT_FIELDS
    }
    return EffectiveAttachmentDefaults(**resolved)


def resolve_product_attachment_content(
    session: Session,
    *,
    product_id: str,
    customer_key: str | None = None,
) -> ProductAttachmentContent:
    normalized_product_id = _clean_text(product_id)
    normalized_customer = _clean_text(customer_key)
    rows = session.scalars(
        select(ProductAttachmentDefault).where(ProductAttachmentDefault.product_id == normalized_product_id)
    ).all()
    product_default = next((row for row in rows if not _clean_text(row.customer_key)), None)
    customer_default = next(
        (row for row in rows if normalized_customer and _clean_text(row.customer_key) == normalized_customer),
        None,
    )

    photos = session.scalars(
        select(ProductPhoto).where(ProductPhoto.product_id == normalized_product_id)
        .order_by(ProductPhoto.sort_order, ProductPhoto.id)
    ).all()
    product_images = _unique_texts([photo.storage_path for photo in photos])
    customer_requirements = _requirement_rows(getattr(customer_default, "product_requirements", None))
    product_requirements = _requirement_rows(getattr(product_default, "product_requirements", None))
    if customer_requirements:
        requirements = customer_requirements
        requirements_source = "customer_product_legacy"
        requirements_source_id = customer_default.id if customer_default else None
        source_updated_at = customer_default.updated_at if customer_default else None
    else:
        requirements = product_requirements
        requirements_source = "product"
        requirements_source_id = product_default.id if product_default else None
        source_updated_at = product_default.updated_at if product_default else None
    return ProductAttachmentContent(
        product_image_paths=product_images,
        product_requirements=requirements,
        images_source_id=photos[0].id if product_images else None,
        requirements_source=requirements_source if requirements else "system_default",
        requirements_source_id=requirements_source_id if requirements else None,
        source_updated_at=source_updated_at if requirements else None,
    )


def _resolve_field(
    field: str,
    *,
    customer_default: ProductAttachmentDefault | None,
    product_default: ProductAttachmentDefault | None,
    category_default: ContractAttachmentCategoryDefaultRecord | None,
    legacy_chain,
    allow_unflagged_legacy: bool,
) -> AttachmentFieldValue:
    customer_value = _enabled_record_value(customer_default, field)
    if not _is_empty(customer_value):
        return _field_result(customer_value, "customer_product", customer_default)

    product_value = _enabled_record_value(product_default, field)
    if not _is_empty(product_value):
        return _field_result(product_value, "product_override", product_default)

    category_value = _normalized_value(getattr(category_default, field, None))
    if not _is_empty(category_value):
        return _field_result(category_value, "category", category_default)

    for template in legacy_chain:
        template_value = _normalized_value(contract_attachment_template_field_value(template, field))
        if _is_empty(template_value):
            continue
        return AttachmentFieldValue(
            value=template_value,
            source=f"legacy_{template.scope}",
            source_id=template.id,
            source_updated_at=template.updated_at,
        )
    if allow_unflagged_legacy:
        customer_legacy_value = _normalized_value(getattr(customer_default, field, None))
        if not _is_empty(customer_legacy_value):
            return _field_result(customer_legacy_value, "legacy_customer_product_default", customer_default)
        product_legacy_value = _normalized_value(getattr(product_default, field, None))
        if not _is_empty(product_legacy_value):
            return _field_result(product_legacy_value, "legacy_product_default", product_default)
    return AttachmentFieldValue(
        value=None,
        source="system_default",
        source_id=None,
        source_updated_at=None,
    )


def _enabled_record_value(record: ProductAttachmentDefault | None, field: str) -> Any:
    if record is None or field not in set(record.override_fields or []):
        return None
    return _normalized_value(getattr(record, field, None))


def _field_result(value: Any, source: str, record) -> AttachmentFieldValue:
    return AttachmentFieldValue(
        value=value,
        source=source,
        source_id=record.id,
        source_updated_at=record.updated_at,
    )


def _category_for_product(session: Session, product_id: str) -> str:
    override = session.scalar(select(ProductOverride).where(ProductOverride.product_id == product_id))
    if override is not None and _clean_text(override.category):
        return _clean_text(override.category)
    product = session.get(Product, product_id)
    return _clean_text(product.product_type if product is not None else None)


def _requirement_rows(value: Any) -> list[dict[str, Any]]:
    normalized = _normalized_value(value)
    if not isinstance(normalized, list):
        return []
    return [
        row
        for row in normalized
        if isinstance(row, dict) and _clean_text(row.get("text"))
    ]


def _normalized_value(value: Any) -> Any:
    if isinstance(value, str):
        normalized = value.strip()
        return None if not normalized or normalized.casefold() == "null" else normalized
    if isinstance(value, list):
        normalized_items = [_normalized_value(item) for item in value]
        return [item for item in normalized_items if not _is_empty(item)]
    if isinstance(value, dict):
        return {key: _normalized_value(item) for key, item in value.items()}
    return value


def _is_empty(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, (str, list, dict, tuple, set)):
        if isinstance(value, dict) and "text" in value:
            return not _clean_text(value.get("text"))
        return len(value) == 0
    return False


def _clean_text(value: Any) -> str:
    normalized = _normalized_value(value)
    return normalized if isinstance(normalized, str) else ""


def _unique_texts(values: Any) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for value in values or []:
        text = _clean_text(value)
        if not text or text in seen:
            continue
        seen.add(text)
        result.append(text)
    return result
