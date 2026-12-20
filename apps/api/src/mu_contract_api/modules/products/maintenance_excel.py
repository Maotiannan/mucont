import base64
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, InvalidOperation
from io import BytesIO
from typing import Any, Literal

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from mu_contract_api.core.database import session_scope
from mu_contract_api.core.ids import new_compact_id
from mu_contract_api.modules.products.models import (
    Product,
    ProductAttachmentDefault,
    ProductImportRecord,
    ProductImportRun,
    ProductImportStatus,
    ProductOverride,
)
from mu_contract_api.modules.products.normalizer import clean_text_preserving_format
from mu_contract_api.modules.products.units import translate_unit_to_english_seed


_IMPORT_KIND = "product_maintenance_excel"
_SOURCE_PREFIX = "maintenance-excel:"


@dataclass(frozen=True)
class MaintenanceExcelColumn:
    header: str
    field: str
    target: Literal["item", "business", "attachment"]
    value_type: Literal["text", "decimal", "requirements", "requirement_cell"] = "text"


MAINTENANCE_EXCEL_COLUMNS: tuple[MaintenanceExcelColumn, ...] = (
    MaintenanceExcelColumn("货号", "item_no", "item"),
    MaintenanceExcelColumn("英文品名", "display_name", "business"),
    MaintenanceExcelColumn("中文品名", "chinese_name", "business"),
    MaintenanceExcelColumn("英文规格", "english_specification", "business"),
    MaintenanceExcelColumn("中文规格", "chinese_specification", "business"),
    MaintenanceExcelColumn("类别", "category", "business"),
    MaintenanceExcelColumn("物料/材质", "material", "business"),
    MaintenanceExcelColumn("默认工厂", "default_factory", "business"),
    MaintenanceExcelColumn("采购币种", "purchase_currency", "business"),
    MaintenanceExcelColumn("默认采购价", "default_purchase_unit_price", "business", "decimal"),
    MaintenanceExcelColumn("单位", "purchase_unit", "business"),
    MaintenanceExcelColumn("英文单位", "english_unit", "business"),
    MaintenanceExcelColumn("默认报价", "default_quote_unit_price", "business", "decimal"),
    MaintenanceExcelColumn("MOQ/备注", "moq_remark", "business"),
    MaintenanceExcelColumn("英文包装", "english_packing", "business"),
    MaintenanceExcelColumn("中文包装", "chinese_packing", "business"),
    MaintenanceExcelColumn("箱规", "outer_capacity", "business", "decimal"),
    MaintenanceExcelColumn("毛重", "outer_gross_weight", "business", "decimal"),
    MaintenanceExcelColumn("净重", "outer_net_weight", "business", "decimal"),
    MaintenanceExcelColumn("体积", "outer_volume", "business", "decimal"),
    MaintenanceExcelColumn("包装说明", "packing_text", "attachment"),
    MaintenanceExcelColumn("质量说明", "quality_text", "attachment"),
    MaintenanceExcelColumn("产品要求", "product_requirements", "attachment", "requirement_cell"),
    MaintenanceExcelColumn("其他要求", "other_requirements", "attachment", "requirements"),
    MaintenanceExcelColumn("侧唛", "side_mark_text", "attachment"),
)

MAINTENANCE_EXCEL_HEADERS = [column.header for column in MAINTENANCE_EXCEL_COLUMNS]


class ProductMaintenanceExcelPreviewRequest(BaseModel):
    file_name: str
    content_base64: str


class ProductMaintenanceExcelConfirmRequest(BaseModel):
    preview_id: str


class ProductMaintenanceExcelError(BaseModel):
    row: int
    item_no: str | None = None
    message: str


class ProductMaintenanceExcelReadyRow(BaseModel):
    row: int
    product_id: str
    item_no: str
    changed_fields: list[str]


class ProductMaintenanceExcelPreviewResult(BaseModel):
    preview_id: str
    source_name: str
    total_rows: int
    valid_rows: int
    failed_rows: int
    ready_rows: list[ProductMaintenanceExcelReadyRow]
    errors: list[ProductMaintenanceExcelError]


class ProductMaintenanceExcelConfirmResult(ProductMaintenanceExcelPreviewResult):
    updated_count: int
    skipped_count: int
    failed_count: int
    status: ProductImportStatus


def render_product_maintenance_template_xlsx(*, session_factory: sessionmaker[Session]) -> bytes:
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "产品维护"
    sheet.append(MAINTENANCE_EXCEL_HEADERS)
    _style_header(sheet)

    with session_factory() as session:
        products = session.scalars(
            select(Product).where(Product.is_active.is_(True)).order_by(Product.item_no.asc(), Product.id.asc())
        ).all()
        product_ids = [product.id for product in products]
        overrides = _overrides_by_product_id(session, product_ids)
        attachments = _attachments_by_product_id(session, product_ids)
        for product in products:
            override = overrides.get(product.id)
            attachment = attachments.get(product.id)
            sheet.append(_template_row(product, override, attachment))

    for column_index, header in enumerate(MAINTENANCE_EXCEL_HEADERS, start=1):
        letter = get_column_letter(column_index)
        sheet.column_dimensions[letter].width = max(12, min(28, len(header) + 8))
    sheet.freeze_panes = "A2"

    stream = BytesIO()
    workbook.save(stream)
    return stream.getvalue()


def preview_product_maintenance_excel(
    payload: ProductMaintenanceExcelPreviewRequest,
    *,
    session_factory: sessionmaker[Session],
) -> ProductMaintenanceExcelPreviewResult:
    file_name = _clean_text(payload.file_name) or "产品维护.xlsx"
    if not file_name.lower().endswith(".xlsx"):
        raise ValueError("只支持上传 .xlsx 文件")
    workbook = _load_workbook_from_base64(payload.content_base64)
    sheet = workbook.worksheets[0]
    headers = [_clean_text(cell.value) for cell in sheet[1]]
    if headers != MAINTENANCE_EXCEL_HEADERS:
        raise ValueError("Excel 表头不匹配，请重新下载维护模板后填写")

    parsed_rows = _parse_sheet_rows(sheet)
    source_name = f"{_SOURCE_PREFIX}{file_name}"
    preview_id = new_compact_id("product-maintenance-import")
    now = datetime.now()

    with session_scope(session_factory) as session:
        products_by_item_no = {
            product.item_no: product
            for product in session.scalars(select(Product).where(Product.is_active.is_(True))).all()
        }
        seen_item_numbers: set[str] = set()
        ready_rows: list[ProductMaintenanceExcelReadyRow] = []
        errors: list[ProductMaintenanceExcelError] = []

        run = ProductImportRun(
            id=preview_id,
            source_name=source_name,
            status=ProductImportStatus.PENDING,
            total_rows=len(parsed_rows),
            added_count=0,
            updated_count=0,
            skipped_count=0,
            failed_count=0,
            started_at=now,
            completed_at=None,
        )
        session.add(run)
        session.flush()

        for row in parsed_rows:
            error_message = _row_error(row, products_by_item_no, seen_item_numbers)
            if error_message is not None:
                error = ProductMaintenanceExcelError(row=row.row_number, item_no=row.item_no, message=error_message)
                errors.append(error)
                session.add(
                    _maintenance_import_record(
                        preview_id=preview_id,
                        product_id=None,
                        row_number=row.row_number,
                        item_no=row.item_no,
                        status="failed",
                        message=error_message,
                        updates={},
                        changed_fields=[],
                    )
                )
                continue

            if row.item_no is None:
                raise ProductMaintenanceExcelError(
                    row=row.row_number,
                    item_no=None,
                    message="货号不能为空",
                )
            product = products_by_item_no[row.item_no]
            seen_item_numbers.add(row.item_no)
            ready = ProductMaintenanceExcelReadyRow(
                row=row.row_number,
                product_id=product.id,
                item_no=row.item_no,
                changed_fields=row.changed_fields,
            )
            ready_rows.append(ready)
            session.add(
                _maintenance_import_record(
                    preview_id=preview_id,
                    product_id=product.id,
                    row_number=row.row_number,
                    item_no=row.item_no,
                    status="ready",
                    message=None,
                    updates=row.updates,
                    changed_fields=row.changed_fields,
                )
            )

        run.updated_count = len(ready_rows)
        run.failed_count = len(errors)
        session.flush()

    return ProductMaintenanceExcelPreviewResult(
        preview_id=preview_id,
        source_name=source_name,
        total_rows=len(parsed_rows),
        valid_rows=len(ready_rows),
        failed_rows=len(errors),
        ready_rows=ready_rows,
        errors=errors,
    )


def confirm_product_maintenance_excel(
    payload: ProductMaintenanceExcelConfirmRequest,
    *,
    session_factory: sessionmaker[Session],
) -> ProductMaintenanceExcelConfirmResult:
    preview_id = _clean_text(payload.preview_id)
    if not preview_id:
        raise ValueError("preview_id is required")
    now = datetime.now()
    updated_at = now.isoformat()

    with session_scope(session_factory) as session:
        run = session.get(ProductImportRun, preview_id)
        if run is None or not run.source_name.startswith(_SOURCE_PREFIX):
            raise LookupError("导入预览不存在")
        if run.status != ProductImportStatus.PENDING:
            raise ValueError("这份导入预览已经确认过，请重新上传")
        records = session.scalars(
            select(ProductImportRecord)
            .where(ProductImportRecord.import_run_id == preview_id)
            .order_by(ProductImportRecord.raw_snapshot["row"].as_integer().asc(), ProductImportRecord.id.asc())
        ).all()
        ready_rows: list[ProductMaintenanceExcelReadyRow] = []
        errors: list[ProductMaintenanceExcelError] = []
        updated_count = 0
        failed_count = 0

        for record in records:
            snapshot = record.raw_snapshot or {}
            row_number = int(snapshot.get("row") or 0)
            item_no = _clean_text(snapshot.get("item_no"))
            changed_fields = [str(value) for value in snapshot.get("changed_fields") or []]
            if record.status != "ready":
                failed_count += 1
                errors.append(
                    ProductMaintenanceExcelError(
                        row=row_number,
                        item_no=item_no,
                        message=record.message or "该行无法导入",
                    )
                )
                continue
            product_id = record.product_id
            if product_id is None:
                failed_count += 1
                errors.append(ProductMaintenanceExcelError(row=row_number, item_no=item_no, message="产品不存在"))
                continue
            product = session.get(Product, product_id)
            if product is None:
                failed_count += 1
                errors.append(ProductMaintenanceExcelError(row=row_number, item_no=item_no, message="产品不存在"))
                continue
            updates = snapshot.get("updates") if isinstance(snapshot.get("updates"), dict) else {}
            _apply_updates(session, product_id=product_id, updates=updates, updated_at=updated_at)
            updated_count += 1
            ready_rows.append(
                ProductMaintenanceExcelReadyRow(
                    row=row_number,
                    product_id=product_id,
                    item_no=item_no or product.item_no,
                    changed_fields=changed_fields,
                )
            )

        run.status = ProductImportStatus.COMPLETED
        run.updated_count = updated_count
        run.skipped_count = 0
        run.failed_count = failed_count
        run.completed_at = now
        source_name = run.source_name
        total_rows = run.total_rows
        session.flush()

    return ProductMaintenanceExcelConfirmResult(
        preview_id=preview_id,
        source_name=source_name,
        total_rows=total_rows,
        valid_rows=len(ready_rows),
        failed_rows=failed_count,
        ready_rows=ready_rows,
        errors=errors,
        updated_count=updated_count,
        skipped_count=0,
        failed_count=failed_count,
        status=ProductImportStatus.COMPLETED,
    )


class _ParsedMaintenanceRow(BaseModel):
    row_number: int
    item_no: str | None
    updates: dict[str, dict[str, Any]]
    changed_fields: list[str]
    parse_error: str | None = None


def _style_header(sheet: Any) -> None:
    fill = PatternFill("solid", fgColor="EAF2F8")
    for cell in sheet[1]:
        cell.font = Font(bold=True)
        cell.fill = fill
        cell.alignment = Alignment(horizontal="center", vertical="center")


def _template_row(
    product: Product,
    override: ProductOverride | None,
    attachment: ProductAttachmentDefault | None,
) -> list[Any]:
    raw = product.raw_snapshot or {}
    purchase_unit = _first_text(override.purchase_unit if override else None, product.unit)
    english_unit = _first_text(
        override.english_unit if override else None,
        translate_unit_to_english_seed(purchase_unit),
        translate_unit_to_english_seed(product.unit),
        product.unit,
    )
    return [
        product.item_no,
        _first_text(override.display_name if override else None, product.english_name),
        _first_text(override.chinese_name if override else None, product.chinese_name),
        _first_text(
            override.english_specification if override else None,
            raw.get("ENGSpecification"),
            raw.get("CHNSpecification"),
        ),
        _first_text(
            override.chinese_specification if override else None,
            override.display_specification if override else None,
            raw.get("CHNSpecification"),
        ),
        _first_text(override.category if override else None),
        _first_text(override.material if override else None, raw.get("Material")),
        _first_text(override.default_factory if override else None),
        _first_text(override.purchase_currency if override else None, "CNY"),
        _decimal_or_blank(override.default_purchase_unit_price if override else None),
        purchase_unit,
        english_unit,
        _decimal_or_blank(override.default_quote_unit_price if override else None),
        _first_text(override.moq_remark if override else None),
        _first_text(override.english_packing if override else None),
        _first_text(
            override.chinese_packing if override else None,
            override.packing if override and override.packing is not None else None,
            product.packing,
        ),
        _decimal_or_blank(override.outer_capacity if override and override.outer_capacity is not None else product.outer_capacity),
        _decimal_or_blank(
            override.outer_gross_weight
            if override and override.outer_gross_weight is not None
            else product.outer_gross_weight
        ),
        _decimal_or_blank(
            override.outer_net_weight if override and override.outer_net_weight is not None else product.outer_net_weight
        ),
        _decimal_or_blank(override.outer_volume if override and override.outer_volume is not None else product.outer_volume),
        _first_text(attachment.packing_text if attachment else None),
        _first_text(attachment.quality_text if attachment else None),
        _requirements_to_text(attachment.product_requirements if attachment else []),
        _requirements_to_text(attachment.other_requirements if attachment else []),
        _first_text(attachment.side_mark_text if attachment else None),
    ]


def _parse_sheet_rows(sheet: Any) -> list[_ParsedMaintenanceRow]:
    parsed: list[_ParsedMaintenanceRow] = []
    for row_index in range(2, sheet.max_row + 1):
        values = [sheet.cell(row=row_index, column=column_index).value for column_index in range(1, len(MAINTENANCE_EXCEL_COLUMNS) + 1)]
        if all(_clean_text(value) is None for value in values):
            continue
        updates: dict[str, dict[str, Any]] = {"business": {}, "attachment": {}}
        changed_fields: list[str] = []
        parse_error: str | None = None
        item_no: str | None = None
        for column, value in zip(MAINTENANCE_EXCEL_COLUMNS, values, strict=True):
            text = _clean_text(value)
            if column.target == "item":
                item_no = text
                continue
            if text is None:
                continue
            try:
                parsed_value = _parse_cell_value(column, value)
            except ValueError as exc:
                parse_error = str(exc)
                continue
            updates[column.target][column.field] = parsed_value
            changed_fields.append(column.header)
        parsed.append(
            _ParsedMaintenanceRow(
                row_number=row_index,
                item_no=item_no,
                updates={key: value for key, value in updates.items() if value},
                changed_fields=changed_fields,
                parse_error=parse_error,
            )
        )
    return parsed


def _parse_cell_value(column: MaintenanceExcelColumn, value: object) -> Any:
    if column.value_type == "decimal":
        return str(_parse_decimal(value, column.header))
    if column.value_type == "requirement_cell":
        text = _clean_text(value)
        return [{"text": text}] if text else []
    if column.value_type == "requirements":
        return [{"text": line} for line in _text_lines(value)]
    return _clean_text(value)


def _row_error(
    row: _ParsedMaintenanceRow,
    products_by_item_no: dict[str, Product],
    seen_item_numbers: set[str],
) -> str | None:
    if row.item_no is None:
        return "货号为空"
    if row.item_no in seen_item_numbers:
        return f"货号重复：{row.item_no}"
    if row.item_no not in products_by_item_no:
        return f"货号不存在：{row.item_no}"
    if row.parse_error:
        return row.parse_error
    return None


def _apply_updates(
    session: Session,
    *,
    product_id: str,
    updates: dict[str, Any],
    updated_at: str,
) -> None:
    business_updates = updates.get("business") if isinstance(updates.get("business"), dict) else {}
    attachment_updates = updates.get("attachment") if isinstance(updates.get("attachment"), dict) else {}
    if business_updates:
        override = _get_or_create_override(session, product_id)
        for field, value in business_updates.items():
            if field in {
                "outer_capacity",
                "outer_gross_weight",
                "outer_net_weight",
                "outer_volume",
                "default_purchase_unit_price",
                "default_quote_unit_price",
            }:
                setattr(override, field, Decimal(str(value)))
            else:
                setattr(override, field, _clean_text(value))
        override.maintenance_status = override.maintenance_status or "draft"
        override.maintenance_updated_at = updated_at
    if attachment_updates:
        attachment = _get_or_create_attachment_default(session, product_id=product_id, updated_at=updated_at)
        for field, value in attachment_updates.items():
            if field in {"product_requirements", "other_requirements"}:
                setattr(attachment, field, list(value or []))
            else:
                setattr(attachment, field, _clean_text(value))
        attachment.updated_at = updated_at


def _maintenance_import_record(
    *,
    preview_id: str,
    product_id: str | None,
    row_number: int,
    item_no: str | None,
    status: str,
    message: str | None,
    updates: dict[str, Any],
    changed_fields: list[str],
) -> ProductImportRecord:
    return ProductImportRecord(
        id=new_compact_id("product-maintenance-row"),
        import_run_id=preview_id,
        product_id=product_id,
        source_record_id=item_no,
        status=status,
        message=message,
        raw_snapshot={
            "kind": _IMPORT_KIND,
            "row": row_number,
            "item_no": item_no,
            "updates": updates,
            "changed_fields": changed_fields,
        },
    )


def _get_or_create_override(session: Session, product_id: str) -> ProductOverride:
    override = session.scalar(select(ProductOverride).where(ProductOverride.product_id == product_id))
    if override is not None:
        return override
    override = ProductOverride(
        id=new_compact_id("product-override"),
        product_id=product_id,
        maintenance_status="draft",
    )
    session.add(override)
    return override


def _get_or_create_attachment_default(
    session: Session,
    *,
    product_id: str,
    updated_at: str,
) -> ProductAttachmentDefault:
    attachment = session.scalar(
        select(ProductAttachmentDefault).where(
            ProductAttachmentDefault.product_id == product_id,
            ProductAttachmentDefault.customer_key.is_(None),
        )
    )
    if attachment is not None:
        return attachment
    attachment = ProductAttachmentDefault(
        id=new_compact_id("product-attachment-default"),
        product_id=product_id,
        customer_key=None,
        show_color_quantity_note=True,
        product_image_paths=[],
        packing_image_paths=[],
        product_requirements=[],
        other_requirements=[],
        updated_at=updated_at,
    )
    session.add(attachment)
    return attachment


def _overrides_by_product_id(session: Session, product_ids: list[str]) -> dict[str, ProductOverride]:
    if not product_ids:
        return {}
    return {
        override.product_id: override
        for override in session.scalars(select(ProductOverride).where(ProductOverride.product_id.in_(product_ids))).all()
    }


def _attachments_by_product_id(session: Session, product_ids: list[str]) -> dict[str, ProductAttachmentDefault]:
    if not product_ids:
        return {}
    rows = session.scalars(
        select(ProductAttachmentDefault).where(
            ProductAttachmentDefault.product_id.in_(product_ids),
            ProductAttachmentDefault.customer_key.is_(None),
        )
    ).all()
    return {row.product_id: row for row in rows}


def _load_workbook_from_base64(content_base64: str) -> Any:
    try:
        content = base64.b64decode(content_base64, validate=True)
    except ValueError as exc:
        raise ValueError("Excel 内容不是有效的 base64") from exc
    try:
        return load_workbook(BytesIO(content), data_only=True)
    except Exception as exc:
        raise ValueError("Excel 文件无法解析，请重新下载模板后填写") from exc


def _parse_decimal(value: object, header: str) -> Decimal:
    text = _clean_text(value)
    if text is None:
        raise ValueError(f"{header} 不能为空")
    try:
        return Decimal(text)
    except (InvalidOperation, ValueError) as exc:
        raise ValueError(f"{header} 必须是数字") from exc


def _clean_text(value: object) -> str | None:
    if value is None:
        return None
    if isinstance(value, float) and value.is_integer():
        value = str(int(value))
    return clean_text_preserving_format(value)


def _first_text(*values: object) -> str | None:
    for value in values:
        text = _clean_text(value)
        if text:
            return text
    return None


def _decimal_or_blank(value: Decimal | None) -> Decimal | str:
    return value if value is not None else ""


def _requirements_to_text(rows: list[dict[str, Any]] | None) -> str | None:
    lines: list[str] = []
    for row in rows or []:
        text = _clean_text(row.get("text") if isinstance(row, dict) else row)
        if text:
            lines.append(text)
    return "\n".join(lines) if lines else None


def _text_lines(value: object) -> list[str]:
    text = _clean_text(value)
    if text is None:
        return []
    return [line.strip() for line in text.splitlines() if line.strip()]
