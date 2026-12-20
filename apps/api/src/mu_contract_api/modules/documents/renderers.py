from os import getenv
import hashlib
import html
import logging
import re
from copy import copy
from collections.abc import Callable
from dataclasses import dataclass
from io import BytesIO
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from typing import Any

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm
from docx.shared import Pt
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.worksheet.worksheet import Worksheet
from PIL import Image, ImageDraw, ImageFont

from mu_contract_api.modules.documents.image_pipeline import (
    DocumentImageProcessingError,
    DocumentImageProcessor,
    DocumentImageProfile,
)
from mu_contract_api.modules.documents.schemas import (
    AttachmentDocumentInput,
    ContractDocumentItem,
    ContractDocumentInput,
    InvoiceWorkbookInput,
    RenderedDocument,
    TotalPackingListWorkbookInput,
)
from mu_contract_api.modules.orders.schemas import (
    ContractAttachmentFromPurchaseOrderOutput,
    ContractAttachmentRequirementRow,
)


_LOGGER = logging.getLogger(__name__)

SLASH_REFERENCE_PATTERN = re.compile(r"(?m)(?<!\S)/([A-Za-z0-9_\-\u4e00-\u9fff]+)")
ATTACHMENT_BUSINESS_IMAGE_MAX_HEIGHT_INCHES = 10.0


@dataclass(frozen=True)
class AttachmentTemplateSpec:
    family: str
    purpose: str
    headers: tuple[str, ...]
    row_builder: Callable[[ContractDocumentItem], list[str]]


# Word renders CJK glyphs via the run's east-asia font slot; Arial (used for
# Latin) has no Chinese glyphs, so the east-asia slot must be a Chinese font or
# Word shows tofu boxes when the .docx is opened directly.
DOCX_EAST_ASIA_FONT = "宋体"


@dataclass(frozen=True)
class AttachmentHeaderFooterConfig:
    header_text: str
    header_font: str = "宋体"
    header_size_pt: float = 12
    header_bold: bool = True
    footer_text: str = "此处填写姓名电话"
    footer_font: str = "宋体"
    footer_size_pt: float = 12
    footer_bold: bool = True
    footer_show_page_number: bool = True


ATTACHMENT_TEMPLATES: dict[str, AttachmentTemplateSpec] = {
    "standard_items": AttachmentTemplateSpec(
        family="Template B - Style With Price",
        purpose="Style-level attachment with explicit customer-visible price and packing requirements.",
        headers=("Item No.", "Product", "Specification", "Qty", "Unit", "Unit Price", "Packing", "Requirement"),
        row_builder=lambda item: [
            item.item_no,
            item.product_name,
            item.specification or "",
            _format_decimal(item.quantity),
            item.unit,
            _format_money(item.unit_price),
            item.packing or "",
            item.visible_remark or "",
        ],
    ),
    "color_size_matrix": AttachmentTemplateSpec(
        family="Template A - Multi-style Color/Size Matrix",
        purpose="Multi-style table for products where color, size, and mark details drive production.",
        headers=("Item No.", "Product", "Color/Size", "Qty", "Unit", "Packing", "Mark"),
        row_builder=lambda item: [
            item.item_no,
            item.product_name,
            item.specification or "",
            _format_decimal(item.quantity),
            item.unit,
            item.packing or "",
            item.visible_remark or "",
        ],
    ),
    "accessory_pack": AttachmentTemplateSpec(
        family="Template C - Accessory List",
        purpose="Accessory checklist for bundled parts, labels, bags, or small supporting materials.",
        headers=("Item No.", "Accessory", "Specification", "Qty", "Unit", "Packing", "Assembly Note"),
        row_builder=lambda item: [
            item.item_no,
            item.product_name,
            item.specification or "",
            _format_decimal(item.quantity),
            item.unit,
            item.packing or "",
            item.visible_remark or "",
        ],
    ),
    "mixed_carton": AttachmentTemplateSpec(
        family="Template E - Specification And Carton Table",
        purpose="Specification table for products where carton grouping and packing dimensions matter.",
        headers=("Item No.", "Product", "Carton Group", "Qty", "Unit", "Packing", "Carton Note"),
        row_builder=lambda item: [
            item.item_no,
            item.product_name,
            item.specification or "",
            _format_decimal(item.quantity),
            item.unit,
            item.packing or "",
            item.visible_remark or "",
        ],
    ),
    "custom_terms": AttachmentTemplateSpec(
        family="Template D - Text Detail Requirements",
        purpose="Text-detail attachment for product-specific requirements, inspection notes, and manual terms.",
        headers=("Item No.", "Product", "Requirement Detail", "Qty", "Unit", "Packing", "Inspection Note"),
        row_builder=lambda item: [
            item.item_no,
            item.product_name,
            item.visible_remark or item.specification or "",
            _format_decimal(item.quantity),
            item.unit,
            item.packing or "",
            item.specification or "",
        ],
    ),
}


def render_contract_html(payload: ContractDocumentInput) -> RenderedDocument:
    snapshot = _contract_snapshot(payload)
    content = _contract_html(snapshot).encode("utf-8")
    file_name = f"{payload.contract_no}-contract.html"
    return RenderedDocument(
        file_name=file_name,
        storage_path=f"generated/contracts/{payload.contract_id}/{file_name}",
        mime_type="text/html",
        content=content,
        file_size=len(content),
        file_hash=hashlib.sha256(content).hexdigest(),
        snapshot=snapshot,
    )


def render_supplier_attachment_docx(payload: AttachmentDocumentInput) -> RenderedDocument:
    template = _attachment_template(payload.template_category)
    snapshot = _attachment_snapshot(payload, template)
    document = Document()
    _apply_attachment_page_setup(document)
    _set_document_default_font(document, "Arial")
    document.add_heading("Supplier Contract Attachment", level=1)
    document.add_paragraph(f"Contract No.: {payload.contract_no}")
    document.add_paragraph(f"Supplier: {payload.supplier_name}")
    document.add_paragraph(f"Customer: {payload.customer_name}")
    document.add_paragraph(f"Template Category: {payload.template_category}")
    document.add_paragraph(f"Template Family: {template.family}")
    document.add_paragraph(template.purpose)
    if payload.signed_contract_required:
        document.add_paragraph("Generate only after customer contract signature is completed.")

    table = document.add_table(rows=1, cols=len(template.headers))
    table.style = "Table Grid"
    header_cells = table.rows[0].cells
    for index, header in enumerate(template.headers):
        header_cells[index].text = header

    for item in payload.items:
        cells = table.add_row().cells
        for index, value in enumerate(template.row_builder(item)):
            cells[index].text = value

    _apply_black_table_borders(document)
    _apply_document_font(document, "Arial")
    buffer = BytesIO()
    document.save(buffer)
    content = buffer.getvalue()
    file_name = f"{payload.contract_no}-supplier-attachment.docx"
    return RenderedDocument(
        file_name=file_name,
        storage_path=f"generated/attachments/{payload.contract_id}/{file_name}",
        mime_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        content=content,
        file_size=len(content),
        file_hash=hashlib.sha256(content).hexdigest(),
        snapshot=snapshot,
    )


def _render_attachment_product_block(
    document,
    payload,
    group,
    line,
    *,
    graphic_assets,
    project_root: Path | None,
    storage_root: Path | None = None,
    mark_png_renderer: Callable[[str], bytes] | None = None,
    image_processor: DocumentImageProcessor | None = None,
    image_profile: DocumentImageProfile | None = None,
) -> None:
    cols = 6
    table = document.add_table(rows=0, cols=cols)
    table.style = "Table Grid"

    order_no = (line.order_no or _business_order_no(payload)).strip()
    spec = (line.specification or "").strip()
    mark_image_paths = [line.mark_image_path] if line.mark_image_path and line.mark_image_path.strip() else []
    mark_text = (line.mark if line.mark_from_master else line.mark or group.mark_text or "").strip()
    has_mark = bool(mark_image_paths or mark_text)

    def _render_mark(cell) -> None:
        # 唛头缩略图：约为正文唛头(5cm)的四分之一面积（边长减半）。
        _add_mark_images_to_cell(
            cell,
            image_paths=mark_image_paths,
            title="主唛",
            mark_text=mark_text,
            project_root=project_root,
            storage_root=storage_root,
            mark_png_renderer=mark_png_renderer,
            width=Cm(2.4),
            image_processor=image_processor,
            image_profile=image_profile,
        )

    # 行1：订单号 / 规格 / 唛头缩略图，行内三对；为空的参数（连同表头）不出现。
    inline: list[tuple[str, str | None, Callable | None]] = []
    if order_no:
        inline.append(("订单号", order_no, None))
    if spec:
        inline.append(("规格", spec, None))
    if has_mark:
        inline.append(("唛头", None, _render_mark))
    if inline:
        cells = table.add_row().cells
        col = 0
        for index, (label, value, render_fn) in enumerate(inline):
            _set_cell_text(cells[col], label, bold=True)
            value_cell = cells[col + 1]
            if index == len(inline) - 1 and col + 1 < cols - 1:
                value_cell = value_cell.merge(cells[cols - 1])
            if render_fn is not None:
                render_fn(value_cell)
            else:
                _set_cell_text(value_cell, value or "")
            col += 2
        for cell in table.rows[-1].cells:
            _set_cell_vertical_alignment(cell, "center")
            _set_cell_horizontal_alignment(cell, WD_ALIGN_PARAGRAPH.CENTER)

    def _add_full_width_row(
        label: str,
        render_content: Callable,
        *,
        content_vertical_alignment: str = "top",
    ) -> None:
        row = table.add_row().cells
        _set_cell_text(row[0], label, bold=True, alignment=WD_ALIGN_PARAGRAPH.CENTER)
        _set_cell_vertical_alignment(row[0], "center")
        content_cell = row[1].merge(row[cols - 1])
        render_content(content_cell)
        _set_cell_vertical_alignment(content_cell, content_vertical_alignment)
        _set_table_row_auto_height(table.rows[-1])

    images = [path for path in (line.image_paths or []) if path and path.strip()]
    if images:
        _add_full_width_row(
            "图片",
            lambda cell: _add_images_or_text(
                cell,
                images,
                project_root=project_root,
                storage_root=storage_root,
                width=Cm(6.4),
                alignment=WD_ALIGN_PARAGRAPH.LEFT,
                image_processor=image_processor,
                image_profile=image_profile,
            ),
            content_vertical_alignment="center",
        )

    if line.color_detail and line.color_detail.strip():
        _add_full_width_row("颜色清单", lambda cell: _set_cell_multiline_text(cell, line.color_detail))

    if line.chinese_packing and line.chinese_packing.strip():
        _add_full_width_row("包装", lambda cell: _set_cell_multiline_text(cell, line.chinese_packing))

    visible_requirements = [requirement for requirement in line.requirements if requirement.text.strip()]
    if visible_requirements:
        def _render_requirements(cell) -> None:
            for requirement in visible_requirements:
                _add_cell_requirement(
                    cell,
                    requirement,
                    graphic_assets=graphic_assets,
                    project_root=project_root,
                    storage_root=storage_root,
                    image_processor=image_processor,
                    image_profile=image_profile,
                )

        _add_full_width_row("其他要求", _render_requirements)

    # 小计 | 数量 | 单位 | 外箱数（每个产品块各自一行，不再有跨块总计）。
    subtotal = table.add_row().cells
    _set_cell_text(subtotal[0], "小计", bold=True, alignment=WD_ALIGN_PARAGRAPH.CENTER)
    _set_cell_text(subtotal[1], str(line.quantity or "").strip(), bold=True)
    unit_cell = subtotal[2].merge(subtotal[3])
    _set_cell_text(unit_cell, _chinese_unit((line.unit or "").strip()), bold=True)
    outer_count = str(getattr(line, "outer_count", "") or "").strip()
    _set_cell_text(subtotal[4], outer_count, bold=True, alignment=WD_ALIGN_PARAGRAPH.RIGHT)
    _set_cell_text(subtotal[5], "外箱数" if outer_count else "", bold=True, alignment=WD_ALIGN_PARAGRAPH.LEFT)
    for cell in table.rows[-1].cells:
        _set_cell_vertical_alignment(cell, "center")

    _set_table_column_widths(table, [2.0, 3.4, 2.0, 3.4, 2.0, 2.6])
    _keep_block_together(table)


def render_real_contract_attachment_docx(
    payload: ContractAttachmentFromPurchaseOrderOutput,
    *,
    project_root: Path | None = None,
    storage_root: Path | None = None,
    mark_png_renderer: Callable[[str], bytes] | None = None,
    header_footer: AttachmentHeaderFooterConfig | None = None,
    image_processor: DocumentImageProcessor | None = None,
    image_profile: DocumentImageProfile | None = None,
) -> RenderedDocument:
    snapshot = payload.model_dump(mode="json")
    if (image_processor is None) != (image_profile is None):
        raise ValueError("image_processor and image_profile must be provided together")
    if image_profile is not None:
        snapshot["document_image_profile"] = image_profile.to_snapshot()
    document = Document()
    _apply_attachment_page_setup(document)
    _set_document_default_font(document, "Arial")
    _apply_attachment_header_footer(
        document,
        header_footer or AttachmentHeaderFooterConfig(header_text=payload.title),
    )
    graphic_assets = _contract_graphic_asset_reference_map(payload)

    _add_section_heading(document, "一、交货期及交货地点")
    delivery_table = document.add_table(rows=1, cols=4)
    delivery_table.style = "Table Grid"
    for column, header in enumerate(["产品", "工厂", "交货期", "交货地点"]):
        _set_cell_text(delivery_table.cell(0, column), header, bold=True)
    for group in payload.groups:
        row = delivery_table.add_row().cells
        _set_cell_text(row[0], group.product_name)
        _set_cell_text(row[1], group.factory)
        _set_cell_text(row[2], group.delivery_date)
        _set_cell_text(row[3], group.delivery_place)

    # 「二、货名和规格」：每条产品一块表格，块间空一行；空参数连表头一起隐藏；不再有底部总计。
    _add_section_heading(document, "二、货名和规格")
    first_block = True
    for group in payload.groups:
        for line in group.lines:
            if not first_block:
                document.add_paragraph()  # 产品块之间空一行
            first_block = False
            _render_attachment_product_block(
                document,
                payload,
                group,
                line,
                graphic_assets=graphic_assets,
                project_root=project_root,
                storage_root=storage_root,
                mark_png_renderer=mark_png_renderer,
                image_processor=image_processor,
                image_profile=image_profile,
            )

    _add_section_heading(document, "三、颜色/数量")
    for group in payload.groups:
        if group.show_color_quantity_note and group.color_quantity_note.strip():
            note = document.add_paragraph()
            _add_run(note, group.color_quantity_note)

    _add_section_heading(document, "四、包装")
    for group in payload.groups:
        if group.packing_text.strip():
            _add_template_text_to_document(
                document,
                group.packing_text,
                graphic_assets=graphic_assets,
                project_root=project_root,
                storage_root=storage_root,
                image_processor=image_processor,
                image_profile=image_profile,
            )
        _add_images_to_document(
            document,
            group.packing_image_paths,
            project_root=project_root,
            storage_root=storage_root,
            image_processor=image_processor,
            image_profile=image_profile,
        )

    _add_section_heading(document, "五、品质")
    for group in payload.groups:
        if group.quality_text.strip():
            _add_template_text_to_document(
                document,
                group.quality_text,
                graphic_assets=graphic_assets,
                project_root=project_root,
                storage_root=storage_root,
                image_processor=image_processor,
                image_profile=image_profile,
            )

    _add_section_heading(document, "六、唛头")
    for group in payload.groups:
        mark_table = document.add_table(rows=2, cols=2)
        mark_table.style = "Table Grid"
        _set_cell_text(mark_table.cell(0, 0), "主唛", bold=True)
        _set_cell_text(mark_table.cell(0, 1), "侧唛", bold=True)
        _add_mark_images_to_cell(
            mark_table.cell(1, 0),
            image_paths=group.mark_image_paths or ([group.mark_image_path] if group.mark_image_path else []),
            title="主唛",
            mark_text=group.mark_text,
            project_root=project_root,
            storage_root=storage_root,
            mark_png_renderer=mark_png_renderer,
            image_processor=image_processor,
            image_profile=image_profile,
        )
        _set_cell_vertical_alignment(mark_table.cell(1, 0), "center")
        _set_cell_horizontal_alignment(mark_table.cell(1, 0), WD_ALIGN_PARAGRAPH.CENTER)
        _add_side_mark_to_cell(
            mark_table.cell(1, 1),
            text=group.side_mark_text,
            image_path=group.side_mark_image_path,
            project_root=project_root,
            storage_root=storage_root,
            graphic_assets=graphic_assets,
            image_processor=image_processor,
            image_profile=image_profile,
        )
        # 唛头模块整块不跨页：放不下则整块移到下一页（自身超过一页则允许换页）。
        _keep_block_together(mark_table)

    other_requirements = [
        requirement
        for requirement in payload.document_other_requirements
        if requirement.text.strip()
    ]
    if other_requirements:
        _add_section_heading(document, "七、其他要求")
        for requirement in other_requirements:
            paragraph = document.add_paragraph()
            _apply_requirement_paragraph(paragraph, requirement)
            _add_template_text_to_paragraph(
                paragraph,
                requirement.text,
                bold=requirement.bold,
                size=requirement.font_size,
                graphic_assets=graphic_assets,
                project_root=project_root,
                storage_root=storage_root,
                image_processor=image_processor,
                image_profile=image_profile,
            )

    _apply_black_table_borders(document)
    _apply_document_font(document, "Arial")
    buffer = BytesIO()
    document.save(buffer)
    content = buffer.getvalue()
    file_name = f"{payload.document_number} 合同附页.docx"
    return RenderedDocument(
        file_name=file_name,
        storage_path=f"generated/contract-attachments/{payload.purchase_order_id}/{file_name}",
        mime_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        content=content,
        file_size=len(content),
        file_hash=hashlib.sha256(content).hexdigest(),
        snapshot=snapshot,
    )


def render_invoice_workbook_xlsx(payload: InvoiceWorkbookInput) -> RenderedDocument:
    snapshot = _invoice_workbook_snapshot(payload)
    workbook = Workbook()
    workbook.calculation.fullCalcOnLoad = True
    workbook.calculation.forceFullCalc = True
    inv = workbook.active
    inv.title = "COMMERCIAL INVOICE"
    pl = workbook.create_sheet("PACKING LIST")
    snapshot_sheet = workbook.create_sheet("SNAPSHOT")
    _populate_invoice_sheet(inv, payload, snapshot)
    _populate_packing_list_sheet(pl, payload, snapshot)
    _populate_invoice_snapshot_sheet(snapshot_sheet, snapshot)
    _apply_workbook_font(workbook)

    buffer = BytesIO()
    workbook.save(buffer)
    content = buffer.getvalue()
    file_name = f"{_invoice_workbook_file_stem(payload)} COMMERCIAL INVOICE.xlsx"
    return RenderedDocument(
        file_name=file_name,
        storage_path=f"generated/invoices/{payload.invoice_set_id}/{file_name}",
        mime_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        content=content,
        file_size=len(content),
        file_hash=hashlib.sha256(content).hexdigest(),
        snapshot=snapshot,
    )


def render_total_packing_list_workbook_xlsx(payload: TotalPackingListWorkbookInput) -> RenderedDocument:
    snapshot = _total_packing_list_snapshot(payload)
    workbook = Workbook()
    workbook.calculation.fullCalcOnLoad = True
    workbook.calculation.forceFullCalc = True
    sheet = workbook.active
    sheet.title = "PACKING LIST"
    snapshot_sheet = workbook.create_sheet("SNAPSHOT")
    _populate_total_packing_list_sheet(sheet, payload, snapshot)
    _populate_total_packing_list_snapshot_sheet(snapshot_sheet, snapshot)
    _apply_workbook_font(workbook)

    buffer = BytesIO()
    workbook.save(buffer)
    content = buffer.getvalue()
    file_name = f"{_safe_file_stem(payload.invoice_number)} PACKING LIST.xlsx"
    return RenderedDocument(
        file_name=file_name,
        storage_path=f"generated/packing-lists/{payload.shipment_id}/{file_name}",
        mime_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        content=content,
        file_size=len(content),
        file_hash=hashlib.sha256(content).hexdigest(),
        snapshot=snapshot,
    )


def _contract_snapshot(payload: ContractDocumentInput) -> dict[str, Any]:
    lines = []
    total = Decimal("0")
    for item in payload.items:
        amount = (item.quantity * item.unit_price).quantize(Decimal("0.01"))
        total += amount
        lines.append(
            {
                "item_no": item.item_no,
                "product_id": item.product_id,
                "product_name": item.product_name,
                "specification": item.specification,
                "quantity": _format_decimal(item.quantity),
                "unit": item.unit,
                "unit_price": _format_decimal(item.unit_price),
                "amount": _format_money(amount),
                "packing": item.packing,
                "visible_remark": item.visible_remark,
            }
        )
    return {
        "contract_id": payload.contract_id,
        "contract_no": payload.contract_no,
        "customer_name": payload.customer_name,
        "issue_date": payload.issue_date,
        "delivery_date": payload.delivery_date,
        "payment_terms": payload.payment_terms,
        "trade_terms": payload.trade_terms,
        "port": payload.port,
        "currency": payload.currency,
        "items": lines,
        "total_amount": _format_money(total.quantize(Decimal("0.01"))),
        "remarks": payload.remarks,
    }


def _attachment_snapshot(payload: AttachmentDocumentInput, template: AttachmentTemplateSpec) -> dict[str, Any]:
    return {
        "contract_id": payload.contract_id,
        "contract_no": payload.contract_no,
        "supplier_name": payload.supplier_name,
        "customer_name": payload.customer_name,
        "template_category": payload.template_category,
        "template_family": template.family,
        "template_headers": list(template.headers),
        "generated_by_account_id": payload.generated_by_account_id,
        "signed_contract_required": payload.signed_contract_required,
        "item_count": len(payload.items),
        "items": [
            {
                "item_no": item.item_no,
                "product_id": item.product_id,
                "product_name": item.product_name,
                "specification": item.specification,
                "quantity": _format_decimal(item.quantity),
                "unit": item.unit,
                "packing": item.packing,
            }
            for item in payload.items
        ],
    }


def _attachment_template(category: str) -> AttachmentTemplateSpec:
    return ATTACHMENT_TEMPLATES[category]


def _apply_attachment_page_setup(document) -> None:
    section = document.sections[0]
    section.page_width = Cm(21.0)
    section.page_height = Cm(29.7)
    section.top_margin = Cm(1.5)
    section.bottom_margin = Cm(1.5)
    section.left_margin = Cm(1.5)
    section.right_margin = Cm(1.5)


def _apply_attachment_header_footer(document, config: AttachmentHeaderFooterConfig) -> None:
    section = document.sections[0]

    header = section.header.paragraphs[0]
    _clear_paragraph(header)
    header.alignment = WD_ALIGN_PARAGRAPH.CENTER
    header_run = header.add_run(config.header_text)
    _set_chinese_font(
        header_run,
        config.header_font,
        config.header_size_pt,
        config.header_bold,
    )

    footer_story = section.footer
    _clear_paragraph(footer_story.paragraphs[0])
    footer_table = footer_story.add_table(
        rows=1,
        cols=2,
        width=section.page_width - section.left_margin - section.right_margin,
    )
    footer_table.autofit = False
    _set_table_no_borders(footer_table)
    left_cell, right_cell = footer_table.rows[0].cells
    left_cell.width = Cm(3.0)
    right_cell.width = section.page_width - section.left_margin - section.right_margin - Cm(3.0)
    left_footer = left_cell.paragraphs[0]
    left_footer.alignment = WD_ALIGN_PARAGRAPH.LEFT
    if config.footer_show_page_number:
        _append_page_number_field(
            left_footer,
            font_name=config.footer_font,
            size_pt=config.footer_size_pt,
        )
    right_footer = right_cell.paragraphs[0]
    right_footer.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    footer_run = right_footer.add_run(config.footer_text)
    _set_chinese_font(
        footer_run,
        config.footer_font,
        config.footer_size_pt,
        config.footer_bold,
    )


def _clear_paragraph(paragraph) -> None:
    paragraph._p.clear_content()


def _set_chinese_font(run, name: str, size_pt: float, bold: bool) -> None:
    run.font.name = name
    run.font.size = Pt(size_pt)
    run.font.bold = bold
    run._element.get_or_add_rPr().rFonts.set(qn("w:eastAsia"), name)


def _append_page_number_field(paragraph, *, font_name: str, size_pt: float) -> None:
    run = paragraph.add_run()
    _set_chinese_font(run, font_name, size_pt, False)
    for tag, attrs, text in (
        ("w:fldChar", {"w:fldCharType": "begin"}, None),
        ("w:instrText", {"xml:space": "preserve"}, "PAGE"),
        ("w:fldChar", {"w:fldCharType": "end"}, None),
    ):
        element = OxmlElement(tag)
        for key, value in attrs.items():
            element.set(qn(key), value)
        if text:
            element.text = text
        run._element.append(element)


def _set_table_no_borders(table) -> None:
    table_properties = table._tbl.tblPr
    borders = table_properties.first_child_found_in("w:tblBorders")
    if borders is None:
        borders = OxmlElement("w:tblBorders")
        table_properties.append(borders)
    for edge in ("top", "left", "bottom", "right", "insideH", "insideV"):
        element = borders.find(qn(f"w:{edge}"))
        if element is None:
            element = OxmlElement(f"w:{edge}")
            borders.append(element)
        element.set(qn("w:val"), "nil")
        element.set(qn("w:sz"), "0")
        element.set(qn("w:space"), "0")


def _set_document_default_font(document, font_name: str) -> None:
    style = document.styles["Normal"]
    style.font.name = font_name
    style.font.size = Pt(10)
    # Latin glyphs use font_name (Arial); CJK glyphs must use a Chinese font,
    # otherwise Word renders Chinese as tofu boxes (the PDF is fine because
    # LibreOffice substitutes a CJK font on the server).
    style.element.get_or_add_rPr().get_or_add_rFonts().set(qn("w:eastAsia"), DOCX_EAST_ASIA_FONT)


def _set_run_latin_and_cjk_font(run, font_name: str) -> None:
    run.font.name = font_name
    run._element.get_or_add_rPr().rFonts.set(qn("w:eastAsia"), DOCX_EAST_ASIA_FONT)


def _apply_document_font(document, font_name: str) -> None:
    for paragraph in document.paragraphs:
        for run in paragraph.runs:
            _set_run_latin_and_cjk_font(run, font_name)
    for table in document.tables:
        for row in table.rows:
            for cell in row.cells:
                for paragraph in cell.paragraphs:
                    for run in paragraph.runs:
                        _set_run_latin_and_cjk_font(run, font_name)


def _apply_black_table_borders(document) -> None:
    for table in document.tables:
        _set_table_black_borders(table)


def _set_table_black_borders(table) -> None:
    table_properties = table._tbl.tblPr
    borders = table_properties.first_child_found_in("w:tblBorders")
    if borders is None:
        borders = OxmlElement("w:tblBorders")
        table_properties.append(borders)
    for edge in ("top", "left", "bottom", "right", "insideH", "insideV"):
        element = borders.find(qn(f"w:{edge}"))
        if element is None:
            element = OxmlElement(f"w:{edge}")
            borders.append(element)
        element.set(qn("w:val"), "single")
        element.set(qn("w:sz"), "4")
        element.set(qn("w:space"), "0")
        element.set(qn("w:color"), "000000")


def _add_section_heading(document, text: str) -> None:
    paragraph = document.add_paragraph()
    _add_run(paragraph, text, bold=True, size=12)


def _set_cell_text(cell, text: str, *, bold: bool = False, alignment=None) -> None:
    cell.text = ""
    paragraph = cell.paragraphs[0]
    if alignment is not None:
        paragraph.alignment = alignment
    _add_run(paragraph, text, bold=bold)


def _set_table_column_widths(table, widths_cm: list[float]) -> None:
    # Word ignores column widths unless autofit is off and every cell in the
    # column carries the width, so set it row-by-row.
    table.autofit = False
    table.allow_autofit = False
    for row in table.rows:
        cells = row.cells
        for index, width in enumerate(widths_cm):
            if index < len(cells):
                cells[index].width = Cm(width)


def _set_table_row_auto_height(row) -> None:
    tr_properties = row._tr.get_or_add_trPr()
    height = tr_properties.first_child_found_in("w:trHeight")
    if height is None:
        height = OxmlElement("w:trHeight")
        tr_properties.append(height)
    height.set(qn("w:hRule"), "auto")


def _set_cell_vertical_alignment(cell, value: str = "top") -> None:
    properties = cell._tc.get_or_add_tcPr()
    element = properties.first_child_found_in("w:vAlign")
    if element is None:
        element = OxmlElement("w:vAlign")
        properties.append(element)
    element.set(qn("w:val"), value)


def _set_cell_horizontal_alignment(cell, alignment) -> None:
    for paragraph in cell.paragraphs:
        paragraph.alignment = alignment


def _add_run(paragraph, text: str, *, bold: bool = False, size: int = 10):
    run = paragraph.add_run(text)
    run.bold = bold
    run.font.name = "Arial"
    run.font.size = Pt(size)
    return run


def _add_cell_paragraph(cell, text: str, *, bold: bool = False) -> None:
    if not text.strip():
        return
    paragraph = cell.add_paragraph()
    _add_run(paragraph, text.strip(), bold=bold)


def _add_cell_requirement(
    cell,
    requirement: ContractAttachmentRequirementRow,
    *,
    graphic_assets: dict[str, dict[str, Any]] | None = None,
    project_root: Path | None = None,
    storage_root: Path | None = None,
    image_processor: DocumentImageProcessor | None = None,
    image_profile: DocumentImageProfile | None = None,
) -> None:
    paragraph = cell.add_paragraph()
    _apply_requirement_paragraph(paragraph, requirement)
    _add_template_text_to_paragraph(
        paragraph,
        requirement.text,
        bold=requirement.bold,
        size=requirement.font_size,
        graphic_assets=graphic_assets or {},
        project_root=project_root,
        storage_root=storage_root,
        image_processor=image_processor,
        image_profile=image_profile,
    )


def _apply_requirement_paragraph(paragraph, requirement: ContractAttachmentRequirementRow) -> None:
    alignments = {
        "center": WD_ALIGN_PARAGRAPH.CENTER,
        "right": WD_ALIGN_PARAGRAPH.RIGHT,
        "left": WD_ALIGN_PARAGRAPH.LEFT,
    }
    paragraph.alignment = alignments.get(requirement.alignment, WD_ALIGN_PARAGRAPH.LEFT)


def _contract_graphic_asset_reference_map(payload: ContractAttachmentFromPurchaseOrderOutput) -> dict[str, dict[str, Any]]:
    snapshot = payload.snapshot if isinstance(payload.snapshot, dict) else {}
    raw = snapshot.get("contract_graphic_asset_references")
    if not isinstance(raw, dict):
        return {}
    return {
        str(reference): dict(value)
        for reference, value in raw.items()
        if isinstance(value, dict)
    }


def _unique_texts(values) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for value in values:
        text = str(value or "").strip()
        key = text.casefold()
        if not text or key in seen:
            continue
        seen.add(key)
        result.append(text)
    return result


def _add_template_text_to_document(
    document,
    text: str,
    *,
    graphic_assets: dict[str, dict[str, Any]],
    project_root: Path | None,
    storage_root: Path | None,
    image_processor: DocumentImageProcessor | None,
    image_profile: DocumentImageProfile | None,
) -> None:
    for line in text.splitlines() or [text]:
        if not line.strip():
            continue
        if _line_is_asset_reference_only(line):
            for reference in _line_asset_references(line):
                image_path = _graphic_asset_image_path(
                    reference,
                    graphic_assets=graphic_assets,
                    project_root=project_root,
                    storage_root=storage_root,
                )
                if image_path is not None:
                    _add_business_picture(
                        document,
                        image_path,
                        width=Cm(5),
                        image_processor=image_processor,
                        image_profile=image_profile,
                    )
            continue
        paragraph = document.add_paragraph()
        _add_template_text_to_paragraph(
            paragraph,
            line,
            graphic_assets=graphic_assets,
            project_root=project_root,
            storage_root=storage_root,
            image_processor=image_processor,
            image_profile=image_profile,
        )


def _add_template_text_to_paragraph(
    paragraph,
    text: str,
    *,
    bold: bool = False,
    size: int = 10,
    graphic_assets: dict[str, dict[str, Any]],
    project_root: Path | None,
    storage_root: Path | None,
    image_processor: DocumentImageProcessor | None,
    image_profile: DocumentImageProfile | None,
) -> None:
    cursor = 0
    matched = False
    for match in SLASH_REFERENCE_PATTERN.finditer(text):
        matched = True
        if match.start() > cursor:
            _add_run(paragraph, text[cursor:match.start()], bold=bold, size=size)
        image_path = _graphic_asset_image_path(
            match.group(1),
            graphic_assets=graphic_assets,
            project_root=project_root,
            storage_root=storage_root,
        )
        if image_path is not None:
            run = paragraph.add_run()
            _add_business_picture(
                run,
                image_path,
                width=Cm(2.6),
                image_processor=image_processor,
                image_profile=image_profile,
            )
        cursor = match.end()
    if not matched:
        _add_run(paragraph, text, bold=bold, size=size)
        return
    if cursor < len(text):
        _add_run(paragraph, text[cursor:], bold=bold, size=size)


def _line_is_asset_reference_only(line: str) -> bool:
    if not _line_asset_references(line):
        return False
    remainder = SLASH_REFERENCE_PATTERN.sub("", line)
    return not remainder.strip(" \t,，;；、")


def _line_asset_references(line: str) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for match in SLASH_REFERENCE_PATTERN.finditer(line):
        reference = match.group(1).strip()
        if reference and reference not in seen:
            seen.add(reference)
            result.append(reference)
    return result


def _graphic_asset_image_path(
    reference: str,
    *,
    graphic_assets: dict[str, dict[str, Any]],
    project_root: Path | None,
    storage_root: Path | None,
) -> Path | None:
    asset = graphic_assets.get(reference)
    if not asset:
        return None
    storage_path = str(asset.get("preview_storage_path") or "")
    return _resolve_image_path(storage_path, project_root, storage_root=storage_root)


def _safe_add_picture(target, image_path, *, width) -> bool:
    """嵌入系统资产或历史原图；损坏时保留旧的跳过/回退行为（返回是否成功）。

    target 可为 document 或 run，二者都有 add_picture。
    """
    try:
        target.add_picture(str(image_path), width=width)
        return True
    except Exception as exc:  # noqa: BLE001 - 系统唛头仍可回退到文字生成
        _LOGGER.warning("无法嵌入合同附页直通图片 %s，将跳过或使用回退内容: %s", image_path, exc)
        return False


def _add_business_picture(
    target,
    image_path: Path,
    *,
    width,
    image_processor: DocumentImageProcessor | None,
    image_profile: DocumentImageProfile | None,
) -> bool:
    if image_processor is None or image_profile is None:
        return _safe_add_picture(target, image_path, width=width)
    prepared = image_processor.prepare(
        image_path,
        image_profile,
        max_width_inches=float(width.inches),
        max_height_inches=ATTACHMENT_BUSINESS_IMAGE_MAX_HEIGHT_INCHES,
        trim_white=False,
        flatten_white=True,
    )
    try:
        target.add_picture(BytesIO(prepared.content), width=width)
    except Exception as exc:  # noqa: BLE001 - 给操作员保留原图路径以便修复数据
        raise DocumentImageProcessingError(f"文档图片嵌入失败：{image_path}（{exc}）") from exc
    return True


def _is_system_mark_image_path(path: str) -> bool:
    normalized = str(path or "").replace("\\", "/")
    return "generated/marks/" in normalized


def _add_mark_or_business_picture(
    target,
    image_path: Path,
    *,
    storage_path: str,
    width,
    image_processor: DocumentImageProcessor | None,
    image_profile: DocumentImageProfile | None,
) -> bool:
    if _is_system_mark_image_path(storage_path):
        return _safe_add_picture(target, image_path, width=width)
    return _add_business_picture(
        target,
        image_path,
        width=width,
        image_processor=image_processor,
        image_profile=image_profile,
    )


def _add_images_or_text(
    cell,
    image_paths: list[str],
    *,
    project_root: Path | None,
    storage_root: Path | None = None,
    width=Cm(3.2),
    alignment=WD_ALIGN_PARAGRAPH.LEFT,
    image_processor: DocumentImageProcessor | None = None,
    image_profile: DocumentImageProfile | None = None,
) -> None:
    visible_paths = [path for path in image_paths if path.strip()]
    if not visible_paths:
        return
    for path in visible_paths:
        image_path = _resolve_image_path(path, project_root, storage_root=storage_root)
        if image_path is not None:
            paragraph = cell.add_paragraph()
            paragraph.alignment = alignment
            run = paragraph.add_run()
            _add_business_picture(
                run,
                image_path,
                width=width,
                image_processor=image_processor,
                image_profile=image_profile,
            )


def _add_images_to_document(
    document,
    image_paths: list[str],
    *,
    project_root: Path | None,
    storage_root: Path | None = None,
    image_processor: DocumentImageProcessor | None = None,
    image_profile: DocumentImageProfile | None = None,
) -> None:
    for path in [path for path in image_paths if path.strip()]:
        image_path = _resolve_image_path(path, project_root, storage_root=storage_root)
        if image_path is not None:
            _add_business_picture(
                document,
                image_path,
                width=Cm(5),
                image_processor=image_processor,
                image_profile=image_profile,
            )


def _set_cell_multiline_text(cell, text: str, *, bold: bool = False) -> None:
    """把含换行的文本按行写入单元格（首行复用单元格自带空段，其余每行一段）。"""
    cell.text = ""
    lines = str(text or "").splitlines() or [""]
    for index, line_text in enumerate(lines):
        paragraph = cell.paragraphs[0] if index == 0 else cell.add_paragraph()
        _add_run(paragraph, line_text, bold=bold)


def _set_row_cant_split(row) -> None:
    tr_properties = row._tr.get_or_add_trPr()
    if tr_properties.first_child_found_in("w:cantSplit") is None:
        tr_properties.append(OxmlElement("w:cantSplit"))


def _set_paragraph_keep_next(paragraph) -> None:
    p_properties = paragraph._p.get_or_add_pPr()
    if p_properties.first_child_found_in("w:keepNext") is None:
        p_properties.append(OxmlElement("w:keepNext"))
    if p_properties.first_child_found_in("w:keepLines") is None:
        p_properties.append(OxmlElement("w:keepLines"))


def _keep_block_together(table) -> None:
    """尽力让整张表（一个产品块 / 唛头模块）不跨页：每行禁止内部断行，并把每行与下一行绑在一起；
    最后一行不绑，留出与后续块之间的自然分页点。若整块本身超过一页，则允许其换页（符合需求）。"""
    rows = table.rows
    last_index = len(rows) - 1
    for index, row in enumerate(rows):
        _set_row_cant_split(row)
        if index < last_index:
            for cell in row.cells:
                for paragraph in cell.paragraphs:
                    _set_paragraph_keep_next(paragraph)


def _add_mark_image_to_cell(
    cell,
    *,
    image_path: str,
    title: str,
    mark_text: str,
    project_root: Path | None,
    storage_root: Path | None = None,
    mark_png_renderer: Callable[[str], bytes] | None = None,
    width=Cm(5),
    image_processor: DocumentImageProcessor | None = None,
    image_profile: DocumentImageProfile | None = None,
) -> None:
    paragraph = cell.add_paragraph()
    run = paragraph.add_run()
    resolved = _resolve_image_path(image_path, project_root, storage_root=storage_root)
    if resolved is not None and _add_mark_or_business_picture(
        run,
        resolved,
        storage_path=image_path,
        width=width,
        image_processor=image_processor,
        image_profile=image_profile,
    ):
        return
    # No stored image: render the proper MU mark template for the current text
    # (empty text -> template with a blank content area), matching the on-screen
    # mark. Only drop to the simple placeholder if the MU renderer is unavailable.
    if mark_png_renderer is not None:
        try:
            data = mark_png_renderer(mark_text)
        except Exception:
            data = None
        if data:
            run.add_picture(BytesIO(data), width=width)
            return
    run.add_picture(_default_mark_image(title=title, mark_text=mark_text), width=width)


def _add_mark_images_to_cell(
    cell,
    *,
    image_paths: list[str],
    title: str,
    mark_text: str,
    project_root: Path | None,
    storage_root: Path | None = None,
    mark_png_renderer: Callable[[str], bytes] | None = None,
    width=Cm(5),
    image_processor: DocumentImageProcessor | None = None,
    image_profile: DocumentImageProfile | None = None,
) -> None:
    visible_paths = [path for path in image_paths if path.strip()]
    if not visible_paths:
        _add_mark_image_to_cell(
            cell,
            image_path="",
            title=title,
            mark_text=mark_text,
            project_root=project_root,
            storage_root=storage_root,
            mark_png_renderer=mark_png_renderer,
            width=width,
            image_processor=image_processor,
            image_profile=image_profile,
        )
        return
    rendered_any = False
    for path in visible_paths:
        resolved = _resolve_image_path(path, project_root, storage_root=storage_root)
        if resolved is None:
            continue
        paragraph = cell.add_paragraph()
        run = paragraph.add_run()
        if _add_mark_or_business_picture(
            run,
            resolved,
            storage_path=path,
            width=width,
            image_processor=image_processor,
            image_profile=image_profile,
        ):
            rendered_any = True
    if not rendered_any:
        _add_mark_image_to_cell(
            cell,
            image_path="",
            title=title,
            mark_text=mark_text,
            project_root=project_root,
            storage_root=storage_root,
            mark_png_renderer=mark_png_renderer,
            width=width,
            image_processor=image_processor,
            image_profile=image_profile,
        )


def _add_side_mark_to_cell(
    cell,
    *,
    text: str,
    image_path: str,
    project_root: Path | None,
    storage_root: Path | None = None,
    graphic_assets: dict[str, dict[str, Any]] | None = None,
    image_processor: DocumentImageProcessor | None = None,
    image_profile: DocumentImageProfile | None = None,
) -> None:
    if text.strip():
        _add_template_text_to_document_cell(
            cell,
            text.strip(),
            bold=True,
            graphic_assets=graphic_assets or {},
            project_root=project_root,
            storage_root=storage_root,
            image_processor=image_processor,
            image_profile=image_profile,
        )
        return
    resolved = _resolve_image_path(image_path, project_root, storage_root=storage_root)
    if resolved is not None:
        paragraph = cell.add_paragraph()
        run = paragraph.add_run()
        _add_mark_or_business_picture(
            run,
            resolved,
            storage_path=image_path,
            width=Cm(5),
            image_processor=image_processor,
            image_profile=image_profile,
        )


def _add_template_text_to_document_cell(
    cell,
    text: str,
    *,
    bold: bool = False,
    size: int = 10,
    graphic_assets: dict[str, dict[str, Any]],
    project_root: Path | None,
    storage_root: Path | None = None,
    image_processor: DocumentImageProcessor | None = None,
    image_profile: DocumentImageProfile | None = None,
) -> None:
    for line in text.splitlines() or [text]:
        if not line.strip():
            continue
        if _line_is_asset_reference_only(line):
            for reference in _line_asset_references(line):
                image_path = _graphic_asset_image_path(
                    reference,
                    graphic_assets=graphic_assets,
                    project_root=project_root,
                    storage_root=storage_root,
                )
                if image_path is not None:
                    paragraph = cell.add_paragraph()
                    run = paragraph.add_run()
                    _add_business_picture(
                        run,
                        image_path,
                        width=Cm(5),
                        image_processor=image_processor,
                        image_profile=image_profile,
                    )
            continue
        paragraph = cell.add_paragraph()
        _add_template_text_to_paragraph(
            paragraph,
            line,
            bold=bold,
            size=size,
            graphic_assets=graphic_assets,
            project_root=project_root,
            storage_root=storage_root,
            image_processor=image_processor,
            image_profile=image_profile,
        )


def _default_mark_image(*, title: str, mark_text: str) -> BytesIO:
    image = Image.new("RGB", (520, 300), "white")
    draw = ImageDraw.Draw(image)
    title_font = _load_mark_font(30)
    mark_font = _load_mark_font(54)
    draw.rectangle((8, 8, 512, 292), outline="black", width=3)
    draw.line((8, 70, 512, 70), fill="black", width=2)
    _draw_centered_text(draw, title, box=(8, 18, 512, 62), font=title_font)
    _draw_centered_text(draw, mark_text or title, box=(8, 88, 512, 270), font=mark_font)
    buffer = BytesIO()
    image.save(buffer, format="PNG")
    buffer.seek(0)
    return buffer


def _load_mark_font(size: int):
    for font_path in (
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
        "/System/Library/Fonts/PingFang.ttc",
        "/System/Library/Fonts/STHeiti Light.ttc",
        "/Library/Fonts/Arial Unicode.ttf",
    ):
        if Path(font_path).exists():
            return ImageFont.truetype(font_path, size=size)
    return ImageFont.load_default()


def _draw_centered_text(
    draw: ImageDraw.ImageDraw,
    text: str,
    *,
    box: tuple[int, int, int, int],
    font,
) -> None:
    try:
        bbox = draw.textbbox((0, 0), text, font=font)
        width = bbox[2] - bbox[0]
        height = bbox[3] - bbox[1]
        x = box[0] + ((box[2] - box[0] - width) / 2)
        y = box[1] + ((box[3] - box[1] - height) / 2)
        draw.text((x, y), text, fill="black", font=font)
    except Exception:
        draw.text((box[0] + 12, box[1] + 12), "MARK", fill="black", font=font)


def _resolve_image_path(path: str, project_root: Path | None, *, storage_root: Path | None = None) -> Path | None:
    candidate = Path(path)
    candidates = [candidate]
    if storage_root is not None and not candidate.is_absolute():
        candidates.append(storage_root / candidate)
    if project_root is not None and not candidate.is_absolute():
        candidates.append(project_root / candidate)
        candidates.append(project_root / "storage" / candidate)
        if candidate.parts and candidate.parts[0] == "PRODUCTS":
            candidates.append(project_root / "PRODUCTS" / Path(*candidate.parts[1:]))
    for current in candidates:
        if current.exists() and current.suffix.lower() in {".png", ".jpg", ".jpeg", ".webp"}:
            return current
    return None


def _sum_quantity_text(groups) -> str:
    parts = [_quantity_with_chinese_unit(group.total_quantity, group.unit) for group in groups if group.total_quantity]
    return " / ".join(parts)


def _business_order_no(payload: ContractAttachmentFromPurchaseOrderOutput) -> str:
    snapshot = payload.snapshot if isinstance(payload.snapshot, dict) else {}
    order_no = snapshot.get("order_no") or snapshot.get("orderNo")
    return str(order_no or payload.purchase_order_no).strip()


def _line_contract_quantity_text(line) -> str:
    return _quantity_with_chinese_unit(line.quantity, line.unit)


def _line_outer_count_text(line) -> str:
    count = str(getattr(line, "outer_count", "") or "").strip()
    return f"{count}箱" if count else ""


def _line_quantity_package_summary(line) -> str:
    parts = [
        part
        for part in [_line_contract_quantity_text(line), _line_outer_count_text(line)]
        if str(part or "").strip()
    ]
    return " / ".join(parts)


def _join_unique_slash(values) -> str:
    result: list[str] = []
    seen: set[str] = set()
    for value in values:
        text = str(value or "").strip()
        if not text or text in seen:
            continue
        seen.add(text)
        result.append(text)
    return "/".join(result)


def _group_outer_count_text(group) -> str:
    total = 0.0
    found = False
    for line in getattr(group, "lines", []) or []:
        raw = str(getattr(line, "outer_count", "") or "").strip()
        if not raw:
            continue
        try:
            total += float(raw)
            found = True
        except (TypeError, ValueError):
            continue
    if not found:
        return ""
    rounded = int(total) if float(total).is_integer() else round(total, 2)
    return f"{rounded}箱"


def _quantity_with_chinese_unit(quantity: object, unit: object) -> str:
    unit_text = _chinese_unit(str(unit or "").strip())
    return f"{str(quantity or '').strip()}{unit_text}".strip()


def _chinese_unit(unit: str) -> str:
    mapping = {
        "PC": "个",
        "PCS": "个",
        "PIECE": "个",
        "PIECES": "个",
        "SET": "套",
        "SETS": "套",
        "BOX": "盒",
        "BOXES": "盒",
        "ROLL": "卷",
        "ROLLS": "卷",
        "CTN": "箱",
        "CTNS": "箱",
        "CARTON": "箱",
        "CARTONS": "箱",
        "BAG": "袋",
        "BAGS": "袋",
        "BALE": "包",
        "BALES": "包",
        "SACK": "袋",
        "SACKS": "袋",
        "CARD": "卡",
        "CARDS": "卡",
        "YD": "码",
        "YDS": "码",
        "M": "米",
        "KG": "千克",
        "KGS": "千克",
    }
    return mapping.get(unit.upper(), unit)


def _invoice_workbook_snapshot(payload: InvoiceWorkbookInput) -> dict[str, Any]:
    invoice_total = sum((line.amount for line in payload.lines), Decimal("0"))
    paid_amount = _non_negative_decimal(payload.paid_amount)
    freight_charge = _non_negative_decimal(payload.freight_charge)
    grand_total = (invoice_total - paid_amount + freight_charge).quantize(Decimal("0.01"))
    package_total = sum((line.packages for line in payload.lines), Decimal("0"))
    gross_total = sum((line.gross_weight for line in payload.lines), Decimal("0"))
    net_total = sum((line.net_weight for line in payload.lines), Decimal("0"))
    cbm_total = sum((line.cbm for line in payload.lines), Decimal("0"))
    amount_words = _money_words(payload.currency, grand_total)
    return {
        "invoice_set_id": payload.invoice_set_id,
        "invoice_number": payload.invoice_number,
        "customer_name": payload.customer_name,
        "invoice_date": payload.invoice_date,
        "currency": payload.currency,
        "trade_terms": payload.trade_terms,
        "port": payload.port,
        "order_numbers": payload.order_numbers,
        "container_no": payload.container_no,
        "consignee": payload.consignee,
        "shipping_mark": payload.shipping_mark or _shipping_mark_from_order_numbers(payload.order_numbers),
        "packing_detail_file_name": payload.packing_detail_file_name,
        "invoice_total": _format_money(invoice_total),
        "paid_amount": _format_money(paid_amount),
        "paid_currency": payload.paid_currency or payload.currency,
        "freight_charge": _format_money(freight_charge),
        "grand_total": _format_money(grand_total),
        "amount_words": amount_words,
        "package_total": _format_decimal(package_total),
        "gross_weight_total": _format_decimal(gross_total),
        "net_weight_total": _format_decimal(net_total),
        "cbm_total": _format_six(cbm_total),
        "freight_allocations": [
            {
                "order": allocation.order,
                "freight_charge": _format_money(allocation.freight_charge),
                "volume": _format_decimal(allocation.volume),
                "packages": _format_decimal(allocation.packages),
            }
            for allocation in payload.freight_allocations
        ],
        "lines": [
            {
                "item_no": line.item_no,
                "product_name": line.product_name,
                "packing": line.packing,
                "quantity": _format_decimal(line.quantity),
                "unit": line.unit,
                "unit_price": _format_decimal(line.unit_price),
                "amount": _format_money(line.amount),
                "packages": _format_decimal(line.packages),
                "gross_weight": _format_decimal(line.gross_weight),
                "net_weight": _format_decimal(line.net_weight),
                "cbm": _format_six(line.cbm),
            }
            for line in payload.lines
        ],
    }


def _total_packing_list_snapshot(payload: TotalPackingListWorkbookInput) -> dict[str, Any]:
    sorted_customers = _sorted_total_packing_list_customers(payload)
    package_total = sum((customer.package_total for customer in sorted_customers), Decimal("0"))
    gross_total = sum((customer.gross_weight_total for customer in sorted_customers), Decimal("0"))
    net_total = sum((customer.net_weight_total for customer in sorted_customers), Decimal("0"))
    cbm_total = sum((customer.cbm_total for customer in sorted_customers), Decimal("0"))
    return {
        "shipment_id": payload.shipment_id,
        "invoice_number": payload.invoice_number,
        "invoice_date": payload.invoice_date,
        "currency": payload.currency,
        "container_no": payload.container_no,
        "consignee": payload.consignee,
        "customer_count": len(sorted_customers),
        "package_total": _format_decimal(package_total),
        "gross_weight_total": _format_decimal(gross_total),
        "net_weight_total": _format_decimal(net_total),
        "cbm_total": _format_six(cbm_total),
        "customers": [
            {
                "customer_id": customer.customer_id,
                "customer_name": customer.customer_name,
                "order_numbers": customer.order_numbers,
                "package_total": _format_decimal(customer.package_total),
                "gross_weight_total": _format_decimal(customer.gross_weight_total),
                "net_weight_total": _format_decimal(customer.net_weight_total),
                "cbm_total": _format_six(customer.cbm_total),
                "lines": [
                    {
                        "order_no": line.order_no,
                        "item_no": line.item_no,
                        "product_name": line.product_name,
                        "packing": line.packing,
                        "quantity": _format_decimal(line.quantity),
                        "unit": line.unit,
                        "packages": _format_decimal(line.packages),
                        "gross_weight": _format_decimal(line.gross_weight),
                        "net_weight": _format_decimal(line.net_weight),
                        "cbm": _format_six(line.cbm),
                    }
                    for line in customer.lines
                ],
            }
            for customer in sorted_customers
        ],
    }


def _populate_invoice_sheet(
    sheet: Worksheet,
    payload: InvoiceWorkbookInput,
    snapshot: dict[str, Any],
) -> None:
    _configure_invoice_columns(sheet)
    _invoice_company_header(sheet, payload, snapshot, title="COMMERCIAL INVOICE")
    row = 11
    _invoice_product_header(sheet, row)
    row += 2
    _merge_and_set(sheet, row, 1, row, 8, _order_numbers_text(payload.order_numbers), bold=True, size=14, align="center")
    _outline_range(sheet, row, 1, row, 8)
    row += 2
    first_line_row = row
    for product_name, lines in _group_invoice_lines(payload.lines):
        sheet.cell(row, 1, product_name)
        sheet.cell(row, 1).font = Font(name="Arial", bold=True)
        row += 1
        for line in lines:
            desc = line.packing or line.item_no
            _merge_and_set(sheet, row, 1, row, 4, desc, align="left")
            sheet.cell(row, 5, _num(line.quantity))
            sheet.cell(row, 6, line.unit.lower())
            sheet.cell(row, 7, _num(line.unit_price))
            sheet.cell(row, 8, f"=E{row}*G{row}")
            sheet.cell(row, 7).number_format = '"US$"#,##0.00'
            sheet.cell(row, 8).number_format = '"$"#,##0.00'
            _align_row(sheet, row, 8, vertical="top")
            row += 1
        row += 1
    paid_amount = _non_negative_decimal(payload.paid_amount)
    freight_charge = _non_negative_decimal(payload.freight_charge)
    if freight_charge > 0:
        _merge_and_set(sheet, row, 1, row, 4, "Freight charge", bold=True)
        sheet.cell(row, 8, _num(freight_charge))
        sheet.cell(row, 8).number_format = '"US$"#,##0.00'
        row += 2
    if paid_amount > 0:
        _merge_and_set(sheet, row, 1, row, 4, "Paid", bold=True)
        sheet.cell(row, 8, -_num(paid_amount))
        sheet.cell(row, 8).number_format = '-"US$"#,##0.00'
        row += 1
    total_row = row
    sheet.cell(total_row, 1, "TOTAL AMOUNT:")
    sheet.cell(total_row, 8, _num(Decimal(snapshot["grand_total"])))
    sheet.cell(total_row, 8).number_format = '"US$"#,##0'
    _bold_row(sheet, total_row, 8)
    row += 1
    words_row = row
    _merge_and_set(sheet, words_row, 1, words_row, 8, snapshot["amount_words"], bold=True)
    _outline_range(sheet, first_line_row - 4, 1, words_row, 8)
    _border_verticals(sheet, first_line_row - 4, words_row, [1, 4, 6, 7, 8])
    last_row = _append_invoice_freight_allocation_table(sheet, payload, start_row=words_row + 3)
    _apply_reference_print_settings(sheet, last_row or words_row, last_column="H", freeze_panes="A11")
    _invoice_sheet_finish(sheet)


def _populate_packing_list_sheet(
    sheet: Worksheet,
    payload: InvoiceWorkbookInput,
    snapshot: dict[str, Any],
) -> None:
    _configure_packing_columns(sheet)
    _invoice_company_header(sheet, payload, snapshot, title="PACKING LIST")
    _merge_and_set(sheet, 8, 1, 8, 2, "SHIPPING MARKS:", bold=True)
    _merge_and_set(sheet, 8, 5, 8, 6, "CONSIGNEE:", bold=True)
    _merge_and_set(sheet, 9, 1, 9, 2, snapshot["shipping_mark"], size=16, align="center")
    _merge_and_set(sheet, 9, 5, 9, 10, payload.consignee or "", align="left")
    _outline_range(sheet, 8, 1, 9, 10)
    row = 10
    _packing_product_header(sheet, row)
    row += 2
    _merge_and_set(sheet, row, 1, row, 10, _order_numbers_text(payload.order_numbers), bold=True, size=14, align="center")
    _outline_range(sheet, row, 1, row, 10)
    row += 2
    first_line_row = row
    for product_name, lines in _group_invoice_lines(payload.lines):
        sheet.cell(row, 1, product_name)
        sheet.cell(row, 1).font = Font(name="Arial", bold=True)
        row += 1
        for line in lines:
            _merge_and_set(sheet, row, 1, row, 4, line.packing or line.item_no, align="left")
            sheet.cell(row, 5, _num(line.quantity))
            sheet.cell(row, 6, line.unit.lower())
            sheet.cell(row, 7, _num(line.packages))
            sheet.cell(row, 8, _num(line.gross_weight))
            sheet.cell(row, 9, _num(line.net_weight))
            sheet.cell(row, 10, _num(line.cbm))
            _align_row(sheet, row, 10, vertical="top")
            row += 1
        row += 1
    total_row = row
    _merge_and_set(sheet, total_row, 1, total_row, 6, "TOTAL:", bold=True, align="right")
    sheet.cell(total_row, 7, _sum_formula("G", first_line_row, total_row - 1))
    sheet.cell(total_row, 8, _sum_formula("H", first_line_row, total_row - 1))
    sheet.cell(total_row, 9, _sum_formula("I", first_line_row, total_row - 1))
    sheet.cell(total_row, 10, _sum_formula("J", first_line_row, total_row - 1))
    _bold_row(sheet, total_row, 10)
    words_row = total_row + 1
    _merge_and_set(sheet, words_row, 1, words_row, 10, _package_words(Decimal(snapshot["package_total"])), bold=True)
    _outline_range(sheet, first_line_row - 4, 1, words_row, 10)
    _border_verticals(sheet, first_line_row - 4, words_row, [1, 4, 6, 7, 8, 9, 10])
    _apply_reference_print_settings(sheet, words_row, last_column="J", freeze_panes="A9")
    _invoice_sheet_finish(sheet)


def _populate_total_packing_list_sheet(
    sheet: Worksheet,
    payload: TotalPackingListWorkbookInput,
    snapshot: dict[str, Any],
) -> None:
    _sheet_title(sheet, "Packing List")
    sheet["A2"] = "INVOICE NO:"
    sheet["B2"] = payload.invoice_number
    sheet["A3"] = "DATE:"
    sheet["B3"] = payload.invoice_date
    sheet["D2"] = "CONTAINER NO:"
    sheet["E2"] = payload.container_no or ""
    sheet["D3"] = "CONSIGNEE:"
    sheet["E3"] = payload.consignee or ""
    headers = [
        "ORDER NO",
        "CUSTOMER",
        "ITEM NO",
        "DESCRIPTION OF GOODS",
        "QUANTITY",
        "UNIT",
        "PKG.",
        "G.W.",
        "N.W.",
        "MEAS.",
    ]
    _write_header_row(sheet, 6, headers)

    row = 7
    for customer in _sorted_total_packing_list_customers(payload):
        order_text = "/".join(customer.order_numbers)
        sheet.cell(row, 1, order_text)
        sheet.cell(row, 2, customer.customer_name)
        _bold_row(sheet, row, len(headers))
        row += 2
        for line in customer.lines:
            sheet.cell(row, 1, line.order_no)
            sheet.cell(row, 2, customer.customer_name)
            sheet.cell(row, 3, line.item_no)
            sheet.cell(row, 4, _line_description(line.product_name, line.packing))
            sheet.cell(row, 5, _num(line.quantity))
            sheet.cell(row, 6, line.unit)
            sheet.cell(row, 7, _num(line.packages))
            sheet.cell(row, 8, _num(line.gross_weight))
            sheet.cell(row, 9, _num(line.net_weight))
            sheet.cell(row, 10, _num(line.cbm))
            row += 1
        row += 1

    row += 1
    total_row = row
    sheet.cell(total_row, 1, "TOTAL")
    sheet.cell(total_row, 7, _num(Decimal(snapshot["package_total"])))
    sheet.cell(total_row, 8, _num(Decimal(snapshot["gross_weight_total"])))
    sheet.cell(total_row, 9, _num(Decimal(snapshot["net_weight_total"])))
    sheet.cell(total_row, 10, _num(Decimal(snapshot["cbm_total"])))
    _bold_row(sheet, total_row, len(headers))
    _apply_total_packing_list_print_settings(sheet, total_row)
    _autosize(sheet)


def _populate_invoice_snapshot_sheet(sheet: Worksheet, snapshot: dict[str, Any]) -> None:
    rows = [
        ("invoice_total", _num(Decimal(snapshot["invoice_total"]))),
        ("package_total", _num(Decimal(snapshot["package_total"]))),
        ("gross_weight_total", _num(Decimal(snapshot["gross_weight_total"]))),
        ("net_weight_total", _num(Decimal(snapshot["net_weight_total"]))),
        ("source_of_truth", "structured_snapshot"),
        ("cbm_total", _num(Decimal(snapshot["cbm_total"]))),
        ("paid_amount", _num(Decimal(snapshot["paid_amount"]))),
        ("freight_charge", _num(Decimal(snapshot["freight_charge"]))),
        ("grand_total", _num(Decimal(snapshot["grand_total"]))),
        ("amount_words", snapshot["amount_words"]),
        ("freight_allocation_count", len(snapshot["freight_allocations"])),
    ]
    for row_index, (key, value) in enumerate(rows, start=1):
        sheet.cell(row_index, 1, key)
        sheet.cell(row_index, 2, value)
    sheet.sheet_state = "hidden"
    _autosize(sheet)


def _append_invoice_freight_allocation_table(
    sheet: Worksheet,
    payload: InvoiceWorkbookInput,
    *,
    start_row: int,
) -> int | None:
    if len(payload.freight_allocations) < 2:
        return None
    headers = ["ORDER", "FREIGHT CHARGE", "VOLUME", "PACKAGES"]
    _write_header_row(sheet, start_row, headers)
    row = start_row + 1
    for allocation in payload.freight_allocations:
        sheet.cell(row, 1, allocation.order)
        sheet.cell(row, 2, _num(allocation.freight_charge))
        sheet.cell(row, 3, _num(allocation.volume))
        sheet.cell(row, 4, _num(allocation.packages))
        row += 1
    total_row = row
    first_allocation_row = start_row + 1
    last_allocation_row = total_row - 1
    sheet.cell(total_row, 1, "TOTAL")
    sheet.cell(total_row, 2, _sum_formula("B", first_allocation_row, last_allocation_row))
    sheet.cell(total_row, 3, _sum_formula("C", first_allocation_row, last_allocation_row))
    sheet.cell(total_row, 4, _sum_formula("D", first_allocation_row, last_allocation_row))
    _bold_row(sheet, total_row, len(headers))
    return total_row


def _invoice_company_header(
    sheet: Worksheet,
    payload: InvoiceWorkbookInput,
    snapshot: dict[str, Any],
    *,
    title: str,
) -> None:
    _merge_and_set(sheet, 1, 1, 1, 4, getenv("MUCONT_COMPANY", ""), bold=True, italic=True, size=15)
    sheet["A2"] = getenv("MUCONT_COMPANY_SUBTITLE", "")
    sheet["A3"] = getenv("MUCONT_ADDRESS", "")
    sheet["A4"] = getenv("MUCONT_CITY", "")
    sheet["A5"] = getenv("MUCONT_PHONE", "")
    sheet["A6"] = getenv("MUCONT_EMAIL", "")
    for row in range(2, 7):
        sheet.cell(row, 1).alignment = Alignment(wrap_text=False, vertical="top")
    metadata = [
        ("INVOICE NO:", payload.invoice_number),
        ("ORDER NO:", _order_numbers_text(payload.order_numbers)),
        ("DATE:", _display_invoice_date(payload.invoice_date)),
        ("CONTAINER NO:", payload.container_no or ""),
    ]
    for row, (label, value) in enumerate(metadata, start=1):
        sheet.cell(row, 6, label)
        sheet.cell(row, 7, value)
        sheet.cell(row, 6).font = Font(name="Arial", bold=True)
        _outline_range(sheet, row, 6, row, 8)
        sheet.merge_cells(start_row=row, start_column=7, end_row=row, end_column=8)
    _merge_and_set(sheet, 7, 1, 7, 8 if title == "COMMERCIAL INVOICE" else 10, title, bold=True, size=16, align="center")
    if title == "COMMERCIAL INVOICE":
        sheet["A8"] = "TO:"
        _merge_and_set(sheet, 9, 1, 9, 4, payload.customer_name, bold=True, size=13, align="center")
        _merge_and_set(sheet, 8, 6, 8, 7, "SHIPPING MARKS:", align="center")
        _merge_and_set(sheet, 9, 6, 9, 8, snapshot["shipping_mark"], bold=True, size=14, align="center")
        _merge_and_set(sheet, 10, 1, 10, 8, _route_text(payload), bold=True)


def _invoice_product_header(sheet: Worksheet, row: int) -> None:
    _merge_and_set(sheet, row, 1, row, 4, "DESCRIPTION OF GOODS", bold=True, align="center")
    _merge_and_set(sheet, row, 5, row + 1, 6, "QUANTITY", bold=True, align="center")
    sheet.cell(row, 7, "UNIT PRICE")
    sheet.cell(row + 1, 7, "(USD)\nFOB")
    sheet.cell(row, 8, "AMOUNT")
    sheet.cell(row + 1, 8, "(USD)\nNINGBO")
    _merge_and_set(sheet, row + 1, 1, row + 1, 4, "TAILORING MATERIALS", bold=True, align="center")
    _outline_range(sheet, row, 1, row + 1, 8)
    _align_row(sheet, row, 8, horizontal="center")
    _align_row(sheet, row + 1, 8, horizontal="center")


def _packing_product_header(sheet: Worksheet, row: int) -> None:
    _merge_and_set(sheet, row, 1, row, 4, "DESCRIPTION OF GOODS", bold=True, align="center")
    _merge_and_set(sheet, row, 5, row, 6, "QUANTITY", bold=True, align="center")
    sheet.cell(row, 7, "PKG.\n(CTN)")
    sheet.cell(row, 8, "G.W.\n(KGS)")
    sheet.cell(row, 9, "N.W.\n(KGS)")
    sheet.cell(row, 10, "MEAS.\n(CBM)")
    _outline_range(sheet, row, 1, row, 10)
    _align_row(sheet, row, 10, horizontal="center")


def _configure_invoice_columns(sheet: Worksheet) -> None:
    widths = {"A": 16, "B": 16, "C": 15, "D": 12, "E": 9, "F": 7, "G": 14, "H": 14}
    for column, width in widths.items():
        sheet.column_dimensions[column].width = width


def _configure_packing_columns(sheet: Worksheet) -> None:
    widths = {"A": 16, "B": 12, "C": 12, "D": 12, "E": 9, "F": 7, "G": 8, "H": 9, "I": 9, "J": 9}
    for column, width in widths.items():
        sheet.column_dimensions[column].width = width


def _group_invoice_lines(lines) -> list[tuple[str, list]]:
    groups: list[tuple[str, list]] = []
    for line in lines:
        if not groups or groups[-1][0] != line.product_name:
            groups.append((line.product_name, []))
        groups[-1][1].append(line)
    return groups


def _merge_and_set(
    sheet: Worksheet,
    start_row: int,
    start_col: int,
    end_row: int,
    end_col: int,
    value: Any,
    *,
    bold: bool = False,
    italic: bool = False,
    size: int = 10,
    align: str = "left",
) -> None:
    if start_row != end_row or start_col != end_col:
        sheet.merge_cells(start_row=start_row, start_column=start_col, end_row=end_row, end_column=end_col)
    cell = sheet.cell(start_row, start_col, value)
    cell.font = Font(name="Arial", bold=bold, italic=italic, size=size)
    cell.alignment = Alignment(horizontal=align, vertical="center", wrap_text=False)


def _outline_range(sheet: Worksheet, start_row: int, start_col: int, end_row: int, end_col: int) -> None:
    thin = Side(style="thin", color="000000")
    for row in range(start_row, end_row + 1):
        for col in range(start_col, end_col + 1):
            cell = sheet.cell(row, col)
            cell.border = Border(
                left=thin if col == start_col else cell.border.left,
                right=thin if col == end_col else cell.border.right,
                top=thin if row == start_row else cell.border.top,
                bottom=thin if row == end_row else cell.border.bottom,
            )


def _border_verticals(sheet: Worksheet, start_row: int, end_row: int, columns: list[int]) -> None:
    thin = Side(style="thin", color="000000")
    for row in range(start_row, end_row + 1):
        for col in columns:
            cell = sheet.cell(row, col)
            cell.border = Border(
                left=thin if col in {columns[0], *columns[1:]} else cell.border.left,
                right=thin,
                top=cell.border.top,
                bottom=cell.border.bottom,
            )


def _align_row(
    sheet: Worksheet,
    row: int,
    last_column: int,
    *,
    horizontal: str | None = None,
    vertical: str = "center",
) -> None:
    for col in range(1, last_column + 1):
        sheet.cell(row, col).alignment = Alignment(
            horizontal=horizontal,
            vertical=vertical,
            wrap_text=False,
        )


def _invoice_sheet_finish(sheet: Worksheet) -> None:
    sheet.sheet_view.showGridLines = False
    for row in sheet.iter_rows():
        for cell in row:
            if cell.value is not None:
                cell.font = copy(cell.font)
                cell.font = Font(
                    name="Arial",
                    bold=cell.font.bold,
                    italic=cell.font.italic,
                    size=cell.font.sz or 10,
                )


def _route_text(payload: InvoiceWorkbookInput) -> str:
    destination = payload.port.upper() if payload.port else ""
    if not destination or "NINGBO" in destination:
        destination = "CONAKRY GUINEA"
    return f"FROM NINGBO CHINA TO {destination} BY SEA"


def _populate_total_packing_list_snapshot_sheet(sheet: Worksheet, snapshot: dict[str, Any]) -> None:
    rows = [
        ("shipment_id", snapshot["shipment_id"]),
        ("invoice_number", snapshot["invoice_number"]),
        ("customer_count", snapshot["customer_count"]),
        ("package_total", _num(Decimal(snapshot["package_total"]))),
        ("gross_weight_total", _num(Decimal(snapshot["gross_weight_total"]))),
        ("net_weight_total", _num(Decimal(snapshot["net_weight_total"]))),
        ("cbm_total", _num(Decimal(snapshot["cbm_total"]))),
        ("source_of_truth", "structured_snapshot"),
    ]
    for row_index, (key, value) in enumerate(rows, start=1):
        sheet.cell(row_index, 1, key)
        sheet.cell(row_index, 2, value)
    sheet.sheet_state = "hidden"
    _autosize(sheet)


def _apply_reference_print_settings(
    sheet: Worksheet,
    total_row: int,
    *,
    last_column: str = "F",
    freeze_panes: str = "A8",
) -> None:
    sheet.print_area = f"A1:{last_column}{total_row}"
    sheet.page_setup.orientation = "portrait"
    sheet.page_setup.paperSize = sheet.PAPERSIZE_A4
    sheet.page_setup.fitToWidth = 1
    sheet.page_setup.fitToHeight = 0
    sheet.sheet_properties.pageSetUpPr.fitToPage = True
    sheet.sheet_view.zoomScale = 100
    sheet.sheet_view.zoomScaleNormal = 100
    sheet.sheet_view.showGridLines = False
    sheet.freeze_panes = freeze_panes


def _apply_total_packing_list_print_settings(sheet: Worksheet, total_row: int) -> None:
    sheet.print_area = f"A1:J{total_row}"
    sheet.page_setup.orientation = "portrait"
    sheet.page_setup.paperSize = sheet.PAPERSIZE_A4
    sheet.page_setup.fitToWidth = 1
    sheet.page_setup.fitToHeight = 0
    sheet.sheet_properties.pageSetUpPr.fitToPage = True
    sheet.sheet_view.zoomScale = 100
    sheet.sheet_view.zoomScaleNormal = 100
    sheet.sheet_view.showGridLines = False
    sheet.freeze_panes = "A7"


def _sheet_title(sheet: Worksheet, title: str) -> None:
    sheet["A1"] = title
    sheet["A1"].font = Font(name="Arial", bold=True, size=16)


def _write_header_row(sheet: Worksheet, row: int, headers: list[str]) -> None:
    fill = PatternFill("solid", fgColor="E5E7EB")
    for index, header in enumerate(headers, start=1):
        cell = sheet.cell(row, index, header)
        cell.font = Font(name="Arial", bold=True)
        cell.fill = fill


def _bold_row(sheet: Worksheet, row: int, last_column: int) -> None:
    for column in range(1, last_column + 1):
        cell = sheet.cell(row, column)
        font = copy(cell.font)
        font.name = "Arial"
        font.bold = True
        cell.font = font


def _apply_workbook_font(workbook: Workbook) -> None:
    for sheet in workbook.worksheets:
        for row in sheet.iter_rows():
            for cell in row:
                if cell.value is None:
                    continue
                font = copy(cell.font)
                font.name = "Arial"
                cell.font = font


def _autosize(sheet: Worksheet) -> None:
    for column_cells in sheet.columns:
        max_length = max(len(str(cell.value or "")) for cell in column_cells)
        sheet.column_dimensions[column_cells[0].column_letter].width = min(max(max_length + 2, 10), 32)


def _sum_formula(column: str, first_row: int, last_row: int) -> str:
    if last_row < first_row:
        return "0"
    return f"=SUM({column}{first_row}:{column}{last_row})"


def _invoice_workbook_file_stem(payload: InvoiceWorkbookInput) -> str:
    order_numbers = [value.strip() for value in payload.order_numbers if value.strip()]
    if order_numbers:
        return _safe_file_stem(" ".join(order_numbers))
    return _safe_file_stem(payload.invoice_number)


def _shipping_mark_from_order_numbers(order_numbers: list[str]) -> str:
    first = next((value.strip() for value in order_numbers if value.strip()), "")
    if not first:
        return ""
    return first.split("-", 1)[0].strip()


def _display_invoice_date(value: str) -> str:
    from datetime import datetime

    text = str(value or "").strip()
    for fmt in ("%Y-%m-%d", "%Y/%m/%d"):
        try:
            date = datetime.strptime(text[:10], fmt)
            return date.strftime("%d/%b/%y")
        except ValueError:
            continue
    return text


def _safe_file_stem(value: str) -> str:
    normalized = " ".join(value.replace("/", " ").replace("\\", " ").replace(":", " ").split())
    return normalized or "document"


def _order_numbers_text(order_numbers: list[str]) -> str:
    return "/".join(value.strip() for value in order_numbers if value.strip())


def _sorted_total_packing_list_customers(payload: TotalPackingListWorkbookInput):
    return sorted(payload.customers, key=lambda customer: customer.cbm_total, reverse=True)


def _line_description(product_name: str, packing: str | None) -> str:
    if packing and packing.strip():
        return f"{product_name}\n{packing.strip()}"
    return product_name


def _non_negative_decimal(value: Decimal | None) -> Decimal:
    if value is None or value <= 0:
        return Decimal("0")
    return value


def _money_words(currency: str, value: Decimal) -> str:
    amount = value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    dollars = int(amount)
    cents = int(((amount - Decimal(dollars)) * 100).to_integral_value(rounding=ROUND_HALF_UP))
    currency_words = "US DOLLARS" if currency.upper() == "USD" else currency.upper()
    if cents:
        return (
            f"SAY {currency_words} {_integer_words(dollars)} "
            f"AND {_integer_words(cents)} CENTS ONLY"
        )
    return f"SAY {currency_words} {_integer_words(dollars)} ONLY"


def _package_words(value: Decimal) -> str:
    packages = int(value.to_integral_value(rounding=ROUND_HALF_UP))
    return f"PACKED IN {_integer_words(packages)} PACKAGES ONLY"


def _integer_words(value: int) -> str:
    if value == 0:
        return "ZERO"
    if value < 0:
        return f"MINUS {_integer_words(abs(value))}"
    groups = [
        (1_000_000_000, "BILLION"),
        (1_000_000, "MILLION"),
        (1_000, "THOUSAND"),
    ]
    parts: list[str] = []
    remainder = value
    for divisor, label in groups:
        count, remainder = divmod(remainder, divisor)
        if count:
            parts.append(f"{_words_under_thousand(count)} {label}")
    if remainder:
        parts.append(_words_under_thousand(remainder))
    return " ".join(parts)


def _words_under_thousand(value: int) -> str:
    units = [
        "",
        "ONE",
        "TWO",
        "THREE",
        "FOUR",
        "FIVE",
        "SIX",
        "SEVEN",
        "EIGHT",
        "NINE",
        "TEN",
        "ELEVEN",
        "TWELVE",
        "THIRTEEN",
        "FOURTEEN",
        "FIFTEEN",
        "SIXTEEN",
        "SEVENTEEN",
        "EIGHTEEN",
        "NINETEEN",
    ]
    tens = [
        "",
        "",
        "TWENTY",
        "THIRTY",
        "FORTY",
        "FIFTY",
        "SIXTY",
        "SEVENTY",
        "EIGHTY",
        "NINETY",
    ]
    if value < 20:
        return units[value]
    if value < 100:
        ten, unit = divmod(value, 10)
        return tens[ten] if unit == 0 else f"{tens[ten]}-{units[unit]}"
    hundred, remainder = divmod(value, 100)
    if remainder == 0:
        return f"{units[hundred]} HUNDRED"
    return f"{units[hundred]} HUNDRED AND {_words_under_thousand(remainder)}"


def _contract_html(snapshot: dict[str, Any]) -> str:
    rows = "\n".join(
        "<tr>"
        f"<td>{_e(line['item_no'])}</td>"
        f"<td>{_e(line['product_name'])}</td>"
        f"<td>{_e(line.get('specification'))}</td>"
        f"<td>{_e(line['quantity'])}</td>"
        f"<td>{_e(line['unit'])}</td>"
        f"<td>{_e(line['unit_price'])}</td>"
        f"<td>{_e(line['amount'])}</td>"
        f"<td>{_e(line.get('packing'))}</td>"
        "</tr>"
        for line in snapshot["items"]
    )
    remarks = f"<p>{_e(snapshot.get('remarks'))}</p>" if snapshot.get("remarks") else ""
    return "\n".join(
        [
            "<!doctype html>",
            '<html lang="en">',
            "<head>",
            '<meta charset="utf-8">',
            f"<title>Contract {_e(snapshot['contract_no'])}</title>",
            "<style>",
            "body{font-family:Arial,sans-serif;color:#111827;margin:32px;}",
            "h1{font-size:24px;margin:0 0 16px;} table{border-collapse:collapse;width:100%;}",
            "td,th{border:1px solid #000;padding:6px;text-align:left;font-size:12px;}",
            "th{background:#f3f4f6;} .meta{margin-bottom:16px;font-size:13px;}",
            "</style>",
            "</head>",
            "<body>",
            f"<h1>Contract {_e(snapshot['contract_no'])}</h1>",
            '<section class="meta">',
            f"<p><strong>Customer:</strong> {_e(snapshot['customer_name'])}</p>",
            f"<p><strong>Issue Date:</strong> {_e(snapshot['issue_date'])}</p>",
            f"<p><strong>Delivery Date:</strong> {_e(snapshot['delivery_date'])}</p>",
            f"<p><strong>Trade Terms:</strong> {_e(snapshot['trade_terms'])}</p>",
            f"<p><strong>Port:</strong> {_e(snapshot['port'])}</p>",
            f"<p><strong>Payment Terms:</strong> {_e(snapshot['payment_terms'])}</p>",
            "</section>",
            "<table>",
            "<thead><tr><th>Item No.</th><th>Product</th><th>Specification</th><th>Qty</th>"
            "<th>Unit</th><th>Unit Price</th><th>Amount</th><th>Packing</th></tr></thead>",
            f"<tbody>{rows}</tbody>",
            "</table>",
            f"<p><strong>Total:</strong> {_e(snapshot['total_amount'])} {_e(snapshot['currency'])}</p>",
            remarks,
            "</body>",
            "</html>",
        ]
    )


def _format_decimal(value: Decimal) -> str:
    return format(value.normalize(), "f") if value == value.to_integral() else format(value, "f")


def _format_money(value: Decimal) -> str:
    return format(value.quantize(Decimal("0.01")), "f")


def _format_six(value: Decimal) -> str:
    return format(value.quantize(Decimal("0.000001")), "f")


def _num(value: Decimal) -> int | float:
    if value == value.to_integral():
        return int(value)
    return float(value)


def _e(value: Any) -> str:
    return html.escape("" if value is None else str(value), quote=True)
