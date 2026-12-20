"""Persistent attachment execution using the existing document ledger and worker.

Submission embeds the fully rendered DOCX (including template and image bytes).
Conversion/publication can then resume without looking up mutable business data.
The existing PostgreSQL session advisory lock is the execution lease; it has no
time expiry during Office conversion and is released on worker connection death.
Every transactional checkpoint also fences the monotonically increasing attempt.
"""
import base64
import hashlib
from datetime import UTC, datetime

from sqlalchemy import select

from mu_contract_api.core.database import session_scope
from mu_contract_api.modules.documents.schemas import RenderedDocument
from mu_contract_api.modules.platform.document_tasks import DocumentTaskSummary
from mu_contract_api.modules.platform.models import DocumentJobRecord
from mu_contract_api.modules.platform.repository import persist_document_task_summary


class AttachmentAttemptLost(RuntimeError):
    pass


def freeze_document(document: RenderedDocument) -> dict:
    return {**document.model_dump(mode="json", exclude={"content"}),
            "content_base64": base64.b64encode(document.content).decode("ascii")}


def thaw_document(data: dict) -> RenderedDocument:
    values = dict(data)
    content = base64.b64decode(values.pop("content_base64"), validate=True)
    if hashlib.sha256(content).hexdigest() != values["file_hash"] or len(content) != values["file_size"]:
        raise ValueError("合同附页冻结文件校验失败")
    return RenderedDocument(**values, content=content)


def assert_attempt(session, task_id: str, attempt: int) -> DocumentJobRecord:
    job = session.scalar(select(DocumentJobRecord).where(DocumentJobRecord.id == task_id)
                         .with_for_update().execution_options(populate_existing=True))
    if job is None or job.attempts != attempt or job.status not in {"queued", "running"}:
        raise AttachmentAttemptLost("合同附页执行权已变化，旧执行者不能发布")
    return job


def checkpoint(session, task_id: str, attempt: int, **updates) -> None:
    session.flush()
    job = assert_attempt(session, task_id, attempt)
    plan = dict(job.payload_snapshot["attachment_execution"])
    plan.update(updates)
    job.payload_snapshot = {**job.payload_snapshot, "attachment_execution": plan}
    job.updated_at = datetime.now(UTC).isoformat()


def resume_attachment_generation(task_id, *, session_factory, storage, file_service):
    from mu_contract_api.modules.documents.image_pipeline import DocumentImageProfile
    from mu_contract_api.modules.orders import service
    from mu_contract_api.modules.orders.schemas import ContractAttachmentGenerateRequest

    with session_scope(session_factory) as session:
        job = session.scalar(select(DocumentJobRecord).where(DocumentJobRecord.id == task_id).with_for_update())
        if job is None or job.status not in {"queued", "running"}:
            return None
        saved = (job.payload_snapshot or {}).get("attachment_execution")
        if not isinstance(saved, dict) or saved.get("schema") != 1:
            return None
        # Reclaiming under the session advisory lock fences a renderer whose
        # lock connection died while its CPU/Office process kept running.
        job.attempts += 1
        attempt = job.attempts
        task = DocumentTaskSummary.from_dict(job.payload_snapshot["task_summary"])
        task = task.transition("running", current_phase="rendering")
        persist_document_task_summary(session, task, now=datetime.now(UTC).isoformat(),
                                      requested_by_account_id=job.requested_by_account_id)
        checkpoint(session, task_id, attempt, heartbeat_at=datetime.now(UTC).isoformat())
    return service._execute_prepared_contract_attachment(
        ContractAttachmentGenerateRequest.model_validate(saved["request"]),
        rendered_docx=thaw_document(saved["docx"]),
        image_profile=DocumentImageProfile(**saved["image_profile"]), task=task,
        attempt=attempt, saved=saved, session_factory=session_factory, storage=storage,
        file_service=file_service,
    )
