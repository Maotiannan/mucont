from __future__ import annotations

import hashlib
from dataclasses import dataclass
from decimal import Decimal
from io import BytesIO
from threading import Lock

from pypdf import PdfReader, PdfWriter
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas

from mu_contract_api.modules.inbound_orders.schemas import InboundOrderDocumentPlan
from mu_contract_api.modules.inbound_orders.template import (
    InboundOrderTemplate,
    load_default_inbound_order_template,
)

_A4 = (595.2756, 841.8898)
_FONT_NAME = "InboundOrderNotoSansSC"
_FONT_LOCK = Lock()
# Column widths and four writing-row heights from the supplied 2026 Word.
_GOODS_TABLE_COLUMN_WIDTHS = (140.1, 85.05, 106.3, 99.2)
_GOODS_TABLE_WIDTH = sum(_GOODS_TABLE_COLUMN_WIDTHS)
_GOODS_TABLE_ROW_Y = (681.7, 667.45, 646.45, 625.45, 604.45, 583.45)
_GOODS_TABLE_HEADERS = ("中文品名", "货号", "PO号", "件数")
_SALES_CONTACT_Y = _GOODS_TABLE_ROW_Y[-1] - 16
_MARK_BODY_WIDTH = 96
_MARK_BODY_PREFERRED_FONT_SIZE = 21
_MARK_BODY_MAX_HEIGHT = 31
_MARK_BODY_MIN_FONT_SIZE = 7


@dataclass(frozen=True)
class RenderedInboundOrder:
    file_name: str
    content: bytes
    sha256: str
    page_count: int
    page_size: tuple[float, float]


class InboundOrderPdfRenderer:
    def __init__(self, template: InboundOrderTemplate | None = None) -> None:
        self._template = template or load_default_inbound_order_template()
        _register_font(self._template)

    @property
    def template_version(self) -> str:
        return self._template.version

    def mark_fits(self, text: str) -> bool:
        try:
            _mark_body_layout(text)
        except ValueError:
            return False
        return True

    def render(self, document: InboundOrderDocumentPlan) -> RenderedInboundOrder:
        overlay = _render_overlay(document, legacy=self._template.template_id == "legacy-2026")
        writer = PdfWriter(clone_from=str(self._template.background_pdf))
        if len(writer.pages) != 1:
            raise ValueError("进仓单底稿必须恰好一页")
        overlay_page = PdfReader(BytesIO(overlay)).pages[0]
        page = writer.pages[0]
        page.merge_page(overlay_page, over=True)
        output = BytesIO()
        writer.write(output)
        content = output.getvalue()
        return RenderedInboundOrder(
            file_name=document.file_name,
            content=content,
            sha256=hashlib.sha256(content).hexdigest(),
            page_count=1,
            page_size=_A4,
        )


def _register_font(template: InboundOrderTemplate) -> None:
    if _FONT_NAME in pdfmetrics.getRegisteredFontNames():
        return
    with _FONT_LOCK:
        if _FONT_NAME not in pdfmetrics.getRegisteredFontNames():
            pdfmetrics.registerFont(TTFont(_FONT_NAME, str(template.font_path)))


def _render_overlay(document: InboundOrderDocumentPlan, *, legacy: bool = False) -> bytes:
    output = BytesIO()
    pdf = canvas.Canvas(output, pagesize=_A4, pageCompression=1)
    pdf.setFillColorRGB(0.05, 0.07, 0.1)
    _draw_mark_body(pdf, document.mark)
    _draw_fitted(pdf, document.inbound_number, x=101, y=721, width=155, font_size=10.5)
    _draw_fitted(pdf, document.category, x=362, y=721, width=103, font_size=10.5)
    _draw_fitted(pdf, _decimal_text(document.cartons), x=154, y=708, width=102, font_size=10.5)
    _draw_fitted(pdf, document.plate_number, x=362, y=708, width=103, font_size=10.5)
    _draw_fitted(pdf, document.driver_phone, x=154, y=695, width=102, font_size=10.5)
    _draw_fitted(pdf, document.sender_factory, x=362, y=695, width=103, font_size=10.5)

    if legacy:
        _draw_legacy_goods_table(pdf, document)
    else:
        _draw_goods_table(pdf, document)
    contact_y = 608 if legacy else _SALES_CONTACT_Y
    _draw_fitted(pdf, document.salesperson, x=156, y=contact_y, width=98, font_size=10.5)
    _draw_fitted(pdf, document.contact_phone, x=382, y=contact_y, width=82, font_size=10.5)
    pdf.showPage()
    pdf.save()
    return output.getvalue()


def _goods_table_left() -> float:
    return (_A4[0] - _GOODS_TABLE_WIDTH) / 2


def _draw_goods_table(pdf: canvas.Canvas, document: InboundOrderDocumentPlan) -> None:
    left = _goods_table_left()
    right = left + _GOODS_TABLE_WIDTH
    bottom = _GOODS_TABLE_ROW_Y[-1]
    top = _GOODS_TABLE_ROW_Y[0]
    pdf.saveState()
    pdf.setStrokeColorRGB(0, 0, 0)
    pdf.setLineWidth(0.75)
    for y in _GOODS_TABLE_ROW_Y:
        pdf.line(left, y, right, y)
    x = left
    pdf.line(x, bottom, x, top)
    for column_width in _GOODS_TABLE_COLUMN_WIDTHS:
        x += column_width
        pdf.line(x, bottom, x, top)

    pdf.setFillColorRGB(0.93, 0, 0)
    x = left
    for header, column_width in zip(_GOODS_TABLE_HEADERS, _GOODS_TABLE_COLUMN_WIDTHS, strict=True):
        _draw_centered(
            pdf,
            header,
            center_x=x + column_width / 2,
            y=(_GOODS_TABLE_ROW_Y[0] + _GOODS_TABLE_ROW_Y[1]) / 2 - 3.9,
            width=column_width - 4,
            font_size=11.2,
        )
        x += column_width

    pdf.setFillColorRGB(0.05, 0.07, 0.1)
    values = (document.category, "-", document.order_no, _decimal_text(document.cartons))
    x = left
    for value, column_width in zip(values, _GOODS_TABLE_COLUMN_WIDTHS, strict=True):
        _draw_centered(
            pdf,
            value,
            center_x=x + column_width / 2,
            y=(_GOODS_TABLE_ROW_Y[1] + _GOODS_TABLE_ROW_Y[2]) / 2 - 3.3,
            width=column_width - 4,
            font_size=9.5,
        )
        x += column_width
    pdf.restoreState()


def _draw_legacy_goods_table(pdf: canvas.Canvas, document: InboundOrderDocumentPlan) -> None:
    column_count = 8
    table_width = 415.8
    row_y = (681.7, 656.1, 643.6, 631.7, 619.2)
    left = (_A4[0] - table_width) / 2
    right = left + table_width
    bottom = row_y[-1]
    top = row_y[0]
    column_width = table_width / column_count

    pdf.saveState()
    pdf.setFillColorRGB(1, 1, 1)
    mask_left = min(50.4, left) - 1
    mask_right = max(466.2, right) + 1
    pdf.rect(mask_left, bottom - 1, mask_right - mask_left, top - bottom + 2, stroke=0, fill=1)
    pdf.setStrokeColorRGB(0, 0, 0)
    pdf.setLineWidth(0.75)
    for y in row_y:
        pdf.line(left, y, right, y)
    for index in range(column_count + 1):
        x = left + index * column_width
        pdf.line(x, bottom, x, top)

    pdf.setFillColorRGB(0.93, 0, 0)
    for index, header in enumerate(_GOODS_TABLE_HEADERS * 2):
        _draw_centered(
            pdf,
            header,
            center_x=left + (index + 0.5) * column_width,
            y=665.1,
            width=column_width - 4,
            font_size=11.2,
        )

    pdf.setFillColorRGB(0.05, 0.07, 0.1)
    values = (document.category, "-", document.order_no, _decimal_text(document.cartons))
    for index, value in enumerate(values):
        _draw_centered(
            pdf,
            value,
            center_x=left + (index + 0.5) * column_width,
            y=647.7,
            width=column_width - 4,
            font_size=9.5,
        )
    pdf.restoreState()


def _draw_mark_body(pdf: canvas.Canvas, text: str) -> None:
    value = str(text or "").strip()
    if not value:
        return
    lines, size, line_height = _mark_body_layout(value)
    pdf.setFont(_FONT_NAME, size)
    first_baseline = 764 - size * 0.82
    for index, line in enumerate(lines):
        pdf.drawString(416, first_baseline - index * line_height, line)


def _mark_body_layout(text: str) -> tuple[list[str], float, float]:
    return _layout_wrapped_block(
        text,
        width=_MARK_BODY_WIDTH,
        preferred_font_size=_MARK_BODY_PREFERRED_FONT_SIZE,
        max_height=_MARK_BODY_MAX_HEIGHT,
        min_font_size=_MARK_BODY_MIN_FONT_SIZE,
    )


def _draw_centered(
    pdf: canvas.Canvas,
    text: str,
    *,
    center_x: float,
    y: float,
    width: float,
    font_size: float,
) -> None:
    value, size = _fit_single_line(text, width=width, font_size=font_size)
    pdf.setFont(_FONT_NAME, size)
    pdf.drawCentredString(center_x, y, value)


def _draw_fitted(
    pdf: canvas.Canvas,
    text: str,
    *,
    x: float,
    y: float,
    width: float,
    font_size: float,
) -> None:
    value = str(text or "").strip()
    if not value:
        return
    value, size = _fit_single_line(value, width=width, font_size=font_size)
    pdf.setFont(_FONT_NAME, size)
    pdf.drawString(x, y, value)


def _fit_single_line(text: str, *, width: float, font_size: float) -> tuple[str, float]:
    size = font_size
    while size > 6.5 and pdfmetrics.stringWidth(text, _FONT_NAME, size) > width:
        size -= 0.25
    if pdfmetrics.stringWidth(text, _FONT_NAME, size) <= width:
        return text, size
    ellipsis = "..."
    value = text
    while value and pdfmetrics.stringWidth(value + ellipsis, _FONT_NAME, size) > width:
        value = value[:-1]
    return value + ellipsis, size


def _layout_wrapped_block(
    text: str,
    *,
    width: float,
    preferred_font_size: float,
    max_height: float,
    min_font_size: float,
) -> tuple[list[str], float, float]:
    value = str(text or "").strip()
    if not value:
        return [], preferred_font_size, preferred_font_size * 1.15
    size = preferred_font_size
    while size >= min_font_size:
        line_height = size * 1.15
        lines = _wrap_complete_lines(value, width=width, font_size=size)
        if len(lines) * line_height <= max_height:
            return lines, size, line_height
        size -= 0.5
    raise ValueError("唛头内容过长，无法放入进仓单唛头框")


def _wrap_complete_lines(text: str, *, width: float, font_size: float) -> list[str]:
    lines: list[str] = []
    for paragraph in text.splitlines() or [text]:
        remaining = paragraph.strip()
        if not remaining:
            lines.append("")
            continue
        while remaining:
            split = _fitting_prefix_length(remaining, width=width, font_size=font_size)
            lines.append(remaining[:split])
            remaining = remaining[split:]
    return lines


def _fitting_prefix_length(text: str, *, width: float, font_size: float) -> int:
    lower = 1
    upper = len(text)
    fitting = 0
    while lower <= upper:
        candidate = (lower + upper) // 2
        if pdfmetrics.stringWidth(text[:candidate], _FONT_NAME, font_size) <= width:
            fitting = candidate
            lower = candidate + 1
        else:
            upper = candidate - 1
    return max(1, fitting)


def _decimal_text(value: Decimal) -> str:
    normalized = value.normalize()
    return format(normalized, "f") if normalized else "0"
