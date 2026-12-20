from dataclasses import dataclass

from sqlalchemy import Select, desc, select
from sqlalchemy.orm import Session

from mu_contract_api.modules.documents.models import GeneratedFileRecord
from mu_contract_api.modules.documents.schemas import GeneratedFileMetadata, GenerationResult
from mu_contract_api.modules.platform.models import (
    AuditLogRecord,
    DocumentJobRecord,
    NotificationEventRecord,
)
from mu_contract_api.modules.platform.repository import (
    persist_audit_event,
    persist_document_job,
    persist_notification_event,
)
from mu_contract_api.modules.platform.schemas import AuditEvent, DocumentJob, NotificationEvent


@dataclass(frozen=True)
class DocumentGenerationPersistenceResult:
    generated_file: GeneratedFileRecord
    document_job: DocumentJobRecord
    audit_log: AuditLogRecord
    notification_event: NotificationEventRecord


def persist_generated_file(
    session: Session,
    generated_file: GeneratedFileMetadata,
    *,
    record_id: str,
) -> GeneratedFileRecord:
    record = GeneratedFileRecord(
        id=record_id,
        output_kind=generated_file.output_kind,
        object_type=generated_file.object_type,
        object_id=generated_file.object_id,
        version_number=generated_file.version_number,
        file_name=generated_file.file_name,
        storage_path=generated_file.storage_path,
        storage_object_id=generated_file.storage_object_id,
        version_id=generated_file.version_id,
        mime_type=generated_file.mime_type,
        file_size=generated_file.file_size,
        file_hash=generated_file.file_hash,
        document_job_id=generated_file.document_job_id,
        snapshot=generated_file.snapshot,
        created_by_account_id=generated_file.created_by_account_id,
        created_at=generated_file.created_at,
    )
    session.add(record)
    return record


def get_latest_generated_file(
    session: Session,
    *,
    output_kind: str,
    object_type: str,
    object_id: str,
) -> GeneratedFileRecord | None:
    statement: Select[tuple[GeneratedFileRecord]] = (
        select(GeneratedFileRecord)
        .where(
            GeneratedFileRecord.output_kind == output_kind,
            GeneratedFileRecord.object_type == object_type,
            GeneratedFileRecord.object_id == object_id,
        )
        .order_by(desc(GeneratedFileRecord.version_number), desc(GeneratedFileRecord.created_at))
        .limit(1)
    )
    return session.scalar(statement)


def persist_document_generation_bundle(
    session: Session,
    result: GenerationResult,
    *,
    generated_file_id: str,
    audit_event: AuditEvent,
    audit_record_id: str,
    notification_event: NotificationEvent,
    notification_event_id: str,
    notification_created_at: str,
    notification_payload_snapshot: dict | None = None,
) -> DocumentGenerationPersistenceResult:
    document_job = persist_document_job(
        session,
        DocumentJob.model_validate(result.document_job),
    )
    session.flush()
    generated_file = persist_generated_file(
        session,
        result.generated_file,
        record_id=generated_file_id,
    )
    audit_log = persist_audit_event(
        session,
        audit_event,
        record_id=audit_record_id,
    )
    notification = persist_notification_event(
        session,
        notification_event,
        event_id=notification_event_id,
        created_at=notification_created_at,
        payload_snapshot=notification_payload_snapshot,
    )
    return DocumentGenerationPersistenceResult(
        generated_file=generated_file,
        document_job=document_job,
        audit_log=audit_log,
        notification_event=notification,
    )
