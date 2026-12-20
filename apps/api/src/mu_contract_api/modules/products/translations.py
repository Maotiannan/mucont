from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import Literal

from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from mu_contract_api.core.database import session_scope
from mu_contract_api.core.ids import new_compact_id
from mu_contract_api.modules.products.catalog import _clean_optional_text
from mu_contract_api.modules.products.models import Product, ProductOverride


class ProductTranslationPreviewRequest(BaseModel):
    product_ids: list[str] = Field(default_factory=list)
    limit: int = Field(default=100, ge=1, le=500)


class ProductTranslationExecuteRequest(BaseModel):
    product_ids: list[str] = Field(default_factory=list)
    limit: int = Field(default=100, ge=1, le=500)


class ProductTranslationConfirmRow(BaseModel):
    product_id: str
    english_packing: str
    chinese_name: str = ""
    chinese_specification: str = ""
    chinese_packing: str = ""


class ProductTranslationConfirmRequest(BaseModel):
    rows: list[ProductTranslationConfirmRow]


class ProductTranslationRow(BaseModel):
    product_id: str
    item_no: str
    english_name: str
    source_packing: str
    suggested_english_packing: str
    chinese_name: str
    chinese_specification: str
    chinese_packing: str
    english_packing_confirmed: bool
    status: Literal["待确认", "已确认"]


class ProductTranslationResult(BaseModel):
    rows: list[ProductTranslationRow]


def preview_product_translations(
    payload: ProductTranslationPreviewRequest,
    *,
    session_factory: sessionmaker[Session],
) -> ProductTranslationResult:
    with session_factory() as session:
        products = _translation_products(session, product_ids=payload.product_ids, limit=payload.limit)
        overrides = _overrides_by_product_id(session, [product.id for product in products])
        return ProductTranslationResult(
            rows=[_translation_row(product, overrides.get(product.id)) for product in products]
        )


def execute_product_translations(
    payload: ProductTranslationExecuteRequest,
    *,
    session_factory: sessionmaker[Session],
) -> ProductTranslationResult:
    now = datetime.now(UTC).isoformat()
    with session_scope(session_factory) as session:
        products = _translation_products(session, product_ids=payload.product_ids, limit=payload.limit)
        rows: list[ProductTranslationRow] = []
        for product in products:
            override = _get_or_create_override(session, product.id)
            row = _translation_row(product, override)
            override.english_packing = row.suggested_english_packing or override.english_packing
            override.pending_english_packing = row.suggested_english_packing or override.pending_english_packing
            override.chinese_name = row.chinese_name or override.chinese_name
            override.chinese_specification = row.chinese_specification or override.chinese_specification
            override.chinese_packing = row.chinese_packing or override.chinese_packing
            override.english_packing_confirmed = False
            override.moq_remark = override.moq_remark
            rows.append(
                row.model_copy(
                    update={
                        "english_packing_confirmed": False,
                        "status": "待确认",
                    }
                )
            )
        session.flush()
        _ = now
        return ProductTranslationResult(rows=rows)


def confirm_product_translations(
    payload: ProductTranslationConfirmRequest,
    *,
    session_factory: sessionmaker[Session],
) -> ProductTranslationResult:
    with session_scope(session_factory) as session:
        rows: list[ProductTranslationRow] = []
        for input_row in payload.rows:
            product = session.get(Product, input_row.product_id)
            if product is None:
                raise LookupError(f"Product {input_row.product_id} was not found")
            override = _get_or_create_override(session, product.id)
            override.english_packing = _clean_optional_text(input_row.english_packing)
            override.pending_english_packing = None
            override.english_packing_confirmed = True
            override.chinese_name = _clean_optional_text(input_row.chinese_name) or override.chinese_name
            override.chinese_specification = (
                _clean_optional_text(input_row.chinese_specification) or override.chinese_specification
            )
            override.chinese_packing = _clean_optional_text(input_row.chinese_packing) or override.chinese_packing
            rows.append(_translation_row(product, override).model_copy(update={"status": "已确认"}))
        session.flush()
        return ProductTranslationResult(rows=rows)


def _translation_products(session: Session, *, product_ids: list[str], limit: int) -> list[Product]:
    statement = select(Product).where(Product.is_active.is_(True))
    normalized_ids = [product_id.strip() for product_id in product_ids if product_id.strip()]
    if normalized_ids:
        statement = statement.where(Product.id.in_(normalized_ids))
    return list(
        session.scalars(statement.order_by(Product.product_type.asc(), Product.item_no.asc()).limit(limit)).all()
    )


def _overrides_by_product_id(session: Session, product_ids: list[str]) -> dict[str, ProductOverride]:
    if not product_ids:
        return {}
    rows = session.scalars(select(ProductOverride).where(ProductOverride.product_id.in_(product_ids))).all()
    return {row.product_id: row for row in rows}


def _get_or_create_override(session: Session, product_id: str) -> ProductOverride:
    override = session.scalar(select(ProductOverride).where(ProductOverride.product_id == product_id))
    if override is not None:
        return override
    override = ProductOverride(id=new_compact_id("product-override"), product_id=product_id)
    session.add(override)
    return override


def _translation_row(product: Product, override: ProductOverride | None) -> ProductTranslationRow:
    source_packing = _first_text(
        getattr(override, "chinese_packing", None),
        getattr(override, "packing", None),
    )
    chinese_specification = _first_text(
        getattr(override, "chinese_specification", None),
    )
    chinese_name = _first_text(
        getattr(override, "chinese_name", None),
    )
    chinese_packing = _first_text(getattr(override, "chinese_packing", None))
    confirmed = bool(getattr(override, "english_packing_confirmed", False))
    suggested = _first_text(
        getattr(override, "english_packing", None) if confirmed else None,
        getattr(override, "pending_english_packing", None),
        translate_packing_to_english(source_packing),
    )
    return ProductTranslationRow(
        product_id=product.id,
        item_no=product.item_no,
        english_name=_first_text(getattr(override, "display_name", None)),
        source_packing=source_packing,
        suggested_english_packing=suggested,
        chinese_name=chinese_name,
        chinese_specification=chinese_specification,
        chinese_packing=chinese_packing,
        english_packing_confirmed=confirmed,
        status="已确认" if confirmed else "待确认",
    )


def translate_packing_to_english(value: str) -> str:
    text = value.strip()
    if not text:
        return ""
    replacements = [
        ("，", ","),
        ("；", ";"),
        ("：", ":"),
        ("（", "("),
        ("）", ")"),
        ("每", "each "),
        ("码", "yds"),
        ("米", "m"),
        ("条", "pcs"),
        ("个", "pcs"),
        ("只", "pcs"),
        ("件", "pcs"),
        ("包", "bag"),
        ("袋", "bag"),
        ("盒", "box"),
        ("箱", "ctn"),
        ("卷", "roll"),
        ("打", "dozen"),
        ("套", "set"),
    ]
    for source, target in replacements:
        text = text.replace(source, target)
    text = re.sub(r"\s+", " ", text)
    text = text.replace("yds/pcs", "yds/pc")
    text = text.replace(" /", "/").replace("/ ", "/")
    text = text.replace(", ", ",")
    return text.strip()


def _translate_english_text_to_chinese_seed(value: object) -> str:
    text = str(value).strip() if value is not None else ""
    if not text or text.upper() == "NULL":
        return ""
    replacements = [
        (r"\bcotton\b", "棉"),
        (r"\blace\b", "花边"),
        (r"\bembroidery\b", "绣花"),
        (r"\bthread\b", "线"),
        (r"\bzipper\b", "拉链"),
        (r"\bfabric\b", "布"),
        (r"\bmotor\b", "电机"),
        (r"\bpacking\b", "包装"),
        (r"\bno stone\b", "无钻"),
    ]
    translated = text
    for pattern, replacement in replacements:
        translated = re.sub(pattern, replacement, translated, flags=re.IGNORECASE)
    return translated.strip()


def _first_text(*values: object) -> str:
    for value in values:
        text = str(value).strip() if value is not None else ""
        if text and text.upper() != "NULL":
            return text
    return ""
