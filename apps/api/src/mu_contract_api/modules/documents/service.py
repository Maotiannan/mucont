import base64
from pathlib import PurePosixPath

from mu_contract_api.modules.documents.pdf import convert_office_document_to_pdf
from mu_contract_api.modules.documents.renderers import (
    render_contract_html,
    render_invoice_workbook_xlsx,
    render_supplier_attachment_docx,
    render_total_packing_list_workbook_xlsx,
)
from mu_contract_api.modules.documents.schemas import (
    GeneratedFileMetadata,
    GenerateDocumentRequest,
    GenerationResult,
    RenderedDocument,
)
from mu_contract_api.modules.platform.documents import (
    create_document_job,
    mark_job_running,
    mark_job_succeeded,
)
from mu_contract_api.modules.platform.schemas import DocumentJobInput
from mu_contract_api.modules.platform.storage import LocalStorageService


def generate_document_to_storage(
    request: GenerateDocumentRequest,
    *,
    storage: LocalStorageService,
    job_id: str | None = None,
    include_content_base64: bool = True,
) -> GenerationResult:
    rendered = render_document(request)
    return write_rendered_document_to_storage(
        request,
        rendered,
        storage=storage,
        job_id=job_id,
        include_content_base64=include_content_base64,
    )


def write_rendered_document_to_storage(
    request: GenerateDocumentRequest,
    rendered: RenderedDocument,
    *,
    storage: LocalStorageService,
    job_id: str | None = None,
    include_content_base64: bool = True,
) -> GenerationResult:
    versioned_path = _versioned_storage_path(rendered.storage_path, request.version_number)
    job = create_document_job(
        DocumentJobInput(
            job_type=request.output_kind,
            object_type=request.object_type,
            object_id=request.object_id,
            payload_snapshot=request.model_dump(mode="json"),
            requested_by_account_id=request.requested_by_account_id,
            input_version=str(request.version_number),
        ),
        now=request.now,
        job_id=job_id,
    )
    running_job = mark_job_running(job, now=request.now)
    stored = storage.write_file(versioned_path, rendered.content, file_name=rendered.file_name)
    succeeded_job = mark_job_succeeded(
        running_job,
        result_file_path=stored.storage_path,
        now=request.now,
    )
    generated_file = GeneratedFileMetadata(
        output_kind=request.output_kind,
        object_type=request.object_type,
        object_id=request.object_id,
        version_number=request.version_number,
        file_name=stored.file_name,
        storage_path=stored.storage_path,
        mime_type=rendered.mime_type,
        file_size=stored.file_size,
        file_hash=stored.file_hash,
        document_job_id=succeeded_job.id,
        snapshot=rendered.snapshot,
        created_by_account_id=request.requested_by_account_id,
        created_at=request.now,
    )
    return GenerationResult(
        generated_file=generated_file,
        document_job=succeeded_job.model_dump(mode="json"),
        content_base64=base64.b64encode(rendered.content).decode("ascii")
        if include_content_base64
        else None,
    )


def render_document(request: GenerateDocumentRequest) -> RenderedDocument:
    if request.output_kind == "contract_html":
        if request.contract is None:
            raise ValueError("contract payload is required for contract_html generation")
        return render_contract_html(request.contract)
    if request.output_kind == "attachment_docx":
        if request.attachment is None:
            raise ValueError("attachment payload is required for attachment_docx generation")
        return render_supplier_attachment_docx(request.attachment)
    if request.output_kind == "attachment_pdf":
        if request.attachment is None:
            raise ValueError("attachment payload is required for attachment_pdf generation")
        rendered_docx = render_supplier_attachment_docx(request.attachment)
        rendered_pdf = convert_office_document_to_pdf(
            file_name=rendered_docx.file_name,
            content=rendered_docx.content,
        )
        return rendered_pdf.model_copy(
            update={
                "storage_path": _pdf_storage_path_from_source(rendered_docx.storage_path),
                "snapshot": {
                    **rendered_docx.snapshot,
                    "pdf_export": rendered_pdf.snapshot,
                },
            }
        )
    if request.output_kind == "invoice_xlsx":
        if request.invoice is None:
            raise ValueError("invoice payload is required for invoice_xlsx generation")
        return render_invoice_workbook_xlsx(request.invoice)
    if request.output_kind == "total_packing_list_xlsx":
        if request.total_packing_list is None:
            raise ValueError("total_packing_list payload is required for total_packing_list_xlsx generation")
        return render_total_packing_list_workbook_xlsx(request.total_packing_list)
    raise ValueError(f"Unsupported document output kind: {request.output_kind}")


def _versioned_storage_path(storage_path: str, version_number: int) -> str:
    path = PurePosixPath(storage_path)
    return (path.parent / f"v{version_number}" / path.name).as_posix()


def versioned_storage_path(storage_path: str, version_number: int) -> str:
    return _versioned_storage_path(storage_path, version_number)


def _pdf_storage_path_from_source(storage_path: str) -> str:
    path = PurePosixPath(storage_path)
    if path.suffix:
        return path.with_suffix(".pdf").as_posix()
    return f"{storage_path}.pdf"
