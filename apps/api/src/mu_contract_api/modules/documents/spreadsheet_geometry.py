from __future__ import annotations

from openpyxl.utils import get_column_letter
from openpyxl.worksheet.worksheet import Worksheet


def excel_column_width_to_pixels(width: float | int | None) -> int:
    value = 8.43 if width is None else max(0.0, float(width))
    if value < 1:
        return int(value * 12 + 0.5)
    return int(value * 7 + 5)


def worksheet_column_span_width_px(
    sheet: Worksheet,
    start_column: int,
    end_column: int,
) -> int:
    if start_column < 1 or end_column < start_column:
        raise ValueError("start_column 必须大于 0 且不大于 end_column")
    total = 0
    for column_index in range(start_column, end_column + 1):
        dimension = sheet.column_dimensions.get(get_column_letter(column_index))
        width = dimension.width if dimension is not None else sheet.sheet_format.defaultColWidth
        total += excel_column_width_to_pixels(width)
    return total


def worksheet_anchor_column_and_offset_px(
    sheet: Worksheet,
    *,
    start_column: int,
    horizontal_offset_px: int,
) -> tuple[int, int]:
    if start_column < 1:
        raise ValueError("start_column 必须大于 0")
    if horizontal_offset_px < 0:
        raise ValueError("horizontal_offset_px 不能小于 0")
    column_index = start_column
    remaining = int(horizontal_offset_px)
    while True:
        dimension = sheet.column_dimensions.get(get_column_letter(column_index))
        width = dimension.width if dimension is not None else sheet.sheet_format.defaultColWidth
        width_px = excel_column_width_to_pixels(width)
        if remaining < width_px:
            return column_index, remaining
        remaining -= width_px
        column_index += 1
