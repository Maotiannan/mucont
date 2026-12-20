"""Insurance General documents. Both renderers consume the exact same input."""
from copy import copy
from math import ceil
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill

from mu_contract_api.modules.real_flow import renderers as sales
from mu_contract_api.modules.real_flow.schemas import BusinessCustomerInput, BusinessPiInput
from mu_contract_api.modules.shipments import invoice_documents as inv
from mu_contract_api.modules.shipments.general_document_model import GeneralDocumentInput

GENERAL_FORMAT_VERSION = 2  # Whole-dollar footers. Earlier snapshots had no format version.


def render_general_documents(source: GeneralDocumentInput, *, template_content: bytes, **pi_assets):
    return [render_general_invoice(source, template_content=template_content),
            render_general_pi(source, **pi_assets)]


def _output(book, source, kind, filename):
    return inv._render_workbook(book, file_name=filename, context=None, kind=kind,
        storage_prefix=f"generated/invoice-batches/{source.invoice_batch_id}/general-documents",
        extra_snapshot={"invoice_batch_id": source.invoice_batch_id, "general_format_version": GENERAL_FORMAT_VERSION,
                        "general_document_input": source.model_dump(mode="json")})


def render_general_invoice(source: GeneralDocumentInput, *, template_content: bytes):
    book = inv._load_template_workbook(template_content)
    inv._keep_only_sheet(book, "INV")
    sheet = book["INV"]
    for row in sheet.iter_rows(min_row=14, max_row=15, min_col=9, max_col=10):
        for cell in row:
            cell.value = None
    sheet["H1"] = source.invoice_number
    sheet["H2"] = source.reference_number
    sheet["H3"] = source.generated_date.isoformat()
    if "G4:H4" in {str(area) for area in sheet.merged_cells}:
        sheet.unmerge_cells("G4:H4")
    sheet["G4"]._style = copy(sheet["G3"]._style)
    sheet["H4"]._style = copy(sheet["H3"]._style)
    sheet["G4"] = "CONTAINER NO:"
    sheet["H4"] = source.container_no
    sheet["B6"] = source.company_name
    inv._set_multiline_cell(sheet, "G7", source.shipping_mark, row_to_resize=9,
        base_height=sheet.row_dimensions[9].height or 15)
    rows = inv._line_row_templates(sheet, order_row=15, name_row=16, detail_row=17, max_col=10, blank_row=18)
    footer = [inv._capture_row_template(sheet, row, max_col=10) for row in (23, 24, 25)]
    inv._resize_dynamic_area(sheet, start_row=15, footer_row=26, needed_rows=3 * len(source.lines) + 3)
    line_rows, row = inv._write_invoice_order_blocks(sheet, list(source.lines), 15, rows, include_order_headers=False)
    for line_row in line_rows:
        quantity, unit = sheet.cell(line_row["detail"], 5), sheet.cell(line_row["detail"], 6)
        alignment = copy(quantity.alignment)
        alignment.vertical = "center"
        quantity.alignment = alignment
        font = copy(quantity.font)
        font.sz = unit.font.sz
        quantity.font = font
    for offset, template in enumerate(footer):
        inv._apply_row_template(sheet, row + offset, template)
        inv._merge_row(sheet, row + offset, 1, 8 if offset == 2 else 4)
    sheet.cell(row, 1).value = "Freight charge"
    sheet.cell(row, 8).value = inv._excel_number(source.freight)
    sheet.cell(row, 8).number_format = '"US$"#,##0.00'
    inv._apply_top_border(sheet, row, start_col=1, end_col=8)
    sheet.cell(row + 1, 1).value = "TOTAL AMOUNT:"
    inv._write_document_total(sheet.cell(row + 1, 8), [f"H15:H{row}"])
    sheet.cell(row + 2, 1).value = f"SAY US DOLLARS {inv._amount_to_words(source.inv_total)} ONLY"
    inv._fit_merged_text_row(sheet, row + 2, end_col=8)
    payment = inv._find_template_image(sheet, min_height=inv._PAYMENT_IMAGE_MIN_HEIGHT)
    if payment is not None:
        sheet._images.remove(payment)
    inv._clear_cell_value(sheet, inv._PAYMENT_IMAGE_PLACEHOLDER)
    inv._position_stamp_image(sheet)
    sheet.row_breaks.brk = []
    inv._set_print_area_to_content(sheet, max_col=8)
    return _output(book, source, "general_inv_xlsx", f"{source.invoice_number} INV.xlsx")


def general_pi_payload(source: GeneralDocumentInput):
    # Only the visual header/footer are shared with ordinary PI. Do not call its
    # line builder, recalculation, master data, or upstream confirmation flow.
    return BusinessPiInput(order_no=source.reference_number, pi_date=source.reference_date.isoformat(),
        delivery_date="", payment_terms="OA 90DAYS", lines=[],
        customer=BusinessCustomerInput(name=source.company_name, address=source.address,
            phone=source.phone, consignee=source.consignee, mark=source.shipping_mark))


def render_general_pi(source: GeneralDocumentInput, *, project_root: Path | None = None,
        storage_root=None, brand_logo_path=None, seller_signature_path=None, seller_signature_missing_label=None, require_signature=False):
    payload = general_pi_payload(source)
    book = Workbook()
    sheet = book.active
    sheet.title = "PI"
    sales._sales_confirmation_header(sheet, payload, project_root=project_root,
        storage_root=storage_root, brand_logo_path=brand_logo_path)
    # General PI has no per-item CBM/image area. Give its number/unit/amount
    # columns enough room for the same values printed in General INV.
    sales._set_widths(sheet, [10, 14, 14, 12, 18, 12, 10, 17, 22])
    sheet.unmerge_cells("F11:H11")
    sheet["I11"] = None
    sheet.merge_cells("F11:G11")
    sheet.merge_cells("H11:I11")
    sheet["H11"] = source.reference_number
    sheet["H11"]._style = copy(sheet["G6"]._style)
    sheet["H11"].alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)
    sales._compact_sales_confirmation_identity(sheet, payload, include_order_number=False)
    for address, width in (("B12", 40), ("C14", 75)):
        cell = sheet[address]
        cell.alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)
        count = sum(max(1, ceil(len(line) / width)) for line in str(cell.value or "").split("\n"))
        sheet.row_dimensions[cell.row].height = max(sheet.row_dimensions[cell.row].height or 22, count * 21)
    sheet.row_dimensions[7].height = 54
    sales._fit_shipping_mark(sheet, preferred_size=15)
    row = 20
    for index, line in enumerate(source.lines, 1):
        sales._write_row(sheet, row, [index, line.product_name, "", "", "", "", "", "", ""])
        sales._merge_cells(sheet, row, 2, row, 5)
        sales._bold_row(sheet, row)
        sales._center_cell(sheet, row, 1)
        sheet.row_dimensions[row].height = max(sales.PRODUCT_NAME_ROW_HEIGHT_POINTS,
                                               sales._product_text_height(line.product_name))
        sheet.cell(row, 2).alignment = Alignment(vertical="center", wrap_text=True)
        row += 1
        description = line.packing or line.specification or ""
        sales._write_row(sheet, row, ["", description, "", "", "", inv._excel_number(line.quantity),
            line.unit, inv._excel_number(line.unit_price), f"=F{row}*H{row}"])
        sales._merge_cells(sheet, row, 2, row, 5)
        sales._style_product_value_row(sheet, row)
        sheet.cell(row, 1).fill = PatternFill()
        sheet.cell(row, 6).number_format = "#,##0.####"
        sheet.cell(row, 8).number_format = '"US$"#,##0.00##'
        sheet.cell(row, 9).number_format = '"US$"#,##0.00'
        sheet.row_dimensions[row].height = sales._product_text_height(description)
        sales._apply_product_block_borders(sheet, row - 1, row)
        row += 1
    total_row = row + 1
    sales._sales_confirmation_footer(sheet, payload, {
        "total_packages": sales._quantity(source.total_packages), "total_volume": source.total_volume,
        "total_amount": source.goods_total,
    }, total_row=total_row, project_root=project_root, storage_root=storage_root,
        seller_signature_path=seller_signature_path, seller_signature_missing_label=seller_signature_missing_label,
        require_signature=require_signature)
    inv._write_document_total(sheet.cell(total_row, 8), [f"I20:I{max(20, row - 1)}"])
    sales._apply_workbook_font(book)
    return _output(book, source, "general_pi_xlsx", f"{source.invoice_number}_PI.xlsx")
