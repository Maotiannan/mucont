import base64
from collections.abc import Callable
from io import BytesIO
from typing import Any

from pydantic import BaseModel
from sqlalchemy.orm import Session, sessionmaker

from mu_contract_api.core.database import session_scope
from mu_contract_api.core.ids import new_compact_id
from mu_contract_api.modules.documents.repository import (
    get_latest_generated_file,
    persist_document_generation_bundle,
)
from mu_contract_api.modules.documents.schemas import (
    GenerateDocumentRequest,
    GeneratedFileMetadata,
    GenerationResult,
    RenderedDocument,
)
from mu_contract_api.modules.documents.service import (
    render_document,
    versioned_storage_path,
)
from mu_contract_api.modules.file_storage.nas import NasReplicaAdapter
from mu_contract_api.modules.file_storage.schemas import FileOwner, PublishRequest
from mu_contract_api.modules.file_storage.service import DurableFileService
from mu_contract_api.modules.platform.audit import record_audit_event
from mu_contract_api.modules.platform.notifications import render_notification_event
from mu_contract_api.modules.platform.documents import (
    create_document_job,
    mark_job_running,
    mark_job_succeeded,
)
from mu_contract_api.modules.platform.schemas import (
    AuditEvent,
    AuditEventInput,
    NotificationEvent,
    NotificationRenderRequest,
    NotificationTemplate,
    DocumentJobInput,
)
from mu_contract_api.modules.platform.storage import LocalStorageService
from mu_contract_api.modules.platform.document_tasks import DocumentTaskFile, DocumentTaskSummary
from mu_contract_api.modules.platform.repository import (
    fail_document_task,
    persist_document_task_summary,
    register_document_task_summary,
)

AuditEventFactory = Callable[[GenerateDocumentRequest, GeneratedFileMetadata, dict[str, Any]], AuditEvent]
NotificationEventFactory = Callable[[GenerateDocumentRequest, GeneratedFileMetadata], NotificationEvent]

class DocumentExecutionError(ValueError):
    pass


class PersistedDocumentGenerateRequest(BaseModel):
    generation: GenerateDocumentRequest
    document_job_id: str | None = None
    generated_file_id: str | None = None
    storage_object_id: str | None = None
    audit_record_id: str | None = None
    notification_event_id: str | None = None
    include_content_base64: bool = False


class PersistedRenderedDocumentGenerateRequest(BaseModel):
    generation: GenerateDocumentRequest
    rendered: RenderedDocument
    document_job_id: str | None = None
    generated_file_id: str | None = None
    storage_object_id: str | None = None
    audit_record_id: str | None = None
    notification_event_id: str | None = None
    include_content_base64: bool = False


class PersistedDocumentGenerationResult(BaseModel):
    generated_file_id: str
    storage_object_id: str
    version_id: str
    first_replica: str
    synchronization_state: str
    audit_record_id: str
    notification_event_id: str
    generated_file: GeneratedFileMetadata
    document_job: dict[str, Any]
    audit_event: AuditEvent
    notification_event: NotificationEvent
    content_base64: str | None = None


def execute_document_generation(
    request: PersistedDocumentGenerateRequest,
    *,
    session_factory: sessionmaker[Session],
    storage: LocalStorageService,
    file_service: DurableFileService | None = None,
    audit_event_factory: AuditEventFactory | None = None,
    notification_event_factory: NotificationEventFactory | None = None,
) -> PersistedDocumentGenerationResult:
    return _execute_rendered_generation(
        request,
        lambda: render_document(request.generation),
        session_factory=session_factory,
        storage=storage,
        file_service=file_service,
        audit_event_factory=audit_event_factory,
        notification_event_factory=notification_event_factory,
    )


def execute_rendered_document_generation(
    request: PersistedRenderedDocumentGenerateRequest,
    *,
    session_factory: sessionmaker[Session],
    storage: LocalStorageService,
    file_service: DurableFileService | None = None,
    audit_event_factory: AuditEventFactory | None = None,
    notification_event_factory: NotificationEventFactory | None = None,
) -> PersistedDocumentGenerationResult:
    return _execute_rendered_generation(
        request,
        request.rendered,
        session_factory=session_factory,
        storage=storage,
        file_service=file_service,
        audit_event_factory=audit_event_factory,
        notification_event_factory=notification_event_factory,
    )


def _execute_rendered_generation(
    request: PersistedDocumentGenerateRequest | PersistedRenderedDocumentGenerateRequest,
    rendered: RenderedDocument | Callable[[], RenderedDocument],
    *,
    session_factory: sessionmaker[Session],
    storage: LocalStorageService,
    file_service: DurableFileService | None,
    audit_event_factory: AuditEventFactory | None,
    notification_event_factory: NotificationEventFactory | None,
) -> PersistedDocumentGenerationResult:
    generation = request.generation
    generated_file_id = request.generated_file_id or _new_id("generated-file")
    job = create_document_job(
        DocumentJobInput(
            job_type=generation.output_kind,
            object_type=generation.object_type,
            object_id=generation.object_id,
            payload_snapshot=generation.model_dump(mode="json"),
            requested_by_account_id=generation.requested_by_account_id,
            input_version=str(generation.version_number),
        ),
        now=generation.now,
        job_id=request.document_job_id,
    )
    running_job = mark_job_running(job, now=generation.now)
    task = DocumentTaskSummary(
        task_id=running_job.id,
        task_type=generation.output_kind,
        object_type=generation.object_type,
        object_id=generation.object_id,
        input_version=str(generation.version_number),
        idempotency_key=running_job.idempotency_key,
        status="running",
        current_phase="rendering",
        files=(DocumentTaskFile(
            file_id=generated_file_id,
            output_kind=generation.output_kind,
            file_name=generation.output_kind,
            status="running",
        ),),
    )
    with session_scope(session_factory) as session:
        _ensure_next_version(session, generation)
        _record, created = register_document_task_summary(
            session, task, now=generation.now,
            requested_by_account_id=generation.requested_by_account_id,
        )
        if not created:
            raise DocumentExecutionError(
                f"相同输入已有生成任务正在执行：{_record.id}，请查询 /platform/document-jobs/{_record.id}"
            )

    try:
        service = file_service or _legacy_file_service(storage)
        rendered = rendered() if callable(rendered) else rendered
        logical_path = versioned_storage_path(rendered.storage_path, generation.version_number)
        storage_object_id = request.storage_object_id or _new_id("storage-object")
        audit_record_id = request.audit_record_id or _new_id("audit")
        notification_event_id = request.notification_event_id or _new_id("notification")
        publish_request = PublishRequest(
            logical_path=logical_path,
            storage_object_id=storage_object_id,
            file_name=rendered.file_name,
            content_type=rendered.mime_type,
            operation_scope=(
                f"generated:{generation.object_type}:{generation.object_id}:{generation.output_kind}"
            ),
            idempotency_key=(
                f"{generation.object_type}:{generation.object_id}:{generation.output_kind}:"
                f"v{generation.version_number}"
            ),
            actor_account_id=generation.requested_by_account_id,
            owner=FileOwner(
                object_type=generation.object_type,
                object_id=generation.object_id,
                role=generation.output_kind,
                link_key="current",
            ),
        )
        with service.prepare_stream(publish_request, BytesIO(rendered.content)) as prepared:
            if (
                prepared.metadata.byte_size != rendered.file_size
                or prepared.metadata.sha256 != rendered.file_hash
            ):
                raise DocumentExecutionError("Rendered document metadata does not match its content")
            with session_scope(session_factory) as session:
                _ensure_next_version(session, generation)
                pending = service.prepare_pending_version(
                    session,
                    request=publish_request,
                    prepared=prepared,
                )
            receipt = service.publish_pending(pending, prepared=prepared)
            succeeded_job = mark_job_succeeded(
                running_job,
                result_file_path=logical_path,
                now=generation.now,
            ).model_copy(
                update={
                    "result_storage_object_id": pending.storage_object_id,
                    "result_version_id": pending.version_id,
                }
            )
            generated_file = GeneratedFileMetadata(
                output_kind=generation.output_kind,
                object_type=generation.object_type,
                object_id=generation.object_id,
                version_number=generation.version_number,
                file_name=rendered.file_name,
                storage_path=logical_path,
                mime_type=rendered.mime_type,
                file_size=prepared.metadata.byte_size,
                file_hash=prepared.metadata.sha256,
                document_job_id=succeeded_job.id,
                snapshot=rendered.snapshot,
                created_by_account_id=generation.requested_by_account_id,
                created_at=generation.now,
                storage_object_id=pending.storage_object_id,
                version_id=pending.version_id,
                first_replica=receipt.first_replica,
                synchronization_state="pending",
            )
            generation_result = GenerationResult(
                generated_file=generated_file,
                document_job=succeeded_job.model_dump(mode="json"),
                content_base64=(
                    base64.b64encode(rendered.content).decode("ascii")
                    if request.include_content_base64
                    else None
                ),
            )
            audit_event = (audit_event_factory or _audit_event)(
                generation,
                generated_file,
                generation_result.document_job,
            )
            notification_event = (notification_event_factory or _notification_event)(
                generation,
                generated_file,
            )
            with session_scope(session_factory) as session:
                def business_writer(confirmed):
                    confirmed.object.linked_object_type = generated_file.object_type
                    confirmed.object.linked_object_id = generated_file.object_id
                    return persist_document_generation_bundle(
                        session,
                        generation_result,
                        generated_file_id=generated_file_id,
                        audit_event=audit_event,
                        audit_record_id=audit_record_id,
                        notification_event=notification_event,
                        notification_event_id=notification_event_id,
                        notification_created_at=generation.now,
                        notification_payload_snapshot={
                            "generated_file": generated_file.model_dump(mode="json")
                        },
                    )

                finalized = service.finalize_generated_version(
                    session,
                    pending=pending,
                    receipt=receipt,
                    business_writer=business_writer,
                )
                persisted = finalized.business_result
                task = task.with_file(DocumentTaskFile(
                    file_id=generated_file_id,
                    output_kind=generation.output_kind,
                    file_name=rendered.file_name,
                    status="succeeded",
                    version_id=finalized.publication.version.id,
                    storage_object_id=finalized.publication.object.id,
                    downloadable=True,
                ))
                persist_document_task_summary(
                    session, task, now=generation.now,
                    requested_by_account_id=generation.requested_by_account_id,
                )
                result = PersistedDocumentGenerationResult(
                    generated_file_id=persisted.generated_file.id,
                    storage_object_id=finalized.publication.object.id,
                    version_id=finalized.publication.version.id,
                    first_replica=finalized.publication.first_replica,
                    synchronization_state=finalized.publication.job.state,
                    audit_record_id=persisted.audit_log.id,
                    notification_event_id=persisted.notification_event.id,
                    generated_file=generated_file,
                    document_job=generation_result.document_job,
                    audit_event=audit_event,
                    notification_event=notification_event,
                    content_base64=generation_result.content_base64,
                )
            return result

    except Exception:
        fail_document_task(session_factory, task.task_id)
        raise


def _legacy_file_service(storage: LocalStorageService) -> DurableFileService:
    nas = NasReplicaAdapter(
        storage_root=storage.root,
        project_root=storage.root,
        runtime=storage.runtime,
    )
    return DurableFileService(mode="legacy_nas", nas=nas, r2=None)


def _ensure_next_version(session: Session, generation: GenerateDocumentRequest) -> None:
    latest = get_latest_generated_file(
        session,
        output_kind=generation.output_kind,
        object_type=generation.object_type,
        object_id=generation.object_id,
    )
    if latest is not None and generation.version_number <= latest.version_number:
        raise DocumentExecutionError(
            "Document version must be greater than latest generated version "
            f"({latest.version_number})"
        )


def _audit_event(
    generation: GenerateDocumentRequest,
    generated_file: GeneratedFileMetadata,
    document_job: dict[str, Any],
) -> AuditEvent:
    return record_audit_event(
        AuditEventInput(
            actor_account_id=generation.requested_by_account_id,
            action="document.generated",
            object_type=generation.object_type,
            object_id=generation.object_id,
            before=None,
            after={
                "generated_file": generated_file.model_dump(mode="json"),
                "document_job": document_job,
            },
            metadata={
                "output_kind": generation.output_kind,
                "version_number": generation.version_number,
                "file_name": generated_file.file_name,
            },
        ),
        now=generation.now,
    )


def _notification_event(
    generation: GenerateDocumentRequest,
    generated_file: GeneratedFileMetadata,
) -> NotificationEvent:
    return render_notification_event(
        NotificationRenderRequest(
            template_key="document.generated",
            channel="in_app",
            preferred_language="en",
            variables={"file_name": generated_file.file_name},
            templates=[
                NotificationTemplate(
                    key="document.generated",
                    channel="in_app",
                    language="en",
                    body_template="Document {{file_name}} has been generated.",
                    required_variables=["file_name"],
                )
            ],
            recipient_account_id=generation.requested_by_account_id,
            object_type=generation.object_type,
            object_id=generation.object_id,
        )
    )


def _new_id(prefix: str) -> str:
    return new_compact_id(prefix)
