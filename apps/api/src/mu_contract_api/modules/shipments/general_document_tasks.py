"""On-demand General INV/PI, independent of invoice accounting publication."""
import hashlib
import json
from dataclasses import replace
from datetime import date
from decimal import Decimal

from pydantic import BaseModel, ConfigDict
from sqlalchemy import select

from mu_contract_api.core.database import session_scope
from mu_contract_api.core.ids import new_compact_id
from mu_contract_api.modules.documents.models import GeneratedFileRecord
from mu_contract_api.modules.platform.document_tasks import DocumentTaskFile, DocumentTaskSummary
from mu_contract_api.modules.platform.models import DocumentJobRecord
from mu_contract_api.modules.platform.repository import (
    find_active_document_task,
    persist_document_task_summary,
    register_document_task_summary,
)
from mu_contract_api.modules.shipments import invoice_documents as invoice
from mu_contract_api.modules.shipments.general_document_model import (
    GeneralDocumentInput,
    fixed_document_date,
    missing_general_fields,
)
from mu_contract_api.modules.shipments.general_document_renderers import GENERAL_FORMAT_VERSION, render_general_documents
from mu_contract_api.modules.shipments.invoice_batches import (
    InvoiceBatchConflictError,
    InvoiceBatchValidationError,
)
from mu_contract_api.modules.shipments.invoice_document_builder import build_invoice_document_model
from mu_contract_api.modules.shipments.invoice_document_model import InvoiceBatchDocumentModel
from mu_contract_api.modules.shipments.invoice_template_snapshot import (
    decode_queued_template,
    queued_template,
)
from mu_contract_api.modules.shipments.models import InvoiceFileSlotRecord
from mu_contract_api.modules.shipments.workflow_schemas import InvoiceBatchGenerationResult
from mu_contract_api.modules.shipments.workflow_state import InvoiceFileStatus

GENERAL_SCOPE = "general_documents"
GENERAL_KINDS = ("general_inv_xlsx", "general_pi_xlsx")


class GeneralDocumentsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    invoice_batch_id: str
    expected_version: int | None = None
    force: bool = False


class GeneralDocumentsPreview(InvoiceBatchGenerationResult):
    missing_fields: list[str]
    blocking_reasons: list[str]
    ready: bool
    reference_date: str | None
    order_name: str | None
    company_name: str | None
    goods_source: str
    inv_amount_rule: str
    pi_amount_rule: str
    excluded_adjustments: list[str]


def _latest_invoice_job_id(session, batch):
    return session.scalar(select(DocumentJobRecord.id).where(
        DocumentJobRecord.object_id == batch.id, DocumentJobRecord.job_type == "invoice",
        DocumentJobRecord.status == "succeeded",
        DocumentJobRecord.payload_snapshot["invoice_execution"]["document_model"]["confirmed_version"].as_integer() == batch.confirmed_version,
    ).order_by(DocumentJobRecord.created_at.desc(), DocumentJobRecord.id.desc()).limit(1))


def source_revision(session, batch) -> str:
    """Track editable facts and the latest published invoice's frozen facts."""
    header = batch.header_snapshot or {}
    credit = header.get("credit_insurance") or {}
    value = {
        "working_version": batch.working_version, "confirmed_version": batch.confirmed_version,
        "invoice_number": batch.invoice_number, "container_no": batch.container_no,
        "consignee": batch.consignee, "total_freight": str(batch.total_freight),
        "credit": {key: credit.get(key) for key in ("orderName", "companyName", "address", "phone")},
        "freight_summary_overrides": header.get("freight_summary_overrides"),
        "reference_date": header.get("general_document_date"),
        "generation_input": header.get("generation_input"),
        # Explicit CI/PL regeneration can refresh projected marks without
        # changing the invoice's editable version or original frozen input.
        "published_invoice_task": _latest_invoice_job_id(session, batch),
    }
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def current_file_output(session, batch, slot, generated):
    output = invoice._file_slot_output(slot, generated)
    if slot.scope_key != GENERAL_SCOPE:
        return output
    snapshot = generated.snapshot if generated and generated.snapshot else {}
    stale = (slot.version_number != batch.confirmed_version or batch.edit_state == "有修改"
        or snapshot.get("general_format_version") != GENERAL_FORMAT_VERSION
        or snapshot.get("general_source_revision") != source_revision(session, batch))
    return output.model_copy(update={"stale": stale})


def _slots(session, batch):
    return list(session.scalars(select(InvoiceFileSlotRecord).where(
        InvoiceFileSlotRecord.invoice_batch_id == batch.id,
        InvoiceFileSlotRecord.version_number == batch.confirmed_version,
        InvoiceFileSlotRecord.scope_key == GENERAL_SCOPE)).all())


def _result(session, batch, task=None):
    return InvoiceBatchGenerationResult(batch_status=batch.status,
        files=[current_file_output(session, batch, slot,
            session.get(GeneratedFileRecord, slot.generated_file_id) if slot.generated_file_id else None)
            for slot in _slots(session, batch)], task=task.to_dict() if task else None)


def _generation_blockers(batch) -> list[str]:
    header = batch.header_snapshot or {}
    missing = missing_general_fields(header.get("credit_insurance") or {}, batch.consignee)
    reasons = ["无法生成 General 文件，缺少：" + "、".join(missing)] if missing else []
    if (not batch.confirmed_version or batch.working_version != batch.confirmed_version
            or batch.edit_state == "有修改"):
        reasons.append("存在未确认修改，请先保存发票后生成 General 文件")
    if header.get("invoice_cancelled") or header.get("line_removal_intent", {}).get("cancel_invoice"):
        reasons.append("已取消的发票不能生成 General 文件")
    if not (batch.invoice_number or "").strip():
        reasons.append("请先填写发票号")
    return reasons


def preview_general_documents(payload, *, session_factory):
    with session_factory() as session:
        batch = invoice._get_batch(session, payload.invoice_batch_id)
        header = batch.header_snapshot or {}
        credit = header.get("credit_insurance") or {}
        missing = missing_general_fields(credit, batch.consignee)
        blockers = _generation_blockers(batch)
        if payload.expected_version is not None and batch.row_version != payload.expected_version:
            blockers.append("发票已更新，请刷新后生成 General 文件")
        return GeneralDocumentsPreview(**{"missing_fields": missing, "blocking_reasons": blockers, "ready": not blockers,
            "reference_date": header.get("general_document_date"),
            "order_name": credit.get("orderName"), "company_name": credit.get("companyName"),
            "goods_source": "当前发票明细，General INV 与 General PI 共用",
            "inv_amount_rule": "商品货值加整票运费，合计四舍五入至整美元",
            "pi_amount_rule": "仅商品货值，合计四舍五入至整美元",
            "excluded_adjustments": ["FEE", "DISCOUNT", "DEPOSIT", "预付款"],
            **_result(session, batch).model_dump(mode="json")})


def _source_model(session, batch):
    # Prefer the most recent published invoice facts, including projected marks.
    # No second upstream lookup is performed by the General PI renderer.
    job_id = _latest_invoice_job_id(session, batch)
    if job_id:
        job = session.get(DocumentJobRecord, job_id)
        saved = (job.payload_snapshot or {}).get("invoice_execution", {}).get("document_model")
        if saved and saved.get("confirmed_version") == batch.confirmed_version:
            return InvoiceBatchDocumentModel.model_validate(saved)
    saved = (batch.header_snapshot or {}).get("generation_input")
    if saved and saved.get("confirmed_version") == batch.confirmed_version:
        return InvoiceBatchDocumentModel.model_validate(saved)
    return build_invoice_document_model(session, batch)


def generate_general_documents(payload, *, session_factory, actor_account_id=None):
    with session_scope(session_factory) as session:
        batch = invoice._get_batch(session, payload.invoice_batch_id, for_update=True)
        if payload.expected_version is not None and batch.row_version != payload.expected_version:
            raise InvoiceBatchConflictError("发票已更新，请刷新后生成 General 文件")
        header = batch.header_snapshot or {}
        credit = header.get("credit_insurance") or {}
        if blockers := _generation_blockers(batch):
            raise InvoiceBatchValidationError(blockers[0])
        key = f"invoice_general:invoice_batch:{batch.id}"
        active = find_active_document_task(session, key)
        if active:
            if active.input_version != source_revision(session, batch):
                raise InvoiceBatchConflictError("上一版 General 文件正在结束，请稍后重试")
            return _result(session, batch, active)
        result = _result(session, batch)
        if not payload.force and len(result.files) == 2 and all(
                file.status == "已生成" and not file.stale for file in result.files):
            return result
        model = _source_model(session, batch)
        if not model.customers or not any(context.lines for context in model.customers):
            raise InvoiceBatchValidationError("发票没有商品明细，不能生成 General 文件")
        today = date.fromisoformat(invoice._beijing_date())
        reference_date = fixed_document_date(header.get("general_document_date"), today=today)
        batch.header_snapshot = {**header, "general_document_date": reference_date.isoformat()}
        source = GeneralDocumentInput.from_contexts(contexts=model.customers,
            invoice_batch_id=batch.id, invoice_number=batch.invoice_number, credit=credit,
            consignee=batch.consignee.strip(), container_no=batch.container_no or "",
            reference_date=reference_date, generated_date=today,
            freight=Decimal(batch.total_freight or 0))
        slots = {slot.output_kind: slot for slot in _slots(session, batch)}
        for kind in GENERAL_KINDS:
            if kind not in slots:
                slots[kind] = InvoiceFileSlotRecord(id=new_compact_id("invoice-slot"), invoice_batch_id=batch.id,
                    version_number=batch.confirmed_version, scope_key=GENERAL_SCOPE, customer_id=None,
                    output_kind=kind, attempt_count=0, updated_at=invoice._now())
                session.add(slots[kind])
            slots[kind].status = InvoiceFileStatus.RUNNING.value
            slots[kind].error_message = None
            slots[kind].attempt_count += 1
        task = DocumentTaskSummary(task_id=new_compact_id("docjob"), task_type="invoice_general",
            object_type="invoice_batch", object_id=batch.id, input_version=source_revision(session, batch),
            idempotency_key=key, execution_mode="background", current_phase="queued",
            files=tuple(DocumentTaskFile(file_id=slots[kind].id, output_kind=kind,
                file_name=f"{batch.invoice_number}{' INV' if kind == 'general_inv_xlsx' else '_PI'}.xlsx")
                for kind in GENERAL_KINDS))
        job, created = register_document_task_summary(session, task, now=invoice._now(), requested_by_account_id=actor_account_id)
        if not created:
            raise InvoiceBatchConflictError("General 文件已在排队，请刷新状态")
        job.payload_snapshot = {**job.payload_snapshot, "general_execution": {
            "schema": 1, "input": source.model_dump(mode="json"),
            **({"staff_session_digest":session.info["staff_session_digest"]} if session.info.get("staff") else {}),
            "template": queued_template(session, batch, read_current=invoice._TEMPLATE_PATH.read_bytes),
            "slot_attempts": {slot.id: slot.attempt_count for slot in slots.values()},
            "confirmed_version": batch.confirmed_version,
        }}
        session.flush()
        return _result(session, batch, task)


def _validate(session, task_id, attempt=None):
    job = session.get(DocumentJobRecord, task_id)
    batch = invoice._get_batch(session, job.object_id, for_update=True)
    job = session.scalar(select(DocumentJobRecord).where(DocumentJobRecord.id == task_id)
        .with_for_update().execution_options(populate_existing=True))
    if job.status not in {"queued", "running"} or (attempt is not None and job.attempts != attempt):
        raise invoice.InvoiceGenerationLeaseLost("General 文件任务已由新执行接管")
    task = DocumentTaskSummary.from_dict(job.payload_snapshot["task_summary"])
    if task.input_version != source_revision(session, batch) or _generation_blockers(batch):
        raise InvoiceBatchConflictError("发票在生成期间已修改，请保存后重新生成 General 文件")
    expected = job.payload_snapshot["general_execution"]["slot_attempts"]
    slots = _slots(session, batch)
    if {slot.id: slot.attempt_count for slot in slots} != expected:
        raise InvoiceBatchConflictError("General 文件版本已变化，请重新生成")
    return batch, job, task, slots


def resume_general_documents(task_id, *, session_factory, storage, file_service):
    with session_scope(session_factory) as session:
        batch, job, task, slots = _validate(session, task_id)
        job.attempts += 1
        attempt, actor = job.attempts, job.requested_by_account_id
        saved = job.payload_snapshot["general_execution"]
        source = GeneralDocumentInput.model_validate(saved["input"])
        task = task.transition("running", current_phase="rendering")
        persist_document_task_summary(session, task, now=invoice._now(), requested_by_account_id=actor)
        plans = [invoice._InvoiceSlotRenderPlan(id=slot.id, invoice_batch_id=batch.id,
            version_number=slot.version_number, scope_key=slot.scope_key, customer_id=None,
            output_kind=slot.output_kind, attempt_count=slot.attempt_count) for slot in slots]
        batch_plan = invoice._InvoiceBatchRenderPlan(batch.id, batch.invoice_number, batch.confirmed_version)
    if "content_base64" in saved["template"]:
        template = decode_queued_template(saved["template"])
    else:
        with session_factory() as session, file_service.open_verified(session, saved["template"]["version_id"]) as handle:
            template = handle.read()
        if hashlib.sha256(template).hexdigest() != saved["template"]["sha256"]:
            raise InvoiceBatchValidationError("General 文件模板快照校验失败")
    outputs = _render(source, template, session_factory=session_factory, storage=storage, file_service=file_service)
    publications = {}
    by_kind = {output.snapshot["output_kind"]: output for output in outputs}
    for slot in plans:
        rendered = by_kind[slot.output_kind]
        rendered.snapshot = {**rendered.snapshot, "generation_task_id": task_id,
            "general_source_revision": task.input_version}
        with session_scope(session_factory) as session:
            _validate(session, task_id, attempt)
        publications[slot.id] = invoice._publish_rendered_invoice_slot(slot=slot, batch=batch_plan,
            rendered=rendered, actor_account_id=actor, file_service=file_service, session_factory=session_factory)
    # Both files become current together. A late result never replaces newer facts.
    with session_scope(session_factory) as session:
        batch, job, task, slots = _validate(session, task_id, attempt)
        for slot in slots:
            rendered, publication = by_kind[slot.output_kind], publications[slot.id]
            invoice._persist_rendered_invoice_slot(session, slot=slot, batch=batch, rendered=rendered,
                actor_account_id=actor, publication=publication, file_service=file_service)
            task = task.with_file(DocumentTaskFile(file_id=slot.id, output_kind=slot.output_kind,
                file_name=rendered.file_name, status="succeeded", downloadable=True,
                version_id=publication.pending.version_id, storage_object_id=publication.pending.storage_object_id))
        persist_document_task_summary(session, task, now=invoice._now(), requested_by_account_id=actor)
        return _result(session, batch, task)


def _render(source, template, *, session_factory, storage, file_service):
    from mu_contract_api.core.config import Settings
    from mu_contract_api.modules.real_flow import service
    from mu_contract_api.modules.real_flow.schemas import BusinessFileGenerateRequest
    from mu_contract_api.modules.shipments.general_document_renderers import general_pi_payload
    settings = Settings()
    selection = service._resolve_pi_seller_signature(session_factory=session_factory, storage=storage, settings=settings)
    payload = BusinessFileGenerateRequest(workflow_run_id=source.invoice_batch_id, now=invoice._now(), pi=general_pi_payload(source))
    with service._materialized_pi_render_inputs(payload, seller_signature=selection,
            session_factory=session_factory, file_service=file_service) as assets:
        return render_general_documents(source, template_content=template, project_root=settings.project_root,
            storage_root=storage.root, brand_logo_path=settings.pi_brand_logo_path,
            seller_signature_path=assets.seller_signature_path,
            seller_signature_missing_label=selection.missing_label, require_signature=True)


def fail_general_documents(task_id, *, session_factory, expected_attempt, error):
    with session_scope(session_factory) as session:
        job = session.get(DocumentJobRecord, task_id)
        if not job:
            return
        # Same batch -> job lock order as normal publication.
        from mu_contract_api.modules.shipments.workflow_locks import lock_invoice_batch
        lock_invoice_batch(session, job.object_id)
        job = session.scalar(select(DocumentJobRecord).where(DocumentJobRecord.id == task_id)
            .with_for_update().execution_options(populate_existing=True))
        if job.status not in {"queued", "running"} or job.attempts not in {expected_attempt, expected_attempt + 1}:
            return
        task = DocumentTaskSummary.from_dict(job.payload_snapshot["task_summary"])
        saved = job.payload_snapshot["general_execution"]
        message = str(error) if isinstance(error, (InvoiceBatchConflictError, InvoiceBatchValidationError)) else "General 文件生成失败，请重试；原文件仍保留"
        superseded = isinstance(error, (InvoiceBatchConflictError, invoice.InvoiceBatchNotFoundError))
        for file in task.files:
            slot = session.get(InvoiceFileSlotRecord, file.file_id)
            if slot and slot.attempt_count == saved["slot_attempts"].get(slot.id):
                slot.status = InvoiceFileStatus.FAILED.value
                slot.error_message = message
            task = task.with_file(replace(file, status="cancelled" if superseded else "failed",
                error_code="superseded" if superseded else "generation_failed", error_summary=message,
                downloadable=False, retryable=not superseded))
        persist_document_task_summary(session, task, now=invoice._now(), requested_by_account_id=job.requested_by_account_id)
