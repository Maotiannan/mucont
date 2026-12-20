from pydantic import BaseModel
from sqlalchemy.orm import Session, sessionmaker

from mu_contract_api.modules.documents.execution import (
    PersistedDocumentGenerateRequest,
    PersistedDocumentGenerationResult,
    execute_document_generation,
)
from mu_contract_api.modules.documents.schemas import (
    AttachmentDocumentInput,
    GenerateDocumentRequest,
    GeneratedFileMetadata,
)
from mu_contract_api.modules.documents.service import generate_document_to_storage
from mu_contract_api.modules.file_storage.service import DurableFileService
from mu_contract_api.modules.platform.audit import record_audit_event
from mu_contract_api.modules.platform.manual_reviews import (
    ManualReviewEvidenceReference,
    ManualReviewEvidenceRequirement,
    require_manual_review_evidence,
)
from mu_contract_api.modules.platform.notifications import render_notification_event
from mu_contract_api.modules.platform.permissions import (
    SUPPLIER_ATTACHMENT_EXECUTE_PERMISSION,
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
from mu_contract_api.modules.sales.schemas import CustomerContract
from mu_contract_api.modules.sales.workflow import SalesWorkflowError, can_generate_supplier_attachments


class SupplierAttachmentGenerationResult(BaseModel):
    generated_file: GeneratedFileMetadata
    document_job: dict
    audit_event: AuditEvent
    notification_event: NotificationEvent
    content_base64: str | None = None


def generate_supplier_attachment_for_contract(
    *,
    contract: CustomerContract,
    attachment: AttachmentDocumentInput,
    storage: LocalStorageService,
    requested_by_account_id: str,
    now: str,
    version_number: int = 1,
    job_id: str | None = None,
) -> SupplierAttachmentGenerationResult:
    _validate_supplier_attachment_generation(contract, attachment)

    generation = generate_document_to_storage(
        _supplier_attachment_document_request(
            contract=contract,
            attachment=attachment,
            requested_by_account_id=requested_by_account_id,
            now=now,
            version_number=version_number,
        ),
        storage=storage,
        job_id=job_id,
        include_content_base64=True,
    )
    audit_event = _supplier_attachment_audit_event(
        contract=contract,
        attachment=attachment,
        requested_by_account_id=requested_by_account_id,
        generated_file=generation.generated_file,
        document_job=generation.document_job,
        now=now,
    )
    notification_event = _supplier_attachment_notification_event(
        contract=contract,
        attachment=attachment,
    )
    return SupplierAttachmentGenerationResult(
        generated_file=generation.generated_file,
        document_job=generation.document_job,
        audit_event=audit_event,
        notification_event=notification_event,
        content_base64=generation.content_base64,
    )


def execute_supplier_attachment_for_contract(
    *,
    contract: CustomerContract,
    attachment: AttachmentDocumentInput,
    session_factory: sessionmaker[Session],
    storage: LocalStorageService,
    file_service: DurableFileService | None = None,
    actor: ExecutionActor,
    requested_by_account_id: str,
    now: str,
    version_number: int = 1,
    manual_review_evidence_id: str | None = None,
    document_job_id: str | None = None,
    generated_file_id: str | None = None,
    storage_object_id: str | None = None,
    audit_record_id: str | None = None,
    notification_event_id: str | None = None,
    include_content_base64: bool = False,
) -> PersistedDocumentGenerationResult:
    require_document_execution_permission(
        actor=actor,
        requested_by_account_id=requested_by_account_id,
        action=SUPPLIER_ATTACHMENT_EXECUTE_PERMISSION,
        target_customer_id=contract.customer_id,
        object_type="contract",
        object_id=contract.id,
    )
    _validate_supplier_attachment_generation(contract, attachment)
    manual_review_evidence = _require_supplier_attachment_manual_review_evidence(
        session_factory,
        evidence_id=manual_review_evidence_id,
        contract_id=contract.id,
    )
    generation_request = _supplier_attachment_document_request(
        contract=contract,
        attachment=attachment,
        requested_by_account_id=requested_by_account_id,
        now=now,
        version_number=version_number,
    )
    return execute_document_generation(
        PersistedDocumentGenerateRequest(
            generation=generation_request,
            document_job_id=document_job_id,
            generated_file_id=generated_file_id,
            storage_object_id=storage_object_id,
            audit_record_id=audit_record_id,
            notification_event_id=notification_event_id,
            include_content_base64=include_content_base64,
        ),
        session_factory=session_factory,
        storage=storage,
        file_service=file_service,
        audit_event_factory=lambda _generation, generated_file, document_job: _supplier_attachment_audit_event(
            contract=contract,
            attachment=attachment,
            requested_by_account_id=requested_by_account_id,
            generated_file=generated_file,
            document_job=document_job,
            now=now,
            manual_review_evidence=manual_review_evidence,
        ),
        notification_event_factory=lambda _generation, _generated_file: _supplier_attachment_notification_event(
            contract=contract,
            attachment=attachment,
        ),
    )


def _validate_supplier_attachment_generation(
    contract: CustomerContract,
    attachment: AttachmentDocumentInput,
) -> None:
    if not can_generate_supplier_attachments(contract):
        raise SalesWorkflowError("Supplier attachments require completed customer signature")
    if attachment.contract_id != contract.id:
        raise SalesWorkflowError("Attachment contract id must match the signed contract")


def _supplier_attachment_document_request(
    *,
    contract: CustomerContract,
    attachment: AttachmentDocumentInput,
    requested_by_account_id: str,
    now: str,
    version_number: int,
) -> GenerateDocumentRequest:
    return GenerateDocumentRequest(
        output_kind="attachment_pdf",
        object_type="contract",
        object_id=contract.id,
        version_number=version_number,
        requested_by_account_id=requested_by_account_id,
        now=now,
        attachment=attachment,
    )


def _supplier_attachment_audit_event(
    *,
    contract: CustomerContract,
    attachment: AttachmentDocumentInput,
    requested_by_account_id: str,
    generated_file: GeneratedFileMetadata,
    document_job: dict,
    now: str,
    manual_review_evidence: ManualReviewEvidenceReference | None = None,
) -> AuditEvent:
    metadata = {
        "contract_no": attachment.contract_no,
        "template_category": attachment.template_category,
    }
    if manual_review_evidence is not None:
        metadata["manual_review_evidence"] = manual_review_evidence.model_dump(mode="json")
    return record_audit_event(
        AuditEventInput(
            actor_account_id=requested_by_account_id,
            action="contract.supplier_attachment_generated",
            object_type="contract",
            object_id=contract.id,
            before={"status": contract.status},
            after={
                "generated_file": generated_file.model_dump(mode="json"),
                "document_job": document_job,
            },
            metadata=metadata,
        ),
        now=now,
    )


def _require_supplier_attachment_manual_review_evidence(
    session_factory: sessionmaker[Session],
    *,
    evidence_id: str | None,
    contract_id: str,
) -> ManualReviewEvidenceReference:
    with session_factory() as session:
        return require_manual_review_evidence(
            session,
            evidence_id=evidence_id,
            requirement=ManualReviewEvidenceRequirement(
                gate_id="customer-visible-documents",
                object_type="contract",
                object_id=contract_id,
                required_checkpoint_ids=[
                    "template-selection",
                    "special-appendix-terms",
                    "customer-visible-wording",
                    "rendered-layout",
                    "final-generated-file",
                ],
            ),
        )


def _supplier_attachment_notification_event(
    *,
    contract: CustomerContract,
    attachment: AttachmentDocumentInput,
) -> NotificationEvent:
    return render_notification_event(
        NotificationRenderRequest(
            template_key="attachment.generated",
            channel="in_app",
            preferred_language="en",
            variables={"contract_no": attachment.contract_no},
            templates=[
                NotificationTemplate(
                    key="attachment.generated",
                    channel="in_app",
                    language="en",
                    body_template="Supplier attachment for contract {{contract_no}} has been generated.",
                    required_variables=["contract_no"],
                )
            ],
            object_type="contract",
            object_id=contract.id,
        )
    )
