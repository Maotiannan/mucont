from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from mu_contract_api.core.config import Settings, get_settings
from mu_contract_api.core.database import session_scope
from mu_contract_api.modules.customers.master_marks import MasterMarkUnavailable
from mu_contract_api.core.dependencies import (
    get_database_session_factory,
    get_durable_file_service,
    get_storage_service,
)
from mu_contract_api.modules.collaboration.factory_binding import binding_context, factory_binding
from mu_contract_api.modules.collaboration.schemas import FactoryBindingContext, FactoryBindingRequest, FactoryBindingView
from mu_contract_api.modules.platform.auth_dependency import authenticate_operator_request
from mu_contract_api.modules.documents.pdf import OfficePdfConversionError
from mu_contract_api.modules.file_storage.repository import (
    FileLedgerNotFound,
    FileUploadOwnershipError,
    FileUploadStateConflict,
)
from mu_contract_api.modules.file_storage.service import DurableFileService, FileVersionAccessDenied
from mu_contract_api.modules.marks.service import MarkImageService
from mu_contract_api.modules.orders.schemas import (
    ContractAttachmentBatchListRequest,
    ContractAttachmentBatchDeleteDirectoriesRequest,
    ContractAttachmentBatchUpdateRequest,
    ContractAttachmentCategoryDefaultGetRequest,
    ContractAttachmentCategoryDefaultSaveRequest,
    ContractAttachmentCustomerFieldDefaultSaveRequest,
    ContractAttachmentDirectoryPageRequest,
    ContractAttachmentDraftDeleteRequest,
    ContractAttachmentDraftDetailRequest,
    ContractAttachmentDraftListRequest,
    ContractAttachmentDraftSaveRequest,
    ContractAttachmentPurchaseContractNoRefreshRequest,
    ContractAttachmentDeleteFileRequest,
    ContractAttachmentDownloadBatchRequest,
    ContractAttachmentDownloadFileRequest,
    ContractAttachmentGenerateRequest,
    ContractAttachmentFromPurchaseLinesPreviewRequest,
    ContractAttachmentQueueRequest,
    ContractAttachmentRefreshLinksRequest,
    ContractAttachmentRegenerateFileRequest,
    ContractAttachmentFromPurchaseOrderPreviewRequest,
    PurchaseOrderExecuteRequest,
    PurchaseOrderLineUpdateRequest,
    PurchaseOrderPreviewRequest,
)
from mu_contract_api.modules.orders.service import (
    ContractAttachmentBatchConflictError,
    ContractAttachmentGenerationInProgressError,
    ContractAttachmentBatchNotFoundError,
    ContractAttachmentDraftNotFoundError,
    ContractAttachmentFileNotFoundError,
    PurchaseOrderConflictError,
    PurchaseOrderNotFoundError,
    PurchaseOrderValidationError,
    batch_delete_contract_attachment_directories,
    download_contract_attachment_batch,
    download_contract_attachment_file,
    download_contract_attachment_file_docx,
    delete_contract_attachment_file,
    delete_contract_attachment_draft,
    delete_purchase_order,
    delete_purchase_order_line,
    execute_purchase_order_from_pi,
    generate_contract_attachment_from_purchase_order,
    get_contract_attachment_category_default,
    get_contract_attachment_draft,
    get_contract_attachment_file_snapshot,
    get_purchase_order,
    list_contract_attachment_directory_page,
    list_purchase_order_line_pool_children,
    list_purchase_order_line_pool_page,
    list_purchase_order_line_pool,
    list_purchase_orders,
    list_contract_attachment_batches,
    list_contract_attachment_drafts,
    preview_attachment_selection,
    preview_contract_attachment_file_pdf,
    preview_contract_attachment_from_purchase_order,
    preview_purchase_order_from_pi,
    regenerate_contract_attachment_file,
    refresh_contract_attachment_purchase_contract_nos,
    refresh_contract_attachment_links,
    save_contract_attachment_category_defaults,
    save_contract_attachment_customer_field_default,
    save_contract_attachment_draft,
    save_contract_attachment_product_defaults,
    update_contract_attachment_batch,
    update_purchase_order_line,
)
from mu_contract_api.modules.platform.permissions import DocumentExecutionPermissionError
from mu_contract_api.modules.platform.storage import LocalStorageService
from mu_contract_api.modules.platform.storage_access import storage_access

from mu_contract_api.modules.customers.mark_projections import purchase_result, attachment_draft, attachment_directory, purchase_search_marks, attachment_search_marks

from .personal_colors import Rules, personal_rules

router = APIRouter(prefix="/orders", tags=["orders"])


@router.get("/contract-attachments/color-rules")
@storage_access("database_read")
def get_personal_rules(session_factory: sessionmaker[Session] = Depends(get_database_session_factory)):
    with session_factory() as db:
        return personal_rules(db)


@router.put("/contract-attachments/color-rules")
@storage_access("database_write")
def save_personal_rules(payload: Rules, session_factory: sessionmaker[Session] = Depends(get_database_session_factory)):
    with session_scope(session_factory) as db:
        return personal_rules(db, payload)



@router.get("/purchase-order-lines/{line_id}/factory-binding/context", response_model=FactoryBindingContext)
def factory_binding_context(line_id: str, request: Request,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory)):
    authenticate_operator_request(request, request.app.state.settings)
    with session_factory() as session:
        return binding_context(session, line_id)


@router.post("/purchase-order-lines/{line_id}/factory-binding/preview", response_model=FactoryBindingView)
@storage_access("database_read")
def preview_factory_binding(line_id: str, payload: FactoryBindingRequest, request: Request,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory)):
    operator = authenticate_operator_request(request, request.app.state.settings)
    return factory_binding(line_id, payload, session_factory=session_factory, actor_id=operator.account_id, execute=False)


@router.post("/purchase-order-lines/{line_id}/factory-binding/save", response_model=FactoryBindingView)
def save_factory_binding(line_id: str, payload: FactoryBindingRequest, request: Request,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory)):
    operator = authenticate_operator_request(request, request.app.state.settings)
    return factory_binding(line_id, payload, session_factory=session_factory, actor_id=operator.account_id, execute=True)


@router.get("/purchase-orders")
def purchase_order_list(
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict[str, object]:
    return purchase_result(list_purchase_orders(session_factory=session_factory), session_factory=session_factory)


@router.get("/purchase-order-lines/pool")
def purchase_order_line_pool(
    status: str = "default",
    query: str | None = Query(default=None),
    statuses: list[str] | None = Query(default=None),
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict[str, object]:
    return purchase_result(list_purchase_order_line_pool(
        status=status,
        query=query,
        statuses=statuses,
        session_factory=session_factory,
    ), session_factory=session_factory)


@router.get("/purchase-order-lines/pool/page")
def purchase_order_line_pool_page(
    status: str = "default",
    missing_only: bool = False,
    limit: int = Query(50, ge=1, le=200),
    cursor: str | None = None,
    query: str | None = Query(default=None),
    statuses: list[str] | None = Query(default=None),
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict[str, object]:
    marks=_read_search_marks(query,session_factory)
    result = purchase_result(list_purchase_order_line_pool_page(
        missing_only=missing_only,
        master_search_marks=marks,
        status=status,
        limit=limit,
        cursor=cursor,
        query=query,
        statuses=statuses,
        session_factory=session_factory,
    ), session_factory=session_factory)

    result["summary"]["mark_search_incomplete"]=bool(getattr(marks,"incomplete",False))
    return result


@router.get("/purchase-order-lines/pool/children")
def purchase_order_line_pool_children(
    order_no: str,
    status: str = "all",
    limit: int = Query(100, ge=1, le=500),
    cursor: str | None = None,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict[str, object]:
    return purchase_result(list_purchase_order_line_pool_children(
        order_no=order_no,
        status=status,
        limit=limit,
        cursor=cursor,
        session_factory=session_factory,
    ), session_factory=session_factory)


@router.get("/purchase-orders/{purchase_order_id}")
def purchase_order_detail(
    purchase_order_id: str,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict[str, object]:
    try:
        return get_purchase_order(purchase_order_id, session_factory=session_factory).model_dump(mode="json")
    except PurchaseOrderNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.delete("/purchase-orders/{purchase_order_id}")
@storage_access("file_write")
def purchase_order_delete(
    purchase_order_id: str,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
    storage: LocalStorageService = Depends(get_storage_service),
    settings: Settings = Depends(get_settings),
) -> dict[str, object]:
    try:
        return delete_purchase_order(
            purchase_order_id,
            session_factory=session_factory,
            storage=storage,
            recovery_days=settings.file_recovery_days,
        ).model_dump(mode="json")
    except PurchaseOrderNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except PurchaseOrderConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except PurchaseOrderValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.delete("/purchase-order-lines/{line_id}")
@storage_access("file_write")
def purchase_order_line_delete(
    line_id: str,
    cascade_attachment: bool = Query(False),
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
    storage: LocalStorageService = Depends(get_storage_service),
    settings: Settings = Depends(get_settings),
) -> dict[str, object]:
    try:
        return delete_purchase_order_line(
            line_id,
            session_factory=session_factory,
            storage=storage,
            cascade_attachment=cascade_attachment,
            recovery_days=settings.file_recovery_days,
        ).model_dump(mode="json")
    except PurchaseOrderNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except PurchaseOrderValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.patch("/purchase-order-lines/{line_id}")
def purchase_order_line_update(
    line_id: str,
    payload: PurchaseOrderLineUpdateRequest,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
    storage: LocalStorageService = Depends(get_storage_service),
    settings: Settings = Depends(get_settings),
) -> dict[str, object]:
    try:
        return update_purchase_order_line(
            line_id,
            payload,
            session_factory=session_factory,
            mark_image_service=MarkImageService(storage=storage, settings=settings),
            actor_account_id=settings.auth_operator_account_id,
        ).model_dump(mode="json")
    except PurchaseOrderNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except PurchaseOrderConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except PurchaseOrderValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/purchase-orders/from-pi/preview")
def purchase_order_from_pi_preview(
    payload: PurchaseOrderPreviewRequest,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
    storage: LocalStorageService = Depends(get_storage_service),
    settings: Settings = Depends(get_settings),
) -> dict[str, object]:
    try:
        return preview_purchase_order_from_pi(
            payload,
            session_factory=session_factory,
            mark_image_service=MarkImageService(storage=storage, settings=settings),
        ).model_dump(mode="json")
    except PurchaseOrderValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/contract-attachments/from-purchase-order/preview")
@storage_access("file_read")
def contract_attachment_from_purchase_order_preview(
    payload: ContractAttachmentFromPurchaseOrderPreviewRequest,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
    storage: LocalStorageService = Depends(get_storage_service),
    settings: Settings = Depends(get_settings),
) -> dict[str, object]:
    try:
        result = preview_contract_attachment_from_purchase_order(
            payload,
            session_factory=session_factory,
            mark_image_service=MarkImageService(storage=storage, settings=settings),
            configured_default_customer_address=settings.business_default_customer_address,
        )
        return attachment_draft(result,session_factory=session_factory).model_dump(mode="json")
    except PurchaseOrderNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except PurchaseOrderValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/contract-attachments/from-purchase-lines/preview")
@storage_access("file_read")
def contract_attachment_from_purchase_lines_preview(
    payload: ContractAttachmentFromPurchaseLinesPreviewRequest,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
    storage: LocalStorageService = Depends(get_storage_service),
    settings: Settings = Depends(get_settings),
) -> dict[str, object]:
    try:
        result = preview_attachment_selection(
            payload,
            session_factory=session_factory,
            mark_image_service=MarkImageService(storage=storage, settings=settings),
            configured_default_customer_address=settings.business_default_customer_address,
        )
        drafts = [attachment_draft(d, session_factory=session_factory).model_dump(mode="json") for d in result]
        return drafts[0] if len(drafts) == 1 else {"drafts": drafts}
    except PurchaseOrderNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except PurchaseOrderValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/contract-attachments/from-purchase-lines/queue")
@storage_access("file_write")
def queue_contract_attachment_from_purchase_lines(
    payload: ContractAttachmentQueueRequest,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
    storage: LocalStorageService = Depends(get_storage_service),
    settings: Settings = Depends(get_settings),
) -> dict[str, int]:
    try:
        if actor := getattr(session_factory, "kw", {}).get("info", {}).get("staff_actor"):
            payload = payload.model_copy(update={"requested_by_account_id": actor.account_id})
        preview = preview_attachment_selection(
            payload, session_factory=session_factory,
            mark_image_service=MarkImageService(storage=storage, settings=settings),
            configured_default_customer_address=settings.business_default_customer_address,
        )
        drafts = [attachment_draft(d, session_factory=session_factory) for d in preview]
        # One transaction for the whole click, locking independent customer groups in stable order.
        with session_scope(session_factory) as transaction:
            for draft in sorted(drafts, key=lambda d: d.purchase_order_id):
                for group in draft.groups:
                    group.delivery_place = group.delivery_place or "宁波外贸仓库"
                    if not group.mark_image_paths and group.mark_image_path:
                        group.mark_image_paths = [group.mark_image_path]
                save_contract_attachment_draft(
                    ContractAttachmentDraftSaveRequest(
                        draft=draft, batch_name=f"{draft.purchase_order_no} {draft.supplier_name}".strip() or None,
                        requested_by_account_id=payload.requested_by_account_id, now=payload.now,
                    ), session_factory=session_factory, from_purchase_selection=True, transaction=transaction,
                )
        return {"directory_count": sum(len(d.groups) for d in drafts)}
    except (PurchaseOrderNotFoundError, FileLedgerNotFound) as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except PurchaseOrderValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FileUploadOwnershipError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except (FileUploadStateConflict, IntegrityError) as exc:
        raise HTTPException(status_code=409, detail="附页目录已变化，请重新读取采购明细") from exc


@router.post("/contract-attachments/from-purchase-order/generate")
@storage_access("file_write")
def contract_attachment_from_purchase_order_generate(
    payload: ContractAttachmentGenerateRequest,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
    storage: LocalStorageService = Depends(get_storage_service),
    file_service: DurableFileService = Depends(get_durable_file_service),
    settings: Settings = Depends(get_settings),
) -> dict[str, object]:
    try:
        from ..accounts.attachment_access import checked_attachment
        payload = checked_attachment(payload, session_factory)
        result = generate_contract_attachment_from_purchase_order(
            payload,
            storage=storage,
            project_root=settings.project_root,
            session_factory=session_factory,
            file_service=file_service,
            mark_image_service=MarkImageService(storage=storage, settings=settings),
            configured_default_customer_address=settings.business_default_customer_address,
        )
        return result.model_dump(mode="json")
    except MasterMarkUnavailable as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    except PurchaseOrderValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except ContractAttachmentBatchConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ContractAttachmentGenerationInProgressError as exc:
        raise HTTPException(status_code=409, detail={
            "message": str(exc), "task_id": exc.task_id,
            "query_url": f"/platform/document-jobs/{exc.task_id}",
        }) from exc
    except ContractAttachmentBatchNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/contract-attachments/drafts/save")
def contract_attachment_draft_save(
    payload: ContractAttachmentDraftSaveRequest,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict[str, object]:
    try:
        from ..accounts.attachment_access import checked_attachment
        payload = checked_attachment(payload, session_factory)
        result = save_contract_attachment_draft(payload, session_factory=session_factory)
        return result.model_copy(update={"draft":attachment_draft(result.draft,session_factory=session_factory)}).model_dump(mode="json")
    except PurchaseOrderNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except PurchaseOrderValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FileLedgerNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except FileUploadOwnershipError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except FileUploadStateConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/contract-attachments/links/refresh")
def contract_attachment_links_refresh(
    payload: ContractAttachmentRefreshLinksRequest,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
    storage: LocalStorageService = Depends(get_storage_service),
    settings: Settings = Depends(get_settings),
) -> dict[str, object]:
    try:
        return refresh_contract_attachment_links(
            payload,
            session_factory=session_factory,
            mark_image_service=MarkImageService(storage=storage, settings=settings),
        ).model_dump(mode="json")
    except (ContractAttachmentDraftNotFoundError, ContractAttachmentFileNotFoundError, ContractAttachmentBatchNotFoundError) as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except PurchaseOrderValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/contract-attachments/purchase-contract-nos/refresh")
def contract_attachment_purchase_contract_nos_refresh(
    payload: ContractAttachmentPurchaseContractNoRefreshRequest,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict[str, object]:
    try:
        return refresh_contract_attachment_purchase_contract_nos(
            payload,
            session_factory=session_factory,
        ).model_dump(mode="json")
    except PurchaseOrderValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/contract-attachments/category-defaults/save")
def contract_attachment_category_defaults_save(
    payload: ContractAttachmentCategoryDefaultSaveRequest,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict[str, object]:
    try:
        from ..accounts.attachment_access import checked_attachment
        payload = checked_attachment(payload, session_factory)
        return save_contract_attachment_category_defaults(payload, session_factory=session_factory).model_dump(mode="json")
    except PurchaseOrderValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FileLedgerNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except FileUploadOwnershipError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except FileUploadStateConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/contract-attachments/category-defaults/get")
@storage_access("database_read")
def contract_attachment_category_defaults_get(
    payload: ContractAttachmentCategoryDefaultGetRequest,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict[str, object]:
    try:
        return get_contract_attachment_category_default(payload, session_factory=session_factory).model_dump(mode="json")
    except PurchaseOrderValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/contract-attachments/customer-field-defaults/save")
def contract_attachment_customer_field_defaults_save(
    payload: ContractAttachmentCustomerFieldDefaultSaveRequest,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict[str, object]:
    try:
        return save_contract_attachment_customer_field_default(
            payload,
            session_factory=session_factory,
        ).model_dump(mode="json")
    except PurchaseOrderValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/contract-attachments/product-defaults/save")
def contract_attachment_product_defaults_save(
    payload: ContractAttachmentCategoryDefaultSaveRequest,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict[str, object]:
    try:
        from ..accounts.attachment_access import checked_attachment
        payload = checked_attachment(payload, session_factory)
        return save_contract_attachment_product_defaults(payload, session_factory=session_factory).model_dump(mode="json")
    except PurchaseOrderValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FileLedgerNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except FileUploadOwnershipError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except FileUploadStateConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/contract-attachments/drafts/list")
@storage_access("database_read")
def contract_attachment_drafts_list(
    payload: ContractAttachmentDraftListRequest,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict[str, object]:
    return list_contract_attachment_drafts(payload, session_factory=session_factory).model_dump(mode="json")


@router.post("/contract-attachments/drafts/detail")
@storage_access("database_read")
def contract_attachment_draft_detail(
    payload: ContractAttachmentDraftDetailRequest,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict[str, object]:
    try:
        return get_contract_attachment_draft(payload, session_factory=session_factory).model_dump(mode="json")
    except ContractAttachmentDraftNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/contract-attachments/directory/page")
@storage_access("database_read")
def contract_attachment_directory_page(
    payload: ContractAttachmentDirectoryPageRequest,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict[str, object]:
    marks=_read_search_marks(payload.query,session_factory,attachment=True)
    result=attachment_directory(list_contract_attachment_directory_page(payload, session_factory=session_factory, master_search_marks=marks),session_factory=session_factory)
    result["summary"]["mark_search_incomplete"]=bool(marks and getattr(marks[1],"incomplete",False))
    return result


@router.post("/contract-attachments/drafts/delete")
def contract_attachment_draft_delete(
    payload: ContractAttachmentDraftDeleteRequest,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict[str, object]:
    try:
        return delete_contract_attachment_draft(payload, session_factory=session_factory).model_dump(mode="json")
    except ContractAttachmentDraftNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/contract-attachments/directories/batch-delete")
@storage_access("file_write")
def contract_attachment_directories_batch_delete(
    payload: ContractAttachmentBatchDeleteDirectoriesRequest,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
    storage: LocalStorageService = Depends(get_storage_service),
    settings: Settings = Depends(get_settings),
) -> dict[str, object]:
    try:
        return batch_delete_contract_attachment_directories(
            payload,
            session_factory=session_factory,
            storage=storage,
            recovery_days=settings.file_recovery_days,
        ).model_dump(mode="json")
    except ContractAttachmentFileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except PurchaseOrderValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/contract-attachments/batches/list")
@storage_access("database_read")
def contract_attachment_batches_list(
    payload: ContractAttachmentBatchListRequest,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict[str, object]:
    return list_contract_attachment_batches(payload, session_factory=session_factory).model_dump(mode="json")


@router.post("/contract-attachments/batches/update")
def contract_attachment_batches_update(
    payload: ContractAttachmentBatchUpdateRequest,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict[str, object]:
    try:
        return update_contract_attachment_batch(payload, session_factory=session_factory).model_dump(mode="json")
    except ContractAttachmentBatchNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ContractAttachmentBatchConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except PurchaseOrderValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/contract-attachments/files/download")
@storage_access("file_read")
def contract_attachment_file_download(
    payload: ContractAttachmentDownloadFileRequest,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
    storage: LocalStorageService = Depends(get_storage_service),
    file_service: DurableFileService = Depends(get_durable_file_service),
) -> dict[str, object]:
    try:
        return download_contract_attachment_file(
            payload,
            session_factory=session_factory,
            storage=storage,
            file_service=file_service,
        ).model_dump(mode="json")
    except FileVersionAccessDenied as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ContractAttachmentFileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except PurchaseOrderValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/contract-attachments/files/docx-download")
@storage_access("file_read")
def contract_attachment_file_docx_download(
    payload: ContractAttachmentDownloadFileRequest,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
    storage: LocalStorageService = Depends(get_storage_service),
    file_service: DurableFileService = Depends(get_durable_file_service),
    settings: Settings = Depends(get_settings),
) -> dict[str, object]:
    try:
        return download_contract_attachment_file_docx(
            payload,
            session_factory=session_factory,
            storage=storage,
            project_root=settings.project_root,
            file_service=file_service,
            mark_image_service=MarkImageService(storage=storage, settings=settings),
            configured_default_customer_address=settings.business_default_customer_address,
        ).model_dump(mode="json")
    except FileVersionAccessDenied as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ContractAttachmentFileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except PurchaseOrderValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/contract-attachments/files/snapshot")
@storage_access("database_read")
def contract_attachment_file_snapshot(
    payload: ContractAttachmentDownloadFileRequest,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict[str, object]:
    try:
        return get_contract_attachment_file_snapshot(payload, session_factory=session_factory).model_dump(mode="json")
    except ContractAttachmentFileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/contract-attachments/files/pdf-preview")
@storage_access("file_read")
def contract_attachment_file_pdf_preview(
    payload: ContractAttachmentDownloadFileRequest,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
    storage: LocalStorageService = Depends(get_storage_service),
    file_service: DurableFileService = Depends(get_durable_file_service),
) -> dict[str, object]:
    try:
        return preview_contract_attachment_file_pdf(
            payload,
            session_factory=session_factory,
            storage=storage,
            file_service=file_service,
        ).model_dump(mode="json")
    except FileVersionAccessDenied as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ContractAttachmentFileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except OfficePdfConversionError as exc:
        raise HTTPException(status_code=400, detail=f"合同附页 PDF 预览生成失败：{exc}") from exc


@router.post("/contract-attachments/files/regenerate")
@storage_access("file_write")
def contract_attachment_file_regenerate(
    payload: ContractAttachmentRegenerateFileRequest,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
    storage: LocalStorageService = Depends(get_storage_service),
    file_service: DurableFileService = Depends(get_durable_file_service),
    settings: Settings = Depends(get_settings),
) -> dict[str, object]:
    try:
        return regenerate_contract_attachment_file(
            payload,
            session_factory=session_factory,
            storage=storage,
            project_root=settings.project_root,
            file_service=file_service,
            mark_image_service=MarkImageService(storage=storage, settings=settings),
        ).model_dump(mode="json")
    except MasterMarkUnavailable as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    except ContractAttachmentFileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (PurchaseOrderValidationError, ContractAttachmentBatchConflictError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/contract-attachments/files/delete")
@storage_access("file_write")
def contract_attachment_file_delete(
    payload: ContractAttachmentDeleteFileRequest,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
    storage: LocalStorageService = Depends(get_storage_service),
    settings: Settings = Depends(get_settings),
) -> dict[str, object]:
    try:
        return delete_contract_attachment_file(
            payload,
            session_factory=session_factory,
            storage=storage,
            recovery_days=settings.file_recovery_days,
        ).model_dump(mode="json")
    except ContractAttachmentFileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except PurchaseOrderValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/contract-attachments/batches/download")
@storage_access("file_read")
def contract_attachment_batch_download(
    payload: ContractAttachmentDownloadBatchRequest,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
    storage: LocalStorageService = Depends(get_storage_service),
    file_service: DurableFileService = Depends(get_durable_file_service),
) -> dict[str, object]:
    try:
        return download_contract_attachment_batch(
            payload,
            session_factory=session_factory,
            storage=storage,
            file_service=file_service,
        ).model_dump(mode="json")
    except (ContractAttachmentBatchNotFoundError, ContractAttachmentFileNotFoundError) as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/purchase-orders/from-pi/execute")
def purchase_order_from_pi_execute(
    payload: PurchaseOrderExecuteRequest,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
    storage: LocalStorageService = Depends(get_storage_service),
    settings: Settings = Depends(get_settings),
) -> dict[str, object]:
    try:
        if actor := getattr(session_factory, "kw", {}).get("info", {}).get("staff_actor"):
            payload = payload.model_copy(update={
                "actor": actor, "requested_by_account_id": actor.account_id,
                "confirmed_by_account_id": actor.account_id,
            })
        return execute_purchase_order_from_pi(
            payload,
            session_factory=session_factory,
            mark_image_service=MarkImageService(storage=storage, settings=settings),
        ).model_dump(mode="json")
    except DocumentExecutionPermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except PurchaseOrderConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except PurchaseOrderValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except IntegrityError as exc:
        raise HTTPException(
            status_code=409,
            detail="采购订单保存冲突，请重试；若反复出现请联系维护",
        ) from exc


def _read_search_marks(query,session_factory,attachment=False):
    if getattr(session_factory, "kw", {}).get("info", {}).get("staff"):
        return None
    try:
        return (attachment_search_marks if attachment else purchase_search_marks)(query,session_factory=session_factory)
    except MasterMarkUnavailable as exc:
        raise HTTPException(status_code=503,detail="最新唛头读取失败，搜索暂未完成，请稍后重试；原目录仍可使用") from exc
