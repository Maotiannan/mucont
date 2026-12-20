"""Shared purchase snapshot edit markers and numeric representation rules."""
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

SNAPSHOT_EDITED_FIELDS_KEY = "__edited__"


PURCHASE_LINE_EDITABLE_FIELD_KEYS = {
    "product_name",
    "chinese_product_name",
    "factory",
    "specification",
    "quantity",
    "purchase_unit_price",
    "color_detail",
    "product_requirement",
    "mark",
}


PURCHASE_LINE_EDITED_SNAPSHOT_KEYS = {
    "product_name": ("product_name", "english_name", "englishName"),
    "chinese_product_name": ("chinese_name", "chineseName", "chn_name", "product_chinese_name"),
    "factory": ("factory", "production_factory", "default_factory"),
    "specification": (
        "chinese_specification",
        "chineseSpecification",
        "display_specification",
        "displaySpecification",
        "specification",
    ),
    "quantity": ("quantity",),
    "purchase_unit_price": (
        "purchaseUnitPrice",
        "purchase_unit_price",
        "default_purchase_unit_price",
        "purchasePrice",
        "purchase_price",
    ),
    "color_detail": ("colorDetail", "color_detail", "colors"),
    "product_requirement": ("product_requirement_text",),
    "mark": ("mark", "mark_text", "shipping_mark", "mark_image_path", "markImagePath", "mark_image_url", "markImageUrl"),
}


def _money(value: Decimal) -> Decimal:
    return value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _display_quantity(value: Decimal) -> str:
    normalized = value.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP).normalize()
    return format(normalized, "f")


def _optional_update_text(value: object) -> str:
    return str(value).strip() if value is not None else ""


def _mark_field_edited(snapshot: dict[str, Any], field_key: str) -> None:
    normalized = _edited_field_key(field_key)
    if not normalized:
        return
    fields = set(_edited_fields(snapshot))
    fields.add(normalized)
    snapshot[SNAPSHOT_EDITED_FIELDS_KEY] = sorted(fields)


def _field_is_edited(snapshot: dict[str, Any], field_key: str) -> bool:
    normalized = _edited_field_key(field_key)
    return bool(normalized and normalized in set(_edited_fields(snapshot)))


def _snapshot_tracks_edited_fields(snapshot: dict[str, Any]) -> bool:
    raw = snapshot.get(SNAPSHOT_EDITED_FIELDS_KEY)
    if isinstance(raw, list):
        return True
    if SNAPSHOT_EDITED_FIELDS_KEY in snapshot:
        snapshot.pop(SNAPSHOT_EDITED_FIELDS_KEY, None)
    return False


def _edited_fields(snapshot: dict[str, Any]) -> list[str]:
    raw = snapshot.get(SNAPSHOT_EDITED_FIELDS_KEY)
    if not isinstance(raw, list):
        snapshot.pop(SNAPSHOT_EDITED_FIELDS_KEY, None)
        return []
    fields = sorted(
        {
            normalized
            for value in raw
            if (normalized := _edited_field_key(value))
        }
    )
    if fields != raw:
        snapshot[SNAPSHOT_EDITED_FIELDS_KEY] = fields
    return fields


def _edited_field_key(value: object) -> str:
    if value is None:
        return ""
    return str(value).strip()


def _set_snapshot_text(snapshot: dict[str, Any], value: str, *keys: str) -> None:
    for key in keys:
        snapshot[key] = value


def _unique_texts(values) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for value in values:
        text = str(value).strip() if value is not None else ""
        if text and text not in seen:
            seen.add(text)
            result.append(text)
    return result
