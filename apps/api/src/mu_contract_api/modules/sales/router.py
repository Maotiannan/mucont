from tempfile import TemporaryDirectory
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session, sessionmaker

from mu_contract_api.core.dependencies import (
    get_database_session_factory,
    get_durable_file_service,
    get_storage_service,
)
from mu_contract_api.modules.documents.execution import DocumentExecutionError
from mu_contract_api.modules.file_storage.repository import (
    FileLedgerNotFound,
    FileUploadOwnershipError,
    FileUploadStateConflict,
)
from mu_contract_api.modules.file_storage.service import DurableFileService
from mu_contract_api.modules.documents.schemas import AttachmentDocumentInput
from mu_contract_api.modules.platform.manual_reviews import ManualReviewEvidenceError
from mu_contract_api.modules.platform.permissions import (
    DocumentExecutionPermissionError,
    ExecutionActor,
)
from mu_contract_api.modules.platform.storage import LocalStorageService
from mu_contract_api.modules.platform.storage_access import storage_access
from mu_contract_api.modules.sales.documents import (
    execute_supplier_attachment_for_contract,
    generate_supplier_attachment_for_contract,
)
from mu_contract_api.modules.sales.schemas import CustomerContract, InquiryDraft, QuoteItemInput, QuoteVersion, SignatureEvidence
from mu_contract_api.modules.sales.signing import (
    ContractSigningConflictError,
    ContractSigningNotFoundError,
    execute_customer_contract_signing,
)
from mu_contract_api.modules.sales.workflow import (
    can_generate_supplier_attachments,
    confirm_quote_version,
    create_contract_from_confirmed_quote,
    create_quote_version,
    record_contract_signature,
    send_quote_version,
    submit_inquiry,
)
from mu_contract_api.modules.sales.workflow import SalesWorkflowError

router = APIRouter(prefix="/sales", tags=["sales"])


class QuoteSendPreviewRequest(BaseModel):
    inquiry: InquiryDraft
    quote_items: list[QuoteItemInput]
    sent_at: str | None = None


class ContractFromQuotePreviewRequest(BaseModel):
    sent_quote: QuoteVersion
    confirmed_by_account_id: str
    contract_id: str
    delivery_date: str
    payment_terms: str
    trade_terms: str
    port: str
    remarks: str | None = None


class AttachmentGatePreviewRequest(BaseModel):
    contract: CustomerContract


class ContractSignPreviewRequest(BaseModel):
    contract: CustomerContract
    evidence: SignatureEvidence


class ContractSignExecuteRequest(BaseModel):
    contract_id: str
    evidence: SignatureEvidence
    actor: ExecutionActor
    requested_by_account_id: str
    signature_id: str | None = None


class SupplierAttachmentGeneratePreviewRequest(BaseModel):
    contract: CustomerContract
    attachment: AttachmentDocumentInput
    requested_by_account_id: str
    now: str
    version_number: int = 1


class SupplierAttachmentGenerateExecuteRequest(SupplierAttachmentGeneratePreviewRequest):
    actor: ExecutionActor
    manual_review_evidence_id: str | None = None
    document_job_id: str | None = None
    generated_file_id: str | None = None
    storage_object_id: str | None = None
    audit_record_id: str | None = None
    notification_event_id: str | None = None
    include_content_base64: bool = False


@router.post("/inquiries/submit/preview")
@storage_access("database_read")
def inquiry_submit_preview(payload: InquiryDraft) -> dict[str, Any]:
    return submit_inquiry(payload).model_dump(mode="json")


@router.post("/quotes/send/preview")
@storage_access("database_read")
def quote_send_preview(payload: QuoteSendPreviewRequest) -> dict[str, Any]:
    inquiry = submit_inquiry(payload.inquiry)
    quote = create_quote_version(inquiry, payload.quote_items, existing_versions=[])
    sent = send_quote_version(quote, sent_at=payload.sent_at)
    return sent.model_dump(mode="json")


@router.post("/contracts/from-quote/preview")
@storage_access("database_read")
def contract_from_quote_preview(payload: ContractFromQuotePreviewRequest) -> dict[str, Any]:
    confirmed = confirm_quote_version(
        payload.sent_quote,
        confirmed_by_account_id=payload.confirmed_by_account_id,
    )
    contract = create_contract_from_confirmed_quote(
        confirmed,
        contract_id=payload.contract_id,
        delivery_date=payload.delivery_date,
        payment_terms=payload.payment_terms,
        trade_terms=payload.trade_terms,
        port=payload.port,
        remarks=payload.remarks,
    )
    return contract.model_dump(mode="json")


@router.post("/contracts/attachment-gate/preview")
@storage_access("database_read")
def attachment_gate_preview(payload: AttachmentGatePreviewRequest) -> dict[str, bool]:
    return {"can_generate_supplier_attachments": can_generate_supplier_attachments(payload.contract)}


@router.post("/contracts/sign/preview")
@storage_access("database_read")
def contract_sign_preview(payload: ContractSignPreviewRequest) -> dict[str, Any]:
    try:
        signed = record_contract_signature(payload.contract, payload.evidence)
        return signed.model_dump(mode="json")
    except SalesWorkflowError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/contracts/sign/execute")
@storage_access("file_write")
def contract_sign_execute(
    payload: ContractSignExecuteRequest,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict[str, Any]:
    try:
        result = execute_customer_contract_signing(
            contract_id=payload.contract_id,
            evidence=payload.evidence,
            session_factory=session_factory,
            actor=payload.actor,
            requested_by_account_id=payload.requested_by_account_id,
            signature_id=payload.signature_id,
        )
        return result.model_dump(mode="json")
    except DocumentExecutionPermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ContractSigningNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ContractSigningConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except FileLedgerNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except FileUploadOwnershipError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except FileUploadStateConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except SalesWorkflowError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/contracts/supplier-attachments/generate/preview")
@storage_access("database_read")
def supplier_attachment_generate_preview(payload: SupplierAttachmentGeneratePreviewRequest) -> dict[str, Any]:
    try:
        with TemporaryDirectory() as root:
            result = generate_supplier_attachment_for_contract(
                contract=payload.contract,
                attachment=payload.attachment,
                storage=LocalStorageService(root=root),
                requested_by_account_id=payload.requested_by_account_id,
                now=payload.now,
                version_number=payload.version_number,
            )
            return result.model_dump(mode="json")
    except SalesWorkflowError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/contracts/supplier-attachments/generate/execute")
@storage_access("file_write")
def supplier_attachment_generate_execute(
    payload: SupplierAttachmentGenerateExecuteRequest,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
    storage: LocalStorageService = Depends(get_storage_service),
    file_service: DurableFileService = Depends(get_durable_file_service),
) -> dict[str, Any]:
    try:
        result = execute_supplier_attachment_for_contract(
            contract=payload.contract,
            attachment=payload.attachment,
            session_factory=session_factory,
            storage=storage,
            file_service=file_service,
            actor=payload.actor,
            requested_by_account_id=payload.requested_by_account_id,
            now=payload.now,
            version_number=payload.version_number,
            manual_review_evidence_id=payload.manual_review_evidence_id,
            document_job_id=payload.document_job_id,
            generated_file_id=payload.generated_file_id,
            storage_object_id=payload.storage_object_id,
            audit_record_id=payload.audit_record_id,
            notification_event_id=payload.notification_event_id,
            include_content_base64=payload.include_content_base64,
        )
        return result.model_dump(mode="json")
    except DocumentExecutionPermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except DocumentExecutionError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ManualReviewEvidenceError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except SalesWorkflowError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
