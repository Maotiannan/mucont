from __future__ import annotations

from collections import Counter
import base64
import hashlib
import time
from copy import copy
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal
from io import BytesIO
from math import ceil
from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory
from typing import Any

from openpyxl import Workbook, load_workbook
from openpyxl.cell.cell import MergedCell
from openpyxl.styles import Alignment, Border, Font, Side
from openpyxl.utils import coordinate_to_tuple, get_column_letter
from openpyxl.worksheet.pagebreak import Break
from openpyxl.worksheet.worksheet import Worksheet
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from mu_contract_api.core.generation_metrics import emit_generation_timing, measure_generation_stage
from mu_contract_api.core.database import session_scope
from mu_contract_api.core.ids import new_compact_id
from mu_contract_api.modules.documents.models import GeneratedFileRecord
from mu_contract_api.modules.documents.renderers import _safe_file_stem
from mu_contract_api.modules.documents.pdf import convert_office_document_to_pdf
from mu_contract_api.modules.documents.schemas import RenderedDocument
from mu_contract_api.modules.file_storage.repository import claim_confirmed_upload_reference
from mu_contract_api.modules.shipments.invoice_dates import normalize_invoice_date
from mu_contract_api.modules.file_storage.schemas import FileOwner, PublishRequest
from mu_contract_api.modules.file_storage.service import (
    DurableFileService,
    PendingPublication,
    PublishedReplicaReceipt,
)
from mu_contract_api.modules.platform.storage import LocalStorageService
from mu_contract_api.modules.platform.models import DocumentJobRecord
from mu_contract_api.modules.platform.repository import (
    find_active_document_task,
    persist_document_task_summary,
    register_document_task_summary,
)
from mu_contract_api.modules.platform.document_tasks import (
    DocumentTaskFile,
    DocumentTaskSummary,
)
from mu_contract_api.modules.shipments.invoice_batches import (
    InvoiceBatchConflictError,
    InvoiceBatchNotFoundError,
    InvoiceBatchValidationError,
    ensure_invoice_customers_confirmed,
    ensure_invoice_freight_current,
    ensure_invoice_generation_slots,
    mark_invoice_generation_pending,
    preserve_invoice_order,
)
from mu_contract_api.modules.shipments.workflow_locks import lock_invoice_batch
from mu_contract_api.modules.shipments.invoice_document_model import (
    InvoiceBatchDocumentModel,
    InvoiceCustomerDocumentContext,
    InvoiceDocumentLine,
    InvoiceFreightSummaryLine,
    ordered_document_lines,
)
from mu_contract_api.modules.shipments.invoice_render_reuse import render_fingerprint, reusable_render
from mu_contract_api.modules.shipments.invoice_amounts import document_whole_dollars, invoice_amounts, order_fees
from mu_contract_api.modules.invoice_sync.snapshot import model_digest
from mu_contract_api.modules.invoice_sync.publications import publish_completed_generation
from mu_contract_api.modules.shipments.invoice_payment_display import InvoicePaymentDisplay
from mu_contract_api.modules.shipments.invoice_template_snapshot import decode_queued_template, queued_template, resolved_template
from mu_contract_api.modules.shipments.invoice_document_builder import build_invoice_document_model
from mu_contract_api.modules.shipments.models import (
    InvoiceBatchRecord,
    InvoiceCustomerFreightRecord,
    InvoiceDraftLineRecord,
    InvoiceFileSlotRecord,
    ShipmentRecord,
    ShipmentWorklistRowRecord,
)
from mu_contract_api.modules.shipments.workflow_schemas import (
    InvoiceBatchFileDownload,
    InvoiceBatchFileDownloadRequest,
    InvoiceBatchFileList,
    InvoiceBatchFileListRequest,
    InvoiceBatchFileOutput,
    InvoiceBatchGenerateRequest,
    InvoiceBatchGenerationResult,
    InvoiceBatchPackingDetailReplaceRequest,
)
from mu_contract_api.modules.shipments.workflow_state import (
    InvoiceEditState,
    InvoiceFileStatus,
    ShipmentOrderStatus,
    required_invoice_output_kinds,
)

XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
PDF_MIME = "application/pdf"
_TEMPLATE_PATH = Path(__file__).with_name("templates") / "commercial_invoice_template.xlsx"
_STAMP_PLACEHOLDER = "{此处放盖章图片}"
_PAYMENT_IMAGE_PLACEHOLDER = "{此处开始往下放收款信息图，单独一页}"
_STAMP_IMAGE_HEIGHT = 187
_STAMP_MAX_WIDTH = 260
_PAYMENT_IMAGE_MIN_HEIGHT = 500
_MARK_TEXT_KEYS = ("shipping_mark", "shippingMark", "mark", "mark_text", "markText")


@dataclass(frozen=True)
class RenderedPdfPath:
    file_name: str
    path: Path
    mime_type: str = PDF_MIME


@dataclass(frozen=True)
class _InvoiceBatchRenderPlan:
    id: str
    invoice_number: str
    confirmed_version: int


@dataclass(frozen=True)
class _InvoiceSlotRenderPlan:
    id: str
    invoice_batch_id: str
    version_number: int
    scope_key: str
    customer_id: str | None
    output_kind: str
    attempt_count: int
    render_date: str | None = None


@dataclass(frozen=True)
class _InvoiceSlotPublication:
    storage_path: str
    pending: PendingPublication
    receipt: PublishedReplicaReceipt


class InvoiceGenerationLeaseLost(RuntimeError):
    """A recovered worker has fenced this execution with a new slot attempt."""


def customer_file_names(context: InvoiceCustomerDocumentContext) -> dict[str, str]:
    context = context.for_rendering()
    prefix = _safe_file_stem(" ".join(_unique_text(context.order_numbers)) or context.invoice_number)
    return {
        "ci_xlsx": f"{prefix}_Commercial Invoice.xlsx",
        "inv_xlsx": f"{prefix} INV.xlsx",
        "pl_xlsx": f"{prefix} PL.xlsx",
        "pd_xlsx": f"{prefix} PD.xlsx",
        "customer_combined_pdf": f"{prefix}_Commercial Invoice.pdf",
    }


def general_file_names(invoice_number: str) -> dict[str, str]:
    return {
        "general_inv_xlsx": f"{invoice_number} INV.xlsx",
        "general_pl_xlsx": f"{invoice_number} PACKING LIST.xlsx",
        "general_pl_pdf": f"{invoice_number} PACKING LIST.pdf",
    }


def reserved_pd_source(context: InvoiceCustomerDocumentContext) -> dict[str, str | None]:
    line = context.lines[0] if context.lines else None
    return {
        "invoice_number": context.invoice_number,
        "order_no": line.order_no if line else None,
        "product_name": line.product_name if line else None,
        "specification_packing": line.packing if line else None,
        "image_path": line.image_path if line else None,
    }


def render_customer_inv_xlsx(context: InvoiceCustomerDocumentContext, *, template_content: bytes | None = None, payment: InvoicePaymentDisplay | None = None) -> RenderedDocument:
    context = context.for_rendering()
    workbook = _load_template_workbook(template_content)
    _keep_only_sheet(workbook, "INV")
    _populate_invoice_template(workbook["INV"], context, payment=payment)
    return _render_workbook(workbook, file_name=customer_file_names(context)["inv_xlsx"], context=context, kind="inv_xlsx")


def render_customer_pl_xlsx(context: InvoiceCustomerDocumentContext, *, template_content: bytes | None = None) -> RenderedDocument:
    context = context.for_rendering()
    workbook = _load_template_workbook(template_content)
    _populate_packing_list_template(workbook["PL"], context, inv_row_refs=None)
    _keep_only_sheet(workbook, "PL")
    return _render_workbook(workbook, file_name=customer_file_names(context)["pl_xlsx"], context=context, kind="pl_xlsx")


def render_customer_ci_xlsx(context: InvoiceCustomerDocumentContext, *, template_content: bytes | None = None, payment: InvoicePaymentDisplay | None = None) -> RenderedDocument:
    context = context.for_rendering()
    workbook = _load_template_workbook(template_content)
    _populate_invoice_template(workbook["INV"], context, payment=payment)
    # Keep the independent PL formulas and values, including saved results.
    _populate_packing_list_template(workbook["PL"], context, inv_row_refs=None)
    for sheet in list(workbook.worksheets):
        if sheet.title not in {"INV", "PL"}:
            workbook.remove(sheet)
    return _render_workbook(workbook, file_name=customer_file_names(context)["ci_xlsx"], context=context, kind="ci_xlsx")


def render_customer_pd_xlsx(context: InvoiceCustomerDocumentContext, *, template_content: bytes | None = None) -> RenderedDocument:
    context = context.for_rendering()
    workbook = _load_template_workbook(template_content)
    _keep_only_sheet(workbook, "PD")
    _populate_pd_template(workbook["PD"], context)
    return _render_workbook(
        workbook,
        file_name=customer_file_names(context)["pd_xlsx"],
        context=context,
        kind="pd_xlsx",
        extra_snapshot={"reserved_pd_source": reserved_pd_source(context)},
    )


def _render_customer_combined_workbook(context: InvoiceCustomerDocumentContext, *, template_content: bytes | None = None, payment: InvoicePaymentDisplay | None = None) -> Workbook:
    context = context.for_rendering()
    workbook = _load_template_workbook(template_content)
    inv_row_refs = _populate_invoice_template(workbook["INV"], context, payment=payment)
    _populate_packing_list_template(workbook["PL"], context, inv_row_refs=inv_row_refs)
    for sheet in list(workbook.worksheets):
        if sheet.title not in {"INV", "PL"}:
            workbook.remove(sheet)
    return workbook


def render_customer_document_set_pdf(
    context: InvoiceCustomerDocumentContext,
    *,
    output_dir: Path,
    template_content: bytes | None = None,
    payment: InvoicePaymentDisplay | None = None,
) -> RenderedPdfPath:
    file_name = customer_file_names(context)["customer_combined_pdf"]
    path = output_dir / file_name
    source_file_name = customer_file_names(context)["inv_xlsx"]
    source_content = _workbook_bytes(_render_customer_combined_workbook(context, template_content=template_content, payment=payment))
    converted = convert_office_document_to_pdf(
        file_name=source_file_name,
        content=source_content,
    )
    path.write_bytes(converted.content)
    return RenderedPdfPath(file_name=file_name, path=path)


def render_general_inv_xlsx(
    invoice_number: str,
    contexts: list[InvoiceCustomerDocumentContext],
    *,
    template_content: bytes | None = None,
    payments: dict[str, InvoicePaymentDisplay] | None = None,
) -> RenderedDocument:
    contexts = [context.for_rendering() for context in contexts]
    workbook = _load_template_workbook(template_content)
    context = _general_packing_list_context(invoice_number, contexts)
    _keep_only_sheet(workbook, "INV")
    _populate_general_invoice_template(workbook["INV"], context, contexts, payments=payments)
    return _render_workbook(
        workbook,
        file_name=general_file_names(invoice_number)["general_inv_xlsx"],
        context=context,
        kind="general_inv_xlsx",
    )


def render_general_pl_xlsx(
    invoice_number: str,
    contexts: list[InvoiceCustomerDocumentContext],
    *,
    template_content: bytes | None = None,
) -> RenderedDocument:
    contexts = [context.for_rendering() for context in contexts]
    workbook = _load_template_workbook(template_content)
    context = _general_packing_list_context(invoice_number, contexts)
    _populate_general_packing_list_template(workbook["PL"], invoice_number, contexts)
    _keep_only_sheet(workbook, "PL")
    file_name = general_file_names(invoice_number)["general_pl_xlsx"]
    return _render_workbook(
        workbook,
        file_name=file_name,
        context=context,
        kind="general_pl_xlsx",
        storage_prefix=f"generated/invoice-batches/{invoice_number}",
    )


def render_general_pl_pdf(
    invoice_number: str,
    contexts: list[InvoiceCustomerDocumentContext],
    *,
    output_dir: Path,
    template_content: bytes | None = None,
) -> RenderedPdfPath:
    source = render_general_pl_xlsx(invoice_number, contexts, template_content=template_content)
    file_name = general_file_names(invoice_number)["general_pl_pdf"]
    converted = convert_office_document_to_pdf(file_name=source.file_name, content=source.content)
    path = output_dir / file_name
    path.write_bytes(converted.content)
    return RenderedPdfPath(file_name=file_name, path=path)


def generate_invoice_batch_files(
    payload: InvoiceBatchGenerateRequest,
    *,
    session_factory: sessionmaker[Session],
    storage: LocalStorageService,
    file_service: DurableFileService,
    require_credit_insurance: bool = False,
    correction_id: str | None = None,
    prepayment_enabled: bool = False,
) -> InvoiceBatchGenerationResult:
    info = session_factory.kw.get("info", {})
    if info.get("staff"):
        if not info.get("invoice_issue"):
            raise InvoiceBatchValidationError("无发票签发权限")
        payload = payload.model_copy(update={"actor_account_id":info["actor_id"], "background":True})
    marks = None
    marks_prepared = True
    if correction_id is None:
        with session_factory() as session:
            batch = _get_batch(session,payload.invoice_batch_id)
            active = find_active_document_task(session,f"invoice:invoice_batch:{batch.id}:{batch.confirmed_version}")
            customer_ids = set(session.scalars(select(InvoiceDraftLineRecord.customer_id).where(InvoiceDraftLineRecord.invoice_batch_id==batch.id)))
        marks_prepared = not active or not customer_ids
        if not active and customer_ids:
            from mu_contract_api.modules.customers.master_marks import generation_marks

            # A billing identity must be confirmed before issue. Raw local keys
            # deliberately carry no ORDER NO or source-PI recovery permission.
            marks = generation_marks(customer_ids, session_factory=session_factory)
    timing = {}
    started = time.perf_counter()
    try:
        with measure_generation_stage(timing, "prepare_seconds" if payload.background else "total_seconds"):
            result = _generate_invoice_batch_files(payload, session_factory=session_factory,
                storage=storage, file_service=file_service, timing=timing,
                require_credit_insurance=require_credit_insurance, correction_id=correction_id, prepayment_enabled=prepayment_enabled, master_marks=marks, marks_prepared=marks_prepared)
    except Exception:
        emit_generation_timing("invoice", None, timing, outcome="failed")
        raise
    timing["total_seconds"] = time.perf_counter() - started
    emit_generation_timing("invoice", (result.task or {}).get("task_id"), timing,
        outcome=("queued" if (result.task or {}).get("status") in {"queued", "running"}
                 else "succeeded" if (result.task or {}).get("status") == "succeeded" else "failed"))
    return result


def _generate_invoice_batch_files(payload, *, session_factory, storage, file_service, timing, require_credit_insurance=False,
                                 correction_id=None, prepayment_enabled=False, master_marks=None, marks_prepared=True):
    with session_scope(session_factory) as session:
        batch = _get_batch(session, payload.invoice_batch_id, for_update=True)
        correction = None
        cancelling = bool((batch.header_snapshot or {}).get("line_removal_intent", {}).get("cancel_invoice"))
        if cancelling and session.scalar(select(InvoiceDraftLineRecord.id).where(InvoiceDraftLineRecord.invoice_batch_id == batch.id).limit(1)):
            raise InvoiceBatchValidationError("取消发票意图与当前明细不一致")
        if correction_id is not None:
            from mu_contract_api.modules.shipments.invoice_document_corrections import correction_slots

            try:
                correction = correction_slots(session, batch, correction_id)
            except ValueError as exc:
                raise InvoiceBatchValidationError(str(exc)) from exc
        if require_credit_insurance and correction is None and not cancelling:
            from mu_contract_api.modules.collaboration.credit_v2 import valid_selection
            if not valid_selection((batch.header_snapshot or {}).get("credit_insurance")):
                raise InvoiceBatchValidationError("请先在发票目录选择有效信保抬头，再生成文件；已有文件不受影响")
        if correction is None:
            ensure_invoice_customers_confirmed(session, batch.id)
        if batch.confirmed_version is None:
            raise InvoiceBatchValidationError("发票尚未确认，不能生成文件")
        if (
            batch.edit_state == InvoiceEditState.DIRTY.value
            or batch.working_version != batch.confirmed_version
        ):
            raise InvoiceBatchValidationError("发票有未确认修改，请先保存并确认发票后再生成文件")
        if not (batch.invoice_number or "").strip():
            raise InvoiceBatchValidationError("请先填写发票号并保存发票，再生成文件")
        if payload.scope_key is not None and payload.confirmed_version != batch.confirmed_version:
            raise InvoiceBatchConflictError("发票确认版本已变化，请刷新后重新生成")
        active = find_active_document_task(session,
            f"invoice:invoice_batch:{batch.id}:{batch.confirmed_version}")
        if active is not None:
            active_record = session.get(DocumentJobRecord, active.task_id)
            active_scope = (active_record.payload_snapshot or {}).get("invoice_target_scope") if active_record else None
            active_correction = (active_record.payload_snapshot or {}).get("presentation_correction_id") if active_record else None
            if payload.scope_key != active_scope or active_correction != correction_id:
                raise InvoiceBatchConflictError("该发票已有其他范围的文件正在生成，请完成后重试")
            emit_generation_timing("invoice", active.task_id, {}, outcome="duplicate")
            return InvoiceBatchGenerationResult(files=[], batch_status=batch.status, task=active.to_dict())
        if correction is None and not cancelling and not marks_prepared:
            raise InvoiceBatchConflictError("上一任务刚完成，请重新点击生成以读取最新客户唛头")
        if correction is None and not cancelling:
            _ensure_freight_allocations(session, batch)
            session.flush()
            ensure_invoice_freight_current(session, batch)
        document_model = (InvoiceBatchDocumentModel(invoice_batch_id=batch.id, invoice_number=batch.invoice_number,
            confirmed_version=batch.confirmed_version) if cancelling else _generation_document_model(session, batch))
        if master_marks is not None:
            from mu_contract_api.modules.customers.master_marks import project_invoice_model
            if set(master_marks) != {context.customer_id for context in document_model.customers}:
                raise InvoiceBatchConflictError("读取唛头时发票客户已变化，请重新生成")
            if session.info.get("staff") and any(
                context.muledger_customer_id and context.muledger_customer_id != master_marks[context.customer_id].customer_id
                for context in document_model.customers
            ):
                raise InvoiceBatchConflictError("发票客户与签发时核实的客户不一致，请重新确认客户")
            document_model = project_invoice_model(document_model,master_marks)
        if cancelling:
            from mu_contract_api.modules.shipments.invoice_line_removal import last_applied_publication
            if last_applied_publication(session, batch.id) is None:
                # No Ledger invoice exists. Do not manufacture a zero-value invoice.
                from mu_contract_api.modules.invoice_sync.prepayment_workflow import unfinished_funding_jobs
                if unfinished_funding_jobs(session, batch.id):
                    raise InvoiceBatchConflictError("尚有未结束的预付款任务，请先等待取消或完成")
                from mu_contract_api.modules.shipments.invoice_line_removal import complete_invoice_cancellation
                complete_invoice_cancellation(session, batch, {"local_only": True, "at": _now()})
                return InvoiceBatchGenerationResult(files=[], batch_status=batch.status, task=None)
        if (batch.header_snapshot or {}).get("invoice_cancelled"):
            raise InvoiceBatchValidationError("这张发票已经取消入账")
        funding = None
        if (batch.header_snapshot or {}).get("requires_shared_v3") and not prepayment_enabled:
            raise InvoiceBatchValidationError("共享出货必须使用 V3 资金核验，不能降级生成")
        if cancelling or prepayment_enabled or (batch.header_snapshot or {}).get('prepayment_plan'):
            from mu_contract_api.modules.invoice_sync.prepayment_workflow import freeze_payment_intent
            funding = freeze_payment_intent(session, batch, document_model)
            from mu_contract_api.modules.invoice_sync.prepayment_contract import financial_hash
            previous = funding.get('previous_plan')
            if payload.scope_key is not None and (not previous or previous['state'] != 'APPLIED'
                    or previous['financialHash'] != financial_hash(funding['snapshot'])):
                raise InvoiceBatchValidationError('本票付款快照尚未确认或应收已变，请先生成全部文件，再按客户重新生成')
            if payload.scope_key is not None and correction is None:
                existing = session.execute(select(InvoiceFileSlotRecord, GeneratedFileRecord)
                    .join(GeneratedFileRecord, GeneratedFileRecord.id == InvoiceFileSlotRecord.generated_file_id)
                    .where(InvoiceFileSlotRecord.invoice_batch_id == batch.id,
                           InvoiceFileSlotRecord.version_number == batch.confirmed_version)).all()
                kinds = required_invoice_output_kinds(customer_count=len(document_model.customers))
                required = {(c.customer_id, kind) for c in document_model.customers for kind in kinds.customer_blocking}
                required.update(('general', kind) for kind in kinds.general_blocking)
                verified = {(slot.scope_key, slot.output_kind) for slot, file in existing
                    if (file.snapshot or {}).get('invoice_input_sha256') == model_digest(document_model)
                    and (file.snapshot or {}).get('payment_plan') == previous['plan']
                    and (file.snapshot or {}).get('payment_state') == 'applied'}
                if not required.issubset(verified):
                    raise InvoiceBatchValidationError('当前版本尚未生成完整文件，请先生成全部文件，再按客户重新生成')
            if correction is not None:
                if not previous or previous['state'] != 'APPLIED' or previous['financialHash'] != financial_hash(funding['snapshot']):
                    raise InvoiceBatchValidationError('付款计划尚未入账，暂不能进行文件文字修正')
                funding = {**funding, 'state': 'ready', 'plan': previous, 'publication_required': False}

        valid_scopes = {context.customer_id for context in document_model.customers}
        if len(valid_scopes) > 1:
            valid_scopes.add("general")
        if payload.scope_key is not None and payload.scope_key not in valid_scopes:
            raise InvoiceBatchValidationError("生成目标不属于当前发票确认版本")
        if correction is None and not cancelling:
            ensure_invoice_generation_slots(session, batch,
                customer_ids=[context.customer_id for context in document_model.customers], now=_now(),
                scope_key=payload.scope_key)
        slots = [] if cancelling else _current_generation_slots(session, batch, include_legacy_general=correction is not None)
        if correction is not None:
            ids = {s["id"] for s in correction["slots"]}
            slots = [s for s in slots if s.id in ids]
            completed = {file.id for file in session.scalars(select(GeneratedFileRecord).where(
                GeneratedFileRecord.id.in_([s.generated_file_id for s in slots if s.generated_file_id]),
                GeneratedFileRecord.snapshot["presentation_correction_id"].as_string() == correction_id)).all()}
            slots = [s for s in slots if s.generated_file_id not in completed]
            if not slots:
                return InvoiceBatchGenerationResult(files=[], batch_status=batch.status, task=None)
        # Explicit source PD and operator-uploaded PD are already immutable
        # outputs. Normal invoice generation must not replace them with a blank.
        selected_pd_ids = set(session.scalars(select(GeneratedFileRecord.id).where(
            GeneratedFileRecord.id.in_([slot.generated_file_id for slot in slots if slot.output_kind == "pd_xlsx"]),
            GeneratedFileRecord.snapshot["source"].as_string().in_(["durable_upload", "collaboration_packing"]))).all())
        slots = [slot for slot in slots if not (slot.output_kind == "pd_xlsx" and slot.status == InvoiceFileStatus.SUCCEEDED.value
            and slot.generated_file_id in selected_pd_ids)]
        if payload.scope_key is not None:
            slots = [slot for slot in slots if slot.scope_key == payload.scope_key and slot.output_kind != "pd_xlsx"]
        with measure_generation_stage(timing, "template_seconds"):
            if cancelling:
                template_content = b""
                template_source = {"sha256": hashlib.sha256(b"").hexdigest()}
                frozen_template = {}
            elif payload.background:
                frozen_template = queued_template(session, batch, read_current=_TEMPLATE_PATH.read_bytes)
                template_content = None
                template_source = {"sha256": frozen_template["sha256"]}
            else:
                template_content = resolved_template(session, batch, file_service=file_service,
                    read_current=_TEMPLATE_PATH.read_bytes, actor_account_id=payload.actor_account_id)
                template_source = {"sha256": hashlib.sha256(template_content).hexdigest()}
        batch_plan = _InvoiceBatchRenderPlan(
            id=batch.id,
            invoice_number=batch.invoice_number or batch.id,
            confirmed_version=batch.confirmed_version,
        )
        slot_plans = [
            _InvoiceSlotRenderPlan(
                id=slot.id,
                invoice_batch_id=slot.invoice_batch_id,
                version_number=slot.version_number,
                scope_key=slot.scope_key,
                customer_id=slot.customer_id,
                output_kind=slot.output_kind,
                attempt_count=slot.attempt_count + 1,
                render_date=(correction.get("render_dates") or {}).get(slot.id) if correction else None,
            )
            for slot in slots
        ]
        task = DocumentTaskSummary(
            task_id=new_compact_id("docjob"), task_type="invoice",
            object_type="invoice_batch", object_id=batch_plan.id,
            input_version=str(batch_plan.confirmed_version),
            idempotency_key=f"invoice:invoice_batch:{batch_plan.id}:{batch_plan.confirmed_version}",
            status="queued" if payload.background else "running",
            execution_mode="background" if payload.background else "inline",
            current_phase="queued" if payload.background else "rendering",
            files=tuple(DocumentTaskFile(
                file_id=slot.id, output_kind=slot.output_kind,
                file_name=f"{slot.output_kind}-{slot.id}", status="queued" if payload.background else "running",
            ) for slot in slot_plans),
        )
        _record, created = register_document_task_summary(
            session, task, now=_now(),
            requested_by_account_id=payload.actor_account_id,
        )
        if not created:
            existing = DocumentTaskSummary.from_dict(
                _record.payload_snapshot["task_summary"]
            )
            return InvoiceBatchGenerationResult(
                files=[], batch_status=batch.status, task=existing.to_dict()
            )
        for slot in slots:
            slot.status = InvoiceFileStatus.RUNNING.value
            slot.attempt_count += 1
            slot.updated_at = _now()
        if any(slot.output_kind != "pd_xlsx" for slot in slots):
            mark_invoice_generation_pending(session, batch, now=_now())
        if cancelling:
            batch.header_snapshot = {**batch.header_snapshot, "line_removal_intent": {
                **batch.header_snapshot["line_removal_intent"], "task_id": task.task_id}}
        _record.payload_snapshot = {**_record.payload_snapshot, "invoice_target_scope": payload.scope_key,
                                    "presentation_correction_id": correction_id}
        _record.payload_snapshot = {**_record.payload_snapshot, "invoice_execution": {
                "schema": 1, "batch_plan": asdict(batch_plan),
                **({"staff_session_digest": session.info["staff_session_digest"]} if session.info.get("staff") else {}),
                "cancel_invoice": cancelling,
                "mark_sources": {identity: mark.metadata() for identity,mark in (master_marks or {}).items()},
                **({"prepayment": funding} if funding else {}),
                "slot_plans": [asdict(slot) for slot in slot_plans],
                "document_model": document_model.model_dump(mode="json"),
                "template_sha256": template_source["sha256"],
                "presentation_correction_id": correction_id,
                "generation_metadata": {key: (batch.header_snapshot or {}).get(key) for key in
                    ("departure_date", "estimated_arrival_date", "release_date", "credit_insurance", "bill_of_lading_copy")},
                **({"queued_template": frozen_template} if payload.background else {}),
            }}
        if payload.background:
            return InvoiceBatchGenerationResult(files=[_slot_output(session, slot) for slot in slots],
                                                batch_status=batch.status, task=task.to_dict())

    return execute_invoice_render_plan(payload=payload, batch_plan=batch_plan, slot_plans=slot_plans,
        document_model=document_model, template_content=template_content, task=task,
        session_factory=session_factory, storage=storage, file_service=file_service, correction_id=correction_id)


def execute_invoice_render_plan(*, payload, batch_plan, slot_plans, document_model, template_content,
                                task, session_factory, storage, file_service, max_files=None,
                                correction_id=None) -> InvoiceBatchGenerationResult:
    """Shared inline/worker executor. Renderers and frozen inputs are unchanged."""
    timing = {"file_count": 0}
    started = time.perf_counter()
    from mu_contract_api.modules.invoice_sync.prepayment_workflow import prepare_generation_payments, display_payments
    funding = prepare_generation_payments(task.task_id, session_factory=session_factory)
    payments = display_payments(funding)
    contexts = {context.customer_id: context for context in document_model.customers}
    template_source = {"sha256": hashlib.sha256(template_content).hexdigest(),
                       "confirmed_version": batch_plan.confirmed_version}

    # Two independent buyers may retain the same source ORDER NO. Keep the
    # document labels intact but isolate their files within this generation.
    names = {key:customer_file_names(c) for key,c in contexts.items()}
    counts = Counter(group["ci_xlsx"].casefold() for group in names.values())
    suffixes = {key:index for index,(key,group) in enumerate(names.items(),1)
                if counts[group["ci_xlsx"].casefold()] > 1}
    processed = 0
    for slot_plan in slot_plans:
        if any(file.file_id == slot_plan.id and file.status in {"succeeded", "failed", "cancelled"} for file in task.files):
            continue
        if max_files is not None and processed >= max_files:
            break
        processed += 1
        try:
            render_contexts = {key:context.model_copy(update={"invoice_date":slot_plan.render_date})
                if slot_plan.render_date and not context.invoice_date else context for key,context in contexts.items()}
            with session_scope(session_factory) as session:
                _validate_render_attempt(session, batch_plan, slot_plan)
            fingerprint = render_fingerprint(slot_plan, contexts=render_contexts,
                template_sha256=template_source["sha256"], payments=payments)
            with measure_generation_stage(timing, "storage_seconds"):
                rendered = reusable_render(slot_plan, fingerprint=fingerprint,
                    session_factory=session_factory, file_service=file_service)
            if rendered is None:
                with measure_generation_stage(timing, "render_seconds"):
                    rendered = _render_slot(slot_plan, batch=batch_plan, contexts=render_contexts,
                        output_dir=storage.root, template_content=template_content, **({"payments": payments} if payments else {}))
            else:
                timing["reused_file_count"] = timing.get("reused_file_count", 0) + 1
            if (slot_plan.scope_key in suffixes or rendered.snapshot.get('customer_filename_suffix')) and slot_plan.scope_key in names and slot_plan.output_kind in names[slot_plan.scope_key]:
                # Always start from the business name, even for a reused prior render.
                rendered.file_name = names[slot_plan.scope_key][slot_plan.output_kind]
                rendered.snapshot.pop("customer_filename_suffix",None)
                if index := suffixes.get(slot_plan.scope_key):
                    rendered.snapshot["customer_filename_suffix"] = index
                    stem, ext = rendered.file_name.rsplit(".", 1)
                    rendered.file_name = f"{stem} ({index}).{ext}"
                rendered.storage_path = str(PurePosixPath(rendered.storage_path).with_name(rendered.file_name))
            rendered.snapshot = {
                **rendered.snapshot,
                "render_fingerprint": fingerprint,
                "invoice_input_sha256": model_digest(document_model),
                "generation_task_id": task.task_id,
                **({'payment_plan': funding['plan']['plan'], 'payment_state': 'awaiting_ledger'
                    if funding.get('publication_required', True) else 'applied'} if funding else {}),
                "document_source": document_model.source_manifest(),
                "template_source": template_source,
                **({"presentation_correction_id": correction_id} if correction_id else {}),
                **({"presentation_render_date":slot_plan.render_date} if slot_plan.render_date else {}),
            }
            with session_scope(session_factory) as session:
                _validate_render_attempt(session, batch_plan, slot_plan)
            with measure_generation_stage(timing, "storage_seconds"):
                publication = _publish_rendered_invoice_slot(
                    slot=slot_plan,
                    batch=batch_plan,
                    rendered=rendered,
                    actor_account_id=payload.actor_account_id,
                    file_service=file_service,
                    session_factory=session_factory,
                )
            with measure_generation_stage(timing, "transaction_seconds"), session_scope(session_factory) as session:
                batch, slot = _validate_render_attempt(session, batch_plan, slot_plan)
                _persist_rendered_invoice_slot(
                    session,
                    slot=slot,
                    batch=batch,
                    rendered=rendered,
                    actor_account_id=payload.actor_account_id,
                    publication=publication,
                    file_service=file_service,
                )
                file = _slot_output(session, slot)
                _refresh_batch_completion(session, batch)
                task = task.with_file(DocumentTaskFile(
                    file_id=slot.id, output_kind=slot.output_kind,
                    file_name=file.file_name or rendered.file_name, status="succeeded",
                    version_id=publication.pending.version_id, storage_object_id=publication.pending.storage_object_id,
                    downloadable=bool(file.version_id and file.storage_object_id) and (not funding or not funding.get('publication_required', True)),
                ))
                if funding and funding.get('publication_required', True) and task.status in {'succeeded', 'partial_success'}:
                    task = replace(task, status='running', current_phase='awaiting_ledger')
                persist_document_task_summary(session, task, now=_now(),
                                              requested_by_account_id=payload.actor_account_id)
                publish_completed_generation(session, batch=batch, task=task, model=document_model,
                                             correction_id=correction_id)
            timing["file_count"] += 1
        except Exception as exc:
            emit_generation_timing("invoice", task.task_id, timing, outcome="failed")
            with session_scope(session_factory) as session:
                # Match the batch-then-slot lock order used by generation and confirmation.
                lock_invoice_batch(session, batch_plan.id)
                slot = session.scalar(select(InvoiceFileSlotRecord).where(
                    InvoiceFileSlotRecord.id == slot_plan.id
                ).with_for_update())
                if payload.background and (slot is None or slot.attempt_count != slot_plan.attempt_count):
                    raise InvoiceGenerationLeaseLost("本次后台执行已由恢复任务接管") from exc
                if slot is not None and slot.attempt_count == slot_plan.attempt_count:
                    slot.status = InvoiceFileStatus.FAILED.value
                    slot.error_message = _invoice_file_error_message(exc)
                    slot.updated_at = _now()
                superseded = isinstance(exc, (InvoiceBatchConflictError, InvoiceBatchNotFoundError))
                task = task.with_file(DocumentTaskFile(
                    file_id=slot_plan.id, output_kind=slot_plan.output_kind,
                    file_name=f"{slot_plan.output_kind}-{slot_plan.id}",
                    status="cancelled" if superseded else "failed",
                    error_code="superseded" if superseded else "generation_failed",
                    error_summary=_invoice_file_error_message(exc), retryable=not superseded,
                ))
                persist_document_task_summary(session, task, now=_now(),
                                              requested_by_account_id=payload.actor_account_id)

    timing["total_seconds"] = time.perf_counter() - started
    emit_generation_timing("invoice", task.task_id, timing,
        outcome="succeeded" if task.status == "succeeded" else "queued" if task.status == "running" else "failed")
    with session_scope(session_factory) as session:
        batch = session.get(InvoiceBatchRecord, payload.invoice_batch_id)
        if batch is None:
            return InvoiceBatchGenerationResult(
                files=[],
                batch_status="deleted",
                task=task.to_dict(),
            )
        batch = _get_batch(session, payload.invoice_batch_id, for_update=True)
        # The receipt consumer takes the same root lock and can complete this
        # task while rendering is between transactions. Discard the local task
        # copy before deciding whether to put it back in the queue.
        job = session.scalar(select(DocumentJobRecord).where(DocumentJobRecord.id == task.task_id)
            .with_for_update().execution_options(populate_existing=True))
        task = DocumentTaskSummary.from_dict(job.payload_snapshot["task_summary"])
        _refresh_batch_completion(session, batch)
        completed_publication = publish_completed_generation(session, batch=batch, task=task, model=document_model,
                                     correction_id=correction_id)
        if funding and completed_publication is not None and completed_publication.delivery_state in {'pending', 'sending', 'retry'}:
            task = replace(task, status='running', current_phase='awaiting_ledger')
            persist_document_task_summary(session, task, now=_now(),
                                          requested_by_account_id=payload.actor_account_id)
        slots_by_id = {
            slot.id: slot
            for slot in session.scalars(
                select(InvoiceFileSlotRecord).where(
                    InvoiceFileSlotRecord.id.in_([slot.id for slot in slot_plans])
                )
            ).all()
        }
        generated = [
            _slot_output(session, slots_by_id[slot.id])
            for slot in slot_plans
            if slot.id in slots_by_id
        ]
        if (max_files is not None and task.status == "running" and task.current_phase != 'awaiting_ledger'
                and any(file.status in {'queued', 'running'} for file in task.files)):
            job = session.scalar(select(DocumentJobRecord).where(DocumentJobRecord.id == task.task_id).with_for_update())
            expected = {slot.id: slot.attempt_count for slot in slot_plans}
            actual = {slot["id"]: slot["attempt_count"] for slot in
                      job.payload_snapshot.get("invoice_execution", {}).get("slot_plans", [])} if job else {}
            if actual != expected:
                raise InvoiceGenerationLeaseLost("本次后台执行已由恢复任务接管")
            task = task.transition("running", current_phase="queued")
            persist_document_task_summary(session, task, now=_now(),
                requested_by_account_id=payload.actor_account_id)
        return InvoiceBatchGenerationResult(
            files=generated,
            batch_status=batch.status,
            task=task.to_dict(),
        )


def resume_invoice_generation(task_id: str, *, session_factory, storage, file_service, max_files=None):
    """Caller owns the cross-process execution lock; only persisted queued plans run."""
    from mu_contract_api.modules.invoice_sync.prepayment_workflow import prepare_generation_payments
    # Funding recovery must see a superseded source before slot validation raises.
    # This call releases its short transactions before any Ledger HTTP request.
    prepare_generation_payments(task_id, session_factory=session_factory)
    with session_scope(session_factory) as session:
        job = session.get(DocumentJobRecord, task_id)
        if job is None or job.status not in {"queued", "running"}:
            return None
        # A queued-job query does not grant ownership of its old JSON snapshot.
        # ACK may win the root lock after this read; refresh the job only after
        # locking the batch so no stale RESERVED/task summary can overwrite it.
        batch = _get_batch(session, job.object_id, for_update=True)
        job = session.scalar(select(DocumentJobRecord).where(DocumentJobRecord.id == task_id)
            .with_for_update().execution_options(populate_existing=True))
        if job is None or job.status not in {"queued", "running"}:
            return None
        saved = (job.payload_snapshot or {}).get("invoice_execution")
        if not isinstance(saved, dict) or saved.get("schema") != 1:
            return None
        task = DocumentTaskSummary.from_dict(job.payload_snapshot["task_summary"])
        plan = _InvoiceBatchRenderPlan(**saved["batch_plan"])
        slots = [_InvoiceSlotRenderPlan(**slot) for slot in saved["slot_plans"]]
        actor = job.requested_by_account_id
        # Validate all slot attempts with one batch lock and one slot query.
        current_slots = {slot.id: slot for slot in session.scalars(select(InvoiceFileSlotRecord).where(
            InvoiceFileSlotRecord.id.in_([slot.id for slot in slots])).with_for_update()).all()}
        for slot_plan in slots:
            slot = current_slots.get(slot_plan.id)
            if slot is None:
                raise InvoiceBatchNotFoundError("发票文件位不存在")
            if (batch.edit_state == InvoiceEditState.DIRTY.value
                or batch.working_version != plan.confirmed_version
                or batch.confirmed_version != plan.confirmed_version
                or slot.version_number != slot_plan.version_number
                or slot.attempt_count != slot_plan.attempt_count):
                raise InvoiceBatchConflictError("发票或生成任务已变化，请重新确认后生成文件")
        frozen = saved.get("queued_template", {})
        content = decode_queued_template(frozen) if "content_base64" in frozen else None
        if frozen.get("version_id") is not None:
            current = (batch.header_snapshot or {}).get("generation_template", {})
            if current.get("version_id") != frozen["version_id"]:
                raise InvoiceBatchConflictError("任务模板引用已变化，不能继续生成")
        timing = {}
        with measure_generation_stage(timing, "template_seconds"):
            template = b"" if saved.get("cancel_invoice") else resolved_template(session, batch, file_service=file_service,
                read_current=(lambda: content) if content is not None else _TEMPLATE_PATH.read_bytes,
                actor_account_id=actor, verified_content=content)
        if hashlib.sha256(template).hexdigest() != saved["template_sha256"]:
            raise InvoiceBatchConflictError("任务模板快照已变化，不能继续生成")
        timing["queue_seconds"] = max(0, (datetime.now(UTC) - datetime.fromisoformat(job.updated_at)).total_seconds())
        emit_generation_timing("invoice", task.task_id, timing, outcome="queued")
        model = InvoiceBatchDocumentModel.model_validate(saved["document_model"])
        if model.invoice_batch_id != plan.id or model.confirmed_version != plan.confirmed_version:
            raise InvoiceBatchConflictError("任务输入与确认版本不一致")
        if job.status == "running" and task.current_phase != "queued":
            # Fence an old process whose advisory connection died while it rendered.
            resumed = []
            completed = {file.file_id for file in task.files if file.status in {"succeeded", "failed", "cancelled"}}
            for slot_plan in slots:
                if slot_plan.id not in completed:
                    slot = current_slots[slot_plan.id]
                    slot.attempt_count += 1
                    slot.updated_at = _now()
                    slot_plan = replace(slot_plan, attempt_count=slot.attempt_count)
                resumed.append(slot_plan)
            slots = resumed
            job.payload_snapshot = {**job.payload_snapshot, "invoice_execution": {
                **saved, "slot_plans": [asdict(slot) for slot in slots],
            }}
        task = task.transition("running", current_phase="rendering")
        persist_document_task_summary(session, task, now=_now(), requested_by_account_id=actor)
    return execute_invoice_render_plan(payload=InvoiceBatchGenerateRequest(
        invoice_batch_id=plan.id, actor_account_id=actor, background=True), batch_plan=plan,
        slot_plans=slots, document_model=model, template_content=template, task=task,
        session_factory=session_factory, storage=storage, file_service=file_service, max_files=max_files,
        correction_id=saved.get("presentation_correction_id"))


def fail_invoice_generation(task_id: str, *, session_factory, expected_plans=None, error=None) -> None:
    """Finish an invalid queued plan without changing a newer slot execution."""
    from mu_contract_api.modules.invoice_sync.prepayment_client import PrepaymentError

    code, message = "generation_failed", "生成未完成，请检查模板和文件服务后重试。"
    from fastapi import HTTPException

    if isinstance(error, PrepaymentError):
        code, message = error.code, error.operator_message
    elif isinstance(error, HTTPException) and error.status_code in (401, 403):
        code, message = "authorization_changed", "签发授权已变更，请核实账号和客户权限"
    elif isinstance(error, HTTPException) and error.status_code == 409:
        code, message = "superseded", "签发资料已变更，请重新生成"
    with session_scope(session_factory) as session:
        job = session.get(DocumentJobRecord, task_id)
        if job is None or job.status not in {"queued", "running"}:
            return
        lock_invoice_batch(session, job.object_id)
        job = session.scalar(select(DocumentJobRecord).where(DocumentJobRecord.id == task_id)
            .with_for_update().execution_options(populate_existing=True))
        if job is None or job.status not in {"queued", "running"}:
            return
        saved = (job.payload_snapshot or {}).get("invoice_execution", {})
        task = DocumentTaskSummary.from_dict(job.payload_snapshot["task_summary"])
        plans = {slot["id"]: slot for slot in saved.get("slot_plans", [])}
        if expected_plans is not None and {key: value["attempt_count"] for key, value in plans.items()} != expected_plans:
            return  # A recovering worker has replaced this failing execution.
        for file in task.files:
            if file.status not in {"queued", "running"}:
                continue
            plan = plans.get(file.file_id, {})
            slot = session.scalar(select(InvoiceFileSlotRecord).where(
                InvoiceFileSlotRecord.id == file.file_id
            ).with_for_update())
            owned = (slot is not None and slot.attempt_count == plan.get("attempt_count")
                     and slot.version_number == plan.get("version_number"))
            if owned:
                slot.status = InvoiceFileStatus.FAILED.value
                slot.error_message = message
                slot.updated_at = _now()
            task = task.with_file(replace(file, status="failed" if owned else "cancelled",
                error_code=code if owned else "superseded",
                error_summary=message if owned else "任务已由新版本替代。",
                downloadable=False, retryable=owned))
        persist_document_task_summary(session, task, now=_now(),
                                      requested_by_account_id=job.requested_by_account_id)


def _validate_render_attempt(
    session: Session,
    plan: _InvoiceBatchRenderPlan,
    slot_plan: _InvoiceSlotRenderPlan,
) -> tuple[InvoiceBatchRecord, InvoiceFileSlotRecord]:
    batch = _get_batch(session, plan.id, for_update=True)
    slot = session.scalar(select(InvoiceFileSlotRecord).where(
        InvoiceFileSlotRecord.id == slot_plan.id
    ).with_for_update())
    if slot is None:
        raise InvoiceBatchNotFoundError("发票文件位不存在")
    if (
        batch.edit_state == InvoiceEditState.DIRTY.value
        or batch.working_version != plan.confirmed_version
        or batch.confirmed_version != plan.confirmed_version
        or slot.version_number != slot_plan.version_number
        or slot.attempt_count != slot_plan.attempt_count
    ):
        raise InvoiceBatchConflictError("发票或生成任务已变化，请重新确认后生成文件")
    return batch, slot


def _publish_rendered_invoice_slot(
    *,
    slot: _InvoiceSlotRenderPlan,
    batch: _InvoiceBatchRenderPlan,
    rendered: RenderedDocument,
    actor_account_id: str | None,
    file_service: DurableFileService,
    session_factory: sessionmaker[Session],
) -> _InvoiceSlotPublication:
    content_sha256 = hashlib.sha256(rendered.content).hexdigest()
    storage_path = _versioned_invoice_storage_path(
        invoice_batch_id=batch.id,
        version_number=slot.version_number,
        rendered_path=rendered.storage_path,
    )
    if slot.scope_key == "general_documents":
        folder, name = storage_path.rsplit("/", 1)
        storage_path = f"{folder}/general-documents/{name}"
    if rendered.snapshot.get('payment_plan'):
        folder, name = storage_path.rsplit('/', 1)
        storage_path = f"{folder}/{rendered.snapshot['generation_task_id']}/{name}"
    request = PublishRequest(
        logical_path=storage_path,
        file_name=rendered.file_name,
        content_type=rendered.mime_type,
        operation_scope=(
            f"invoice-batch:{batch.id}:v{slot.version_number}:"
            f"{slot.scope_key}:{slot.output_kind}"
        ),
        idempotency_key=(f"{slot.id}:{rendered.snapshot['generation_task_id']}:{content_sha256}"
                         if rendered.snapshot.get('payment_plan') else f"{slot.id}:{content_sha256}"),
        actor_account_id=actor_account_id,
        owner=FileOwner(
            object_type="invoice_batch",
            object_id=batch.id,
            role=slot.output_kind,
            link_key=f"v{slot.version_number}:{slot.scope_key}",
        ),
    )
    with file_service.prepare_stream(request, BytesIO(rendered.content)) as prepared:
        with session_scope(session_factory) as session:
            pending = file_service.prepare_pending_version(
                session,
                request=request,
                prepared=prepared,
            )
        receipt = file_service.publish_pending(pending, prepared=prepared)
    return _InvoiceSlotPublication(
        storage_path=storage_path,
        pending=pending,
        receipt=receipt,
    )


def _persist_rendered_invoice_slot(
    session: Session,
    *,
    slot: InvoiceFileSlotRecord,
    batch: InvoiceBatchRecord,
    rendered: RenderedDocument,
    actor_account_id: str | None,
    publication: _InvoiceSlotPublication,
    file_service: DurableFileService,
) -> None:
    generated_file = session.get(GeneratedFileRecord, slot.generated_file_id) if slot.generated_file_id else None
    if rendered.snapshot.get('payment_plan'):
        if generated_file is not None:
            previous = generated_file.snapshot or {}
            rendered.snapshot = {**rendered.snapshot, 'previous_published_file':
                previous.get('previous_published_file') if previous.get('payment_state') == 'awaiting_ledger'
                else {'generated_file_id': generated_file.id, 'output': _file_slot_output(slot, generated_file)
                    .model_copy(update={'status': InvoiceFileStatus.SUCCEEDED.value}).model_dump(mode='json')}}
        generated_file = None

    storage_path = publication.storage_path
    path_owner = session.scalar(
        select(GeneratedFileRecord).where(GeneratedFileRecord.storage_path == storage_path)
    )
    if path_owner is not None and (generated_file is None or path_owner.id != generated_file.id):
        raise InvoiceBatchValidationError("发票文件保存位置冲突，请重试当前版本")

    def persist_business(confirmed):
        confirmed.object.linked_object_type = "invoice_batch"
        confirmed.object.linked_object_id = batch.id
        record = generated_file
        with session.begin_nested():
            if record is None:
                record = GeneratedFileRecord(
                    id=new_compact_id("generated-file"),
                    output_kind=slot.output_kind,
                    object_type="invoice_batch",
                    object_id=batch.id,
                    version_number=slot.version_number,
                    file_name=rendered.file_name,
                    storage_path=storage_path,
                    storage_object_id=publication.pending.storage_object_id,
                    version_id=publication.pending.version_id,
                    mime_type=rendered.mime_type,
                    file_size=publication.pending.metadata.byte_size,
                    file_hash=publication.pending.metadata.sha256,
                    document_job_id=None,
                    snapshot=rendered.snapshot,
                    created_by_account_id=actor_account_id,
                    created_at=_now(),
                )
                session.add(record)
            else:
                record.output_kind = slot.output_kind
                record.object_type = "invoice_batch"
                record.object_id = batch.id
                record.version_number = slot.version_number
                record.file_name = rendered.file_name
                record.storage_path = storage_path
                record.storage_object_id = publication.pending.storage_object_id
                record.version_id = publication.pending.version_id
                record.mime_type = rendered.mime_type
                record.file_size = publication.pending.metadata.byte_size
                record.file_hash = publication.pending.metadata.sha256
                record.snapshot = rendered.snapshot
                record.created_by_account_id = actor_account_id
                record.created_at = _now()
            slot.generated_file_id = record.id
            slot.status = InvoiceFileStatus.SUCCEEDED.value
            slot.error_message = None
            slot.updated_at = _now()
            session.flush()
        return record

    file_service.finalize_generated_version(
        session,
        pending=publication.pending,
        receipt=publication.receipt,
        business_writer=persist_business,
    )


def _versioned_invoice_storage_path(
    *,
    invoice_batch_id: str,
    version_number: int,
    rendered_path: str,
) -> str:
    file_name = PurePosixPath(rendered_path).name
    return f"generated/invoice-batches/{invoice_batch_id}/v{version_number}/{file_name}"


def _invoice_file_error_message(exc: Exception) -> str:
    if isinstance(exc, IntegrityError):
        return "文件记录保存失败，请重试当前版本"
    return str(exc).strip() or "文件生成失败，请重试当前版本"


def list_invoice_batch_files(
    payload: InvoiceBatchFileListRequest,
    *,
    session_factory: sessionmaker[Session],
) -> InvoiceBatchFileList:
    with session_scope(session_factory) as session:
        batch = _get_batch(session, payload.invoice_batch_id)
        rows = session.execute(
            select(InvoiceFileSlotRecord, GeneratedFileRecord)
            .outerjoin(GeneratedFileRecord, GeneratedFileRecord.id == InvoiceFileSlotRecord.generated_file_id)
            .where(InvoiceFileSlotRecord.invoice_batch_id == batch.id)
            .order_by(InvoiceFileSlotRecord.version_number, InvoiceFileSlotRecord.scope_key, InvoiceFileSlotRecord.output_kind)
        ).all()
        from mu_contract_api.modules.shipments.general_document_tasks import current_file_output
        return InvoiceBatchFileList(files=[current_file_output(session, batch, slot, generated) for slot, generated in rows])


def replace_invoice_batch_customer_packing_detail(
    payload: InvoiceBatchPackingDetailReplaceRequest,
    *,
    actor_account_id: str,
    session_factory: sessionmaker[Session],
) -> InvoiceBatchFileOutput:
    with session_scope(session_factory) as session:
        batch = lock_invoice_batch(session, payload.invoice_batch_id)
        if batch is None:
            raise InvoiceBatchNotFoundError(f"发票批次不存在：{payload.invoice_batch_id}")
        if batch.confirmed_version is None:
            raise InvoiceBatchValidationError("发票尚未确认，不能替换 Packing Details")
        if batch.confirmed_version != payload.confirmed_version:
            raise InvoiceBatchConflictError("发票版本已变化，请刷新后重新上传 Packing Details")

        slots = session.scalars(
            select(InvoiceFileSlotRecord)
            .where(
                InvoiceFileSlotRecord.invoice_batch_id == batch.id,
                InvoiceFileSlotRecord.version_number == batch.confirmed_version,
                InvoiceFileSlotRecord.scope_key == payload.customer_id,
                InvoiceFileSlotRecord.customer_id == payload.customer_id,
                InvoiceFileSlotRecord.output_kind == "pd_xlsx",
            )
            .with_for_update()
        ).all()
        if not slots:
            raise InvoiceBatchNotFoundError("当前发票版本没有该客户的 Packing Details 文件位")
        if len(slots) != 1:
            raise InvoiceBatchConflictError("客户 Packing Details 文件位不唯一，请刷新后重试")
        slot = slots[0]

        owner_id = f"{batch.id}:{payload.customer_id}"
        claimed = claim_confirmed_upload_reference(
            session,
            reference=payload.durable_file_ref,
            actor_account_id=actor_account_id,
            expected_owner_type="invoice_batch_customer",
            expected_owner_ids={owner_id},
            allowed_upload_kinds={"packing_detail"},
            allowed_owner_roles={"packing_detail"},
        )
        if claimed.upload.owner_link_key != "current":
            raise InvoiceBatchValidationError("Packing Details 上传引用无效，请重新选择文件")
        if not claimed.version.file_name.lower().endswith(".xlsx") or claimed.version.content_type not in {
            XLSX_MIME,
            "application/octet-stream",
        }:
            raise InvoiceBatchValidationError("Packing Details 仅支持 XLSX 文件")

        generated = session.scalar(
            select(GeneratedFileRecord).where(
                GeneratedFileRecord.storage_path == claimed.object.storage_path
            )
        )
        if generated is not None and (
            generated.object_type != "invoice_batch"
            or generated.object_id != batch.id
            or generated.version_number != batch.confirmed_version
            or generated.output_kind != "pd_xlsx"
            or generated.snapshot.get("customer_id") != payload.customer_id
            or generated.snapshot.get("version_id") != claimed.version.id
        ):
            raise InvoiceBatchConflictError("上传文件已关联到其他业务记录")
        if generated is None:
            generated = GeneratedFileRecord(
                id=new_compact_id("generated-file"),
                output_kind="pd_xlsx",
                object_type="invoice_batch",
                object_id=batch.id,
                version_number=batch.confirmed_version,
                file_name=claimed.version.file_name,
                storage_path=claimed.object.storage_path,
                storage_object_id=claimed.object.id,
                version_id=claimed.version.id,
                mime_type=claimed.version.content_type or XLSX_MIME,
                file_size=claimed.version.byte_size,
                file_hash=claimed.version.sha256,
                document_job_id=None,
                snapshot={
                    "source": "durable_upload",
                    "customer_id": payload.customer_id,
                    "storage_object_id": claimed.object.id,
                    "version_id": claimed.version.id,
                },
                created_by_account_id=actor_account_id,
                created_at=_now(),
            )
            session.add(generated)
            session.flush()
        else:
            generated.storage_object_id = claimed.object.id
            generated.version_id = claimed.version.id

        if slot.generated_file_id != generated.id:
            slot.attempt_count += 1
            # Manual replacement wins explicitly. Clear only this customer's
            # active source selection, retaining old immutable records/audits.
            selections=dict((batch.header_snapshot or {}).get("packing_selections",{}))
            previous_selection=selections.pop(payload.customer_id,None)
            if previous_selection is not None:
                from mu_contract_api.modules.platform.audit import record_audit_event
                from mu_contract_api.modules.platform.repository import persist_audit_event
                from mu_contract_api.modules.platform.schemas import AuditEventInput
                event=record_audit_event(AuditEventInput(actor_account_id=actor_account_id,
                    action="invoice.packing.manual_replaced",object_type="invoice_batch",object_id=batch.id,
                    before={"packingSelection":previous_selection,"generatedFileId":slot.generated_file_id},
                    after={"customerId":payload.customer_id,"generatedFileId":generated.id,"versionId":claimed.version.id},
                    metadata={"source":"operator","customerId":payload.customer_id}),now=_now())
                persist_audit_event(session,event,record_id=new_compact_id("audit"))
            batch.header_snapshot={**(batch.header_snapshot or {}),"packing_selections":selections}
            batch.row_version += 1
            batch.updated_at = _now()
        slot.generated_file_id = generated.id
        slot.status = InvoiceFileStatus.SUCCEEDED.value
        slot.error_message = None
        slot.updated_at = _now()
        session.flush()
        return _slot_output(session, slot)


def download_invoice_batch_file(
    payload: InvoiceBatchFileDownloadRequest,
    *,
    session_factory: sessionmaker[Session],
    storage: LocalStorageService,
    file_service: DurableFileService | None = None,
) -> InvoiceBatchFileDownload:
    with session_scope(session_factory) as session:
        slot = session.get(InvoiceFileSlotRecord, payload.file_slot_id)
        if slot is None:
            raise InvoiceBatchNotFoundError("发票文件不存在")
        staff = session.info.get("staff")
        if staff and slot.output_kind in {"general_pi_xlsx","general_inv_xlsx"} and not (
            staff.allows("finance") and staff.allows("customer")
        ):
            raise InvoiceBatchNotFoundError("发票文件不存在")
        if slot.status != InvoiceFileStatus.SUCCEEDED.value or not slot.generated_file_id:
            raise InvoiceBatchValidationError("发票文件尚未生成成功")
        generated = session.get(GeneratedFileRecord, slot.generated_file_id)
        if generated is None:
            raise InvoiceBatchNotFoundError("发票文件元数据不存在")
        if (generated.snapshot or {}).get('payment_state') == 'awaiting_ledger':
            previous = (generated.snapshot or {}).get('previous_published_file') or {}
            generated = session.get(GeneratedFileRecord, previous.get('generated_file_id')) if previous.get('generated_file_id') else None
            if generated is None:
                raise InvoiceBatchValidationError('文件已生成，正在确认预付款入账，请稍后下载')
        if file_service is not None and generated.version_id:
            with file_service.open_verified(session, generated.version_id) as source:
                content = source.read()
        else:
            content = storage.read_file(generated.storage_path)
        return InvoiceBatchFileDownload(
            file_name=generated.file_name,
            mime_type=generated.mime_type,
            content=base64.b64encode(content).decode("ascii"),
            storage_object_id=generated.storage_object_id,
            version_id=generated.version_id,
        )


def _populate_invoice_sheet(sheet, context: InvoiceCustomerDocumentContext) -> None:
    sheet.append(["COMMERCIAL INVOICE"])
    sheet.append(["Invoice No.", context.invoice_number])
    sheet.append(["Customer", context.customer_name])
    sheet.append(["Order No.", " ".join(context.order_numbers)])
    sheet.append(["Item No.", "Description", "Quantity", "Unit", "Price", "Amount"])
    for line in context.lines:
        sheet.append(
            [
                line.item_no,
                line.product_name,
                float(line.quantity),
                line.unit,
                float(line.unit_price),
                float(line.quantity * line.unit_price),
            ]
        )


def _populate_packing_list_sheet(sheet, context: InvoiceCustomerDocumentContext) -> None:
    sheet.append(["PACKING LIST"])
    sheet.append(["Invoice No.", context.invoice_number])
    sheet.append(["Customer", context.customer_name])
    sheet.append(["Item No.", "Description", "Packing", "Quantity", "Packages", "G.W.", "N.W.", "CBM"])
    for line in context.lines:
        sheet.append(
            [
                line.item_no,
                line.product_name,
                line.packing,
                float(line.quantity),
                float(line.packages),
                float(line.gross_weight),
                float(line.net_weight),
                float(line.cbm),
            ]
        )


def _load_template_workbook(template_content: bytes | None = None) -> Workbook:
    return load_workbook(BytesIO(template_content) if template_content is not None else _TEMPLATE_PATH)


def _keep_only_sheet(workbook: Workbook, sheet_name: str) -> None:
    for sheet in list(workbook.worksheets):
        if sheet.title != sheet_name:
            workbook.remove(sheet)
    workbook.active = workbook.sheetnames.index(sheet_name)


def _populate_invoice_template(
    sheet: Worksheet,
    context: InvoiceCustomerDocumentContext,
    *, payment: InvoicePaymentDisplay | None = None,
) -> list[dict[str, int]]:
    order_text = "/".join(_unique_text(context.order_numbers))
    # These cells are authoring notes outside the template's A:H invoice body.
    for row in sheet.iter_rows(min_row=14, max_row=15, min_col=9, max_col=10):
        for cell in row:
            cell.value = None
    sheet["H1"] = context.invoice_number
    sheet["H2"] = order_text
    sheet["H3"] = context.invoice_date or _beijing_date()
    if any(str(area) == "G4:H4" for area in sheet.merged_cells.ranges):
        sheet.unmerge_cells("G4:H4")
    sheet["G4"]._style = copy(sheet["G3"]._style)
    sheet["H4"]._style = copy(sheet["H3"]._style)
    sheet["G4"] = "CONTAINER NO:"
    sheet["H4"] = context.container_no or ""
    _populate_invoice_customer_text(sheet, context)
    _set_multiline_cell(sheet, "G7", _shipping_mark(context), row_to_resize=9, base_height=sheet.row_dimensions[9].height or 15)

    dynamic_start = 15
    footer_start = 23
    row_templates = _line_row_templates(sheet, order_row=15, name_row=16, detail_row=17, max_col=10, blank_row=18)
    grouped_lines = _group_lines_by_order(context.lines)
    # Keep one deliberate spacer between each ORDER NO row and its first item.
    # This makes the order boundary readable when a customer has several orders.
    needed_rows = sum(2 + 3 * len(lines) for _, lines in grouped_lines)
    footer_row = _resize_dynamic_area(sheet, start_row=dynamic_start, footer_row=footer_start, needed_rows=needed_rows)

    row_refs, _ = _write_invoice_order_blocks(sheet, context.lines, dynamic_start, row_templates)
    amounts = invoice_amounts(context)
    freight = amounts.freight
    fees = _invoice_order_fees(context)
    total_amount = amounts.total
    sheet.cell(row=footer_row, column=1).value = "Freight charge"
    sheet.cell(row=footer_row, column=8).value = _excel_number(freight)
    sheet.cell(row=footer_row, column=8).number_format = '"US$"#,##0.00'
    _apply_top_border(sheet, footer_row, start_col=1, end_col=8)
    if fees:
        fee_template = _capture_row_template(sheet, footer_row, max_col=10)
        _resize_dynamic_area(sheet, start_row=footer_row + 1, footer_row=footer_row + 1, needed_rows=len(fees))
        _write_invoice_fee_rows(sheet, footer_row + 1, fees, fee_template)
    total_row = footer_row + len(fees) + 1
    sheet.cell(row=total_row, column=1).value = "TOTAL AMOUNT:"
    _set_cell_alignment(sheet.cell(row=total_row, column=1), wrap_text=False)
    amount_ranges = []
    if row_refs:
        amount_ranges.append(f"H{row_refs[0]['detail']}:H{row_refs[-1]['detail']}")
    amount_ranges.append(f"H{footer_row}:H{total_row - 1}")
    _write_document_total(sheet.cell(total_row, 8), amount_ranges)
    payment_rows = payment.rows(total_amount) if payment else []
    if payment_rows:
        _resize_dynamic_area(sheet, start_row=total_row + 1, footer_row=total_row + 1, needed_rows=len(payment_rows) + 1)
        last_row = _write_invoice_payment_rows(sheet, total_row, amount_ranges, payment_rows,
            _capture_row_template(sheet, footer_row, max_col=10))
    else:
        last_row = total_row
    say_cell = sheet.cell(row=last_row + 1, column=1)
    say_cell.value = f"SAY US DOLLARS {_amount_to_words(payment.remaining_amount if payment_rows else total_amount)} ONLY"
    _fit_merged_text_row(sheet, say_cell.row, end_col=8)
    _position_invoice_template_images_and_freight_summary(
        sheet,
        context,
        invoice_content_end=last_row + 1,
    )
    return row_refs


def _write_document_total(cell, amount_ranges: list[str]) -> None:
    # Keep the formula editable and in sync with document_whole_dollars.
    cell.value = f"=ROUND(ROUND(SUM({','.join(amount_ranges)}),2),0)"
    cell.number_format = '"US$"#,##0'


def _write_invoice_payment_rows(sheet, total_row, amount_ranges, rows, template):
    total_template = _capture_row_template(sheet, total_row, max_col=10)
    _unmerge_rows(sheet, total_row + 1, total_row + len(rows) + 1)
    for offset, (label, amount) in enumerate(rows, 1):
        row = total_row + offset
        _apply_row_template(sheet, row, template)
        _merge_row(sheet, row, 1, 4)
        sheet.cell(row, 1).value = label
        sheet.cell(row, 8).value = _excel_number(amount)
        sheet.cell(row, 8).number_format = '\"US$\"#,##0.00'
    balance_row = total_row + len(rows) + 1
    _apply_row_template(sheet, balance_row, total_template)
    _merge_row(sheet, balance_row, 1, 4)
    sheet.cell(balance_row, 1).value = "BALANCE DUE:"
    # Deduct from the original amounts. The printed gross total is already rounded.
    _write_document_total(sheet.cell(balance_row, 8), [*amount_ranges, f"H{total_row + 1}:H{balance_row - 1}"])
    return balance_row


def _populate_invoice_customer_text(sheet: Worksheet, context: InvoiceCustomerDocumentContext) -> None:
    # The saved name defaults to company, then person; manual invoice text wins.
    # Address and phone remain in the snapshot and are not printed in INV.
    sheet["B6"].value = context.customer_name


def _invoice_order_fees(context: InvoiceCustomerDocumentContext) -> list[tuple[str, Decimal]]:
    return order_fees(context)


def _write_invoice_fee_rows(sheet, row, fees, template):
    for offset, (order, amount) in enumerate(fees):
        _apply_row_template(sheet, row + offset, template)
        _merge_row(sheet, row + offset, 1, 4)
        sheet.cell(row + offset, 1).value = f"{order} {'FEE' if amount > 0 else 'DISCOUNT'}"
        sheet.cell(row + offset, 8).value = _excel_number(amount)


def _write_invoice_order_blocks(
    sheet: Worksheet,
    lines: list[InvoiceDocumentLine],
    row: int,
    row_templates: dict[str, dict[str, Any]],
    *, include_order_headers: bool = True,
) -> tuple[list[dict[str, int]], int]:
    """The same item rows and formulas serve customer INV and General INV."""
    row_refs: list[dict[str, int]] = []
    groups = _group_lines_by_order(lines) if include_order_headers else [("", lines)]
    for order_no, order_lines in groups:
        order_row = row
        if include_order_headers:
            _apply_row_template(sheet, row, row_templates["order"])
            _merge_row(sheet, row, 1, 8)
            sheet.cell(row=row, column=1).value = order_no
            _apply_order_row_borders(sheet, row, max_col=8)
            order_row = row
            row += 1

            _apply_blank_row(sheet, row, row_templates["blank"], max_col=10)
            _ensure_invoice_detail_vertical_borders(sheet, row)
            row += 1

        for line in order_lines:
            _apply_row_template(sheet, row, row_templates["name"])
            _merge_row(sheet, row, 1, 4)
            sheet.cell(row=row, column=1).value = line.product_name
            _fit_description_row(sheet, row)
            _remove_horizontal_borders(sheet, row, max_col=10)
            _apply_top_border(sheet, row, start_col=1, end_col=8)
            name_row = row
            row += 1

            _apply_row_template(sheet, row, row_templates["detail"])
            _merge_row(sheet, row, 1, 4)
            sheet.cell(row=row, column=1).value = line.packing or line.specification or ""
            _fit_description_row(sheet, row)
            sheet.cell(row=row, column=5).value = _excel_number(line.quantity)
            sheet.cell(row=row, column=6).value = line.unit
            sheet.cell(row=row, column=7).value = _excel_number(line.unit_price)
            sheet.cell(row=row, column=8).value = f"=E{row}*G{row}"
            _remove_horizontal_borders(sheet, row, max_col=10)
            _ensure_invoice_detail_vertical_borders(sheet, row)
            row_refs.append({"order": order_row, "name": name_row, "detail": row})
            row += 1

            _apply_blank_row(sheet, row, row_templates["blank"], max_col=10)
            _ensure_invoice_detail_vertical_borders(sheet, row)
            row += 1
    return row_refs, row


def _populate_general_invoice_template(
    sheet: Worksheet,
    display: InvoiceCustomerDocumentContext,
    contexts: list[InvoiceCustomerDocumentContext],
    *, payments: dict[str, InvoicePaymentDisplay] | None = None,
) -> None:
    selected = _largest_volume_context(contexts)
    for cells in sheet.iter_rows(min_row=14, max_row=15, min_col=9, max_col=10):
        for cell in cells:
            cell.value = None
    sheet["H1"] = display.invoice_number
    sheet["H2"] = "/".join(_unique_text(selected.order_numbers)) if selected else ""
    sheet["H3"] = display.invoice_date or _beijing_date()
    if "G4:H4" in {str(area) for area in sheet.merged_cells}:
        sheet.unmerge_cells("G4:H4")
    sheet["G4"]._style = copy(sheet["G3"]._style)
    sheet["H4"]._style = copy(sheet["H3"]._style)
    sheet["G4"] = "CONTAINER NO:"
    sheet["H4"] = display.container_no or ""
    sheet["B6"] = None
    _set_multiline_cell(sheet, "G7", _shipping_mark(selected) if selected else "", row_to_resize=9,
                        base_height=sheet.row_dimensions[9].height or 15)

    row_templates = _line_row_templates(sheet, order_row=15, name_row=16, detail_row=17, max_col=10, blank_row=18)
    footer_templates = [_capture_row_template(sheet, row, max_col=10) for row in (23, 24, 25)]
    blocks = _general_customer_runs(contexts)
    last_block = {block.customer_id: index for index, block in enumerate(blocks)}
    originals = {context.customer_id: context for context in contexts}
    payment_rows = {context.customer_id: payments[context.customer_id].rows(invoice_amounts(context).total)
        for context in contexts if payments and context.customer_id in payments}
    needed_rows = sum(
        sum(2 + 3 * len(lines) for _, lines in _group_lines_by_order(block.lines))
        for block in blocks
    ) + sum(3 + len(_invoice_order_fees(context)) + (len(payment_rows.get(context.customer_id, [])) + 1
        if payment_rows.get(context.customer_id) else 0) for context in contexts)
    # Replace the template's three totals rows as well; the stamp moves once
    # below the final customer, without leaving an unused footer behind.
    _resize_dynamic_area(sheet, start_row=15, footer_row=26, needed_rows=needed_rows)
    row = 15
    ranges: dict[str, list[tuple[int, int]]] = {}
    for index, block in enumerate(blocks):
        refs, row = _write_invoice_order_blocks(sheet, block.lines, row, row_templates)
        if refs:
            ranges.setdefault(block.customer_id, []).append((refs[0]["detail"], refs[-1]["detail"]))
        if index != last_block[block.customer_id]:
            continue
        context = originals[block.customer_id]
        fees = _invoice_order_fees(context)
        for offset, template in enumerate(footer_templates):
            target = row + offset + (len(fees) if offset else 0)
            _apply_row_template(sheet, target, template)
            _merge_row(sheet, target, 1, 8 if offset == 2 else 4)
        freight = _money(context.freight_allocation)
        sheet.cell(row, 1).value = "Freight charge"
        sheet.cell(row, 8).value = _excel_number(freight)
        sheet.cell(row, 8).number_format = '"US$"#,##0.00'
        _apply_top_border(sheet, row, start_col=1, end_col=8)
        if fees:
            _write_invoice_fee_rows(sheet, row + 1, fees, _capture_row_template(sheet, row, max_col=10))
        total_row = row + len(fees) + 1
        sheet.cell(total_row, 1).value = "TOTAL AMOUNT:"
        _set_cell_alignment(sheet.cell(total_row, 1), wrap_text=False)
        amount_ranges = [f"H{start}:H{end}" for start, end in ranges.get(block.customer_id, [])]
        amount_ranges.append(f"H{row}:H{total_row - 1}")
        _write_document_total(sheet.cell(total_row, 8), amount_ranges)
        total = invoice_amounts(context).total
        paid_rows = payment_rows.get(context.customer_id, [])
        if paid_rows:
            total = payments[context.customer_id].remaining_amount
            last_row = _write_invoice_payment_rows(sheet, total_row, amount_ranges, paid_rows, footer_templates[0])
            _apply_row_template(sheet, last_row + 1, footer_templates[2])
            _merge_row(sheet, last_row + 1, 1, 8)
        else:
            last_row = total_row
        sheet.cell(last_row + 1, 1).value = f"SAY US DOLLARS {_amount_to_words(total)} ONLY"
        _fit_merged_text_row(sheet, last_row + 1, end_col=8)
        row = last_row + 2

    payment = _find_template_image(sheet, min_height=_PAYMENT_IMAGE_MIN_HEIGHT)
    if payment is not None:
        sheet._images.remove(payment)
    _clear_cell_value(sheet, _PAYMENT_IMAGE_PLACEHOLDER)
    _position_stamp_image(sheet)
    sheet.row_breaks.brk = []
    _set_print_area_to_content(sheet, max_col=8)


def _packing_header_offset(sheet: Worksheet) -> int:
    """Frozen templates retain their own header/body layout on same-version retries."""
    return 2 if sheet["F6"].value == "CARRIER:" else 0


def _packing_date(value: str | None) -> str:
    try:
        normalized = normalize_invoice_date(value) or _beijing_date()
    except ValueError:
        # Already-frozen legacy input must remain downloadable/retryable.
        return value or _beijing_date()
    day = datetime.strptime(normalized, "%Y-%m-%d")
    months = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
    return f"{day.day:02d}/{months[day.month - 1]}/{day.year % 100:02d}"


def _populate_packing_header(sheet: Worksheet, context: InvoiceCustomerDocumentContext) -> None:
    sheet["H4"] = _packing_date(context.invoice_date)
    sheet["H5"] = context.container_no or ""
    sheet["H6"] = context.carrier or ""
    for coordinate in ("H3", "H5", "H6"):
        alignment = copy(sheet[coordinate].alignment)
        alignment.shrinkToFit = True
        sheet[coordinate].alignment = alignment


def _populate_packing_list_template(
    sheet: Worksheet,
    context: InvoiceCustomerDocumentContext,
    *,
    inv_row_refs: list[dict[str, int]] | None,
) -> None:
    header_offset = _packing_header_offset(sheet)
    order_text = "/".join(_unique_text(context.order_numbers))
    if inv_row_refs is None:
        sheet["H2"] = context.invoice_number
        sheet["H3"] = order_text
        sheet["H4"] = context.invoice_date or _beijing_date()
    else:
        sheet["H2"] = "=INV!H1"
        sheet["H3"] = "=INV!H2"
        sheet["H4"] = "=INV!H3"
    if header_offset:
        _populate_packing_header(sheet, context)
    _set_multiline_cell(sheet, f"A{9 + header_offset}", _shipping_mark(context), row_to_resize=9 + header_offset, base_height=sheet.row_dimensions[9 + header_offset].height or 21)
    sheet[f"E{9 + header_offset}"] = context.consignee or ""
    _set_cell_alignment(sheet[f"E{9 + header_offset}"], vertical="top", wrap_text=True)
    _fit_row_height_for_text(sheet, 9 + header_offset, str(sheet[f"E{9 + header_offset}"].value or ""), base_height=sheet.row_dimensions[9 + header_offset].height or 21, chars_per_line=55)

    dynamic_start = 12 + header_offset
    footer_start = 20 + header_offset
    row_templates = _line_row_templates(
        sheet, order_row=dynamic_start, name_row=dynamic_start + 1, detail_row=dynamic_start + 2, max_col=13, blank_row=dynamic_start + 3
    )
    grouped_lines = _group_lines_by_order(context.lines)
    needed_rows = sum(1 + 3 * len(lines) for _, lines in grouped_lines)
    footer_row = _resize_dynamic_area(sheet, start_row=dynamic_start, footer_row=footer_start, needed_rows=needed_rows)

    refs_by_line_id = _refs_by_line_id(context.lines, inv_row_refs)
    detail_rows: list[int] = []
    row = dynamic_start
    for order_no, lines in grouped_lines:
        first_ref = refs_by_line_id.get(lines[0].line_id) if lines else None
        _apply_row_template(sheet, row, row_templates["order"])
        _merge_row(sheet, row, 1, 10)
        sheet.cell(row=row, column=1).value = f"=INV!A{first_ref['order']}" if first_ref else order_no
        sheet.row_dimensions[row].height = _invoice_order_row_height(sheet)
        _apply_order_row_borders(sheet, row, max_col=10)
        row += 1

        for line in lines:
            ref = refs_by_line_id.get(line.line_id)
            _apply_row_template(sheet, row, row_templates["name"])
            _merge_row(sheet, row, 1, 4)
            sheet.cell(row=row, column=1).value = f"=INV!A{ref['name']}" if ref else line.product_name
            _fit_description_row(sheet, row, line.product_name)
            row += 1

            _apply_row_template(sheet, row, row_templates["detail"])
            _merge_row(sheet, row, 1, 4)
            sheet.cell(row=row, column=1).value = f"=INV!A{ref['detail']}" if ref else (line.packing or line.specification or "")
            _fit_description_row(sheet, row, line.packing or line.specification or "")
            sheet.cell(row=row, column=5).value = f"=INV!E{ref['detail']}" if ref else _excel_number(line.quantity)
            sheet.cell(row=row, column=6).value = f"=INV!F{ref['detail']}" if ref else line.unit
            sheet.cell(row=row, column=7).value = _excel_number(line.packages)
            sheet.cell(row=row, column=8).value = _excel_number(line.gross_weight)
            sheet.cell(row=row, column=9).value = _excel_number(line.net_weight)
            sheet.cell(row=row, column=10).value = _excel_number(line.cbm)
            sheet.cell(row=row, column=8).number_format = "#,##0"
            sheet.cell(row=row, column=9).number_format = "#,##0"
            sheet.cell(row=row, column=10).number_format = "#,##0.00"
            detail_rows.append(row)
            row += 1

            _apply_blank_row(sheet, row, row_templates["blank"], max_col=13)
            row += 1

    _merge_row(sheet, footer_row, 1, 4)
    sheet.cell(row=footer_row, column=6).value = "TOTAL:"
    _bold_row(sheet, footer_row, max_col=13)
    if detail_rows:
        sheet.cell(row=footer_row, column=7).value = f"=SUM(G{min(detail_rows)}:G{max(detail_rows)})"
        sheet.cell(row=footer_row, column=8).value = f"=SUM(H{min(detail_rows)}:H{max(detail_rows)})"
        sheet.cell(row=footer_row, column=9).value = f"=SUM(I{min(detail_rows)}:I{max(detail_rows)})"
        sheet.cell(row=footer_row, column=10).value = f"=SUM(J{min(detail_rows)}:J{max(detail_rows)})"
    else:
        for column in range(7, 11):
            sheet.cell(row=footer_row, column=column).value = 0
    sheet.cell(row=footer_row, column=8).number_format = "#,##0"
    sheet.cell(row=footer_row, column=9).number_format = "#,##0"
    sheet.cell(row=footer_row, column=10).number_format = "#,##0.00"
    total_packages = sum((line.packages for line in context.lines), Decimal("0"))
    package_words = _integer_to_words(int(total_packages.to_integral_value(rounding=ROUND_HALF_UP)))
    sheet.cell(row=footer_row + 1, column=1).value = f"PACKED IN {package_words} PACKAGES ONLY"
    _position_stamp_image(sheet)
    _remove_pl_outer_vertical_borders(sheet)
    _set_print_area_to_content(sheet, max_col=10)


def _populate_general_packing_list_template(
    sheet: Worksheet,
    invoice_number: str,
    contexts: list[InvoiceCustomerDocumentContext],
) -> None:
    header_offset = _packing_header_offset(sheet)
    selected_context = _largest_volume_context(contexts)
    display_context = _general_packing_list_context(invoice_number, contexts)
    selected_orders = "\n".join(_unique_text(selected_context.order_numbers if selected_context else []))
    selected_marks = _shipping_mark(selected_context) if selected_context is not None else ""

    sheet["H2"] = invoice_number
    if header_offset:
        sheet["H3"] = "/".join(_unique_text(selected_context.order_numbers if selected_context else []))
        _populate_packing_header(sheet, display_context)
    else:
        _set_multiline_cell(sheet, "H3", selected_orders, row_to_resize=3, base_height=sheet.row_dimensions[3].height or 30)
    sheet["H4"] = _packing_date(display_context.invoice_date) if header_offset else (display_context.invoice_date or _beijing_date())
    _set_multiline_cell(sheet, f"A{9 + header_offset}", selected_marks, row_to_resize=9 + header_offset, base_height=sheet.row_dimensions[9 + header_offset].height or 21)
    sheet[f"E{9 + header_offset}"] = display_context.consignee or ""
    _set_cell_alignment(sheet[f"E{9 + header_offset}"], vertical="top", wrap_text=True)
    _fit_row_height_for_text(sheet, 9 + header_offset, str(sheet[f"E{9 + header_offset}"].value or ""), base_height=sheet.row_dimensions[9 + header_offset].height or 21, chars_per_line=55)

    dynamic_start = 12 + header_offset
    footer_start = 20 + header_offset
    row_templates = _line_row_templates(
        sheet, order_row=dynamic_start, name_row=dynamic_start + 1, detail_row=dynamic_start + 2, max_col=13, blank_row=dynamic_start + 3
    )
    total_template = _capture_row_template(sheet, footer_start, max_col=13)
    packed_template = _capture_row_template(sheet, footer_start + 1, max_col=13)
    customer_blocks = _general_customer_runs(contexts)
    last_block = {context.customer_id:index for index, context in enumerate(customer_blocks)}
    needed_rows = sum(
        sum(1 + 3 * len(lines) for _, lines in _group_lines_by_order(context.lines))
        for context in customer_blocks
    ) + (2 if header_offset else 1) * len(last_block)
    footer_row = _resize_dynamic_area(sheet, start_row=dynamic_start, footer_row=footer_start, needed_rows=needed_rows)

    row = dynamic_start
    total_packages = Decimal("0")
    customer_ranges: dict[str, list[tuple[int, int]]] = {}
    for block_index, context in enumerate(customer_blocks):
        detail_rows: list[int] = []
        for order_no, lines in _group_lines_by_order(context.lines):
            _apply_row_template(sheet, row, row_templates["order"])
            _merge_row(sheet, row, 1, 10)
            sheet.cell(row=row, column=1).value = order_no
            sheet.row_dimensions[row].height = _invoice_order_row_height(sheet)
            _apply_order_row_borders(sheet, row, max_col=10)
            row += 1

            for line in lines:
                _apply_row_template(sheet, row, row_templates["name"])
                _merge_row(sheet, row, 1, 4)
                sheet.cell(row=row, column=1).value = line.product_name
                row += 1

                _apply_row_template(sheet, row, row_templates["detail"])
                _merge_row(sheet, row, 1, 4)
                sheet.cell(row=row, column=1).value = line.packing or line.specification or ""
                sheet.cell(row=row, column=5).value = _excel_number(line.quantity)
                sheet.cell(row=row, column=6).value = line.unit
                sheet.cell(row=row, column=7).value = _excel_number(line.packages)
                sheet.cell(row=row, column=8).value = _excel_number(line.gross_weight)
                sheet.cell(row=row, column=9).value = _excel_number(line.net_weight)
                sheet.cell(row=row, column=10).value = _excel_number(line.cbm)
                sheet.cell(row=row, column=7).number_format = "0"
                sheet.cell(row=row, column=8).number_format = "#,##0"
                sheet.cell(row=row, column=9).number_format = "#,##0"
                sheet.cell(row=row, column=10).number_format = "#,##0.00"
                detail_rows.append(row)
                total_packages += line.packages
                row += 1

                _apply_blank_row(sheet, row, row_templates["blank"], max_col=13)
                row += 1

        if detail_rows:
            customer_ranges.setdefault(context.customer_id, []).append((min(detail_rows), max(detail_rows)))
        if block_index != last_block[context.customer_id]:
            continue
        _apply_row_template(sheet, row, total_template)
        _merge_row(sheet, row, 1, 4)
        sheet.cell(row=row, column=6).value = "TOTAL:"
        _bold_row(sheet, row, max_col=13)
        if customer_ranges.get(context.customer_id):
            for column, letter in ((7,'G'),(8,'H'),(9,'I'),(10,'J')):
                ranges = ','.join(f'{letter}{start}:{letter}{end}' for start, end in customer_ranges[context.customer_id])
                sheet.cell(row=row, column=column).value = f'=SUM({ranges})'
        else:
            for column in range(7, 11):
                sheet.cell(row=row, column=column).value = 0
        sheet.cell(row=row, column=7).number_format = "0"
        sheet.cell(row=row, column=8).number_format = "#,##0"
        sheet.cell(row=row, column=9).number_format = "#,##0"
        sheet.cell(row=row, column=10).number_format = "#,##0.00"
        row += 1
        if header_offset:
            _unmerge_rows(sheet, row, row)
            _apply_row_template(sheet, row, packed_template)
            _merge_row(sheet, row, 1, 10)
            packages = sum((line.packages for original in contexts if original.customer_id == context.customer_id for line in original.lines), Decimal("0"))
            words = _integer_to_words(int(packages.to_integral_value(rounding=ROUND_HALF_UP)))
            sheet.cell(row, 1).value = f"PACKED IN {words} PACKAGES ONLY"
            _fit_merged_text_row(sheet, row, end_col=10)
            row += 1

    # The resized footer carries A:D from the TOTAL row. Replacing it with
    # A:J without unmerging creates overlapping merges and truncates the words
    # behind the stamp area in Office even though openpyxl reads the full text.
    _unmerge_rows(sheet, footer_row, footer_row)
    if header_offset:
        _clear_row_values(sheet, footer_row, max_col=13)
    else:
        _apply_row_template(sheet, footer_row, packed_template)
        _merge_row(sheet, footer_row, 1, 10)
        package_words = _integer_to_words(int(total_packages.to_integral_value(rounding=ROUND_HALF_UP)))
        sheet.cell(row=footer_row, column=1).value = f"PACKED IN {package_words} PACKAGES ONLY"
        _fit_merged_text_row(sheet, footer_row, end_col=10)
    # Remove the retired template footer merge before clearing its cells;
    # otherwise merged children retain borders in the downloaded workbook.
    _unmerge_rows(sheet, footer_row + 1, footer_row + 1)
    _clear_row_values(sheet, footer_row + 1, max_col=13)
    _position_stamp_image(sheet)
    _remove_pl_outer_vertical_borders(sheet)
    _set_print_area_to_content(sheet, max_col=10)


def _general_customer_runs(contexts: list[InvoiceCustomerDocumentContext]) -> list[InvoiceCustomerDocumentContext]:
    """Render global invoice order and total each customer once at its last run."""
    owners = {line.line_id:context for context in contexts for line in context.lines}
    runs: list[InvoiceCustomerDocumentContext] = []
    for line in ordered_document_lines(contexts):
        context = owners[line.line_id]
        if not runs or runs[-1].customer_id != context.customer_id:
            runs.append(context.model_copy(update={'lines':[], 'order_numbers':[]}))
        runs[-1].lines.append(line)
        if line.order_no not in runs[-1].order_numbers:
            runs[-1].order_numbers.append(line.order_no)
    return runs


def _populate_pd_template(sheet: Worksheet, context: InvoiceCustomerDocumentContext) -> None:
    line = context.lines[0] if context.lines else None
    sheet["A1"] = f"PACKING DETAILS OF {context.invoice_number}"
    _merge_row(sheet, 3, 1, sheet.max_column)
    sheet["A3"] = line.order_no if line else ""
    _set_cell_alignment(sheet["A3"], horizontal="center", vertical="center", wrap_text=True)
    _apply_order_row_borders(sheet, 3, max_col=sheet.max_column)
    _merge_row(sheet, 4, 1, sheet.max_column)
    item = ""
    if line:
        item = " ".join(value for value in (line.product_name, line.packing or line.specification) if value)
    sheet["A4"] = item
    _set_cell_alignment(sheet["A4"], horizontal="center", vertical="center", wrap_text=True)
    sheet.row_dimensions[4].height = max(sheet.row_dimensions[4].height or 15, 30 if "\n" in item else 15)
    # PD is intentionally a lightweight handoff sheet until the dedicated
    # packing-detail module is implemented; remove the template detail grid.
    for row in sheet.iter_rows(min_row=5, max_row=sheet.max_row, min_col=1, max_col=sheet.max_column):
        for cell in row:
            if not isinstance(cell, MergedCell):
                cell.value = None
                cell.border = Border()


def _line_row_templates(
    sheet: Worksheet,
    *,
    order_row: int,
    name_row: int,
    detail_row: int,
    max_col: int,
    blank_row: int | None = None,
) -> dict[str, dict[str, Any]]:
    templates = {
        "order": _capture_row_template(sheet, order_row, max_col=max_col),
        "name": _capture_row_template(sheet, name_row, max_col=max_col),
        "detail": _capture_row_template(sheet, detail_row, max_col=max_col),
    }
    if blank_row is not None:
        templates["blank"] = _capture_row_template(sheet, blank_row, max_col=max_col)
    return templates


def _capture_row_template(sheet: Worksheet, row: int, *, max_col: int) -> dict[str, Any]:
    return {
        "height": sheet.row_dimensions[row].height,
        "cells": [_capture_cell_template(sheet.cell(row=row, column=column)) for column in range(1, max_col + 1)],
    }


def _capture_cell_template(cell) -> dict[str, Any]:
    return {
        "style": copy(cell._style),
        "number_format": cell.number_format,
        "alignment": copy(cell.alignment),
        "protection": copy(cell.protection),
    }


def _apply_row_template(sheet: Worksheet, row: int, template: dict[str, Any]) -> None:
    sheet.row_dimensions[row].height = template["height"]
    for column, cell_template in enumerate(template["cells"], start=1):
        cell = sheet.cell(row=row, column=column)
        if isinstance(cell, MergedCell):
            continue
        cell.value = None
        cell._style = copy(cell_template["style"])
        cell.number_format = cell_template["number_format"]
        cell.alignment = copy(cell_template["alignment"])
        cell.protection = copy(cell_template["protection"])


def _apply_blank_row(sheet: Worksheet, row: int, template: dict[str, Any], *, max_col: int) -> None:
    _apply_row_template(sheet, row, template)
    sheet.row_dimensions[row].height = template["height"] or 15
    for column in range(1, max_col + 1):
        cell = sheet.cell(row=row, column=column)
        if isinstance(cell, MergedCell):
            continue
        cell.value = None
    _remove_horizontal_borders(sheet, row, max_col=max_col)
    _clear_cell_right_border(sheet.cell(row=row, column=1))


def _apply_order_row_borders(sheet: Worksheet, row: int, *, max_col: int) -> None:
    """Give every ORDER NO boundary its own top and bottom rule."""
    side = Side(style="thin", color="000000")
    for column in range(1, max_col + 1):
        cell = sheet.cell(row=row, column=column)
        if isinstance(cell, MergedCell):
            continue
        border = cell.border
        cell.border = Border(
            left=copy(border.left),
            right=copy(border.right),
            top=side,
            bottom=side,
            diagonal=copy(border.diagonal),
            diagonal_direction=border.diagonal_direction,
            diagonalUp=border.diagonalUp,
            diagonalDown=border.diagonalDown,
            outline=border.outline,
            vertical=copy(border.vertical),
            horizontal=copy(border.horizontal),
        )


def _apply_top_border(sheet: Worksheet, row: int, *, start_col: int, end_col: int) -> None:
    side = Side(style="thin", color="000000")
    for column in range(start_col, end_col + 1):
        cell = sheet.cell(row=row, column=column)
        border = cell.border
        cell.border = Border(
            left=copy(border.left),
            right=copy(border.right),
            top=side,
            bottom=copy(border.bottom),
            diagonal=copy(border.diagonal),
            diagonal_direction=border.diagonal_direction,
            diagonalUp=border.diagonalUp,
            diagonalDown=border.diagonalDown,
            outline=border.outline,
            vertical=copy(border.vertical),
            horizontal=copy(border.horizontal),
        )


def _invoice_order_row_height(sheet: Worksheet) -> float | None:
    """Use INV's ORDER NO height for standalone and combined PL workbooks."""
    return sheet.parent["INV"].row_dimensions[15].height


def _clear_cell_right_border(cell) -> None:
    border = cell.border
    cell.border = Border(
        left=copy(border.left),
        right=Side(style=None),
        top=copy(border.top),
        bottom=copy(border.bottom),
        diagonal=copy(border.diagonal),
        diagonal_direction=border.diagonal_direction,
        diagonalUp=border.diagonalUp,
        diagonalDown=border.diagonalDown,
        outline=border.outline,
        vertical=copy(border.vertical),
        horizontal=copy(border.horizontal),
    )


def _resize_dynamic_area(sheet: Worksheet, *, start_row: int, footer_row: int, needed_rows: int) -> int:
    capacity = footer_row - start_row
    delta = needed_rows - capacity
    footer_merges = [copy(area) for area in sheet.merged_cells.ranges if area.min_row >= footer_row]
    footer_dimensions = {index: copy(dimension) for index, dimension in sheet.row_dimensions.items() if index >= footer_row}
    # openpyxl moves cells, but not merge ranges, row dimensions or manual breaks.
    _unmerge_rows(sheet, start_row, max(sheet.max_row, footer_row))
    for index in list(sheet.row_dimensions):
        if index >= start_row:
            del sheet.row_dimensions[index]
    if needed_rows > capacity:
        sheet.insert_rows(footer_row, amount=needed_rows - capacity)
    elif needed_rows < capacity:
        sheet.delete_rows(start_row + needed_rows, amount=capacity - needed_rows)
    for index, dimension in footer_dimensions.items():
        dimension.index = index + delta
        sheet.row_dimensions[index + delta] = dimension
    for area in footer_merges:
        area.shift(row_shift=delta)
        sheet.merge_cells(str(area))
    sheet.row_breaks.brk = [row_break for row_break in sheet.row_breaks.brk if row_break.id < start_row]
    resized_footer_row = start_row + needed_rows
    return resized_footer_row


def _remove_horizontal_borders(sheet: Worksheet, row: int, *, max_col: int) -> None:
    empty = Side(style=None)
    for column in range(1, max_col + 1):
        cell = sheet.cell(row=row, column=column)
        if isinstance(cell, MergedCell):
            continue
        border = cell.border
        cell.border = Border(
            left=copy(border.left),
            right=copy(border.right),
            top=empty,
            bottom=empty,
            diagonal=copy(border.diagonal),
            diagonal_direction=border.diagonal_direction,
            diagonalUp=border.diagonalUp,
            diagonalDown=border.diagonalDown,
            outline=border.outline,
            vertical=copy(border.vertical),
            horizontal=empty,
        )


def _clear_row_top_border(sheet: Worksheet, row: int, *, max_col: int) -> None:
    empty = Side(style=None)
    for column in range(1, max_col + 1):
        cell = sheet.cell(row=row, column=column)
        if isinstance(cell, MergedCell):
            continue
        border = cell.border
        cell.border = Border(
            left=copy(border.left),
            right=copy(border.right),
            top=empty,
            bottom=copy(border.bottom),
            diagonal=copy(border.diagonal),
            diagonal_direction=border.diagonal_direction,
            diagonalUp=border.diagonalUp,
            diagonalDown=border.diagonalDown,
            outline=border.outline,
            vertical=copy(border.vertical),
            horizontal=copy(border.horizontal),
        )


def _ensure_invoice_detail_vertical_borders(sheet: Worksheet, row: int) -> None:
    side = Side(style="thin", color="000000")
    for column in range(5, 9):
        cell = sheet.cell(row=row, column=column)
        if isinstance(cell, MergedCell):
            continue
        border = cell.border
        cell.border = Border(
            left=side if column == 5 else copy(border.left),
            right=side,
            top=copy(border.top),
            bottom=copy(border.bottom),
            diagonal=copy(border.diagonal),
            diagonal_direction=border.diagonal_direction,
            diagonalUp=border.diagonalUp,
            diagonalDown=border.diagonalDown,
            outline=border.outline,
            vertical=copy(border.vertical),
            horizontal=copy(border.horizontal),
        )


def _bold_row(sheet: Worksheet, row: int, *, max_col: int) -> None:
    for column in range(1, max_col + 1):
        cell = sheet.cell(row=row, column=column)
        if isinstance(cell, MergedCell):
            continue
        cell.font = _font_with(cell.font, bold=True)


def _font_with(font, *, bold: bool):
    return Font(
        name=font.name,
        sz=font.sz,
        b=bold,
        i=font.i,
        charset=font.charset,
        u=font.u,
        strike=font.strike,
        color=copy(font.color),
        vertAlign=font.vertAlign,
        scheme=font.scheme,
        family=font.family,
        outline=font.outline,
        shadow=font.shadow,
        condense=font.condense,
        extend=font.extend,
    )


def _set_cell_alignment(
    cell,
    *,
    horizontal: str | None = None,
    vertical: str | None = None,
    wrap_text: bool | None = None,
) -> None:
    alignment = cell.alignment
    cell.alignment = Alignment(
        horizontal=horizontal if horizontal is not None else alignment.horizontal,
        vertical=vertical if vertical is not None else alignment.vertical,
        textRotation=alignment.textRotation,
        wrapText=wrap_text if wrap_text is not None else alignment.wrap_text,
        shrinkToFit=alignment.shrink_to_fit,
        indent=alignment.indent,
        relativeIndent=alignment.relativeIndent,
        justifyLastLine=alignment.justifyLastLine,
        readingOrder=alignment.readingOrder,
    )


def _fit_row_height_for_text(
    sheet: Worksheet,
    row: int,
    text: str,
    *,
    base_height: float,
    chars_per_line: int,
) -> None:
    if not text:
        return
    visual_lines = sum(max(1, ceil(len(part) / chars_per_line)) for part in text.splitlines() or [""])
    sheet.row_dimensions[row].height = base_height * max(1, visual_lines)


def _fit_description_row(sheet: Worksheet, row: int, text: str | None = None) -> None:
    cell = sheet.cell(row, 1)
    text = str(cell.value or "") if text is None else text
    font_size = float(cell.font.sz or 10)
    width = _column_span_pixels(sheet, 1, 4)
    chars_per_line = max(1, int((width - 8) / (font_size * 0.75)))
    _set_cell_alignment(cell, wrap_text=True, vertical="center")
    _fit_row_height_for_text(sheet, row, text,
        base_height=max(sheet.row_dimensions[row].height or sheet.sheet_format.defaultRowHeight or 15, font_size + 3),
        chars_per_line=chars_per_line)


def _fit_merged_text_row(sheet: Worksheet, row: int, *, end_col: int) -> None:
    cell = sheet.cell(row, 1)
    font_size = float(cell.font.sz or 10)
    # Excel does not auto-fit merged cells. Reserve height using the actual
    # merged width and font, while leaving wrapping enabled for Excel/Office.
    width = _column_span_pixels(sheet, 1, end_col)
    chars_per_line = max(1, int((width - 12) / (font_size * 0.75)))
    _set_cell_alignment(cell, horizontal="left", vertical="center", wrap_text=True)
    _fit_row_height_for_text(sheet, row, str(cell.value or ""),
        base_height=max(sheet.row_dimensions[row].height or 15, font_size + 4),
        chars_per_line=chars_per_line)


def _set_multiline_cell(
    sheet: Worksheet,
    coordinate: str,
    text: str,
    *,
    row_to_resize: int,
    base_height: float,
    included_lines: int = 2,
) -> None:
    cell = sheet[coordinate]
    cell.value = text
    _set_cell_alignment(cell, vertical="center", wrap_text=True)
    line_count = len([line for line in text.splitlines() if line.strip()])
    if line_count <= included_lines:
        sheet.row_dimensions[row_to_resize].height = base_height
        return
    sheet.row_dimensions[row_to_resize].height = base_height * (line_count - included_lines + 1)


def _clear_row_values(sheet: Worksheet, row: int, *, max_col: int) -> None:
    for column in range(1, max_col + 1):
        cell = sheet.cell(row=row, column=column)
        if isinstance(cell, MergedCell):
            continue
        cell.value = None
        cell.border = Border()


def _position_stamp_image(sheet: Worksheet):
    placeholder = _find_cell_value(sheet, _STAMP_PLACEHOLDER)
    if placeholder is None:
        return None
    row, column = placeholder
    sheet.cell(row=row, column=column).value = None
    stamp = _find_template_image(sheet, exact_height=_STAMP_IMAGE_HEIGHT)
    if stamp is not None:
        stamp.anchor = f"{sheet.cell(row=row + 1, column=column).coordinate}"
        _fit_image_within_columns(sheet, stamp, start_col=column, end_col=8 if sheet.title == "INV" else 10, max_width=_STAMP_MAX_WIDTH)
    return row, stamp


def _position_invoice_template_images_and_freight_summary(
    sheet: Worksheet,
    context: InvoiceCustomerDocumentContext,
    *,
    invoice_content_end: int,
) -> None:
    _clear_cell_value(sheet, _PAYMENT_IMAGE_PLACEHOLDER)
    stamp_placement = _position_stamp_image(sheet)
    placeholder_row, stamp = stamp_placement if stamp_placement is not None else (24, None)
    stamp_anchor_row = placeholder_row + 1
    stamp_rows = _estimated_image_rows(stamp) if stamp is not None else 10
    table_start = max(invoice_content_end + 2, stamp_anchor_row + stamp_rows + 1)
    table_end = _write_freight_summary_table(sheet, table_start, context.freight_summary)
    payment = _find_template_image(sheet, min_height=_PAYMENT_IMAGE_MIN_HEIGHT)
    if payment is None:
        sheet.row_breaks.brk = []
        _set_print_area_to_content(sheet, max_col=8)
        return
    payment_row = table_end + 2
    sheet.row_breaks.brk = [Break(id=payment_row - 1)]
    payment.anchor = f"A{payment_row}"
    _fit_image_within_box(
        sheet,
        payment,
        start_col=1,
        end_col=8,
        max_width=_column_span_pixels(sheet, 1, 8),
        max_height=_printable_page_image_height_px(sheet),
    )
    _set_print_area_to_content(sheet, max_col=8)


def _printable_page_image_height_px(sheet: Worksheet) -> int:
    a4_portrait_height_points = 841.89
    usable_height_points = a4_portrait_height_points - (
        sheet.page_margins.top + sheet.page_margins.bottom
    ) * 72
    return max(1, int((usable_height_points - 6) * 4 / 3))


def _write_freight_summary_table(
    sheet: Worksheet,
    start_row: int,
    rows: list[InvoiceFreightSummaryLine],
) -> int:
    headers = ["ORDER", "FREIGHT CHARGE", "VOLUME", "PACKAGES"]
    spans = [(1, 3), (4, 5), (6, 7), (8, 8)]
    border = _thin_border()
    def style_row(row: int, size: int, bold: bool = False) -> None:
        for start_col, end_col in spans:
            _merge_row(sheet, row, start_col, end_col)
            for column in range(start_col, end_col + 1):
                sheet.cell(row, column).border = copy(border)
                _set_cell_alignment(sheet.cell(row, column), horizontal="center", vertical="center", wrap_text=True)
            cell = sheet.cell(row, start_col)
            cell.font = Font(name="Arial", sz=size, bold=bold)
            _set_cell_alignment(cell, horizontal="center", vertical="center", wrap_text=True)
        sheet.row_dimensions[row].height = size + 6
    style_row(start_row, 11, True)
    for offset, header in enumerate(headers):
        cell = sheet.cell(row=start_row, column=spans[offset][0])
        cell.value = header
        cell.font = Font(name="Arial", sz=11, bold=True)
        cell.border = border
        _set_cell_alignment(cell, horizontal="center", vertical="center", wrap_text=True)
    total_freight = Decimal("0")
    total_volume = Decimal("0")
    total_packages = Decimal("0")
    current_row = start_row + 1
    for summary in rows:
        style_row(current_row, 10)
        sheet.cell(current_row, 1).value = "\n".join(_unique_text(summary.order_numbers))
        sheet.cell(current_row, 4).value = _excel_number(_money(summary.freight_allocation))
        sheet.cell(current_row, 6).value = _excel_number(summary.volume)
        sheet.cell(current_row, 8).value = _excel_number(summary.packages)
        sheet.cell(current_row, 4).number_format = '"$"#,##0.00'
        sheet.cell(current_row, 6).number_format = "#,##0.00"
        sheet.cell(current_row, 8).number_format = "0"
        sheet.row_dimensions[current_row].height = 15 * max(1, len(_unique_text(summary.order_numbers)))
        total_freight += _money(summary.freight_allocation)
        total_volume += summary.volume
        total_packages += summary.packages
        current_row += 1
    style_row(current_row, 11, True)
    sheet.cell(current_row, 1).value = "TOTAL:"
    sheet.cell(current_row, 4).value = _excel_number(_money(total_freight))
    sheet.cell(current_row, 6).value = _excel_number(total_volume)
    sheet.cell(current_row, 8).value = _excel_number(total_packages)
    sheet.cell(current_row, 4).number_format = '"$"#,##0.00'
    sheet.cell(current_row, 6).number_format = "#,##0.00"
    sheet.cell(current_row, 8).number_format = "0"
    return current_row


def _thin_border() -> Border:
    side = Side(style="thin", color="000000")
    return Border(left=side, right=side, top=side, bottom=side)


def _remove_pl_outer_vertical_borders(sheet: Worksheet) -> None:
    empty = Side(style=None)
    for column, edge in ((1, "left"), (10, "right")):
        dimension = sheet.column_dimensions[get_column_letter(column)]
        border = dimension.border
        dimension.border = Border(
            left=empty if edge == "left" else copy(border.left),
            right=empty if edge == "right" else copy(border.right),
            top=copy(border.top),
            bottom=copy(border.bottom),
            diagonal=copy(border.diagonal),
            diagonal_direction=border.diagonal_direction,
            diagonalUp=border.diagonalUp,
            diagonalDown=border.diagonalDown,
            outline=border.outline,
            vertical=copy(border.vertical),
            horizontal=copy(border.horizontal),
        )
    full_width_merge_anchors = {
        (area.min_row, area.min_col)
        for area in sheet.merged_cells.ranges
        if area.min_col == 1 and area.max_col == 10 and area.min_row == area.max_row
    }
    for row in range(1, max(sheet.max_row, _last_content_row(sheet)) + 1):
        for column, edge in ((1, "left"), (10, "right")):
            cell = sheet.cell(row=row, column=column)
            border = cell.border
            cell.border = Border(
                left=empty if edge == "left" else copy(border.left),
                right=empty if edge == "right" else copy(border.right),
                top=copy(border.top),
                bottom=copy(border.bottom),
                diagonal=copy(border.diagonal),
                diagonal_direction=border.diagonal_direction,
                diagonalUp=border.diagonalUp,
                diagonalDown=border.diagonalDown,
                outline=border.outline,
                vertical=copy(border.vertical),
                horizontal=copy(border.horizontal),
            )
        if (row, 1) in full_width_merge_anchors:
            anchor = sheet.cell(row=row, column=1)
            border = anchor.border
            anchor.border = Border(
                left=copy(border.left),
                right=empty,
                top=copy(border.top),
                bottom=copy(border.bottom),
                diagonal=copy(border.diagonal),
                diagonal_direction=border.diagonal_direction,
                diagonalUp=border.diagonalUp,
                diagonalDown=border.diagonalDown,
                outline=border.outline,
                vertical=copy(border.vertical),
                horizontal=copy(border.horizontal),
            )


def _clear_cell_value(sheet: Worksheet, value: str) -> None:
    placeholder = _find_cell_value(sheet, value)
    if placeholder is None:
        return
    row, column = placeholder
    sheet.cell(row=row, column=column).value = None


def _fit_image_within_columns(
    sheet: Worksheet,
    image,
    *,
    start_col: int,
    end_col: int,
    max_width: int,
) -> None:
    available_width = min(max_width, _column_span_pixels(sheet, start_col, end_col))
    if available_width <= 0 or image.width <= available_width:
        return
    ratio = Decimal(available_width) / Decimal(image.width)
    image.width = int(available_width)
    image.height = max(1, int(Decimal(image.height) * ratio))


def _fit_image_within_box(
    sheet: Worksheet,
    image,
    *,
    start_col: int,
    end_col: int,
    max_width: int,
    max_height: int,
) -> None:
    available_width = min(max_width, _column_span_pixels(sheet, start_col, end_col))
    if available_width <= 0 or max_height <= 0 or image.width <= 0 or image.height <= 0:
        return
    ratio = min(
        Decimal(available_width) / Decimal(image.width),
        Decimal(max_height) / Decimal(image.height),
    )
    image.width = max(1, int(Decimal(image.width) * ratio))
    image.height = max(1, int(Decimal(image.height) * ratio))


def _column_span_pixels(sheet: Worksheet, start_col: int, end_col: int) -> int:
    width = Decimal("0")
    for column in range(start_col, end_col + 1):
        dimension = next((item for item in sheet.column_dimensions.values()
                          if (item.min or 0) <= column <= (item.max or 0)), None)
        width += Decimal(str(dimension.width if dimension is not None else sheet.sheet_format.defaultColWidth or 8.43))
    return int(width * Decimal("7"))


def _set_print_area_to_content(sheet: Worksheet, *, max_col: int) -> None:
    last_row = _last_content_row(sheet)
    if last_row <= 0:
        return
    sheet.print_area = f"A1:{get_column_letter(max_col)}{last_row}"
    sheet.sheet_properties.pageSetUpPr.fitToPage = True
    sheet.page_setup.fitToWidth = 1
    sheet.page_setup.fitToHeight = 0


def _last_content_row(sheet: Worksheet) -> int:
    last_row = 0
    for row in sheet.iter_rows():
        for cell in row:
            if cell.value not in (None, ""):
                last_row = max(last_row, cell.row)
    for image in getattr(sheet, "_images", []):
        if hasattr(image.anchor, "_from"):
            last_row = max(last_row, image.anchor._from.row + 1 + _estimated_image_rows(image))
        elif isinstance(image.anchor, str):
            anchor_row, _ = coordinate_to_tuple(image.anchor)
            last_row = max(last_row, anchor_row + _estimated_image_rows(image))
    return last_row


def _find_cell_value(sheet: Worksheet, value: str) -> tuple[int, int] | None:
    for row in sheet.iter_rows():
        for cell in row:
            if cell.value == value:
                return cell.row, cell.column
    return None


def _find_template_image(sheet: Worksheet, *, exact_height: int | None = None, min_height: int | None = None):
    for image in getattr(sheet, "_images", []):
        if exact_height is not None and image.height == exact_height:
            return image
        if min_height is not None and image.height >= min_height:
            return image
    return None


def _estimated_image_rows(image) -> int:
    if image is None:
        return 0
    return max(1, ceil(image.height * Decimal("0.75") / Decimal("15")))


def _unmerge_rows(sheet: Worksheet, start_row: int, end_row: int) -> None:
    for merged_range in list(sheet.merged_cells.ranges):
        if merged_range.min_row <= end_row and merged_range.max_row >= start_row:
            try:
                sheet.unmerge_cells(str(merged_range))
            except (KeyError, ValueError):
                if merged_range in sheet.merged_cells.ranges:
                    sheet.merged_cells.ranges.remove(merged_range)
                first = True
                for row, column in merged_range.cells:
                    if first:
                        first = False
                        continue
                    if isinstance(sheet._cells.get((row, column)), MergedCell):
                        sheet._cells.pop((row, column), None)


def _merge_row(sheet: Worksheet, row: int, start_col: int, end_col: int) -> None:
    if start_col == end_col:
        return
    range_text = f"{sheet.cell(row=row, column=start_col).coordinate}:{sheet.cell(row=row, column=end_col).coordinate}"
    if range_text not in {str(merged_range) for merged_range in sheet.merged_cells.ranges}:
        sheet.merge_cells(range_text)


def _group_lines_by_order(lines: list[InvoiceDocumentLine]) -> list[tuple[str, list[InvoiceDocumentLine]]]:
    groups: list[tuple[str, list[InvoiceDocumentLine]]] = []
    for line in lines:
        if not groups or groups[-1][0] != line.order_no:
            groups.append((line.order_no, []))
        groups[-1][1].append(line)
    return groups


def _refs_by_line_id(
    lines: list[InvoiceDocumentLine],
    refs: list[dict[str, int]] | None,
) -> dict[str, dict[str, int]]:
    if refs is None:
        return {}
    return {line.line_id: ref for line, ref in zip(lines, refs, strict=False)}


def _excel_number(value: Decimal) -> int | float:
    if value == value.to_integral_value():
        return int(value)
    return float(value)


def _money(value: Decimal) -> Decimal:
    return Decimal(value).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _plain_decimal(value: Decimal) -> str:
    normalized = value.normalize()
    if normalized == normalized.to_integral_value():
        return str(int(normalized))
    return format(normalized, "f")


def _amount_to_words(value: Decimal) -> str:
    return _integer_to_words(int(document_whole_dollars(value)))


def _integer_to_words(value: int) -> str:
    if value < 0:
        return f"NEGATIVE {_integer_to_words(abs(value))}"
    if value == 0:
        return "ZERO"
    if value < 1000:
        return _three_digit_words(value)
    units = [
        (1_000_000_000, "BILLION"),
        (1_000_000, "MILLION"),
        (1_000, "THOUSAND"),
    ]
    for unit_value, unit_name in units:
        if value >= unit_value:
            head = value // unit_value
            tail = value % unit_value
            words = f"{_integer_to_words(head)} {unit_name}"
            if tail:
                words = f"{words} {_integer_to_words(tail)}"
            return words
    return _three_digit_words(value)


def _three_digit_words(value: int) -> str:
    if value >= 100:
        head = value // 100
        tail = value % 100
        words = f"{_small_number_to_words(head)} HUNDRED"
        if tail:
            words = f"{words} AND {_small_number_to_words(tail)}"
        return words
    return _small_number_to_words(value)


def _small_number_to_words(value: int) -> str:
    ones = [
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
    tens = ["", "", "TWENTY", "THIRTY", "FORTY", "FIFTY", "SIXTY", "SEVENTY", "EIGHTY", "NINETY"]
    if value < 20:
        return ones[value]
    ten = value // 10
    one = value % 10
    return tens[ten] if one == 0 else f"{tens[ten]}-{ones[one]}"


def _beijing_date() -> str:
    return datetime.now(UTC).astimezone().date().isoformat()


def _shipping_mark(context: InvoiceCustomerDocumentContext) -> str:
    if context is None:
        return ""
    return "\n".join(_unique_text([line.shipping_mark or "" for line in context.lines]))


def _largest_volume_context(
    contexts: list[InvoiceCustomerDocumentContext],
) -> InvoiceCustomerDocumentContext | None:
    if not contexts:
        return None
    indexed = list(enumerate(contexts))
    return max(
        indexed,
        key=lambda item: (
            _context_volume(item[1]),
            _reverse_sort_text(_context_entry_key(item[1], fallback_index=item[0])),
        ),
    )[1]


def _context_volume(context: InvoiceCustomerDocumentContext) -> Decimal:
    return sum((line.cbm for line in context.lines), Decimal("0"))


def _context_entry_key(context: InvoiceCustomerDocumentContext, *, fallback_index: int) -> str:
    values = [line.shipment_entry_key or "" for line in context.lines if (line.shipment_entry_key or "").strip()]
    if context.shipment_entry_key:
        values.append(context.shipment_entry_key)
    return min(values) if values else f"{fallback_index:08d}"


def _reverse_sort_text(value: str) -> tuple[int, ...]:
    return tuple(-ord(character) for character in value)


def _snapshot_lookup(snapshot: Any, *keys: str) -> Any:
    if isinstance(snapshot, dict):
        for key in keys:
            if key in snapshot and snapshot[key] not in (None, ""):
                return snapshot[key]
        for value in snapshot.values():
            nested = _snapshot_lookup(value, *keys)
            if nested not in (None, ""):
                return nested
    if isinstance(snapshot, list):
        for value in snapshot:
            nested = _snapshot_lookup(value, *keys)
            if nested not in (None, ""):
                return nested
    return None


def _invoice_line_shipping_mark(
    line: InvoiceDraftLineRecord,
    worklist_row: ShipmentWorklistRowRecord | None,
) -> str | None:
    for snapshot in (line.snapshot, worklist_row.snapshot if worklist_row is not None else None):
        value = _snapshot_lookup(snapshot, *_MARK_TEXT_KEYS)
        if value is not None and str(value).strip():
            return str(value).strip()
    return None


def _invoice_line_entry_key(
    line: InvoiceDraftLineRecord,
    worklist_row: ShipmentWorklistRowRecord | None,
) -> str:
    if worklist_row is not None and worklist_row.created_at:
        return worklist_row.created_at
    snapshot = line.snapshot if isinstance(line.snapshot, dict) else {}
    return str(snapshot.get("worklist_created_at") or line.updated_at or line.id)


def _render_workbook(
    workbook: Workbook,
    *,
    file_name: str,
    context: InvoiceCustomerDocumentContext | None,
    kind: str,
    extra_snapshot: dict[str, Any] | None = None,
    storage_prefix: str | None = None,
) -> RenderedDocument:
    from mu_contract_api.modules.shipments.invoice_formula_results import with_saved_invoice_formula_results

    content = _workbook_bytes(workbook)
    if kind in {"ci_xlsx", "inv_xlsx", "pl_xlsx", "general_pl_xlsx", "general_inv_xlsx", "general_pi_xlsx"}:
        content = with_saved_invoice_formula_results(content)
    invoice_batch_id = context.invoice_batch_id if context else "general"
    storage_path = f"{storage_prefix or f'generated/invoice-batches/{invoice_batch_id}'}/{file_name}"
    return RenderedDocument(
        file_name=file_name,
        storage_path=storage_path,
        mime_type=XLSX_MIME,
        content=content,
        file_size=len(content),
        file_hash=hashlib.sha256(content).hexdigest(),
        snapshot={
            "output_kind": kind,
            "invoice_batch_id": invoice_batch_id,
            **(extra_snapshot or {}),
        },
    )


def _workbook_bytes(workbook: Workbook) -> bytes:
    buffer = BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def _render_slot(
    slot: InvoiceFileSlotRecord,
    *,
    batch: InvoiceBatchRecord,
    contexts: dict[str, InvoiceCustomerDocumentContext],
    output_dir: Path,
    template_content: bytes | None = None,
    payments: dict[str, InvoicePaymentDisplay] | None = None,
) -> RenderedDocument:
    if slot.output_kind == "general_inv_xlsx":
        return render_general_inv_xlsx(batch.invoice_number or batch.id, list(contexts.values()), template_content=template_content, payments=payments)
    if slot.output_kind == "general_pl_xlsx":
        return render_general_pl_xlsx(batch.invoice_number or batch.id, list(contexts.values()), template_content=template_content)
    if slot.output_kind == "general_pl_pdf":
        with TemporaryDirectory(prefix="mu-contract-general-pl-pdf-") as temp_dir:
            result = render_general_pl_pdf(
                batch.invoice_number or batch.id,
                list(contexts.values()),
                output_dir=Path(temp_dir),
                template_content=template_content,
            )
            content = result.path.read_bytes()
        return _render_pdf_bytes(batch.id, file_name=result.file_name, output_kind=slot.output_kind, content=content)
    context = contexts[slot.scope_key]
    payment = (payments or {}).get(slot.scope_key)
    if slot.output_kind == "ci_xlsx":
        return render_customer_ci_xlsx(context, template_content=template_content, payment=payment)
    if slot.output_kind == "inv_xlsx":
        return render_customer_inv_xlsx(context, template_content=template_content, payment=payment)
    if slot.output_kind == "pl_xlsx":
        return render_customer_pl_xlsx(context, template_content=template_content)
    if slot.output_kind == "pd_xlsx":
        return render_customer_pd_xlsx(context, template_content=template_content)
    if slot.output_kind == "customer_combined_pdf":
        del output_dir
        with TemporaryDirectory(prefix="mu-contract-invoice-pdf-") as temp_dir:
            result = render_customer_document_set_pdf(
                context, output_dir=Path(temp_dir), template_content=template_content, payment=payment
            )
            content = result.path.read_bytes()
        return _render_pdf_bytes(
            context.invoice_batch_id,
            file_name=result.file_name,
            output_kind=slot.output_kind,
            content=content,
        )
    raise ValueError(f"不支持的发票文件类型：{slot.output_kind}")


def _render_pdf_bytes(
    invoice_batch_id: str,
    *,
    file_name: str,
    output_kind: str,
    content: bytes,
) -> RenderedDocument:
    return RenderedDocument(
        file_name=file_name,
        storage_path=f"generated/invoice-batches/{invoice_batch_id}/{file_name}",
        mime_type=PDF_MIME,
        content=content,
        file_size=len(content),
        file_hash=hashlib.sha256(content).hexdigest(),
        snapshot={"output_kind": output_kind, "invoice_batch_id": invoice_batch_id},
    )


def _generation_document_model(session: Session, batch: InvoiceBatchRecord) -> InvoiceBatchDocumentModel:
    """Caller holds the batch lock; the first attempt fixes this version's facts."""
    snapshot = (batch.header_snapshot or {}).get("generation_input")
    if snapshot is not None:
        try:
            saved = InvoiceBatchDocumentModel.model_validate(snapshot)
            if (
                saved.schema_version != 1
                or saved.invoice_batch_id != batch.id
                or saved.confirmed_version is None
                or saved.confirmed_version > batch.confirmed_version
            ):
                raise ValueError("unsupported or mismatched snapshot")
            if saved.confirmed_version == batch.confirmed_version:
                checked = InvoiceBatchDocumentModel.from_customer_contexts(
                    invoice_batch_id=batch.id,
                    invoice_number=batch.invoice_number,
                    confirmed_version=batch.confirmed_version,
                    contexts=saved.customers,
                )
                ordered_document_lines(saved.customers)
                if (
                    saved.invoice_number != batch.invoice_number
                    or not saved.customers
                    or any(context.invoice_number != saved.invoice_number for context in saved.customers)
                    or len({context.customer_id for context in saved.customers}) != len(saved.customers)
                    or checked.confirmed_version != saved.confirmed_version
                ):
                    raise ValueError("inconsistent snapshot")
                return saved
        except (ValidationError, ValueError, TypeError) as exc:
            raise InvoiceBatchValidationError("发票生成输入快照无效，请联系维护人员检查") from exc
    _ensure_freight_allocations(session, batch)
    model = build_invoice_document_model(session, batch)
    batch.header_snapshot = {**(batch.header_snapshot or {}), "generation_input": model.model_dump(mode="json")}
    return model


def _contexts_for_batch(
    session: Session,
    batch: InvoiceBatchRecord,
) -> dict[str, InvoiceCustomerDocumentContext]:
    return {context.customer_id:context for context in build_invoice_document_model(session, batch).customers}


def _general_packing_list_context(
    invoice_number: str,
    contexts: list[InvoiceCustomerDocumentContext],
) -> InvoiceCustomerDocumentContext:
    batch_id = contexts[0].invoice_batch_id if contexts else invoice_number
    return InvoiceBatchDocumentModel.from_customer_contexts(
        invoice_batch_id=batch_id,
        invoice_number=invoice_number,
        contexts=contexts,
    ).general_context()


def _ensure_freight_allocations(session: Session, batch: InvoiceBatchRecord) -> None:
    lines = session.scalars(
        select(InvoiceDraftLineRecord).where(InvoiceDraftLineRecord.invoice_batch_id == batch.id)
    ).all()
    customer_ids = {line.customer_id for line in lines}
    if not customer_ids:
        return
    existing = session.scalars(
        select(InvoiceCustomerFreightRecord).where(InvoiceCustomerFreightRecord.invoice_batch_id == batch.id)
    ).all()
    if {record.customer_id for record in existing} == customer_ids:
        return
    if existing:
        raise InvoiceBatchValidationError("客户集合已变化，请先重新分配运费并确认发票")
    for record in existing:
        session.delete(record)
    cbm_by_customer: dict[str, Decimal] = {}
    for line in lines:
        cbm_by_customer[line.customer_id] = cbm_by_customer.get(line.customer_id, Decimal("0")) + Decimal(line.cbm)
    total_freight = _money(batch.total_freight or Decimal("0"))
    total_cbm = sum(cbm_by_customer.values(), Decimal("0"))
    allocated = Decimal("0.00")
    now = _now()
    items = list(cbm_by_customer.items())
    for index, (customer_id, cbm) in enumerate(items):
        if total_cbm <= 0 or total_freight <= 0:
            freight = Decimal("0.00")
        elif index == len(items) - 1:
            freight = _money(total_freight - allocated)
        else:
            freight = _money(total_freight * cbm / total_cbm)
            allocated += freight
        session.add(
            InvoiceCustomerFreightRecord(
                id=new_compact_id("invoice-freight"),
                invoice_batch_id=batch.id,
                customer_id=customer_id,
                cbm=cbm,
                freight_allocation=freight,
                manually_adjusted=False,
                updated_at=now,
            )
        )


def _freight_summary_lines(
    lines: list[InvoiceDraftLineRecord],
    freight_records: dict[str, InvoiceCustomerFreightRecord],
) -> list[InvoiceFreightSummaryLine]:
    grouped: dict[str, dict[str, Any]] = {}
    for line in lines:
        bucket = grouped.setdefault(
            line.customer_id,
            {"order_numbers": [], "volume": Decimal("0"), "packages": Decimal("0")},
        )
        bucket["order_numbers"].append(line.order_no)
        bucket["volume"] += Decimal(line.cbm)
        bucket["packages"] += Decimal(line.packages)
    summary: list[InvoiceFreightSummaryLine] = []
    for customer_id, bucket in grouped.items():
        record = freight_records.get(customer_id)
        summary.append(
            InvoiceFreightSummaryLine(
                order_numbers=_unique_text(bucket["order_numbers"]),
                freight_allocation=record.freight_allocation if record is not None else Decimal("0.00"),
                volume=bucket["volume"],
                packages=bucket["packages"],
            )
        )
    return sorted(summary, key=lambda row: -row.volume)


def _current_generation_slots(session: Session, batch: InvoiceBatchRecord, *, include_legacy_general=False) -> list[InvoiceFileSlotRecord]:
    version = batch.confirmed_version
    slots = session.scalars(
        select(InvoiceFileSlotRecord)
        .where(
            InvoiceFileSlotRecord.invoice_batch_id == batch.id,
            InvoiceFileSlotRecord.version_number == version,
        )
        .order_by(InvoiceFileSlotRecord.scope_key, InvoiceFileSlotRecord.output_kind)
    ).all()
    ci_scopes = {slot.scope_key for slot in slots if slot.output_kind == "ci_xlsx"}
    # General INV/PI now use their own on-demand task. Frozen older invoice
    # tasks still execute their saved slot plans, including legacy General INV.
    return [slot for slot in slots if slot.scope_key != "general_documents"
        and (include_legacy_general or slot.output_kind != "general_inv_xlsx") and not (
            slot.scope_key in ci_scopes and slot.output_kind in {"inv_xlsx", "pl_xlsx"})]


def _refresh_batch_completion(session: Session, batch: InvoiceBatchRecord) -> None:
    header = batch.header_snapshot or {}
    if header.get("invoice_cancelled") or header.get("line_removal_intent", {}).get("cancel_invoice"):
        return
    if batch.edit_state == InvoiceEditState.DIRTY.value or batch.working_version != batch.confirmed_version:
        return
    version = batch.confirmed_version
    if (batch.published_version == version and batch.status == ShipmentOrderStatus.COMPLETED.value
            and batch.edit_state == InvoiceEditState.CLEAN.value):
        return
    slots = _current_generation_slots(session, batch)
    blocking = [slot for slot in slots if slot.output_kind != "pd_xlsx"]
    if any((session.get(GeneratedFileRecord, slot.generated_file_id).snapshot or {}).get('payment_state') == 'awaiting_ledger'
           for slot in blocking if slot.generated_file_id and session.get(GeneratedFileRecord, slot.generated_file_id)):
        return
    if blocking and all(slot.status == InvoiceFileStatus.SUCCEEDED.value for slot in blocking):
        batch.status = ShipmentOrderStatus.COMPLETED.value
        batch.published_version = version
        batch.edit_state = InvoiceEditState.CLEAN.value
        batch.updated_at = _now()
        batch.row_version += 1
        shipment = session.get(ShipmentRecord, batch.shipment_id)
        if shipment is not None:
            shipment.status = ShipmentOrderStatus.COMPLETED.value
            shipment.row_version += 1


def _slot_output(session: Session, slot: InvoiceFileSlotRecord) -> InvoiceBatchFileOutput:
    generated = session.get(GeneratedFileRecord, slot.generated_file_id) if slot.generated_file_id else None
    return _file_slot_output(slot, generated)


def _file_slot_output(
    slot: InvoiceFileSlotRecord, generated: GeneratedFileRecord | None,
) -> InvoiceBatchFileOutput:
    if generated is not None and (generated.snapshot or {}).get('payment_state') == 'awaiting_ledger':
        previous = (generated.snapshot or {}).get('previous_published_file')
        if previous and previous.get('output'):
            return InvoiceBatchFileOutput.model_validate(previous['output'])
        return InvoiceBatchFileOutput(file_slot_id=slot.id, invoice_batch_id=slot.invoice_batch_id,
            version_number=slot.version_number, scope_key=slot.scope_key, customer_id=slot.customer_id,
            output_kind=slot.output_kind, status=InvoiceFileStatus.RUNNING.value, attempt_count=slot.attempt_count,
            error_message='已生成，正在确认预付款入账')
    return InvoiceBatchFileOutput(
        file_slot_id=slot.id,
        invoice_batch_id=slot.invoice_batch_id,
        version_number=slot.version_number,
        scope_key=slot.scope_key,
        customer_id=slot.customer_id,
        output_kind=slot.output_kind,
        status=slot.status,
        file_name=generated.file_name if generated else None,
        mime_type=generated.mime_type if generated else None,
        file_size=generated.file_size if generated else None,
        storage_object_id=generated.storage_object_id if generated else None,
        version_id=generated.version_id if generated else None,
        error_message=slot.error_message,
        attempt_count=slot.attempt_count,
        is_placeholder=slot.output_kind == "pd_xlsx" and (
            generated is None or (generated.snapshot or {}).get("source") not in {"durable_upload", "collaboration_packing"}
        ),
    )


def _get_batch(session: Session, batch_id: str, *, for_update: bool = False) -> InvoiceBatchRecord:
    query = select(InvoiceBatchRecord).where(InvoiceBatchRecord.id == batch_id)
    batch = lock_invoice_batch(session, batch_id) if for_update else session.scalar(query)
    if batch is None:
        raise InvoiceBatchNotFoundError(f"发票批次不存在：{batch_id}")
    if for_update:
        preserve_invoice_order(session, batch)
    return batch


def _simple_pdf(lines: list[str]) -> bytes:
    objects: list[bytes] = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        f"<< /Type /Pages /Kids [{' '.join(f'{3 + index * 2} 0 R' for index in range(len(lines)))}] /Count {len(lines)} >>".encode(),
    ]
    for index, text in enumerate(lines):
        page_no = 3 + index * 2
        content_no = page_no + 1
        stream = _pdf_text_stream(text)
        objects.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 {3 + len(lines) * 2} 0 R >> >> /Contents {content_no} 0 R >>".encode()
        )
        objects.append(b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream")
    objects.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    chunks = [b"%PDF-1.4\n"]
    offsets = [0]
    for number, obj in enumerate(objects, start=1):
        offsets.append(sum(len(chunk) for chunk in chunks))
        chunks.append(f"{number} 0 obj\n".encode() + obj + b"\nendobj\n")
    xref_offset = sum(len(chunk) for chunk in chunks)
    chunks.append(f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode())
    for offset in offsets[1:]:
        chunks.append(f"{offset:010d} 00000 n \n".encode())
    chunks.append(
        f"trailer\n<< /Root 1 0 R /Size {len(objects) + 1} >>\nstartxref\n{xref_offset}\n%%EOF\n".encode()
    )
    return b"".join(chunks)


def _pdf_text_stream(text: str) -> bytes:
    if not text:
        return b""
    escaped = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    return f"BT /F1 20 Tf 72 720 Td ({escaped}) Tj ET".encode()


def _unique_text(values: list[str]) -> list[str]:
    unique: list[str] = []
    for value in values:
        text = str(value).strip()
        if text and text not in unique:
            unique.append(text)
    return unique


def _now() -> str:
    return datetime.now(UTC).isoformat()
