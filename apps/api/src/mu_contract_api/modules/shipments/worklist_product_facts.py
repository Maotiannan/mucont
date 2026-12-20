from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

from mu_contract_api.modules.orders.models import PurchaseOrderLineRecord
from mu_contract_api.modules.products.models import Product, ProductOverride


ENGLISH_NAME_KEYS = (
    "english_product_name",
    "englishProductName",
    "english_name",
    "englishName",
)
CHINESE_NAME_KEYS = (
    "chinese_product_name",
    "chineseProductName",
    "chinese_name",
    "chineseName",
    "chn_name",
    "product_chinese_name",
)


@dataclass(frozen=True, slots=True)
class WorklistProductFacts:
    english_name: str
    chinese_name: str


def resolve_worklist_product_facts(
    *,
    row_snapshot: Mapping[str, Any] | None,
    source_line: PurchaseOrderLineRecord | None,
    product: Product | None,
    product_override: ProductOverride | None,
) -> WorklistProductFacts:
    snapshot = dict(row_snapshot or {})
    source_snapshot = (
        dict(source_line.snapshot)
        if source_line is not None and isinstance(source_line.snapshot, dict)
        else {}
    )
    persisted_source = _mapping(snapshot.get("purchase_order_line_snapshot"))
    line_snapshot = _first_line_snapshot(snapshot)

    english_name = _first_text(
        _mapping_text(source_snapshot, *ENGLISH_NAME_KEYS),
        _mapping_text(persisted_source, *ENGLISH_NAME_KEYS),
        source_line.product_name if source_line is not None else None,
        _mapping_text(snapshot, *ENGLISH_NAME_KEYS),
        _mapping_text(line_snapshot, *ENGLISH_NAME_KEYS),
        product_override.display_name if product_override is not None else None,
        product.english_name if product is not None else None,
        source_line.item_no if source_line is not None else None,
        snapshot.get("item_no"),
    )
    chinese_name = _first_text(
        _mapping_text(source_snapshot, *CHINESE_NAME_KEYS),
        _mapping_text(persisted_source, *CHINESE_NAME_KEYS),
        _mapping_text(snapshot, *CHINESE_NAME_KEYS),
        _mapping_text(line_snapshot, *CHINESE_NAME_KEYS),
        product_override.chinese_name if product_override is not None else None,
        product.chinese_name if product is not None else None,
    )
    return WorklistProductFacts(
        english_name=english_name,
        chinese_name=chinese_name,
    )


def _first_line_snapshot(snapshot: Mapping[str, Any]) -> dict[str, Any]:
    lines = snapshot.get("lines")
    if not isinstance(lines, list):
        return {}
    for line in lines:
        if isinstance(line, dict):
            return line
    return {}


def _mapping(value: Any) -> dict[str, Any]:
    return dict(value) if isinstance(value, dict) else {}


def _mapping_text(value: Mapping[str, Any], *keys: str) -> str:
    for key in keys:
        text = _text(value.get(key))
        if text:
            return text
    return ""


def _first_text(*values: Any) -> str:
    for value in values:
        text = _text(value)
        if text:
            return text
    return ""


def _text(value: Any) -> str:
    return str(value or "").strip()
