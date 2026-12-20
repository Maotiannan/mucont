from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from decimal import Decimal
from io import BytesIO
from pathlib import Path
from typing import Any, Literal

from openpyxl import Workbook
from openpyxl.utils import get_column_letter
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.worksheet.worksheet import Worksheet
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from mu_contract_api.modules.customers.models import Customer
from mu_contract_api.modules.documents.execution import (
    PersistedDocumentGenerationResult,
    PersistedRenderedDocumentGenerateRequest,
    execute_rendered_document_generation,
)
from mu_contract_api.modules.documents.pdf import (
    OfficePdfConversionError,
    OfficePdfRunner,
    convert_office_document_to_pdf,
)
from mu_contract_api.modules.documents.schemas import GenerateDocumentRequest, GeneratedFileMetadata, RenderedDocument
from mu_contract_api.modules.documents.service import write_rendered_document_to_storage
from mu_contract_api.modules.file_storage.service import DurableFileService
from mu_contract_api.modules.platform.audit import record_audit_event
from mu_contract_api.modules.platform.manual_reviews import (
    ManualReviewEvidenceReference,
    ManualReviewEvidenceRequirement,
    require_manual_review_evidence,
)
from mu_contract_api.modules.platform.notifications import render_notification_event
from mu_contract_api.modules.platform.permissions import (
    PRODUCT_TEMPLATE_DOCUMENT_EXECUTE_PERMISSION,
    ExecutionActor,
    require_document_execution_permission,
)
from mu_contract_api.modules.platform.schemas import (
    AuditEvent,
    AuditEventInput,
    NotificationEvent,
    NotificationRenderRequest,
    NotificationTemplate,
)
from mu_contract_api.modules.platform.storage import LocalStorageService
from mu_contract_api.modules.products.models import Product, ProductOverride
from mu_contract_api.modules.products.template_profiles import (
    TemplateProfileRecommendation,
    recommend_template_profile,
)

ProductTemplateDocumentKind = Literal["pi", "contract_attachment", "mark"]

PRODUCT_TEMPLATE_DOCUMENT_OBJECT_TYPE = "product_template_document"
PRODUCT_TEMPLATE_DOCUMENT_CHECKPOINT_IDS = [
    "template-selection",
    "special-appendix-terms",
    "customer-visible-wording",
    "rendered-layout",
    "final-generated-file",
]

_DOCUMENT_TITLES: dict[str, str] = {
    "pi": "PROFORMA INVOICE DRAFT",
    "contract_attachment": "CONTRACT ATTACHMENT DRAFT",
    "mark": "SHIPPING MARK DRAFT",
}

_ADJUSTMENT_SURFACES = [
    "DOCUMENT sheet visible cells",
    "ADJUSTMENTS sheet editable fields",
    "PDF/rendered preview before execute",
    "Manual Review Evidence checkpoints",
]


class ProductTemplateDocumentDraftInput(BaseModel):
    product_id: str
    document_kind: ProductTemplateDocumentKind
    customer_id: str | None = None
    customer_name: str | None = None
    document_number: str
    issue_date: str
    quantity: Decimal = Decimal("1")
    unit_price: Decimal = Decimal("0")
    currency: str = "USD"
    trade_terms: str | None = None
    port: str | None = None
    special_terms: list[str] = Field(default_factory=list)
    mark_lines: list[str] = Field(default_factory=list)
    operator_adjustments: dict[str, Any] = Field(default_factory=dict)
    object_id: str | None = None
    requested_by_account_id: str | None = None
    now: str
    version_number: int = 1


class ProductTemplateDocumentExecuteInput(ProductTemplateDocumentDraftInput):
    actor: ExecutionActor
    manual_review_evidence_id: str | None = None
    document_job_id: str | None = None
    generated_file_id: str | None = None
    storage_object_id: str | None = None
    audit_record_id: str | None = None
    notification_event_id: str | None = None
    include_content_base64: bool = False


class ProductTemplateDocumentGenerationResult(BaseModel):
    generated_file: GeneratedFileMetadata
    document_job: dict[str, Any]
    audit_event: AuditEvent
    notification_event: NotificationEvent
    recommendation: TemplateProfileRecommendation
    object_type: str
    object_id: str
    content_base64: str | None = None


class ProductTemplateDocumentPdfPreviewResult(ProductTemplateDocumentGenerationResult):
    layout_review: dict[str, Any]


class ProductTemplateDocumentExecuteResult(PersistedDocumentGenerationResult):
    recommendation: TemplateProfileRecommendation
    object_type: str
    object_id: str


class ProductTemplateDocumentError(ValueError):
    pass


@dataclass(frozen=True)
class _ProductTemplateContext:
    draft: ProductTemplateDocumentDraftInput
    product: Product
    override: ProductOverride | None
    customer_name: str
    recommendation: TemplateProfileRecommendation
    object_id: str


def generate_product_template_document_preview(
    *,
    draft: ProductTemplateDocumentDraftInput,
    session_factory: sessionmaker[Session],
    storage: LocalStorageService,
    job_id: str | None = None,
    project_root: Path | None = None,
    reference_case_roots: str | list[str] | None = None,
) -> ProductTemplateDocumentGenerationResult:
    context = _build_context(
        draft=draft,
        session_factory=session_factory,
        project_root=project_root,
        reference_case_roots=reference_case_roots,
    )
    rendered = render_product_template_document_xlsx(context)
    generation_request = _generation_request(context)
    generation = write_rendered_document_to_storage(
        generation_request,
        rendered,
        storage=storage,
        job_id=job_id,
        include_content_base64=True,
    )
    audit_event = _audit_event(
        context=context,
        generated_file=generation.generated_file,
        document_job=generation.document_job,
        manual_review_evidence=None,
    )
    notification_event = _notification_event(context)
    return ProductTemplateDocumentGenerationResult(
        generated_file=generation.generated_file,
        document_job=generation.document_job,
        audit_event=audit_event,
        notification_event=notification_event,
        recommendation=context.recommendation,
        object_type=PRODUCT_TEMPLATE_DOCUMENT_OBJECT_TYPE,
        object_id=context.object_id,
        content_base64=generation.content_base64,
    )


def generate_product_template_document_pdf_preview(
    *,
    draft: ProductTemplateDocumentDraftInput,
    session_factory: sessionmaker[Session],
    storage: LocalStorageService,
    job_id: str | None = None,
    pdf_runner: OfficePdfRunner | None = None,
    project_root: Path | None = None,
    reference_case_roots: str | list[str] | None = None,
) -> ProductTemplateDocumentPdfPreviewResult:
    context = _build_context(
        draft=draft,
        session_factory=session_factory,
        project_root=project_root,
        reference_case_roots=reference_case_roots,
    )
    source_xlsx = render_product_template_document_xlsx(context)
    pdf_rendered = render_product_template_document_pdf_preview(
        context,
        source_xlsx=source_xlsx,
        pdf_runner=pdf_runner,
    )
    generation_request = _generation_request(context, output_kind="product_template_pdf_preview")
    generation = write_rendered_document_to_storage(
        generation_request,
        pdf_rendered,
        storage=storage,
        job_id=job_id,
        include_content_base64=True,
    )
    audit_event = _audit_event(
        context=context,
        generated_file=generation.generated_file,
        document_job=generation.document_job,
        manual_review_evidence=None,
    )
    notification_event = _notification_event(context)
    return ProductTemplateDocumentPdfPreviewResult(
        generated_file=generation.generated_file,
        document_job=generation.document_job,
        audit_event=audit_event,
        notification_event=notification_event,
        recommendation=context.recommendation,
        object_type=PRODUCT_TEMPLATE_DOCUMENT_OBJECT_TYPE,
        object_id=context.object_id,
        content_base64=generation.content_base64,
        layout_review=_layout_review(context, source_xlsx=source_xlsx, pdf_rendered=pdf_rendered),
    )


def execute_product_template_document_generation(
    *,
    payload: ProductTemplateDocumentExecuteInput,
    session_factory: sessionmaker[Session],
    storage: LocalStorageService,
    file_service: DurableFileService | None = None,
    project_root: Path | None = None,
    reference_case_roots: str | list[str] | None = None,
) -> ProductTemplateDocumentExecuteResult:
    requested_by = _required_text(payload.requested_by_account_id, "requested_by_account_id")
    require_document_execution_permission(
        actor=payload.actor,
        requested_by_account_id=requested_by,
        action=PRODUCT_TEMPLATE_DOCUMENT_EXECUTE_PERMISSION,
        target_customer_id=payload.customer_id,
        object_type=PRODUCT_TEMPLATE_DOCUMENT_OBJECT_TYPE,
        object_id=payload.object_id or payload.document_number,
    )
    context = _build_context(
        draft=payload,
        session_factory=session_factory,
        project_root=project_root,
        reference_case_roots=reference_case_roots,
    )
    manual_review_evidence = _require_product_template_document_evidence(
        session_factory,
        evidence_id=payload.manual_review_evidence_id,
        object_id=context.object_id,
    )
    rendered = render_product_template_document_xlsx(context)
    result = execute_rendered_document_generation(
        PersistedRenderedDocumentGenerateRequest(
            generation=_generation_request(context),
            rendered=rendered,
            document_job_id=payload.document_job_id,
            generated_file_id=payload.generated_file_id,
            storage_object_id=payload.storage_object_id,
            audit_record_id=payload.audit_record_id,
            notification_event_id=payload.notification_event_id,
            include_content_base64=payload.include_content_base64,
        ),
        session_factory=session_factory,
        storage=storage,
        file_service=file_service,
        audit_event_factory=lambda _generation, generated_file, document_job: _audit_event(
            context=context,
            generated_file=generated_file,
            document_job=document_job,
            manual_review_evidence=manual_review_evidence,
        ),
        notification_event_factory=lambda _generation, _generated_file: _notification_event(context),
    )
    return ProductTemplateDocumentExecuteResult(
        **result.model_dump(mode="json"),
        recommendation=context.recommendation,
        object_type=PRODUCT_TEMPLATE_DOCUMENT_OBJECT_TYPE,
        object_id=context.object_id,
    )


def render_product_template_document_xlsx(context: _ProductTemplateContext) -> RenderedDocument:
    snapshot = _snapshot(context)
    workbook = Workbook()
    workbook.calculation.fullCalcOnLoad = True
    workbook.calculation.forceFullCalc = True
    document = workbook.active
    document.title = "DOCUMENT"
    adjustments = workbook.create_sheet("ADJUSTMENTS")
    snapshot_sheet = workbook.create_sheet("SNAPSHOT")

    _populate_document_sheet(document, context)
    _populate_adjustments_sheet(adjustments, context)
    _populate_snapshot_sheet(snapshot_sheet, snapshot)

    buffer = BytesIO()
    workbook.save(buffer)
    content = buffer.getvalue()
    file_name = _file_name(context)
    return RenderedDocument(
        file_name=file_name,
        storage_path=(
            f"generated/product-template-documents/{context.draft.document_kind}/"
            f"{context.product.id}/{file_name}"
        ),
        mime_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        content=content,
        file_size=len(content),
        file_hash=hashlib.sha256(content).hexdigest(),
        snapshot=snapshot,
    )


def render_product_template_document_pdf_preview(
    context: _ProductTemplateContext,
    *,
    source_xlsx: RenderedDocument,
    pdf_runner: OfficePdfRunner | None = None,
) -> RenderedDocument:
    try:
        converted = convert_office_document_to_pdf(
            file_name=source_xlsx.file_name,
            content=source_xlsx.content,
            runner=pdf_runner,
        )
        conversion_snapshot = {
            **converted.snapshot,
            "conversion_status": "converted",
            "layout_fidelity": "office-rendered",
        }
        content = converted.content
    except (OfficePdfConversionError, OSError) as exc:
        conversion_snapshot = {
            "source_file_name": source_xlsx.file_name,
            "source_file_size": source_xlsx.file_size,
            "conversion": "native_product_template_pdf_fallback",
            "conversion_status": "fallback",
            "conversion_error": str(exc),
            "layout_fidelity": "low",
        }
        content = _fallback_pdf_preview_content(context, source_xlsx=source_xlsx, conversion_error=str(exc))

    file_name = _pdf_file_name(context)
    snapshot = {
        **_snapshot(context),
        "source_file_name": source_xlsx.file_name,
        "source_file_hash": source_xlsx.file_hash,
        "source_mime_type": source_xlsx.mime_type,
        "manual_review_checkpoint_id": "rendered-layout",
        "layout_review_required": True,
        "pdf_preview": conversion_snapshot,
    }
    return RenderedDocument(
        file_name=file_name,
        storage_path=(
            f"generated/product-template-documents/{context.draft.document_kind}/"
            f"{context.product.id}/pdf-preview/{file_name}"
        ),
        mime_type="application/pdf",
        content=content,
        file_size=len(content),
        file_hash=hashlib.sha256(content).hexdigest(),
        snapshot=snapshot,
    )


def _build_context(
    *,
    draft: ProductTemplateDocumentDraftInput,
    session_factory: sessionmaker[Session],
    project_root: Path | None = None,
    reference_case_roots: str | list[str] | None = None,
) -> _ProductTemplateContext:
    with session_factory() as session:
        product = session.get(Product, draft.product_id)
        if product is None:
            raise ProductTemplateDocumentError(f"Product {draft.product_id} was not found")
        override = session.scalar(select(ProductOverride).where(ProductOverride.product_id == product.id))
        customer_name = _customer_name(session, draft)
    recommendation = recommend_template_profile(
        product_id=draft.product_id,
        document_kind=draft.document_kind,
        customer_id=draft.customer_id,
        session_factory=session_factory,
        project_root=project_root,
        reference_case_roots=reference_case_roots,
    )
    return _ProductTemplateContext(
        draft=draft,
        product=product,
        override=override,
        customer_name=customer_name,
        recommendation=recommendation,
        object_id=_object_id(draft, product),
    )


def _customer_name(session: Session, draft: ProductTemplateDocumentDraftInput) -> str:
    normalized = _optional_text(draft.customer_name)
    if normalized:
        return normalized
    if draft.customer_id:
        customer = session.get(Customer, draft.customer_id)
        if customer is not None:
            return customer.legal_name or customer.short_name or customer.customer_code
    return ""


def _generation_request(
    context: _ProductTemplateContext,
    *,
    output_kind: Literal["product_template_xlsx", "product_template_pdf_preview"] = "product_template_xlsx",
) -> GenerateDocumentRequest:
    return GenerateDocumentRequest(
        output_kind=output_kind,
        object_type=PRODUCT_TEMPLATE_DOCUMENT_OBJECT_TYPE,
        object_id=context.object_id,
        version_number=context.draft.version_number,
        requested_by_account_id=context.draft.requested_by_account_id,
        now=context.draft.now,
        product_template={
            "document_kind": context.draft.document_kind,
            "product_id": context.product.id,
            "item_no": context.product.item_no,
            "product_type": context.recommendation.product_type,
            "document_number": context.draft.document_number,
            "template_profile_id": context.recommendation.template_profile.id,
            "rule_id": context.recommendation.rule_id,
            "match_scope": context.recommendation.match_scope,
            "manual_adjustment_surfaces": _ADJUSTMENT_SURFACES,
            "layout_review_checkpoint_id": "rendered-layout",
        },
    )


def _populate_document_sheet(sheet: Worksheet, context: _ProductTemplateContext) -> None:
    draft = context.draft
    product = context.product
    recommendation = context.recommendation
    sheet.merge_cells("A1:H1")
    sheet["A1"] = _DOCUMENT_TITLES[draft.document_kind]
    sheet["A1"].font = Font(bold=True, size=16)
    sheet["A1"].alignment = Alignment(horizontal="center")

    metadata = [
        ("Document No.", draft.document_number),
        ("Issue Date", draft.issue_date),
        ("Customer", context.customer_name),
        ("Product", product.item_no),
        ("Product Type", recommendation.product_type),
        ("Template Profile", recommendation.template_profile.id),
        ("Match Scope", recommendation.match_scope),
    ]
    for offset, (label, value) in enumerate(metadata, start=3):
        sheet.cell(offset, 1, label).font = Font(bold=True)
        sheet.cell(offset, 2, value)

    headers = ["Item No.", "Product", "Specification", "Packing", "Quantity", "Unit", "Unit Price", "Amount"]
    _write_header_row(sheet, 11, headers)
    sheet["A12"] = product.item_no
    sheet["B12"] = _product_display_name(context)
    sheet["C12"] = _product_specification(context)
    sheet["D12"] = _product_packing(context)
    sheet["E12"] = _num(draft.quantity)
    sheet["F12"] = _product_unit(context)
    sheet["G12"] = _num(draft.unit_price)
    sheet["H12"] = "=E12*G12"
    sheet["G12"].number_format = "0.00"
    sheet["H12"].number_format = "0.00"
    sheet["G13"] = f"Total {draft.currency}"
    sheet["G13"].font = Font(bold=True)
    sheet["H13"] = "=SUM(H12:H12)"
    sheet["H13"].number_format = "0.00"

    sheet["A16"] = "Trade Terms"
    sheet["B16"] = draft.trade_terms or ""
    sheet["A17"] = "Port"
    sheet["B17"] = draft.port or ""
    sheet["A18"] = "Special Terms"
    sheet["A18"].font = Font(bold=True)
    for index, term in enumerate(draft.special_terms or ["Operator to confirm no special terms."], start=19):
        sheet.cell(index, 1, index - 18)
        sheet.cell(index, 2, term)

    mark_start = max(22, 19 + len(draft.special_terms))
    sheet.cell(mark_start, 1, "Mark Lines").font = Font(bold=True)
    for index, line in enumerate(draft.mark_lines or [product.item_no], start=mark_start + 1):
        sheet.cell(index, 1, index - mark_start)
        sheet.cell(index, 2, line)

    _apply_print_settings(sheet, max(mark_start + len(draft.mark_lines) + 2, 24))
    _autosize(sheet)


def _populate_adjustments_sheet(sheet: Worksheet, context: _ProductTemplateContext) -> None:
    draft = context.draft
    recommendation = context.recommendation
    sheet["A1"] = "Manual Adjustment Surface"
    sheet["A1"].font = Font(bold=True, size=14)
    _write_header_row(sheet, 3, ["Field", "Current Value", "Operator Notes"])
    rows = [
        ("document_kind", draft.document_kind, "Change by choosing a supported document kind."),
        ("template_profile_id", recommendation.template_profile.id, "Override through template rules before execute."),
        ("rule_id", recommendation.rule_id, "Trace of selected rule."),
        ("special_terms", json.dumps(draft.special_terms, ensure_ascii=False), "Edit before final customer delivery."),
        ("mark_lines", json.dumps(draft.mark_lines, ensure_ascii=False), "Edit carton/customer marks."),
        (
            "operator_adjustments",
            json.dumps(draft.operator_adjustments, ensure_ascii=False, sort_keys=True),
            "Structured operator edits captured from UI/API.",
        ),
    ]
    for row_index, row in enumerate(rows, start=4):
        for column_index, value in enumerate(row, start=1):
            sheet.cell(row_index, column_index, value)
    _apply_print_settings(sheet, 4 + len(rows))
    _autosize(sheet)


def _populate_snapshot_sheet(sheet: Worksheet, snapshot: dict[str, Any]) -> None:
    for row_index, (key, value) in enumerate(snapshot.items(), start=1):
        sheet.cell(row_index, 1, key)
        sheet.cell(row_index, 2, json.dumps(value, ensure_ascii=False) if isinstance(value, (dict, list)) else value)
    sheet.sheet_state = "hidden"
    _autosize(sheet)


def _snapshot(context: _ProductTemplateContext) -> dict[str, Any]:
    draft = context.draft
    product = context.product
    recommendation = context.recommendation
    return {
        "document_kind": draft.document_kind,
        "document_number": draft.document_number,
        "issue_date": draft.issue_date,
        "object_type": PRODUCT_TEMPLATE_DOCUMENT_OBJECT_TYPE,
        "object_id": context.object_id,
        "product_id": product.id,
        "item_no": product.item_no,
        "product_type": recommendation.product_type,
        "customer_id": draft.customer_id,
        "customer_name": context.customer_name,
        "template_profile_id": recommendation.template_profile.id,
        "template_source_family": recommendation.template_profile.source_family,
        "template_reference_paths": recommendation.template_profile.reference_paths,
        "rule_id": recommendation.rule_id,
        "match_scope": recommendation.match_scope,
        "quantity": _format_decimal(draft.quantity),
        "unit_price": _format_money(draft.unit_price),
        "currency": draft.currency,
        "special_terms": draft.special_terms,
        "mark_lines": draft.mark_lines,
        "operator_adjustments": draft.operator_adjustments,
        "manual_adjustment_surfaces": _ADJUSTMENT_SURFACES,
    }


def _audit_event(
    *,
    context: _ProductTemplateContext,
    generated_file: GeneratedFileMetadata,
    document_job: dict[str, Any],
    manual_review_evidence: ManualReviewEvidenceReference | None,
) -> AuditEvent:
    metadata: dict[str, Any] = {
        "document_kind": context.draft.document_kind,
        "product_id": context.product.id,
        "item_no": context.product.item_no,
        "product_type": context.recommendation.product_type,
        "recommended_template_profile_id": context.recommendation.template_profile.id,
        "recommended_rule_id": context.recommendation.rule_id,
        "recommended_match_scope": context.recommendation.match_scope,
        "manual_adjustment_surfaces": _ADJUSTMENT_SURFACES,
    }
    if manual_review_evidence is not None:
        metadata["manual_review_evidence"] = manual_review_evidence.model_dump(mode="json")
    return record_audit_event(
        AuditEventInput(
            actor_account_id=context.draft.requested_by_account_id,
            action="product.template_document_generated",
            object_type=PRODUCT_TEMPLATE_DOCUMENT_OBJECT_TYPE,
            object_id=context.object_id,
            before=None,
            after={
                "generated_file": generated_file.model_dump(mode="json"),
                "document_job": document_job,
            },
            metadata=metadata,
        ),
        now=context.draft.now,
    )


def _notification_event(context: _ProductTemplateContext) -> NotificationEvent:
    return render_notification_event(
        NotificationRenderRequest(
            template_key="product_template_document.generated",
            channel="in_app",
            preferred_language="en",
            variables={
                "document_kind": context.draft.document_kind,
                "item_no": context.product.item_no,
            },
            templates=[
                NotificationTemplate(
                    key="product_template_document.generated",
                    channel="in_app",
                    language="en",
                    body_template="Product {{item_no}} {{document_kind}} draft has been generated.",
                    required_variables=["item_no", "document_kind"],
                )
            ],
            object_type=PRODUCT_TEMPLATE_DOCUMENT_OBJECT_TYPE,
            object_id=context.object_id,
        )
    )


def _require_product_template_document_evidence(
    session_factory: sessionmaker[Session],
    *,
    evidence_id: str | None,
    object_id: str,
) -> ManualReviewEvidenceReference:
    with session_factory() as session:
        return require_manual_review_evidence(
            session,
            evidence_id=evidence_id,
            requirement=ManualReviewEvidenceRequirement(
                gate_id="customer-visible-documents",
                object_type=PRODUCT_TEMPLATE_DOCUMENT_OBJECT_TYPE,
                object_id=object_id,
                required_checkpoint_ids=PRODUCT_TEMPLATE_DOCUMENT_CHECKPOINT_IDS,
            ),
        )


def _object_id(draft: ProductTemplateDocumentDraftInput, product: Product) -> str:
    normalized = _optional_text(draft.object_id)
    if normalized:
        return normalized
    return f"{draft.document_kind}:{product.id}:{_file_token(draft.document_number)}"


def _file_name(context: _ProductTemplateContext) -> str:
    draft = context.draft
    return f"{_file_token(draft.document_number)}-{draft.document_kind}-{_file_token(context.product.item_no)}.xlsx"


def _pdf_file_name(context: _ProductTemplateContext) -> str:
    return f"{_file_token(context.draft.document_number)}-{context.draft.document_kind}-{_file_token(context.product.item_no)}.pdf"


def _layout_review(
    context: _ProductTemplateContext,
    *,
    source_xlsx: RenderedDocument,
    pdf_rendered: RenderedDocument,
) -> dict[str, Any]:
    pdf_preview = pdf_rendered.snapshot.get("pdf_preview")
    return {
        "manual_review_checkpoint_id": "rendered-layout",
        "required_before_execute": True,
        "source_file_name": source_xlsx.file_name,
        "source_file_hash": source_xlsx.file_hash,
        "pdf_file_name": pdf_rendered.file_name,
        "pdf_file_hash": pdf_rendered.file_hash,
        "conversion": pdf_preview.get("conversion") if isinstance(pdf_preview, dict) else None,
        "conversion_status": pdf_preview.get("conversion_status") if isinstance(pdf_preview, dict) else None,
        "layout_fidelity": pdf_preview.get("layout_fidelity") if isinstance(pdf_preview, dict) else None,
        "template_profile_id": context.recommendation.template_profile.id,
        "adjustment_surfaces": _ADJUSTMENT_SURFACES,
    }


def _fallback_pdf_preview_content(
    context: _ProductTemplateContext,
    *,
    source_xlsx: RenderedDocument,
    conversion_error: str,
) -> bytes:
    draft = context.draft
    lines = [
        _DOCUMENT_TITLES[draft.document_kind],
        f"Document No.: {draft.document_number}",
        f"Issue Date: {draft.issue_date}",
        f"Customer: {context.customer_name or '-'}",
        f"Product: {context.product.item_no} / {_product_display_name(context)}",
        f"Product Type: {context.recommendation.product_type}",
        f"Template Profile: {context.recommendation.template_profile.id}",
        f"Quantity: {_format_decimal(draft.quantity)} {_product_unit(context)}",
        f"Unit Price: {draft.currency} {_format_money(draft.unit_price)}",
        f"Source XLSX: {source_xlsx.file_name}",
        "Conversion fallback: LibreOffice PDF conversion was unavailable.",
        f"Conversion error: {conversion_error[:180]}",
        "Manual review checkpoint: rendered-layout",
        "Operator must verify final PDF/XLSX layout before customer delivery.",
    ]
    return _simple_text_pdf(lines)


def _simple_text_pdf(lines: list[str]) -> bytes:
    stream_lines = ["BT", "/F1 10 Tf", "72 780 Td"]
    for index, line in enumerate(lines):
        if index:
            stream_lines.append("0 -16 Td")
        stream_lines.append(f"({_pdf_text(line)}) Tj")
    stream_lines.append("ET")
    stream = "\n".join(stream_lines).encode("latin-1", "replace")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Length " + str(len(stream)).encode("ascii") + b" >>\nstream\n" + stream + b"\nendstream",
    ]
    pdf = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for index, obj in enumerate(objects, start=1):
        offsets.append(len(pdf))
        pdf.extend(f"{index} 0 obj\n".encode("ascii"))
        pdf.extend(obj)
        pdf.extend(b"\nendobj\n")
    xref_start = len(pdf)
    pdf.extend(f"xref\n0 {len(objects) + 1}\n".encode("ascii"))
    pdf.extend(b"0000000000 65535 f \n")
    for offset in offsets[1:]:
        pdf.extend(f"{offset:010d} 00000 n \n".encode("ascii"))
    pdf.extend(
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref_start}\n%%EOF\n".encode(
            "ascii"
        )
    )
    return bytes(pdf)


def _pdf_text(value: str) -> str:
    normalized = value.encode("latin-1", "replace").decode("latin-1")
    return normalized.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _product_display_name(context: _ProductTemplateContext) -> str:
    return _optional_text(context.override.display_name if context.override else None) or ""


def _product_specification(context: _ProductTemplateContext) -> str:
    return (
        _optional_text(context.override.english_specification if context.override else None)
        or _optional_text((context.product.raw_snapshot or {}).get("ENGSpecification"))
        or ""
    )


def _product_packing(context: _ProductTemplateContext) -> str:
    return _optional_text(context.override.english_packing if context.override else None) or ""


def _product_unit(context: _ProductTemplateContext) -> str:
    if context.override is None:
        return ""
    return _optional_text(context.override.english_unit) or _optional_text(context.override.purchase_unit) or ""


def _write_header_row(sheet: Worksheet, row: int, headers: list[str]) -> None:
    fill = PatternFill("solid", fgColor="E5E7EB")
    for index, header in enumerate(headers, start=1):
        cell = sheet.cell(row, index, header)
        cell.font = Font(bold=True)
        cell.fill = fill


def _apply_print_settings(sheet: Worksheet, last_row: int) -> None:
    sheet.print_area = f"A1:H{last_row}"
    sheet.page_setup.orientation = "portrait"
    sheet.page_setup.paperSize = sheet.PAPERSIZE_A4
    sheet.page_setup.fitToWidth = 1
    sheet.page_setup.fitToHeight = 0
    sheet.sheet_properties.pageSetUpPr.fitToPage = True
    sheet.sheet_view.showGridLines = False
    sheet.freeze_panes = "A11" if sheet.title == "DOCUMENT" else "A4"


def _autosize(sheet: Worksheet) -> None:
    for column_index, column_cells in enumerate(sheet.columns, start=1):
        max_length = max(len(str(cell.value or "")) for cell in column_cells)
        sheet.column_dimensions[get_column_letter(column_index)].width = min(max(max_length + 2, 10), 42)


def _file_token(value: str) -> str:
    normalized = re.sub(r"[^A-Za-z0-9._-]+", "-", value.strip())
    return normalized.strip("-") or "document"


def _optional_text(value: Any) -> str | None:
    normalized = str(value).strip() if value is not None else ""
    return normalized or None


def _required_text(value: Any, field_name: str) -> str:
    normalized = _optional_text(value)
    if normalized is None:
        raise ProductTemplateDocumentError(f"{field_name} is required")
    return normalized


def _format_decimal(value: Decimal) -> str:
    return format(value.normalize(), "f") if value == value.to_integral() else format(value, "f")


def _format_money(value: Decimal) -> str:
    return format(value.quantize(Decimal("0.01")), "f")


def _num(value: Decimal) -> int | float:
    if value == value.to_integral():
        return int(value)
    return float(value)
