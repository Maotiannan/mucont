from typing import Any
from dataclasses import replace
from types import SimpleNamespace
from datetime import UTC, datetime

from sqlalchemy import and_, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker
from mu_contract_api.core.database import session_scope

from mu_contract_api.modules.platform.models import (
    AuditLogRecord,
    DocumentJobRecord,
    NotificationEventRecord,
    PlatformSettingDefinitionRecord,
    PlatformSettingValueRecord,
    StorageObjectRecord,
)
from mu_contract_api.modules.platform.schemas import (
    AuditEvent,
    DocumentJob,
    NotificationEvent,
    SettingDefinition,
    SettingOverride,
    StoredFile,
)
from mu_contract_api.modules.platform.document_tasks import DocumentTaskSummary


def fail_document_task(session_factory: sessionmaker[Session], task_id: str, *,
                       error_code: str = "generation_failed",
                       error_summary: str = "生成未完成，请检查模板和文件服务后重试。",
                       expected_attempt: int | None = None) -> None:
    """Release a failed execution's active key; preserve already committed files."""
    with session_scope(session_factory) as session:
        record = session.scalar(select(DocumentJobRecord).where(DocumentJobRecord.id == task_id).with_for_update())
        if (record is None or record.status not in {"queued", "running"}
            or (expected_attempt is not None and record.attempts != expected_attempt)):
            return
        task = DocumentTaskSummary.from_dict(record.payload_snapshot["task_summary"])
        for file in task.files:
            if file.status in {"queued", "running"}:
                task = task.with_file(replace(
                    file, status="failed", error_code=error_code,
                    error_summary=error_summary,
                    downloadable=False, retryable=True,
                ))
        persist_document_task_summary(session, task, now=datetime.now(UTC).isoformat(),
                                      requested_by_account_id=record.requested_by_account_id)


def _document_job_projection():
    # Queued tasks may contain megabytes of frozen workbook bytes. Do not bring
    # those private inputs into Python merely to poll a task or list its status.
    return select(
        *(column for column in DocumentJobRecord.__table__.columns if column.key != "payload_snapshot"),
        DocumentJobRecord.payload_snapshot["_task_metadata"].label("task_metadata"),
        DocumentJobRecord.payload_snapshot["task_summary"].label("task_summary"),
    )


def _projected_document_job(row) -> SimpleNamespace:
    values = dict(row)
    values["payload_snapshot"] = {
        "_task_metadata": values.pop("task_metadata") or {},
        "task_summary": values.pop("task_summary") or {},
    }
    return SimpleNamespace(**values)


def get_document_job_projection(session: Session, job_id: str) -> SimpleNamespace | None:
    row = session.execute(_document_job_projection().where(DocumentJobRecord.id == job_id)).mappings().first()
    return _projected_document_job(row) if row is not None else None


def list_document_job_records(
    session: Session, *, status: str | None, task_type: str | None,
    object_type: str | None, object_id: str | None,
    created_on_or_after: str | None, created_on_or_before: str | None,
    after: dict[str, str], limit: int,
) -> list[SimpleNamespace]:
    statement = _document_job_projection()
    for column, value in (
        (DocumentJobRecord.status, status), (DocumentJobRecord.job_type, task_type),
        (DocumentJobRecord.object_type, object_type), (DocumentJobRecord.object_id, object_id),
    ):
        if value is not None:
            statement = statement.where(column == value)
    # Historical timestamps include differing offsets. These filters explicitly
    # address the calendar date written in the record, not a UTC instant.
    if created_on_or_after:
        statement = statement.where(func.substr(DocumentJobRecord.created_at, 1, 10) >= created_on_or_after)
    if created_on_or_before:
        statement = statement.where(func.substr(DocumentJobRecord.created_at, 1, 10) <= created_on_or_before)
    if after:
        statement = statement.where(or_(
            DocumentJobRecord.created_at < after["created_at"],
            and_(DocumentJobRecord.created_at == after["created_at"], DocumentJobRecord.id < after["id"]),
        ))
    return [_projected_document_job(row) for row in session.execute(statement.order_by(
        DocumentJobRecord.created_at.desc(), DocumentJobRecord.id.desc(),
    ).limit(limit + 1)).mappings()]


def document_job_list_item(job: DocumentJobRecord | SimpleNamespace) -> dict[str, Any]:
    """Allowlisted lightweight projection; never return business inputs or raw errors."""
    payload = job.payload_snapshot if isinstance(job.payload_snapshot, dict) else {}
    metadata = payload.get("_task_metadata")
    metadata = metadata if isinstance(metadata, dict) else {}
    summary = payload.get("task_summary") if metadata.get("schema") == "generation_attempt_v1" else None
    summary = summary if isinstance(summary, dict) else {}
    return {
        "task_id": job.id, "task_type": job.job_type,
        "object_type": job.object_type, "object_id": job.object_id,
        "status": job.status, "input_version": metadata.get("input_version"),
        "execution_mode": metadata.get("execution_mode", "inline"),
        "current_phase": summary.get("current_phase"),
        **{key: summary.get(key) for key in (
            "total_files", "completed_files", "succeeded_files", "failed_files",
        )},
        "created_at": job.created_at, "updated_at": job.updated_at,
        "query_url": f"/platform/document-jobs/{job.id}",
    }


def find_active_document_task(session: Session, idempotency_key: str) -> DocumentTaskSummary | None:
    record = session.scalar(select(DocumentJobRecord).where(
        DocumentJobRecord.idempotency_key == idempotency_key,
        DocumentJobRecord.status.in_(("queued", "running")),
    ))
    summary = (record.payload_snapshot or {}).get("task_summary") if record else None
    return DocumentTaskSummary.from_dict(summary) if summary else None


def register_document_task_summary(
    session: Session, task: DocumentTaskSummary, *, now: str,
    requested_by_account_id: str | None,
) -> tuple[DocumentJobRecord, bool]:
    """Atomically claim an active idempotency key, returning an existing task on a race."""
    existing = find_active_document_task(session, task.idempotency_key)
    if existing is not None:
        return session.get(DocumentJobRecord, existing.task_id), False
    if session.get(DocumentJobRecord, task.task_id) is not None:
        raise ValueError("任务 ID 已存在；重新执行需要新的任务 ID")
    try:
        with session.begin_nested():
            record = persist_document_task_summary(
                session, task, now=now,
                requested_by_account_id=requested_by_account_id,
            )
            session.flush()
        return record, True
    except IntegrityError:
        existing = find_active_document_task(session, task.idempotency_key)
        if existing is None:
            raise
        return session.get(DocumentJobRecord, existing.task_id), False


def persist_document_task_summary(
    session: Session, task: DocumentTaskSummary, *, now: str,
    requested_by_account_id: str | None,
) -> DocumentJobRecord:
    """Store an attempt snapshot in the existing job ledger, in the caller's transaction.

    Each execution owns a unique ID. This is not an idempotency/locking primitive.
    File references remain in the file ledger. Queued execution plans may include
    immutable template/workbook bytes to survive process and release changes;
    public task projections never expose these private inputs.
    """
    record = session.get(DocumentJobRecord, task.task_id)
    if record is None:
        record = DocumentJobRecord(
            id=task.task_id, job_type=task.task_type, object_type=task.object_type,
            object_id=task.object_id, requested_by_account_id=requested_by_account_id,
            attempts=1, max_attempts=1, created_at=now,
        )
        session.add(record)
    elif (record.job_type, record.object_type) != (task.task_type, task.object_type):
        raise ValueError("任务 ID 已属于其他生成对象")
    elif record.status not in {"queued", "running"} and record.object_id != task.object_id:
        raise ValueError("已完成任务不能更换业务对象")
    else:
        # 合同附页在登记时只有稳定的文档编号，批次 ID 会在事务发布后产生。
        record.object_id = task.object_id
    record.status = task.status
    record.idempotency_key = task.idempotency_key
    record.updated_at = now
    record.payload_snapshot = {
        **(record.payload_snapshot or {}),
        "_task_metadata": {
            "schema": "generation_attempt_v1",
            "idempotency_key": task.idempotency_key,
            "input_version": task.input_version,
            "execution_mode": task.execution_mode,
        },
        "task_summary": task.to_dict(),
    }
    return record


def upsert_setting_definition(
    session: Session,
    definition: SettingDefinition,
) -> PlatformSettingDefinitionRecord:
    record = PlatformSettingDefinitionRecord(
        key=definition.key,
        value_type=definition.value_type,
        default_value=definition.default_value,
        group=definition.group,
        description=definition.description,
        is_secret=definition.is_secret,
    )
    return session.merge(record)


def upsert_setting_value(
    session: Session,
    override: SettingOverride,
    *,
    record_id: str,
    updated_at: str,
) -> PlatformSettingValueRecord:
    record = PlatformSettingValueRecord(
        id=record_id,
        key=override.key,
        scope_type=override.scope_type,
        scope_id=override.scope_id,
        value=override.value,
        updated_by_account_id=override.updated_by_account_id,
        updated_at=updated_at,
    )
    return session.merge(record)


def persist_audit_event(
    session: Session,
    event: AuditEvent,
    *,
    record_id: str,
) -> AuditLogRecord:
    record = AuditLogRecord(
        id=record_id,
        actor_account_id=event.actor_account_id,
        action=event.action,
        object_type=event.object_type,
        object_id=event.object_id,
        before=event.before,
        after=event.after,
        event_metadata=event.metadata,
        correlation_id=event.correlation_id,
        created_at=event.created_at,
    )
    session.add(record)
    return record


def _operation_scope(session, statement):
    staff = session.info.get("staff")
    if not staff or staff.level == 1:
        return statement
    from ..accounts.models import Account
    managed = select(Account.id).where(Account.muledger_user_id.in_(staff.ownerVisibleIds))
    return statement.where(AuditLogRecord.actor_account_id.in_(managed))


def count_operation_event_records(
    session: Session,
    *,
    since: str,
    action: str | None,
    result: str | None,
) -> int:
    statement = select(func.count()).select_from(AuditLogRecord).where(
        AuditLogRecord.created_at >= since,
        AuditLogRecord.event_metadata["event_kind"].as_string() == "business_operation",
    )
    statement = _operation_scope(session, statement)
    if action:
        statement = statement.where(AuditLogRecord.action == action)
    if result:
        statement = statement.where(AuditLogRecord.event_metadata["result"].as_string() == result)
    return int(session.scalar(statement) or 0)


def list_operation_event_records(
    session: Session,
    *,
    since: str,
    action: str | None,
    result: str | None,
    offset: int,
    limit: int,
) -> list[AuditLogRecord]:
    statement = select(AuditLogRecord).where(
        AuditLogRecord.created_at >= since,
        AuditLogRecord.event_metadata["event_kind"].as_string() == "business_operation",
    )
    statement = _operation_scope(session, statement)
    if action:
        statement = statement.where(AuditLogRecord.action == action)
    if result:
        statement = statement.where(AuditLogRecord.event_metadata["result"].as_string() == result)
    statement = statement.order_by(AuditLogRecord.created_at.desc(), AuditLogRecord.id.desc()).offset(offset).limit(limit)
    return list(session.scalars(statement).all())


def persist_storage_object(
    session: Session,
    stored_file: StoredFile,
    *,
    record_id: str,
    linked_object_type: str | None,
    linked_object_id: str | None,
    created_by_account_id: str | None,
    created_at: str,
    content_type: str | None = None,
) -> StorageObjectRecord:
    record = StorageObjectRecord(
        id=record_id,
        storage_path=stored_file.storage_path,
        file_name=stored_file.file_name,
        file_size=stored_file.file_size,
        file_hash=stored_file.file_hash,
        content_type=content_type,
        linked_object_type=linked_object_type,
        linked_object_id=linked_object_id,
        created_by_account_id=created_by_account_id,
        created_at=created_at,
        deleted_at=None,
    )
    session.add(record)
    return record


def persist_document_job(session: Session, job: DocumentJob) -> DocumentJobRecord:
    existing = session.get(DocumentJobRecord, job.id)
    existing_task_summary = ((existing.payload_snapshot or {}).get("task_summary")
                             if existing is not None else None)
    record = DocumentJobRecord(
        id=job.id,
        job_type=job.job_type,
        object_type=job.object_type,
        object_id=job.object_id,
        status=job.status,
        idempotency_key=job.idempotency_key,
        payload_snapshot={
            **job.payload_snapshot,
            "_task_metadata": {
                "idempotency_key": job.idempotency_key,
                "input_version": job.input_version,
                "execution_mode": job.execution_mode,
            },
            **({"task_summary": existing_task_summary} if existing_task_summary else {}),
        },
        requested_by_account_id=job.requested_by_account_id,
        attempts=job.attempts,
        max_attempts=job.max_attempts,
        result_file_path=job.result_file_path,
        result_storage_object_id=job.result_storage_object_id,
        result_version_id=job.result_version_id,
        error_message=job.error_message,
        created_at=job.created_at,
        updated_at=job.updated_at,
    )
    return session.merge(record)


def persist_notification_event(
    session: Session,
    event: NotificationEvent,
    *,
    event_id: str,
    created_at: str,
    payload_snapshot: dict[str, Any] | None = None,
    error_message: str | None = None,
    sent_at: str | None = None,
) -> NotificationEventRecord:
    record = NotificationEventRecord(
        id=event_id,
        template_key=event.template_key,
        channel=event.channel,
        language=event.language,
        subject=event.subject,
        body=event.body,
        recipient_account_id=event.recipient_account_id,
        object_type=event.object_type,
        object_id=event.object_id,
        status=event.status,
        skip_reason=event.skip_reason,
        payload_snapshot=payload_snapshot,
        error_message=error_message,
        created_at=created_at,
        sent_at=sent_at,
    )
    session.add(record)
    return record
