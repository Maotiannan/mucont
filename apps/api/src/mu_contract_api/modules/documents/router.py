import base64
import binascii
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
from mu_contract_api.modules.documents.execution import (
    DocumentExecutionError,
    PersistedDocumentGenerateRequest,
    execute_document_generation,
)
from mu_contract_api.modules.documents.models import GeneratedFileRecord
from mu_contract_api.modules.documents.pdf import OfficePdfConversionError, convert_office_document_to_pdf
from mu_contract_api.modules.documents.quality import DocumentQualityError, inspect_office_document_quality
from mu_contract_api.modules.documents.renderers import (
    render_contract_html,
    render_invoice_workbook_xlsx,
    render_supplier_attachment_docx,
)
from mu_contract_api.modules.documents.schemas import (
    AttachmentDocumentInput,
    ContractDocumentInput,
    DocumentQualityPreviewRequest,
    GenerateDocumentRequest,
    GeneratedFileMetadata,
    InvoiceWorkbookInput,
    RenderedDocument,
)
from mu_contract_api.modules.documents.service import generate_document_to_storage
from mu_contract_api.modules.file_storage.service import DurableFileService
from mu_contract_api.modules.platform.audit import record_audit_event
from mu_contract_api.modules.platform.manual_reviews import (
    ManualReviewEvidenceError,
    ManualReviewEvidenceReference,
    ManualReviewEvidenceRequirement,
    require_manual_review_evidence,
)
from mu_contract_api.modules.platform.permissions import (
    DOCUMENT_EXECUTE_PERMISSION,
    DocumentExecutionPermissionError,
    ExecutionActor,
    require_document_execution_permission,
)
from mu_contract_api.modules.platform.schemas import AuditEvent, AuditEventInput
from mu_contract_api.modules.platform.storage import LocalStorageService
from mu_contract_api.modules.platform.storage_access import storage_access

router = APIRouter(prefix="/documents", tags=["documents"])


class DocumentGenerateExecuteRequest(PersistedDocumentGenerateRequest):
    actor: ExecutionActor
    manual_review_evidence_id: str | None = None


class OfficePdfPreviewRequest(BaseModel):
    file_name: str
    content_base64: str


@router.post("/contracts/html/preview")
@storage_access("database_read")
def contract_html_preview(payload: ContractDocumentInput) -> dict[str, Any]:
    rendered = render_contract_html(payload)
    return _rendered_response(rendered, content_text=rendered.content.decode("utf-8"))


@router.post("/attachments/docx/preview")
@storage_access("database_read")
def attachment_docx_preview(payload: AttachmentDocumentInput) -> dict[str, Any]:
    rendered = render_supplier_attachment_docx(payload)
    return _rendered_response(rendered, content_base64=_b64(rendered.content))


@router.post("/invoices/xlsx/preview")
@storage_access("database_read")
def invoice_xlsx_preview(payload: InvoiceWorkbookInput) -> dict[str, Any]:
    rendered = render_invoice_workbook_xlsx(payload)
    return _rendered_response(rendered, content_base64=_b64(rendered.content))


@router.post("/office/pdf/preview")
@storage_access("database_read")
def office_pdf_preview(payload: OfficePdfPreviewRequest) -> dict[str, Any]:
    try:
        content = base64.b64decode(payload.content_base64, validate=True)
        rendered = convert_office_document_to_pdf(file_name=payload.file_name, content=content)
        return _rendered_response(rendered, content_base64=_b64(rendered.content))
    except binascii.Error as exc:
        raise HTTPException(status_code=400, detail="content_base64 must be valid base64") from exc
    except OfficePdfConversionError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/quality/preview")
@storage_access("file_read")
def document_quality_preview(
    payload: DocumentQualityPreviewRequest,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
    storage: LocalStorageService = Depends(get_storage_service),
    file_service: DurableFileService = Depends(get_durable_file_service),
) -> dict[str, Any]:
    try:
        file_name, content, generated_file_id = _document_quality_source(
            payload,
            session_factory=session_factory,
            storage=storage,
            file_service=file_service,
        )
        return inspect_office_document_quality(
            file_name=file_name,
            content=content,
            required_font_name=payload.required_font_name,
            require_total_rows_bold=payload.require_total_rows_bold,
            require_images=payload.require_images,
            generated_file_id=generated_file_id,
        ).model_dump(mode="json")
    except binascii.Error as exc:
        raise HTTPException(status_code=400, detail="content_base64 must be valid base64") from exc
    except DocumentQualityError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail="生成文件内容不存在，请重新生成文件") from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/generate/preview")
@storage_access("database_read")
def generate_preview(payload: GenerateDocumentRequest) -> dict[str, Any]:
    with TemporaryDirectory() as root:
        result = generate_document_to_storage(
            payload,
            storage=LocalStorageService(root=root),
            include_content_base64=True,
        )
        return result.model_dump(mode="json")


@router.post("/generate/execute")
@storage_access("file_write")
def generate_execute(
    payload: DocumentGenerateExecuteRequest,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
    storage: LocalStorageService = Depends(get_storage_service),
    file_service: DurableFileService = Depends(get_durable_file_service),
) -> dict[str, Any]:
    try:
        require_document_execution_permission(
            actor=payload.actor,
            requested_by_account_id=payload.generation.requested_by_account_id or "",
            action=DOCUMENT_EXECUTE_PERMISSION,
            target_customer_id=None,
            object_type=payload.generation.object_type,
            object_id=payload.generation.object_id,
        )
        manual_review_evidence = _require_document_generation_manual_review_evidence(
            session_factory,
            evidence_id=payload.manual_review_evidence_id,
            generation=payload.generation,
        )
        result = execute_document_generation(
            payload,
            session_factory=session_factory,
            storage=storage,
            file_service=file_service,
            audit_event_factory=lambda generation, generated_file, document_job: _document_generation_audit_event(
                generation,
                generated_file,
                document_job,
                manual_review_evidence=manual_review_evidence,
            ),
        )
        return result.model_dump(mode="json")
    except DocumentExecutionPermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except DocumentExecutionError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ManualReviewEvidenceError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def _require_document_generation_manual_review_evidence(
    session_factory: sessionmaker[Session],
    *,
    evidence_id: str | None,
    generation: GenerateDocumentRequest,
) -> ManualReviewEvidenceReference:
    with session_factory() as session:
        return require_manual_review_evidence(
            session,
            evidence_id=evidence_id,
            requirement=ManualReviewEvidenceRequirement(
                gate_id="customer-visible-documents",
                object_type=generation.object_type,
                object_id=generation.object_id,
                required_checkpoint_ids=[
                    "template-selection",
                    "customer-visible-wording",
                    "rendered-layout",
                    "final-generated-file",
                ],
            ),
        )


def _document_generation_audit_event(
    generation: GenerateDocumentRequest,
    generated_file: GeneratedFileMetadata,
    document_job: dict[str, Any],
    *,
    manual_review_evidence: ManualReviewEvidenceReference,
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
                "manual_review_evidence": manual_review_evidence.model_dump(mode="json"),
            },
        ),
        now=generation.now,
    )


def _document_quality_source(
    payload: DocumentQualityPreviewRequest,
    *,
    session_factory: sessionmaker[Session],
    storage: LocalStorageService,
    file_service: DurableFileService,
) -> tuple[str, bytes, str | None]:
    if payload.generated_file_id:
        with session_factory() as session:
            generated_file = session.get(GeneratedFileRecord, payload.generated_file_id)
            if generated_file is None:
                raise ValueError("找不到这个生成文件记录")
            if generated_file.version_id:
                with file_service.open_verified(session, generated_file.version_id) as source:
                    content = source.read()
            else:
                content = storage.read_file(generated_file.storage_path)
            return (
                generated_file.file_name,
                content,
                generated_file.id,
            )
    if payload.file_name and payload.content_base64:
        return (
            payload.file_name,
            base64.b64decode(payload.content_base64, validate=True),
            None,
        )
    raise ValueError("请提供 generated_file_id 或 file_name + content_base64")


def _rendered_response(
    rendered: RenderedDocument,
    *,
    content_text: str | None = None,
    content_base64: str | None = None,
) -> dict[str, Any]:
    response = {
        "file_name": rendered.file_name,
        "storage_path": rendered.storage_path,
        "mime_type": rendered.mime_type,
        "file_size": rendered.file_size,
        "file_hash": rendered.file_hash,
        "snapshot": rendered.snapshot,
    }
    if content_text is not None:
        response["content"] = content_text
    if content_base64 is not None:
        response["content_base64"] = content_base64
    return response


def _b64(content: bytes) -> str:
    return base64.b64encode(content).decode("ascii")
