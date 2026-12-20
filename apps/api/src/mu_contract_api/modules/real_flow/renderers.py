from __future__ import annotations
from os import getenv

import hashlib
import unicodedata
from dataclasses import dataclass
from decimal import Decimal, ROUND_CEILING, ROUND_DOWN, ROUND_HALF_UP
from io import BytesIO
from math import ceil
from pathlib import Path
from typing import Any

from openpyxl import Workbook
from openpyxl.cell.rich_text import CellRichText, TextBlock
from openpyxl.cell.text import InlineFont
from openpyxl.drawing.image import Image as OpenpyxlImage
from openpyxl.drawing.spreadsheet_drawing import AnchorMarker, OneCellAnchor
from openpyxl.drawing.xdr import XDRPositiveSize2D
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.worksheet.worksheet import Worksheet
from reportlab.pdfbase.pdfmetrics import stringWidth

from mu_contract_api.modules.documents.image_pipeline import DocumentImageProcessor, DocumentImageProfile
from mu_contract_api.modules.documents.schemas import RenderedDocument
from mu_contract_api.modules.documents.spreadsheet_geometry import (
    worksheet_column_span_width_px,
)
from mu_contract_api.modules.real_flow.errors import BusinessPiValidationError
from mu_contract_api.modules.real_flow.pi_calculations import compute_pi_lines, compute_pi_totals
from mu_contract_api.modules.real_flow.schemas import (
    BusinessComputedLine,
    BusinessPiInput,
)


ARIAL = "Arial"
THIN = Side(style="thin", color="FF000000")
BORDER = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)
NO_BORDER = Border()
HEADER_FONT_SIZE = 13
# _apply_workbook_font adds 3pt globally; 8pt here renders as the intended 11pt.
LONG_HEADER_LABEL_FONT_SIZE = 8
TERMS_FONT_SIZE = 12
PI_PRODUCT_TABLE_FONT_SIZE = 12
PIXEL_EMU = 9525
IMAGE_PX_TO_POINT = 0.75  # 96dpi 像素转磅：1px = 72/96 磅
# LibreOffice 25 会把非 0.75 磅整数倍的行高向下取整，但不同步调整图片的绝对位置。
LO_ROW_HEIGHT_QUANTUM_POINTS = Decimal("0.75")
PI_TITLE_ROW_HEIGHT_POINTS = 23.25
IMAGE_ROW_HEIGHT_PX = 72
IMAGE_ROW_HEIGHT_POINTS = 54
PRODUCT_IMAGE_HEIGHT_PX = 56
PRODUCT_IMAGE_MAX_WIDTH_PX = 92  # 近正方形图的常规宽度上限（保持产品 1 现有尺寸不变）
PRODUCT_IMAGE_MAX_HEIGHT_PX = 180  # 高度上限：过高图收口到此
PRODUCT_IMAGE_FALLBACK_CELL_WIDTH_PX = 340
PRODUCT_IMAGE_MIN_HEIGHT_PX = 55  # 高度地板：宽图按常规宽度上限会被压扁到此值以下时，改按地板放大
PRODUCT_IMAGE_TRIM_THRESHOLD = 24  # 裁白容差：diff 大于该值才算产品内容（越大裁得越狠）
PRODUCT_IMAGE_PROFILE_MAX_HEIGHT_INCHES = PRODUCT_IMAGE_MAX_HEIGHT_PX / 96
LARGE_PRODUCT_IMAGE_MAX_HEIGHT_PX = 112
LARGE_PRODUCT_IMAGE_BAND_HEIGHT_PX = 114
LARGE_PRODUCT_IMAGE_BAND_HEIGHT_POINTS = 85.5
LARGE_PRODUCT_IMAGE_GAP_PX = 1
LARGE_PRODUCT_IMAGE_PROFILE_MAX_HEIGHT_INCHES = LARGE_PRODUCT_IMAGE_MAX_HEIGHT_PX / 96
PRODUCT_TOTAL_TEXT_HEIGHT_POINTS = 27  # Total:Xpackages 文字行高（独立成行；留出空白让下方裁紧的图略微上溢也不压字）
PRODUCT_NAME_ROW_HEIGHT_POINTS = 24  # 货名行固定行高（放大字号下必须够高，否则累积撑高导致图片漂移）
IMAGE_HORIZONTAL_PADDING_PX = 1
PRODUCT_DESCRIPTION_WRAP_CHARS = 36  # 放大字号后同列宽放得下的字符更少（原 44）
PI_BRAND_LOGO_PATH = Path("assets/pi/logo.png")
PI_SELLER_SIGNATURE_PATH = Path("assets/pi/卖方签字图.png")
PI_BRAND_LOGO_MAX_WIDTH_PX = 140
PI_BRAND_LOGO_MAX_HEIGHT_PX = 34
PI_SELLER_SIGNATURE_MAX_WIDTH_PX = 360  # 等比放大到原来的 2 倍
PI_SELLER_SIGNATURE_MAX_HEIGHT_PX = 140  # 等比放大到原来的 2 倍
SIGN_ROW_HEIGHT_POINTS = 22  # 卖方签字文字行高度，便于把签字图底边对齐到该行底部
SIGN_SIGNATURE_COLUMN = 5  # E 列（「Confirmed by seller」在 D 列，签字图放它右侧）
SIGN_SIGNATURE_COL_OFFSET_PX = 70  # 越过「Confirmed by seller」文字在 E 列里的溢出，落到文字右侧
SIGN_SIGNATURE_DOWN_NUDGE_PX = 32
SIGN_SIGNATURE_PRINT_OVERFLOW_POINTS = SIGN_SIGNATURE_DOWN_NUDGE_PX * IMAGE_PX_TO_POINT


def compute_pi_snapshot(payload: BusinessPiInput) -> dict[str, Any]:
    lines = compute_pi_lines(payload)
    totals = compute_pi_totals(payload)
    adjustment_amount = -totals.discount_amount
    adjustment_label = ""
    if totals.discount_amount > 0:
        adjustment_label = "DISCOUNT"
    elif totals.discount_amount < 0:
        adjustment_label = "ADDITIONAL CHARGE"
    return {
        "document": "SALES CONFIRMATION",
        "order_no": payload.order_no,
        "pi_number": payload.pi_number,
        "pi_date": payload.pi_date,
        "delivery_date": payload.delivery_date,
        "customer": payload.customer.model_dump(mode="json"),
        "payment_terms": payload.payment_terms,
        "trade_terms": payload.trade_terms,
        "port_of_departure": payload.port_of_departure,
        "port_of_destination": payload.port_of_destination,
        "shipment": payload.shipment,
        "currency": payload.currency,
        "detail_remark": payload.detail_remark,
        "lines": [line.model_dump(mode="json") for line in lines],
        "product_amount": _money(totals.subtotal),
        "subtotal_amount": _money(totals.subtotal),
        "discount_amount": _money(totals.discount_amount),
        "adjustment_label": adjustment_label,
        "adjustment_amount": _money(adjustment_amount),
        "total_amount": _money(totals.total_amount),
        "total_packages": _quantity(totals.packages),
        "total_volume": _cbm(totals.volume),
        "total_gross_weight": _quantity(totals.gross_weight),
        "total_net_weight": _quantity(totals.net_weight),
        "template_reference": "PI/*.xlsx SALES CONFIRMATION samples",
    }


def render_sales_confirmation_xlsx(
    payload: BusinessPiInput,
    *,
    project_root: Path | None = None,
    storage_root: Path | None = None,
    brand_logo_path: Path | str | None = None,
    seller_signature_path: Path | str | None = None,
    seller_signature_missing_label: str | None = None,
    require_signature: bool = False,
    image_png_compression_level: int = 3,
    image_processor: DocumentImageProcessor | None = None,
    image_profile: DocumentImageProfile | None = None,
) -> RenderedDocument:
    snapshot = compute_pi_snapshot(payload)
    if (image_processor is None) != (image_profile is None):
        raise ValueError("image_processor and image_profile must be provided together")
    if image_profile is not None:
        snapshot["document_image_profile"] = image_profile.to_snapshot()
    workbook = Workbook()
    workbook.calculation.fullCalcOnLoad = True
    workbook.calculation.forceFullCalc = True
    sheet = workbook.active
    sheet.title = "PI"
    _populate_sales_confirmation(
        sheet,
        payload,
        snapshot,
        project_root=project_root,
        storage_root=storage_root,
        brand_logo_path=brand_logo_path,
        seller_signature_path=seller_signature_path,
        seller_signature_missing_label=seller_signature_missing_label,
        require_signature=require_signature,
        image_png_compression_level=image_png_compression_level,
        image_processor=image_processor,
        image_profile=image_profile,
    )
    _apply_workbook_font(workbook)

    buffer = BytesIO()
    workbook.save(buffer)
    content = buffer.getvalue()
    file_name = f"{payload.order_no} SALES CONFIRMATION.xlsx"
    return RenderedDocument(
        file_name=file_name,
        storage_path=f"generated/real-flow/pi/{payload.order_no}/{file_name}",
        mime_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        content=content,
        file_size=len(content),
        file_hash=hashlib.sha256(content).hexdigest(),
        snapshot=snapshot,
    )


def _populate_sales_confirmation(
    sheet: Worksheet,
    payload: BusinessPiInput,
    snapshot: dict[str, Any],
    *,
    project_root: Path | None = None,
    storage_root: Path | None = None,
    brand_logo_path: Path | str | None = None,
    seller_signature_path: Path | str | None = None,
    seller_signature_missing_label: str | None = None,
    require_signature: bool = False,
    image_png_compression_level: int = 3,
    image_processor: DocumentImageProcessor | None = None,
    image_profile: DocumentImageProfile | None = None,
) -> None:
    _sales_confirmation_header(sheet, payload, project_root=project_root,
        storage_root=storage_root, brand_logo_path=brand_logo_path)
    _compact_sales_confirmation_identity(sheet, payload)
    product_image_cell_width_px = worksheet_column_span_width_px(sheet, 2, 5)

    row = 20
    for line_data in snapshot["lines"]:
        line = BusinessComputedLine.model_validate(line_data)
        product_start_row = row
        _write_row(sheet, row, [line.sequence, line.product_name, "", "", "", "", "", "", ""])
        _merge_cells(sheet, row, 2, row, 5)
        _bold_row(sheet, row)
        _center_cell(sheet, row, 1)
        # 关键：必须给货名行设定足够的 customHeight。否则放大字号后默认行高放不下，
        # LibreOffice 转 PDF 时会按字体把该行撑高，逐个产品累积下移文字，而锚定图片不跟着移，
        # 导致页 2 起产品图渐次上浮、压住 Total。固定行高即可消除这种累积漂移。
        sheet.row_dimensions[row].height = PRODUCT_NAME_ROW_HEIGHT_POINTS
        row += 1
        _write_row(
            sheet,
            row,
            [
                _cbm_display(line.volume),
                line.specification_packing,
                "",
                "",
                "",
                _quantity(line.order_quantity),
                line.unit.lower(),
                _usd(line.unit_price),
                _usd(line.amount),
            ],
        )
        _merge_cells(sheet, row, 2, row, 5)
        _style_product_value_row(sheet, row)
        sheet.row_dimensions[row].height = _product_text_height(line.specification_packing)
        row += 1
        if line.color_detail:
            _write_row(sheet, row, ["", line.color_detail, "", "", "", "", "", "", ""])
            _merge_cells(sheet, row, 2, row, 5)
            sheet.cell(row, 2).alignment = Alignment(wrap_text=True, vertical="center")
            sheet.row_dimensions[row].height = _product_text_height(line.color_detail)
            row += 1
        # Total 文字单独成行（vertical=top，让裁紧后的产品图即便略微上溢也只进入本行空白处、不压字），
        # 产品图各自占据其「下方的一整行」。
        _write_row(sheet, row, ["", f"Total:{_quantity(line.packages)}packages", "", "", "", "", "", "", ""])
        _merge_cells(sheet, row, 2, row, 5)
        sheet.cell(row, 2).font = Font(name=ARIAL, bold=True, size=PI_PRODUCT_TABLE_FONT_SIZE)
        sheet.cell(row, 2).alignment = Alignment(horizontal="left", vertical="top", wrap_text=False)
        sheet.row_dimensions[row].height = PRODUCT_TOTAL_TEXT_HEIGHT_POINTS
        if line.moq_remark:
            _merge_cells(sheet, row, 6, row, 9)
            sheet.cell(row, 6).value = _moq_display(line.moq_remark)
            sheet.cell(row, 6).alignment = Alignment(wrap_text=True, vertical="top")
            sheet.cell(row, 6).font = Font(name=ARIAL, size=PI_PRODUCT_TABLE_FONT_SIZE)
        total_row = row
        row += 1
        # 每张图各占 Total 下方的一整行；图片行保持空内容、仅设 customHeight（见 _insert_product_images）。
        insert_images = _insert_large_product_images if line.large_image else _insert_product_images
        next_row = insert_images(
            sheet,
            row,
            line.image_paths,
            project_root=project_root,
            storage_root=storage_root,
            image_png_compression_level=image_png_compression_level,
            image_processor=image_processor,
            image_profile=image_profile,
            cell_width_px=product_image_cell_width_px,
        )
        image_last_row = (next_row - 1) if next_row > row else total_row
        _apply_product_block_borders(sheet, product_start_row, image_last_row)
        row = max(next_row, total_row + 1)

    has_adjustment = Decimal(str(snapshot["discount_amount"])) != 0
    adjustment_row = row + 1 if has_adjustment else None
    total_row = row + 2 if has_adjustment else row + 1
    if adjustment_row is not None:
        _write_row(
            sheet,
            adjustment_row,
            [
                "",
                snapshot["adjustment_label"],
                "",
                "",
                "",
                "",
                "",
                _signed_usd(Decimal(str(snapshot["adjustment_amount"]))),
                "",
            ],
        )
        _merge_cells(sheet, adjustment_row, 2, adjustment_row, 7)
        _merge_cells(sheet, adjustment_row, 8, adjustment_row, 9)
        sheet.cell(adjustment_row, 2).alignment = Alignment(horizontal="left", vertical="center")
        sheet.cell(adjustment_row, 8).alignment = Alignment(horizontal="center", vertical="center")
        _apply_total_row_border(sheet, adjustment_row)
    _sales_confirmation_footer(sheet, payload, snapshot, total_row=total_row,
        project_root=project_root, storage_root=storage_root,
        seller_signature_path=seller_signature_path,
        seller_signature_missing_label=seller_signature_missing_label, require_signature=require_signature)


def _sales_confirmation_header(sheet, payload, *, project_root=None, storage_root=None, brand_logo_path=None):
    """Shared seller/buyer layout; callers supply their own document facts."""
    _set_widths(sheet, [16, 16, 15, 13, 22, 9, 6, 14, 16])
    sheet.merge_cells("A1:I1")
    sheet["A1"] = "   SALES CONFIRMATION "
    sheet["A1"].font = Font(name=ARIAL, bold=True, size=16)
    sheet["A1"].alignment = Alignment(horizontal="center")
    sheet.row_dimensions[1].height = PI_TITLE_ROW_HEIGHT_POINTS
    _insert_fixed_image(
        sheet,
        brand_logo_path or PI_BRAND_LOGO_PATH,
        row=2,
        column=1,
        max_width=PI_BRAND_LOGO_MAX_WIDTH_PX,
        max_height=PI_BRAND_LOGO_MAX_HEIGHT_PX,
        project_root=project_root,
        storage_root=storage_root,
    )

    rows = {
        5: ["THE SELLER:", "", "", "", "", "Invoice No.:", "", "", ""],
        6: [getenv("MUCONT_COMPANY", ""), "", "", "", "", "Date:", payload.pi_date, "", ""],
        7: [
            getenv("MUCONT_ADDRESS", ""),
            "",
            "",
            "",
            "",
            getenv("MUCONT_CONTACT", ""),
            "",
            "",
            "",
        ],
        8: [getenv("MUCONT_WEBSITE", ""), "", "", "", "", getenv("MUCONT_PHONE", ""), "", "", ""],
        9: [getenv("MUCONT_EMAIL", ""), "", "", "", "", getenv("MUCONT_FAX", ""), "", "", ""],
        11: ["THE BUYER:", "", payload.customer.name, "", "", "Buyer's P/I No.:", "", "", payload.order_no],
        12: ["Add.:", payload.customer.address, "", "", "", "Tel:", payload.customer.phone, "", ""],
        14: ["Consignee:", "", payload.customer.consignee, "", "", "", "", "", ""],
        15: ["", "", "", "", "", "", "", "SHIPPING MARK", ""],
        16: [
            "PORT OF DEPARTURE",
            "",
            payload.port_of_departure,
            "",
            "PAYMENT  TERM",
            payload.trade_terms,
            "",
            payload.customer.mark,
            "",
        ],
        17: ["PORT OF DESTINATION", "", payload.port_of_destination, "", "", "", "", "", ""],
        18: ["DELIVERY", "", "Around 60days after confirmation", "", "", "", "", "", ""],
        19: ["ART NO", "DESCRIPTION OF GOODS", "", "", "", "QUANTITY", "", f"PRICE\n({payload.currency})", f"AMOUNT\n({payload.currency})"],
    }
    for row_index, values in rows.items():
        _write_row(sheet, row_index, values)
    _merge_header_blocks(sheet)
    # 头部 SELLER/BUYER 等行：放大字号(约16磅)下需要更高行高，否则单行文字被裁切。
    for header_row in range(5, 19):
        sheet.row_dimensions[header_row].height = _libreoffice_stable_row_height(22)
    for header_row in [7, 12, 18]:
        sheet.row_dimensions[header_row].height = 36
    _style_sales_confirmation_header(sheet)
    _bold_row(sheet, 19)
    _fill_row(sheet, 19, "E5E7EB")
    _center_row(sheet, 19)
    for column_index in (8, 9):
        sheet.cell(19, column_index).alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
    sheet.row_dimensions[19].height = 36
    _apply_table_header_borders(sheet)



def _fit_shipping_mark(sheet, *, preferred_size=23):
    """Size the merged H16:I18 area for the final font, retaining original text."""
    cell = sheet["H16"]
    width = (worksheet_column_span_width_px(sheet, 8, 9) - 10) * IMAGE_PX_TO_POINT
    # Leave room for the wider substituted font in the Office PDF converter.
    width *= 0.92
    lines = str(cell.value or "").split("\n")

    def measure(text):
        return sum(1.05 if unicodedata.east_asian_width(c) in {"F", "W"}
                   else stringWidth(c, "Helvetica-Bold", 1) for c in text)

    longest = max((measure(word) for line in lines for word in line.split()), default=0)
    size = max(11, min(preferred_size, int(width / max(1, longest))))
    count = 0
    for line in lines:
        count += 1
        used = 0.0
        for word in line.split(" "):
            word_width = measure(word) * size
            if used and used + word_width > width:
                count += 1
                used = 0
            if word_width > width:
                count += ceil(word_width / (width - size)) - 1
            used += word_width + size * 0.3
    cell.font = Font(name=ARIAL, bold=True, size=size - PI_FONT_SIZE_BUMP)
    cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
    fixed = sum(sheet.row_dimensions[i].height or 22 for i in (16, 17))
    required = max(36, ceil(count * size * 1.5 + 3 - fixed))
    sheet.row_dimensions[18].height = _libreoffice_stable_row_height(required)


def _compact_sales_confirmation_identity(sheet, payload, *, include_order_number=True):
    """Keep label/value spacing independent of the product table's columns."""
    fields = [("A11:E11", "THE BUYER:", payload.customer.name, 1, 5)]
    if include_order_number:
        fields.append(("F11:I11", "Buyer's P/I No.:", payload.order_no, 6, 9))
    size = HEADER_FONT_SIZE + PI_FONT_SIZE_BUMP
    for area, label, value, first, last in fields:
        for merged in list(sheet.merged_cells.ranges):
            if merged.min_row == merged.max_row == 11 and first <= merged.min_col <= last:
                sheet.unmerge_cells(str(merged))
        for column in range(first, last + 1):
            sheet.cell(11, column).value = None
            sheet.cell(11, column).border = NO_BORDER
        sheet.merge_cells(area)
        cell = sheet.cell(11, first)
        cell.value = CellRichText(
            TextBlock(InlineFont(rFont=ARIAL, sz=size, b=True), f"{label} "),
            TextBlock(InlineFont(rFont=ARIAL, sz=size, b=False, u="single"), value or ""),
        )
        cell.alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)
        # Arial and Helvetica have compatible Latin metrics. Measure the two
        # runs so short values do not unnecessarily double the header height.
        width = (worksheet_column_span_width_px(sheet, first, last) - 4) * IMAGE_PX_TO_POINT
        value_lines = (value or "").split("\n")
        widths = [stringWidth(f"{label} ", "Helvetica-Bold", size)
                  + stringWidth(value_lines[0], "Helvetica", size)]
        widths.extend(stringWidth(line, "Helvetica", size) for line in value_lines[1:])
        lines = sum(max(1, ceil(line_width / width)) for line_width in widths)
        sheet.row_dimensions[11].height = max(sheet.row_dimensions[11].height or 22, lines * 21.75)


def _sales_confirmation_footer(sheet, payload, snapshot, *, total_row,
        project_root=None, storage_root=None, seller_signature_path=None, seller_signature_missing_label=None, require_signature=False):
    """Shared total/terms/signature layout, with no business calculations."""
    _write_row(
        sheet,
        total_row,
        [
            f"TOTAL AMOUNT: {snapshot['total_packages']}packages   Volume: {_cbm_display(Decimal(str(snapshot['total_volume'])))}CBM",
            "",
            "",
            "",
            "",
            "",
            "",
            _usd(Decimal(str(snapshot["total_amount"]))),
            "",
        ],
    )
    _merge_cells(sheet, total_row, 1, total_row, 7)
    _merge_cells(sheet, total_row, 8, total_row, 9)
    _bold_row(sheet, total_row)
    _center_row(sheet, total_row)
    sheet.cell(total_row, 1).alignment = Alignment(horizontal="left", vertical="center", wrap_text=False)
    _apply_total_row_border(sheet, total_row)

    terms_start = total_row + 2
    terms = [
        "Delivery date: Around 60 days after order confirmed.",
        f"Payment term: {payload.payment_terms}",
        f"Shipment: {payload.shipment}",
        "Bank details:",
        getenv("MUCONT_BENEFICIARY", ""),
        getenv("MUCONT_BANK_ADDRESS", ""),
        getenv("MUCONT_BANK", ""),
        getenv("MUCONT_BANK_ACCOUNT", ""),
        getenv("MUCONT_BANK_BRANCH", ""),
        "",
        "Remarks:",
        "1.The seller will not take charge of any Quality/Quantity discrepancy and claim if they have passed the appointed inspection of buyer and provide the related inspection report.",
        "2.Claims concerning quantity shall be made within 2 months after the arrival of the goods at destination.",
    ]
    for offset, text in enumerate(terms):
        term_row = terms_start + offset
        _write_row(sheet, term_row, [text, "", "", "", "", "", "", "", ""])
        _merge_cells(sheet, term_row, 1, term_row, 9)
        sheet.cell(term_row, 1).font = Font(name=ARIAL, size=TERMS_FONT_SIZE)
        sheet.cell(term_row, 1).alignment = Alignment(wrap_text=True, vertical="top")
        sheet.row_dimensions[term_row].height = _text_height(text)
        _clear_row_borders(sheet, term_row)
    sign_row = terms_start + len(terms) + 4
    # 先落「Confirmed by buyer / Confirmed by seller」文字并固定该行高度，
    # 保留签字图现有视觉位置，并把它实际向下占用的空间纳入打印区域，避免跨页拆图或裁底。
    _write_row(sheet, sign_row, ["Confirmed by buyer", "", "", "Confirmed by seller", "", "", "", "", ""])
    for column in (1, 4):
        sheet.cell(sign_row, column).font = Font(name=ARIAL, size=TERMS_FONT_SIZE)
        sheet.cell(sign_row, column).alignment = Alignment(horizontal="left", vertical="bottom")
    sheet.row_dimensions[sign_row].height = SIGN_ROW_HEIGHT_POINTS
    _clear_row_borders(sheet, sign_row)
    signature_inserted = _insert_fixed_image(
        sheet,
        seller_signature_path or PI_SELLER_SIGNATURE_PATH,
        row=sign_row,
        column=SIGN_SIGNATURE_COLUMN,
        col_offset_px=SIGN_SIGNATURE_COL_OFFSET_PX,
        align_bottom_row_height_px=int(round(SIGN_ROW_HEIGHT_POINTS / IMAGE_PX_TO_POINT)),
        down_nudge_px=SIGN_SIGNATURE_DOWN_NUDGE_PX,
        max_width=PI_SELLER_SIGNATURE_MAX_WIDTH_PX,
        max_height=PI_SELLER_SIGNATURE_MAX_HEIGHT_PX,
        project_root=project_root,
        storage_root=storage_root,
    )
    if not signature_inserted:
        if require_signature:
            raise BusinessPiValidationError("公司卖方签字图不可用，请核对签字图后重新生成，原文件不受影响")
        _write_missing_signature_notice(sheet, sign_row - 3)
    print_end_row = sign_row
    if signature_inserted:
        print_end_row += 1
        sheet.row_dimensions[print_end_row].height = SIGN_SIGNATURE_PRINT_OVERFLOW_POINTS
        _clear_row_borders(sheet, print_end_row)
    sheet.print_area = f"A1:I{print_end_row}"
    sheet.page_setup.orientation = "portrait"
    sheet.page_setup.paperSize = sheet.PAPERSIZE_A4
    sheet.sheet_properties.pageSetUpPr.fitToPage = True
    sheet.page_setup.fitToWidth = 1
    # Fit a short single-item sheet, without shrinking genuinely long documents.
    height = sum(sheet.row_dimensions[i].height or 15 for i in range(1, print_end_row + 1))
    sheet.page_setup.fitToHeight = int(len(payload.lines) == 1 and height <= 1190)
    sheet.sheet_view.showGridLines = False


def _write_row(sheet: Worksheet, row_index: int, values: list[Any]) -> None:
    for column_index, value in enumerate(values, start=1):
        cell = sheet.cell(row_index, column_index, value)
        size = HEADER_FONT_SIZE if 5 <= row_index <= 18 else PI_PRODUCT_TABLE_FONT_SIZE if row_index >= 19 else 10
        cell.font = Font(name=ARIAL, size=size)
        cell.alignment = Alignment(vertical="top", wrap_text=False)
        if row_index >= 15:
            cell.border = BORDER


def _bold_row(sheet: Worksheet, row_index: int) -> None:
    for cell in sheet[row_index]:
        cell.font = Font(name=ARIAL, bold=True, size=cell.font.sz or 10)


def _fill_row(sheet: Worksheet, row_index: int, color: str) -> None:
    fill = PatternFill("solid", fgColor=color)
    for cell in sheet[row_index]:
        cell.fill = fill


def _center_row(sheet: Worksheet, row_index: int) -> None:
    for cell in sheet[row_index]:
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=False)


def _center_cell(sheet: Worksheet, row_index: int, column_index: int) -> None:
    sheet.cell(row_index, column_index).alignment = Alignment(
        horizontal="center",
        vertical="center",
        wrap_text=False,
    )


def _style_sales_confirmation_header(sheet: Worksheet) -> None:
    label_cells = [
        "A5",
        "F5",
        "F6",
        "F7",
        "F8",
        "F9",
        "A11",
        "F11",
        "A12",
        "F12",
        "A14",
        "A16",
        "A17",
        "A18",
        "E16",
        "H15",
    ]
    value_cells = ["H5", "G6", "C11", "I11", "B12", "G12", "C14", "C16", "F16", "C17", "C18"]
    for address in label_cells:
        cell = sheet[address]
        cell.font = Font(name=ARIAL, bold=True, size=HEADER_FONT_SIZE)
    for address in value_cells:
        cell = sheet[address]
        cell.font = Font(name=ARIAL, size=HEADER_FONT_SIZE)
        cell.border = Border(bottom=THIN)
        cell.alignment = Alignment(horizontal="left", vertical="center", wrap_text=False)
    for address in ["A16", "A17", "E16"]:
        cell = sheet[address]
        cell.font = Font(name=ARIAL, bold=True, size=LONG_HEADER_LABEL_FONT_SIZE)
        cell.alignment = Alignment(horizontal="left", vertical="center", wrap_text=False)
    sheet["B12"].alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)
    sheet["F16"].alignment = Alignment(
        horizontal="left",
        vertical="center",
        wrap_text=False,
        shrink_to_fit=True,
    )
    _fit_shipping_mark(sheet)
    sheet["H15"].alignment = Alignment(horizontal="center", vertical="center", wrap_text=False)
    sheet["I11"].alignment = Alignment(horizontal="left", vertical="center", wrap_text=False)
    sheet["G12"].alignment = Alignment(horizontal="left", vertical="center", wrap_text=False)
    sheet["A7"].alignment = Alignment(wrap_text=True, vertical="top")
    for column in range(1, 10):
        sheet.cell(18, column).alignment = Alignment(
            horizontal=sheet.cell(18, column).alignment.horizontal,
            vertical="center",
            wrap_text=False,
        )
    for cell_range in ["H5:I5", "C11:E11", "I11:I11", "B12:E12", "G12:I12", "C14:I14"]:
        _apply_bottom_border_to_range(sheet, cell_range)
    for cell_range in [
        "A16:B16",
        "C16:D16",
        "E16:E16",
        "F16:G16",
        "H15:I15",
        "H16:I18",
        "A17:B17",
        "C17:D17",
        "A18:B18",
        "C18:G18",
    ]:
        _apply_full_border_to_range(sheet, cell_range)


def _style_product_value_row(sheet: Worksheet, row_index: int) -> None:
    volume_cell = sheet.cell(row_index, 1)
    volume_cell.fill = PatternFill("solid", fgColor="FFF2CC")
    volume_cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=False)
    sheet.cell(row_index, 2).alignment = Alignment(wrap_text=True, vertical="center")
    sheet.cell(row_index, 6).alignment = Alignment(horizontal="right", vertical="center", wrap_text=False)
    sheet.cell(row_index, 7).alignment = Alignment(horizontal="left", vertical="center", wrap_text=False)
    for column in (8, 9):
        sheet.cell(row_index, column).alignment = Alignment(horizontal="center", vertical="center", wrap_text=False)


def _border_row(sheet: Worksheet, row_index: int) -> None:
    for cell in sheet[row_index]:
        cell.border = BORDER


def _clear_row_borders(sheet: Worksheet, row_index: int) -> None:
    for cell in sheet[row_index]:
        cell.border = NO_BORDER


def _set_widths(sheet: Worksheet, widths: list[int]) -> None:
    for index, width in enumerate(widths, start=1):
        sheet.column_dimensions[chr(64 + index)].width = width


def _apply_table_header_borders(sheet: Worksheet) -> None:
    for cell_range in ["A19:A19", "B19:E19", "F19:G19", "H19:H19", "I19:I19"]:
        _apply_full_border_to_range(sheet, cell_range)


def _apply_product_block_borders(sheet: Worksheet, start_row: int, end_row: int) -> None:
    for row_index in range(start_row, end_row + 1):
        top = row_index == start_row
        bottom = row_index == end_row
        for column in range(1, 10):
            left = column in {1, 2, 6, 7, 8, 9}
            right = column in {1, 5, 6, 7, 8, 9}
            sheet.cell(row_index, column).border = _border_sides(
                left=left,
                right=right,
                top=top,
                bottom=bottom,
            )


def _apply_total_row_border(sheet: Worksheet, row_index: int) -> None:
    for column in range(1, 10):
        sheet.cell(row_index, column).border = _border_sides(
            left=column in {1, 8},
            right=column in {7, 9},
            top=True,
            bottom=True,
        )


def _apply_full_border_to_range(sheet: Worksheet, cell_range: str) -> None:
    for row in sheet[cell_range]:
        for cell in row:
            cell.border = BORDER


def _apply_bottom_border_to_range(sheet: Worksheet, cell_range: str) -> None:
    for row in sheet[cell_range]:
        for cell in row:
            cell.border = _border_sides(bottom=True)


def _border_sides(*, left: bool = False, right: bool = False, top: bool = False, bottom: bool = False) -> Border:
    return Border(
        left=THIN if left else Side(),
        right=THIN if right else Side(),
        top=THIN if top else Side(),
        bottom=THIN if bottom else Side(),
    )


def _merge_header_blocks(sheet: Worksheet) -> None:
    for cell_range in [
        "A5:E5",
        "F5:G5",
        "H5:I5",
        "A6:E6",
        "G6:I6",
        "A7:E7",
        "F7:I7",
        "A8:E8",
        "F8:I8",
        "A9:E9",
        "F9:I9",
        "A11:B11",
        "C11:E11",
        "F11:H11",
        "B12:E12",
        "G12:I12",
        "A14:B14",
        "C14:I14",
        "H15:I15",
        "A16:B16",
        "C16:D16",
        "F16:G16",
        "H16:I18",
        "A17:B17",
        "C17:D17",
        "A18:B18",
        "C18:G18",
        "B19:E19",
        "F19:G19",
    ]:
        sheet.merge_cells(cell_range)


def _merge_cells(sheet: Worksheet, start_row: int, start_column: int, end_row: int, end_column: int) -> None:
    if start_row == end_row and start_column == end_column:
        return
    sheet.merge_cells(
        start_row=start_row,
        start_column=start_column,
        end_row=end_row,
        end_column=end_column,
    )


def _load_trimmed_image(path: Path, *, image_png_compression_level: int = 3) -> OpenpyxlImage | None:
    """加载产品图并裁掉四周接近纯白的留白，再交给 openpyxl。
    若 Pillow 不可用或裁剪失败，则退回原图，保证不影响出图。"""
    try:
        from PIL import Image as PILImage, ImageChops
    except Exception:
        return OpenpyxlImage(str(path))
    try:
        with PILImage.open(path) as raw:
            pil = raw.convert("RGBA")
            # 透明像素先铺白底，避免透明区域被当成内容。
            flattened = PILImage.new("RGBA", pil.size, (255, 255, 255, 255))
            flattened.alpha_composite(pil)
            rgb = flattened.convert("RGB")
            background = PILImage.new("RGB", rgb.size, (255, 255, 255))
            diff = ImageChops.difference(rgb, background).convert("L")
            # 容差：把接近白/浅灰的背景都视作留白裁掉（产品图常带浅灰拍摄底），
            # 让真正的产品内容贴齐图框，从而贴齐行底，不再出现「离行底一段固定空白」。
            mask = diff.point(lambda value: 255 if value > PRODUCT_IMAGE_TRIM_THRESHOLD else 0)
            bbox = mask.getbbox()
            if bbox is None:
                return OpenpyxlImage(str(path))
            pad = 1
            left = max(0, bbox[0] - pad)
            upper = max(0, bbox[1] - pad)
            right = min(rgb.width, bbox[2] + pad)
            lower = min(rgb.height, bbox[3] + pad)
            if right - left < 2 or lower - upper < 2:
                return OpenpyxlImage(str(path))
            cropped = rgb.crop((left, upper, right, lower))
            buffer = BytesIO()
            cropped.save(buffer, format="PNG", compress_level=image_png_compression_level)
            buffer.seek(0)
            return OpenpyxlImage(buffer)
    except Exception:
        try:
            return OpenpyxlImage(str(path))
        except Exception:
            return None


def _fit_product_image_size(
    original_width: int,
    original_height: int,
    *,
    cell_width_px: int,
) -> tuple[int, int]:
    """把产品图等比缩放进单元格盒子。

    常规：宽<=92、高<=180（保持近正方形图现有尺寸）。
    被压扁的宽图（按常规缩放后高<55）抬到 55px 高度地板，宽度可放大到 B:E 实际宽度。
    过高/过宽图始终收口在 B:E 实际宽度 x 180 内；极端横幅填满宽度即止。
    """
    original_width = max(1, int(original_width))
    original_height = max(1, int(original_height))
    scale = min(
        PRODUCT_IMAGE_MAX_WIDTH_PX / original_width,
        PRODUCT_IMAGE_MAX_HEIGHT_PX / original_height,
        1,
    )
    width = max(1, int(original_width * scale))
    height = max(1, int(original_height * scale))
    if height < PRODUCT_IMAGE_MIN_HEIGHT_PX:
        floor_scale = min(
            PRODUCT_IMAGE_MIN_HEIGHT_PX / original_height,
            max(1, cell_width_px) / original_width,
        )
        if floor_scale > scale:
            width = max(1, int(original_width * floor_scale))
            height = max(1, int(original_height * floor_scale))
    return width, height


@dataclass(frozen=True)
class LargeProductImagePlacement:
    band: int
    x: int
    y: int
    width: int
    height: int


@dataclass(frozen=True)
class LoadedProductImage:
    image: OpenpyxlImage
    raster_content: bytes
    layout_width_px: int
    layout_height_px: int


@dataclass(frozen=True)
class ComposedLargeProductImageBand:
    band: int
    content: bytes
    logical_width_px: int
    logical_height_px: int


def _layout_large_product_image_bands(
    sizes: list[tuple[int, int]],
    *,
    band_width_px: int,
) -> list[LargeProductImagePlacement]:
    placements: list[LargeProductImagePlacement] = []
    band = 0
    cursor_x = 0
    for original_width, original_height in sizes:
        width_value = max(1, int(original_width))
        height_value = max(1, int(original_height))
        scale = min(
            max(1, band_width_px) / width_value,
            LARGE_PRODUCT_IMAGE_MAX_HEIGHT_PX / height_value,
        )
        width = max(1, int(width_value * scale))
        height = max(1, int(height_value * scale))
        if cursor_x and cursor_x + width > band_width_px:
            band += 1
            cursor_x = 0
        y = 1 if height >= LARGE_PRODUCT_IMAGE_MAX_HEIGHT_PX else max(
            1,
            (LARGE_PRODUCT_IMAGE_BAND_HEIGHT_PX - height) // 2,
        )
        placements.append(
            LargeProductImagePlacement(
                band=band,
                x=cursor_x,
                y=y,
                width=width,
                height=height,
            )
        )
        cursor_x += width + LARGE_PRODUCT_IMAGE_GAP_PX
    return placements


def _compose_large_product_image_bands(
    raster_contents: list[bytes],
    placements: list[LargeProductImagePlacement],
    *,
    target_dpi: int,
    png_compression_level: int,
) -> list[ComposedLargeProductImageBand]:
    if len(raster_contents) != len(placements):
        raise ValueError("图片内容数量与排版位置数量不一致")
    if not placements:
        return []

    from PIL import Image as PILImage

    density = max(1.0, target_dpi / 96)
    composed: list[ComposedLargeProductImageBand] = []
    for band_number in sorted({placement.band for placement in placements}):
        band_items = [
            (content, placement)
            for content, placement in zip(raster_contents, placements, strict=True)
            if placement.band == band_number
        ]
        logical_width_px = max(placement.x + placement.width for _, placement in band_items)
        logical_height_px = LARGE_PRODUCT_IMAGE_BAND_HEIGHT_PX
        canvas = PILImage.new(
            "RGBA",
            (
                max(1, round(logical_width_px * density)),
                max(1, round(logical_height_px * density)),
            ),
            (255, 255, 255, 0),
        )
        for content, placement in band_items:
            left = round(placement.x * density)
            top = round(placement.y * density)
            right = round((placement.x + placement.width) * density)
            bottom = round((placement.y + placement.height) * density)
            with PILImage.open(BytesIO(content)) as source:
                raster = source.convert("RGBA").resize(
                    (max(1, right - left), max(1, bottom - top)),
                    PILImage.Resampling.LANCZOS,
                )
            canvas.alpha_composite(raster, dest=(left, top))

        buffer = BytesIO()
        canvas.save(
            buffer,
            format="PNG",
            compress_level=png_compression_level,
            dpi=(target_dpi, target_dpi),
        )
        composed.append(
            ComposedLargeProductImageBand(
                band=band_number,
                content=buffer.getvalue(),
                logical_width_px=logical_width_px,
                logical_height_px=logical_height_px,
            )
        )
    return composed


def _insert_product_images(
    sheet: Worksheet,
    row: int,
    image_paths: list[str],
    *,
    project_root: Path | None = None,
    storage_root: Path | None = None,
    image_png_compression_level: int = 3,
    image_processor: DocumentImageProcessor | None = None,
    image_profile: DocumentImageProfile | None = None,
    cell_width_px: int = PRODUCT_IMAGE_FALLBACK_CELL_WIDTH_PX,
) -> int:
    """每张产品图各占一整行（Total 下方），左对齐、垂直居中、上下左各留 1px，等比缩放（允许长图变高）。
    返回所有图片行之后的下一可用行号；无图片时原样返回 row。"""
    current = row
    for image_path in image_paths:
        loaded = _load_product_image_for_document(
            image_path,
            project_root=project_root,
            storage_root=storage_root,
            image_png_compression_level=image_png_compression_level,
            image_processor=image_processor,
            image_profile=image_profile,
            profile_max_width_inches=max(1, cell_width_px) / 96,
            profile_max_height_inches=PRODUCT_IMAGE_PROFILE_MAX_HEIGHT_INCHES,
        )
        if loaded is None:
            continue
        image = loaded.image
        width, height = _fit_product_image_size(
            loaded.layout_width_px,
            loaded.layout_height_px,
            cell_width_px=cell_width_px,
        )
        image.width = width
        image.height = height
        # 空的 merge 行（撑高但不写任何单元格内容）。关键：一旦给该行单元格写入文本/空格，
        # LibreOffice 转 PDF 时会按文本自动重算行高、无视 customHeight，把图片行压扁导致跨页累积上浮。
        # 留空 + 仅设 customHeight 才能让行高被稳定保留（与历史可用版本一致）。
        _write_image_row(sheet, current, (height + 2 * IMAGE_HORIZONTAL_PADDING_PX) * IMAGE_PX_TO_POINT)
        image.anchor = OneCellAnchor(
            _from=AnchorMarker(
                col=1,
                colOff=IMAGE_HORIZONTAL_PADDING_PX * PIXEL_EMU,
                row=current - 1,
                rowOff=IMAGE_HORIZONTAL_PADDING_PX * PIXEL_EMU,
            ),
            ext=XDRPositiveSize2D(cx=width * PIXEL_EMU, cy=height * PIXEL_EMU),
        )
        sheet.add_image(image)
        current += 1
    return current


def _insert_large_product_images(
    sheet: Worksheet,
    row: int,
    image_paths: list[str],
    *,
    project_root: Path | None = None,
    storage_root: Path | None = None,
    image_png_compression_level: int = 3,
    image_processor: DocumentImageProcessor | None = None,
    image_profile: DocumentImageProfile | None = None,
    cell_width_px: int = PRODUCT_IMAGE_FALLBACK_CELL_WIDTH_PX,
) -> int:
    images: list[LoadedProductImage] = []
    for image_path in image_paths:
        loaded = _load_product_image_for_document(
            image_path,
            project_root=project_root,
            storage_root=storage_root,
            image_png_compression_level=image_png_compression_level,
            image_processor=image_processor,
            image_profile=image_profile,
            profile_max_width_inches=max(1, cell_width_px) / 96,
            profile_max_height_inches=LARGE_PRODUCT_IMAGE_PROFILE_MAX_HEIGHT_INCHES,
        )
        if loaded is not None:
            images.append(loaded)
    if not images:
        return row

    placements = _layout_large_product_image_bands(
        [(loaded.layout_width_px, loaded.layout_height_px) for loaded in images],
        band_width_px=cell_width_px,
    )
    bands = _compose_large_product_image_bands(
        [loaded.raster_content for loaded in images],
        placements,
        target_dpi=image_profile.target_dpi if image_profile is not None else 96,
        png_compression_level=image_png_compression_level,
    )
    for band in bands:
        _write_image_row(
            sheet,
            row + band.band,
            LARGE_PRODUCT_IMAGE_BAND_HEIGHT_POINTS,
        )
        image = OpenpyxlImage(BytesIO(band.content))
        image.width = band.logical_width_px
        image.height = band.logical_height_px
        image.anchor = OneCellAnchor(
            _from=AnchorMarker(
                col=1,
                colOff=0,
                row=row + band.band - 1,
                rowOff=0,
            ),
            ext=XDRPositiveSize2D(
                cx=band.logical_width_px * PIXEL_EMU,
                cy=band.logical_height_px * PIXEL_EMU,
            ),
        )
        sheet.add_image(image)
    return row + len(bands)


def _load_product_image_for_document(
    image_path: str,
    *,
    project_root: Path | None,
    storage_root: Path | None,
    image_png_compression_level: int,
    image_processor: DocumentImageProcessor | None,
    image_profile: DocumentImageProfile | None,
    profile_max_width_inches: float,
    profile_max_height_inches: float,
) -> LoadedProductImage | None:
    path = _resolve_image_path(image_path, project_root=project_root, storage_root=storage_root)
    if path is None:
        return None
    if image_processor is not None and image_profile is not None:
        prepared = image_processor.prepare(
            path,
            image_profile,
            max_width_inches=profile_max_width_inches,
            max_height_inches=profile_max_height_inches,
            trim_white=True,
            flatten_white=True,
        )
        return LoadedProductImage(
            image=OpenpyxlImage(BytesIO(prepared.content)),
            raster_content=prepared.content,
            layout_width_px=prepared.layout_width_px,
            layout_height_px=prepared.layout_height_px,
        )
    try:
        image = _load_trimmed_image(
            path,
            image_png_compression_level=image_png_compression_level,
        )
        return LoadedProductImage(
            image=image,
            raster_content=_openpyxl_image_content(image),
            layout_width_px=int(image.width),
            layout_height_px=int(image.height),
        )
    except Exception:
        return None


def _openpyxl_image_content(image: OpenpyxlImage) -> bytes:
    reference = image.ref
    if isinstance(reference, (str, Path)):
        return Path(reference).read_bytes()
    if hasattr(reference, "read") and hasattr(reference, "seek"):
        original_position = reference.tell()
        try:
            reference.seek(0)
            return bytes(reference.read())
        finally:
            reference.seek(original_position)
    return image._data()


def _insert_fixed_image(
    sheet: Worksheet,
    image_path: Path | str,
    *,
    row: int,
    column: int,
    max_width: int,
    max_height: int,
    project_root: Path | None = None,
    storage_root: Path | None = None,
    col_offset_px: int = 0,
    align_bottom_row_height_px: int | None = None,
    down_nudge_px: int = 0,
) -> bool:
    path = _resolve_image_path(str(image_path), project_root=project_root, storage_root=storage_root)
    if path is None:
        return False
    try:
        image = OpenpyxlImage(str(path))
    except Exception:
        return False
    width, height = _fit_image_size(
        max(1, int(image.width)),
        max(1, int(image.height)),
        max_width=max_width,
        max_height=max_height,
    )
    image.width = width
    image.height = height
    # align_bottom_row_height_px：让图片底边对齐锚点行的底部（rowOff 取负值把图上移），
    # 用于签字图——其左下角落在卖方签字文字行的底部。
    row_off_px = (align_bottom_row_height_px - height) if align_bottom_row_height_px is not None else 0
    row_off_px += down_nudge_px
    image.anchor = OneCellAnchor(
        _from=AnchorMarker(
            col=column - 1,
            colOff=col_offset_px * PIXEL_EMU,
            row=row - 1,
            rowOff=int(row_off_px * PIXEL_EMU),
        ),
        ext=XDRPositiveSize2D(cx=width * PIXEL_EMU, cy=height * PIXEL_EMU),
    )
    sheet.add_image(image)
    return True


def _write_missing_signature_notice(sheet: Worksheet, row: int) -> None:
    _merge_cells(sheet, row, 5, row + 1, 8)
    cell = sheet.cell(row, 5)
    cell.value = "预览 · 未签字"
    cell.font = Font(name=ARIAL, bold=True, size=9, color="B91C1C")
    cell.alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)
    cell.fill = PatternFill("solid", fgColor="FEE2E2")
    for row_index in range(row, row + 2):
        sheet.row_dimensions[row_index].height = 24
        for column_index in range(5, 9):
            sheet.cell(row_index, column_index).border = BORDER


def _fit_image_size(width: int, height: int, *, max_width: int, max_height: int) -> tuple[int, int]:
    scale = min(max_width / max(1, width), max_height / max(1, height), 1)
    return max(1, int(width * scale)), max(1, int(height * scale))


def _write_image_row(sheet: Worksheet, row: int, height_points: float | None = None) -> None:
    for column in range(1, 10):
        sheet.cell(row, column)
    _merge_cells(sheet, row, 2, row, 5)
    sheet.row_dimensions[row].height = height_points if height_points is not None else IMAGE_ROW_HEIGHT_POINTS


def _resolve_image_path(
    value: str,
    *,
    project_root: Path | None = None,
    storage_root: Path | None = None,
) -> Path | None:
    normalized = value.strip()
    if not normalized or normalized.startswith("/products/photos/"):
        return None
    path = Path(normalized).expanduser()
    candidates = [path] if path.is_absolute() else []
    roots = [
        storage_root,
        project_root,
        project_root / "storage" if project_root is not None else None,
        Path.cwd(),
        Path.cwd().parent,
        Path.cwd().parent.parent,
    ]
    for root in roots:
        if root is None:
            continue
        candidates.append(root / path)
    for candidate in candidates:
        if candidate.exists() and candidate.is_file():
            return candidate
    return None


# 整页字体 +3 磅后，行高/换行宽度必须按放大后的字号重算：否则 wrap_text 行在转 PDF 时会被
# LibreOffice 自动撑高，把下方锚定的产品图/签字图往下推（错位），且单行文本（SELLER、remarks）
# 会因行高不足而被裁切。下面的换行宽度变小（同宽度放得下的字更少）、每行高度变大。
TERMS_WRAP_CHARS = 96  # 条款/备注整行（A~I 合并）在放大字号下每行可视字符数估计


def _text_height(value: str) -> float:
    line_count = 0
    for raw_line in (value or "").splitlines() or [""]:
        visual_length = _visual_text_length(raw_line)
        line_count += max(1, (visual_length + TERMS_WRAP_CHARS - 1) // TERMS_WRAP_CHARS)
    return _libreoffice_stable_row_height(min(160, max(21, 7 + line_count * 21)))


def _product_text_height(value: str) -> float:
    line_count = 0
    for raw_line in (value or "").splitlines() or [""]:
        visual_length = _visual_text_length(raw_line)
        line_count += max(1, (visual_length + PRODUCT_DESCRIPTION_WRAP_CHARS - 1) // PRODUCT_DESCRIPTION_WRAP_CHARS)
    return _libreoffice_stable_row_height(min(220, max(28, 12 + line_count * 23)))


def _libreoffice_stable_row_height(value: float | int) -> float:
    points = Decimal(str(value))
    pixel_rows = (points / LO_ROW_HEIGHT_QUANTUM_POINTS).quantize(
        Decimal("1"),
        rounding=ROUND_DOWN,
    )
    return float(pixel_rows * LO_ROW_HEIGHT_QUANTUM_POINTS)


def _visual_text_length(value: str) -> int:
    length = 0
    for char in value:
        length += 2 if unicodedata.east_asian_width(char) in {"F", "W"} else 1
    return length


PI_FONT_SIZE_BUMP = 3  # PI（PDF）所有字体在原基础上统一放大 3 磅


def _apply_workbook_font(workbook: Workbook) -> None:
    for sheet in workbook.worksheets:
        for row in sheet.iter_rows():
            for cell in row:
                if cell.value is not None:
                    cell.font = Font(
                        name=ARIAL,
                        bold=cell.font.bold,
                        italic=cell.font.italic,
                        underline=cell.font.underline,
                        color=cell.font.color,
                        size=(cell.font.sz or 10) + PI_FONT_SIZE_BUMP,
                    )


def _packages(quantity: Decimal, outer_capacity: Decimal) -> Decimal:
    if outer_capacity <= 0:
        return Decimal("0")
    return (quantity / outer_capacity).quantize(Decimal("1"), rounding=ROUND_CEILING)


def _quantity(value: Decimal) -> str:
    return format(value.quantize(Decimal("0.0001")).normalize(), "f")


def _money(value: Decimal) -> str:
    return format(value.quantize(Decimal("0.01")), "f")


def _cbm(value: Decimal) -> str:
    return format(value.quantize(Decimal("0.000001")).normalize(), "f")


def _cbm_display(value: Decimal) -> str:
    return format(value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP), "f")


def _moq_display(value: str) -> str:
    trimmed = value.strip()
    if not trimmed:
        return ""
    lowered = trimmed.lower()
    for prefix in ("color moq=", "color moq:", "color moq", "moq=", "moq:", "moq"):
        if lowered.startswith(prefix):
            remainder = trimmed[len(prefix) :].strip()
            return f"MOQ={remainder}" if remainder else "MOQ="
    return f"MOQ={trimmed}"


def _usd(value: Decimal) -> str:
    return f"US${format(value.quantize(Decimal('0.01')), ',.2f')}"


def _signed_usd(value: Decimal) -> str:
    amount = value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    sign = "+" if amount >= 0 else "-"
    return f"{sign}US${format(abs(amount), ',.2f')}"
