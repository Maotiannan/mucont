from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from mu_contract_api.modules.products.field_dictionary import REQUIRED_SOURCE_COLUMNS
from mu_contract_api.modules.products.schemas import ProductSourceDraft

NULLISH_VALUES = {"", "NULL", "null", "None", "none", "-", " "}


class ProductRowValidationError(ValueError):
    pass


def clean_text(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).replace("\t", " ").strip()
    text = " ".join(text.split())
    if text in NULLISH_VALUES:
        return None
    return text


def clean_text_preserving_format(value: Any) -> str | None:
    if clean_text(value) is None:
        return None
    return str(value).strip()


def to_decimal(value: Any) -> Decimal:
    text = clean_text(value)
    if text is None:
        return Decimal("0")
    try:
        return Decimal(str(text))
    except InvalidOperation as exc:
        raise ProductRowValidationError(f"Invalid numeric product value: {value!r}") from exc


def validate_source_headers(headers: list[str]) -> None:
    present = {header for header in headers if header}
    missing = sorted(REQUIRED_SOURCE_COLUMNS - present)
    if missing:
        raise ProductRowValidationError(f"Missing required product source columns: {', '.join(missing)}")


def normalize_source_row(row: dict[str, Any]) -> ProductSourceDraft:
    validate_source_headers(list(row.keys()))
    source_record_id = clean_text(row.get("RecordID"))
    item_no = clean_text(row.get("ItemNo"))
    english_name = clean_text(row.get("ENGItemName"))
    if source_record_id is None or item_no is None or english_name is None:
        raise ProductRowValidationError("Product row requires product record ID, internal product number, and English name")

    return ProductSourceDraft(
        source_record_id=source_record_id,
        item_no=item_no,
        customer_item_no=clean_text(row.get("CustomerItemNo")),
        customer_no=clean_text(row.get("CustomerNo")),
        customer_short_name=clean_text(row.get("CustomerShortName")),
        chinese_name=clean_text(row.get("CHNItemName")),
        english_name=english_name,
        product_type=clean_text(row.get("ItemConstruction")) or "unclassified",
        chinese_specification=clean_text(row.get("CHNSpecification")),
        english_specification=clean_text(row.get("ENGSpecification")),
        material=clean_text(row.get("Material")),
        unit=clean_text(row.get("Unit")),
        packing=clean_text(row.get("Packing")),
        outer_capacity=to_decimal(row.get("OuterCapacity")),
        carton_unit=clean_text(row.get("CartonUnit")),
        outer_length=to_decimal(row.get("OuterLength")),
        outer_width=to_decimal(row.get("OuterWidth")),
        outer_height=to_decimal(row.get("OuterHeight")),
        outer_volume=to_decimal(row.get("OuterVolume")),
        outer_gross_weight=to_decimal(row.get("OuterGrossWeight")),
        outer_net_weight=to_decimal(row.get("OuterNetWeight")),
        raw_snapshot={key: _json_safe(value) for key, value in row.items()},
    )


def _json_safe(value: Any) -> Any:
    if isinstance(value, datetime | date):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, dict):
        return {str(key): _json_safe(child) for key, child in value.items()}
    if isinstance(value, list | tuple):
        return [_json_safe(child) for child in value]
    return value
