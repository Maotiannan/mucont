from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request, Response, File, Form, UploadFile
from pydantic import ValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session, sessionmaker

from mu_contract_api.core.dependencies import get_database_session_factory
from mu_contract_api.core.dependencies import get_durable_file_service
from mu_contract_api.core.dependencies import get_storage_service
from mu_contract_api.core.config import Settings, get_settings
from mu_contract_api.modules.platform.storage import LocalStorageService
from mu_contract_api.modules.marks.service import MarkImageService
from mu_contract_api.modules.file_storage.service import DurableFileService
from mu_contract_api.modules.collaboration import images
from mu_contract_api.modules.collaboration import bill_of_lading
from mu_contract_api.modules.collaboration import procurement_files
from mu_contract_api.modules.collaboration import inbound
from mu_contract_api.modules.collaboration.schemas import BillOfLadingUpload, BillOfLadingFile
from mu_contract_api.modules.collaboration.auth import fail
from mu_contract_api.modules.file_storage.schemas import build_content_disposition
from mu_contract_api.modules.collaboration.auth import PREFIX, Principal, require_service
from mu_contract_api.modules.collaboration.purchases import (
    factory_view,
    get_factory,
    get_purchase_line,
    list_factories,
    list_purchase_lines,
)
from mu_contract_api.modules.collaboration import invoices
from mu_contract_api.modules.collaboration.schemas import (
    BillOfLadingDeleteResult,
    InvoiceWriteRequest,
    ChangeHistory,
    ChangePreview,
    ChangeResult,
    ErrorResponse,
    FactoryView,
    InvoiceChange,
    InvoiceView,
    Page,
    PurchaseLineView,
    RequestResult,
)
from mu_contract_api.modules.platform.storage_access import storage_access

router = APIRouter(
    prefix=PREFIX,
    tags=["collaboration-v1"],
    dependencies=[Depends(require_service)],
    responses={status: {"model": ErrorResponse} for status in (401, 403, 404, 409, 422, 503)},
)
Identity = Annotated[Principal, Depends(require_service)]
Database = Annotated[sessionmaker[Session], Depends(get_database_session_factory)]
After = Annotated[str | None, Query(max_length=36)]
Limit = Annotated[int, Query(ge=1, le=200)]


@router.get("/factories", response_model=Page[FactoryView])
def factories(principal: Identity, factory: Database, after: After = None, limit: Limit = 100):
    with factory() as session:
        return list_factories(session, principal, after, limit)


@router.get("/factories/{factory_id}", response_model=FactoryView)
def factory_detail(factory_id: str, principal: Identity, factory: Database):
    with factory() as session:
        return factory_view(get_factory(session, principal, factory_id, scope="factories:read"))


@router.get("/factories/{factory_id}/purchase-lines", response_model=Page[PurchaseLineView])
def purchase_lines(
    factory_id: str, principal: Identity, factory: Database, after: After = None, limit: Limit = 100
):
    with factory() as session:
        return list_purchase_lines(session, principal, factory_id, after, limit)


@router.get("/factories/{factory_id}/purchase-lines/{line_id}", response_model=PurchaseLineView)
def purchase_line_detail(factory_id: str, line_id: str, principal: Identity, factory: Database):
    with factory() as session:
        return get_purchase_line(session, principal, factory_id, line_id)


@router.get(
    "/factories/{factory_id}/attachments", response_model=Page[procurement_files.AttachmentView]
)
def attachment_list(
    factory_id: str, principal: Identity, factory: Database, after: After = None, limit: Limit = 100
):
    with factory() as session:
        return procurement_files.list_attachments(session, principal, factory_id, after, limit)


@router.get("/factories/{factory_id}/attachments/{attachment_id}/versions/{version_id}/content")
@storage_access("file_read")
def attachment_download(
    factory_id: str,
    attachment_id: str,
    version_id: str,
    principal: Identity,
    factory: Database,
    service: Annotated[DurableFileService, Depends(get_durable_file_service)],
):
    with factory() as session:
        content, file = procurement_files.attachment_content(
            session,
            service,
            principal,
            factory_id,
            attachment_id,
            version_id,
        )
    return Response(
        content,
        media_type=file.content_type,
        headers={
            "X-Content-Hash": file.content_hash,
            "Content-Disposition": build_content_disposition("attachment", file.file_name),
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "private, no-store",
        },
    )


@router.get("/factories/{factory_id}/purchase-lines/{line_id}/mark.pdf")
@storage_access("file_read")
def purchase_mark_pdf(
    factory_id: str,
    line_id: str,
    principal: Identity,
    factory: Database,
    storage: Annotated[LocalStorageService, Depends(get_storage_service)],
    settings: Annotated[Settings, Depends(get_settings)],
):
    with factory() as session:
        content, name = procurement_files.mark_pdf(
            session,
            principal,
            factory_id,
            line_id,
            MarkImageService(storage=storage, settings=settings),
        )
    return Response(
        content,
        media_type="application/pdf",
        headers={
            "Content-Disposition": build_content_disposition("attachment", name),
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get(
    "/factories/{factory_id}/purchase-lines/{line_id}/inbound-orders",
    response_model=inbound.InboundPreview,
)
@storage_access("database_read")
def inbound_preview(
    factory_id: str,
    line_id: str,
    principal: Identity,
    factory: Database,
    settings: Annotated[Settings, Depends(get_settings)],
):
    with factory() as session:
        return inbound.preview(session, principal, factory_id, line_id, settings)


@router.post(
    "/factories/{factory_id}/purchase-lines/{line_id}/inbound-orders/ensure",
    response_model=inbound.InboundPreview,
)
@storage_access("file_write")
def inbound_ensure(
    factory_id: str,
    line_id: str,
    payload: inbound.InboundEnsure,
    principal: Identity,
    factory: Database,
    service: Annotated[DurableFileService, Depends(get_durable_file_service)],
    settings: Annotated[Settings, Depends(get_settings)],
):
    from mu_contract_api.modules.inbound_orders import service as workflow

    try:
        return inbound.ensure(factory, service, principal, factory_id, line_id, payload, settings)
    except workflow.InboundOrderStalePlanError:
        fail(409, "version_conflict", "进仓单来源已变化，请重新读取")
    except (workflow.InboundOrderSourceBusyError, workflow.InboundOrderGenerationBusyError):
        fail(429, "generation_busy", "进仓单生成中，请使用原请求稍后重试")
    except workflow.InboundOrderValidationError as error:
        fail(422, "validation_failed", str(error))
    except workflow.InboundOrderGenerationError:
        fail(503, "source_unavailable", "进仓单生成尚未完成，请使用原请求重试")


@router.get("/factories/{factory_id}/inbound-orders/requests/{request_id}")
def inbound_request(factory_id: str, request_id: str, principal: Identity, factory: Database):
    with factory() as session:
        return inbound.request_result(session, principal, factory_id, request_id)


@router.get("/factories/{factory_id}/inbound-orders/{document_id}/versions/{version_id}/content")
@storage_access("file_read")
def inbound_download(
    factory_id: str,
    document_id: str,
    version_id: str,
    principal: Identity,
    factory: Database,
    service: Annotated[DurableFileService, Depends(get_durable_file_service)],
):
    with factory() as session:
        data, file = inbound.content(
            session, service, principal, factory_id, document_id, version_id
        )
    return Response(
        data,
        media_type=file.content_type,
        headers={
            "X-Content-Hash": file.content_hash,
            "Content-Disposition": build_content_disposition("attachment", file.file_name),
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get(
    "/factories/{factory_id}/purchase-lines/{line_id}/products/{product_id}/style-images",
    response_model=Page[images.StyleImageView],
)
def style_images(
    factory_id: str,
    line_id: str,
    product_id: str,
    principal: Identity,
    factory: Database,
    after: After = None,
    limit: Limit = 100,
):
    with factory() as session:
        return images.list_images(session, principal, factory_id, line_id, product_id, after, limit)


@router.get(
    "/factories/{factory_id}/purchase-lines/{line_id}/products/{product_id}/style-images/{image_id}/versions/{version_id}/content"
)
@storage_access("file_read")
def style_image_content(
    factory_id: str,
    line_id: str,
    product_id: str,
    image_id: str,
    version_id: str,
    principal: Identity,
    factory: Database,
    service: Annotated[DurableFileService, Depends(get_durable_file_service)],
):
    with factory() as session:
        content, mime, digest = images.image_bytes(
            session, service, principal, factory_id, line_id, product_id, image_id, version_id
        )
    return Response(
        content,
        media_type=mime,
        headers={"X-Content-Hash": digest, "X-Content-Type-Options": "nosniff"},
    )


@router.get("/invoices", response_model=Page[InvoiceView])
def invoice_list(principal: Identity, factory: Database, after: After = None, limit: Limit = 100):
    with factory() as session:
        return invoices.list_invoices(session, principal, after, limit)


@router.get("/invoices/{batch_id}", response_model=InvoiceView)
def invoice_detail(batch_id: str, principal: Identity, factory: Database):
    with factory() as session:
        return invoices.view(invoices.get_invoice(session, principal, batch_id), session=session)


@router.post("/invoices/{batch_id}/changes/preview", response_model=ChangePreview)
@storage_access("database_read")
def invoice_change_preview(
    batch_id: str, payload: InvoiceChange, principal: Identity, factory: Database
):
    with factory() as session:
        return invoices.preview_change(session, principal, batch_id, payload)


@router.patch("/invoices/{batch_id}", response_model=ChangeResult)
def invoice_change(batch_id: str, payload: InvoiceChange, principal: Identity, factory: Database):
    status, result = invoices.apply_change(factory, principal, batch_id, payload)
    return JSONResponse(status_code=status, content=result)


@router.get("/requests/{request_id}", response_model=RequestResult)
def saved_request(request_id: str, principal: Identity, factory: Database):
    with factory() as session:
        return invoices.request_result(session, principal, request_id)


@router.get("/invoices/{batch_id}/changes", response_model=Page[ChangeHistory])
def invoice_change_history(
    batch_id: str, principal: Identity, factory: Database, after: After = None, limit: Limit = 100
):
    with factory() as session:
        return invoices.list_changes(session, principal, batch_id, after, limit)


@router.post("/invoices/{batch_id}/bill-of-lading/preview")
@storage_access("database_read")
def bl_preview(batch_id: str, payload: BillOfLadingUpload, principal: Identity, factory: Database):
    with factory() as session:
        return bill_of_lading.preview(session, principal, batch_id, payload)


@router.post("/invoices/{batch_id}/bill-of-lading", response_model=ChangeResult)
@storage_access("file_write")
def bl_upload(
    batch_id: str,
    principal: Identity,
    factory: Database,
    service: Annotated[DurableFileService, Depends(get_durable_file_service)],
    metadata: Annotated[str, Form(max_length=8192)],
    file: Annotated[UploadFile, File()],
):
    try:
        payload = BillOfLadingUpload.model_validate_json(metadata)
    except ValidationError:
        fail(422, "validation_failed", "B/L元数据不符合契约")
    principal.require("invoices:write")
    content = file.file.read(bill_of_lading.MAX_BYTES + 1)
    if len(content) > bill_of_lading.MAX_BYTES:
        fail(413, "file_too_large", "B/L文件不能超过20MiB")
    status, result = bill_of_lading.upload(factory, service, principal, batch_id, payload, content)
    return JSONResponse(status_code=status, content=result)


@router.post("/invoices/{batch_id}/bill-of-lading/from-nas", response_model=ChangeResult)
@storage_access("file_write")
def bl_upload_from_nas(
    batch_id: str,
    payload: BillOfLadingUpload,
    request: Request,
    principal: Identity,
    factory: Database,
    service: Annotated[DurableFileService, Depends(get_durable_file_service)],
):
    principal.require("invoices:write")
    nas_root = request.app.state.settings.storage_marker_path.parent
    status, result = bill_of_lading.upload_from_nas(factory, service, principal, batch_id, payload, nas_root)
    return JSONResponse(status_code=status, content=result)


@router.get("/invoices/{batch_id}/bill-of-lading/versions", response_model=Page[BillOfLadingFile])
def bl_versions(
    batch_id: str, principal: Identity, factory: Database, after: After = None, limit: Limit = 100
):
    with factory() as session:
        invoices.get_invoice(session, principal, batch_id)
        return bill_of_lading.versions(session, batch_id, after, limit)


@router.delete("/invoices/{batch_id}/bill-of-lading/versions/{version_id}", response_model=BillOfLadingDeleteResult)
@storage_access("file_write")
def bl_delete(
    batch_id: str, version_id: str, payload: InvoiceWriteRequest, principal: Identity, factory: Database,
    request: Request,
):
    status, result = bill_of_lading.delete_version(
        factory, principal, batch_id, version_id, payload, recovery_days=request.app.state.settings.file_recovery_days
    )
    return JSONResponse(status_code=status, content=result)


@router.get("/invoices/{batch_id}/bill-of-lading/versions/{version_id}/content")
@storage_access("file_read")
def bl_content(
    batch_id: str,
    version_id: str,
    principal: Identity,
    factory: Database,
    service: Annotated[DurableFileService, Depends(get_durable_file_service)],
):
    with factory() as session:
        invoices.get_invoice(session, principal, batch_id)
        content, file = bill_of_lading.content(session, service, batch_id, version_id)
    return Response(
        content,
        media_type=file["contentType"],
        headers={
            "X-Content-Hash": file["contentHash"],
            "Content-Disposition": build_content_disposition("attachment", file["fileName"]),
            "X-Content-Type-Options": "nosniff",
        },
    )
