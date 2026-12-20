"""Durable PI PDF/publication work, using an immutable submission-time workbook."""
import base64
import hashlib
from datetime import UTC, datetime

from sqlalchemy import select

from mu_contract_api.core.database import session_scope
from mu_contract_api.core.generation_metrics import emit_generation_timing, measure_generation_stage
from mu_contract_api.modules.documents.schemas import RenderedDocument
from mu_contract_api.modules.platform.document_tasks import DocumentTaskSummary
from mu_contract_api.modules.platform.models import DocumentJobRecord
from mu_contract_api.modules.platform.repository import (
    find_active_document_task, persist_document_task_summary, register_document_task_summary,
)
from mu_contract_api.modules.real_flow import service
from mu_contract_api.modules.real_flow.models import BusinessPiRecord
from mu_contract_api.modules.real_flow.schemas import BusinessFileGenerateRequest, BusinessFileGenerateResult


def _queued_result(payload, task):
    return BusinessFileGenerateResult(workflow_run_id=payload.workflow_run_id, workflow_kind="pi",
        business_key=payload.pi.order_no, status="queued", snapshot={}, files=[], task=task.to_dict())


def enqueue_pi_generation(payload, *, task, session_factory, storage, file_service, settings):
    with session_factory() as session:
        active = find_active_document_task(session, task.idempotency_key)
        if active is not None:
            if active.input_version != task.input_version:
                raise service.BusinessPiConflictError("该 PI 的上一版正在生成，请完成后再生成修改版")
            return _queued_result(payload, active)
        original = service._pi_record_revision(session.get(BusinessPiRecord, payload.workflow_run_id))
        if (payload.expected_source_updated_at is not None
            and original.get("updated_at") != payload.expected_source_updated_at):
            raise service.BusinessPiConflictError("PI 已被更新，请重新打开后再生成")
    timing = {}
    try:
        with measure_generation_stage(timing, "prepare_seconds"):
            workbook = service._render_pi_xlsx(service._enabled_pi_generation_payload(payload),
                storage=storage, settings=settings, session_factory=session_factory,
                file_service=file_service or service._legacy_pi_file_service(storage),
                generation_timing=timing)
    except Exception:
        emit_generation_timing("pi", None, timing, outcome="failed")
        raise
    timing["xlsx_bytes"] = len(workbook.content)
    with session_scope(session_factory) as session:
        current = session.scalar(select(BusinessPiRecord).where(
            BusinessPiRecord.id == payload.workflow_run_id).with_for_update())
        if service._pi_record_revision(current) != original:
            raise service.BusinessPiConflictError("PI 在准备文件时已修改，请重新生成")
        record, created = register_document_task_summary(session, task,
            now=datetime.now(UTC).isoformat(), requested_by_account_id=payload.requested_by_account_id)
        if not created:
            active = DocumentTaskSummary.from_dict(record.payload_snapshot["task_summary"])
            if active.input_version != task.input_version:
                raise service.BusinessPiConflictError("该 PI 的上一版正在生成，请完成后再生成修改版")
            return _queued_result(payload, active)
        record.payload_snapshot = {**record.payload_snapshot, "pi_execution": {
            "schema": 1, "request": payload.model_dump(mode="json"), "source_revision": original,
            **({"staff_session_digest":session.info["staff_session_digest"]} if session.info.get("staff") else {}),
            "workbook": {**workbook.model_dump(mode="json", exclude={"content"}),
                         "content_base64": base64.b64encode(workbook.content).decode("ascii")},
        }}
    emit_generation_timing("pi", task.task_id, timing, outcome="queued")
    return _queued_result(payload, task)


def resume_pi_generation(task_id, *, session_factory, storage, file_service):
    with session_scope(session_factory) as session:
        job = session.scalar(select(DocumentJobRecord).where(DocumentJobRecord.id == task_id).with_for_update())
        if job is None or job.status not in {"queued", "running"}:
            return None
        saved = (job.payload_snapshot or {}).get("pi_execution")
        if not isinstance(saved, dict) or saved.get("schema") != 1:
            return None
        task = DocumentTaskSummary.from_dict(job.payload_snapshot["task_summary"])
        payload = BusinessFileGenerateRequest.model_validate(saved["request"])
        data = dict(saved["workbook"])
        content = base64.b64decode(data.pop("content_base64"), validate=True)
        if hashlib.sha256(content).hexdigest() != data["file_hash"] or len(content) != data["file_size"]:
            raise service.BusinessPiValidationError("PI 工作簿快照内容校验失败")
        if task.object_id != payload.workflow_run_id or task.input_version != service._pi_source_content_hash(payload.pi):
            raise service.BusinessPiValidationError("PI 工作簿任务来源不一致")
        current = session.scalar(select(BusinessPiRecord).where(
            BusinessPiRecord.id == payload.workflow_run_id).with_for_update())
        if service._pi_record_revision(current) != saved["source_revision"]:
            raise service.BusinessPiConflictError("PI 在排队期间已修改或删除，请重新生成")
        if job.status == "running":
            job.attempts += 1  # Fences an old renderer whose advisory connection died.
        attempt = job.attempts
        task = task.transition("running", current_phase="rendering")
        persist_document_task_summary(session, task, now=datetime.now(UTC).isoformat(),
                                      requested_by_account_id=job.requested_by_account_id)
        queue_seconds = max(0, (datetime.now(UTC) - datetime.fromisoformat(job.created_at)).total_seconds())
    emit_generation_timing("pi", task_id, {"queue_seconds": queue_seconds}, outcome="queued")
    result = service._execute_pi_generation(payload, task=task, session_factory=session_factory,
        storage=storage, file_service=file_service, frozen_xlsx=RenderedDocument(content=content, **data),
        expected_source=saved["source_revision"], expected_attempt=attempt,
        # Only a server-frozen employee task rechecked by recovery_factory may supply this ID.
        verified_quote_customer=(payload.pi.customer.mark_sync or {}).get("customerId")
        if saved.get("staff_session_digest") else None)
    return result
