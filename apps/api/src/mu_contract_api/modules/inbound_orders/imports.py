from __future__ import annotations

import csv
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from io import StringIO
from pathlib import Path
from typing import Any, BinaryIO, Iterable
from zipfile import BadZipFile

from openpyxl import load_workbook
from python_calamine import CalamineError, CalamineWorkbook

from mu_contract_api.modules.inbound_orders.schemas import NormalizedInboundOrderRowInput
from mu_contract_api.modules.inbound_orders.limits import InboundOrderResourceLimitError


ALIASES = {
    "factory": ("厂", "工厂", "供应商"),
    "category": ("货", "物品名", "中文品名", "货物名称", "品类", "品类名称"),
    "order_no": ("单", "单号", "ORDER NO", "ORDER NO.", "PO号", "采购单号"),
    "inbound_number": ("进仓编号", "进仓号", "入仓编号", "采购合同号"),
    "cartons": ("件数", "数量", "箱数", "件数/体积", "外箱数"),
    "mark": ("唛头", "唛头款号"),
    "plate_number": ("车牌", "车牌号"),
    "driver_phone": ("送货司机手机号", "司机手机号", "司机电话"),
    "sender_factory": ("送货工厂", "发货工厂"),
}
REQUIRED_FIELDS = ("factory", "category", "order_no", "inbound_number", "cartons")


@dataclass(frozen=True)
class InboundOrderImportPreview:
    file_name: str
    sheet_name: str
    headers: tuple[str, ...]
    rows: tuple[dict[str, str], ...]
    mapping: dict[str, str]
    missing_required: tuple[str, ...]
    normalized_rows: tuple[NormalizedInboundOrderRowInput, ...]


def parse_inbound_order_file(
    file_object: BinaryIO,
    file_name: str,
    *,
    max_rows: int,
    mapping_override: dict[str, str] | None = None,
) -> InboundOrderImportPreview:
    suffix = Path(file_name).suffix.casefold()
    try:
        if suffix == ".xlsx":
            headers, parsed_rows, sheet_name = _parse_xlsx(file_object, max_rows=max_rows)
        elif suffix == ".xls":
            headers, parsed_rows, sheet_name = _parse_xls(file_object, max_rows=max_rows)
        elif suffix == ".csv":
            headers, parsed_rows, sheet_name = _parse_csv(file_object, max_rows=max_rows)
        else:
            raise ValueError(f"不支持的数据文件格式：{suffix or '未知'}")
    except (BadZipFile, CalamineError) as error:
        raise ValueError("数据文件损坏或内容无法识别，请重新导出后再试") from error
    mapping = _resolved_mapping(headers, mapping_override)
    missing = tuple(field for field in REQUIRED_FIELDS if not mapping.get(field))
    normalized = tuple(
        _normalized_row(source_row_number, row, mapping)
        for source_row_number, row in parsed_rows
    )
    return InboundOrderImportPreview(
        file_name=file_name,
        sheet_name=sheet_name,
        headers=tuple(headers),
        rows=tuple(row for _source_row_number, row in parsed_rows),
        mapping=mapping,
        missing_required=missing,
        normalized_rows=normalized,
    )


def _parse_xlsx(
    file_object: BinaryIO,
    *,
    max_rows: int,
) -> tuple[list[str], list[tuple[int, dict[str, str]]], str]:
    file_object.seek(0)
    workbook = load_workbook(file_object, read_only=True, data_only=True)
    try:
        worksheet = workbook.worksheets[0]
        headers, rows = _table(worksheet.iter_rows(values_only=True), max_rows=max_rows)
        return headers, rows, worksheet.title
    finally:
        workbook.close()


def _parse_xls(
    file_object: BinaryIO,
    *,
    max_rows: int,
) -> tuple[list[str], list[tuple[int, dict[str, str]]], str]:
    file_object.seek(0)
    workbook = CalamineWorkbook.from_filelike(file_object)
    worksheet = workbook.get_sheet_by_index(0)
    headers, rows = _table(worksheet.to_python(skip_empty_area=False), max_rows=max_rows)
    return headers, rows, worksheet.name


def _parse_csv(
    file_object: BinaryIO,
    *,
    max_rows: int,
) -> tuple[list[str], list[tuple[int, dict[str, str]]], str]:
    file_object.seek(0)
    content = file_object.read()
    for encoding in ("utf-8-sig", "gb18030"):
        try:
            decoded = content.decode(encoding)
            headers, rows = _table(csv.reader(StringIO(decoded)), max_rows=max_rows)
            return headers, rows, "CSV"
        except UnicodeDecodeError:
            continue
    raise ValueError("CSV 编码无法识别，请使用 UTF-8 或 GB18030")


def _table(
    rows: Iterable[Iterable[Any]],
    *,
    max_rows: int,
) -> tuple[list[str], list[tuple[int, dict[str, str]]]]:
    iterator = iter(rows)
    try:
        raw_headers = next(iterator)
    except StopIteration:
        raise ValueError("数据文件没有可读取的内容")
    headers = _unique_headers(raw_headers)
    parsed: list[tuple[int, dict[str, str]]] = []
    for source_row_number, raw in enumerate(iterator, start=2):
        values = [_text(value) for value in raw[: len(headers)]]
        values.extend([""] * (len(headers) - len(values)))
        if any(values):
            if len(parsed) >= max_rows:
                raise InboundOrderResourceLimitError(
                    f"导入数据最多允许 {max_rows} 行，请拆分文件后重试"
                )
            parsed.append((source_row_number, dict(zip(headers, values, strict=True))))
    return headers, parsed


def _unique_headers(raw_headers: Iterable[Any]) -> list[str]:
    output: list[str] = []
    counts: dict[str, int] = {}
    for index, value in enumerate(raw_headers, start=1):
        base = _text(value) or f"Column{index}"
        key = base.casefold()
        counts[key] = counts.get(key, 0) + 1
        output.append(base if counts[key] == 1 else f"{base}_{counts[key]}")
    return output


def _suggest_mapping(headers: list[str]) -> dict[str, str]:
    normalized = {header.casefold(): header for header in headers}
    return {
        field: next(
            (normalized[alias.casefold()] for alias in aliases if alias.casefold() in normalized),
            "",
        )
        for field, aliases in ALIASES.items()
    }


def _resolved_mapping(
    headers: list[str],
    mapping_override: dict[str, str] | None,
) -> dict[str, str]:
    mapping = _suggest_mapping(headers)
    if mapping_override is None:
        return mapping
    header_set = set(headers)
    for field, header in mapping_override.items():
        if field not in ALIASES:
            continue
        normalized_header = str(header or "").strip()
        if normalized_header and normalized_header not in header_set:
            raise ValueError(f"列映射不存在：{normalized_header}")
        mapping[field] = normalized_header
    return mapping


def _normalized_row(
    source_row_number: int,
    row: dict[str, str],
    mapping: dict[str, str],
) -> NormalizedInboundOrderRowInput:
    values = {field: row.get(header, "").strip() if header else "" for field, header in mapping.items()}
    cartons = _parse_cartons(values["cartons"], row_number=source_row_number)
    return NormalizedInboundOrderRowInput(
        row_id=f"import-{source_row_number}",
        factory=values["factory"],
        category=values["category"],
        order_no=values["order_no"],
        inbound_number=values["inbound_number"],
        cartons=cartons,
        mark=values["mark"],
        plate_number=values["plate_number"],
        driver_phone=values["driver_phone"],
        sender_factory=values["sender_factory"],
    )


def _parse_cartons(value: str, *, row_number: int) -> Decimal:
    normalized = value.replace(",", "").replace("，", "").replace(" ", "").strip()
    if not normalized:
        return Decimal("0")
    try:
        return Decimal(normalized)
    except InvalidOperation as error:
        raise ValueError(f"第 {row_number} 行件数“{value}”无法识别，请填写数字") from error


def _text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "是" if value else "否"
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    return str(value).strip()
