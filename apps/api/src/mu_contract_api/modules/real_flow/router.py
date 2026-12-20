from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from sqlalchemy.orm import Session, sessionmaker

from mu_contract_api.core.config import Settings, get_settings
from mu_contract_api.modules.customers.master_marks import MasterMarkUnavailable
from mu_contract_api.modules.customers.profiles import CustomerProfileError
from mu_contract_api.core.dependencies import (
    get_database_session_factory,
    get_durable_file_service,
    get_storage_service,
)
from mu_contract_api.modules.file_storage.service import DurableFileService
from mu_contract_api.modules.file_storage.schemas import ReplicaUnavailableError
from mu_contract_api.modules.documents.pdf import OfficePdfConversionError
from mu_contract_api.modules.platform.storage import LocalStorageService
from mu_contract_api.modules.platform.storage_access import storage_access
from mu_contract_api.modules.real_flow.errors import (
    BusinessPiConflictError,
    BusinessPiValidationError,
)
from mu_contract_api.modules.real_flow.pi_pricing import update_pi_line_prices
from mu_contract_api.modules.real_flow.schemas import (
    BusinessFileGenerateRequest,
    BusinessPiLinePriceUpdate,
    BusinessPiLineImagesAttachRequest,
    BusinessPiRecordDirectoryFieldsUpdate,
    BusinessPiRecordSaveRequest,
    BusinessPiRecordPatchRequest,
)
from mu_contract_api.modules.real_flow.service import (
    attach_pi_line_images,
    delete_pi_record,
    generate_pi_file,
    generate_pi_pdf_preview,
    get_pi_record,
    get_pi_record_file,
    get_pi_record_identity,
    get_pi_record_summary,
    get_pi_record_pdf,
    list_pi_record_page,
    list_pi_records,
    list_recent_pi_product_images,
    refresh_pi_line_product_source,
    save_pi_record,
    update_pi_record_directory_fields,
)

router = APIRouter(prefix="/real-flow", tags=["real-flow"])


@router.get("/order-trace")
def order_trace(
    request: Request, response: Response,
    query: str | None = Query(default=None, min_length=1, max_length=128),
    pi_id: str | None = Query(default=None, min_length=1, max_length=64),
    batch_id: str | None = Query(default=None, min_length=1, max_length=36),
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
):
    from mu_contract_api.modules.accounts.models import Account, AccountKind
    from mu_contract_api.modules.platform.auth_dependency import authenticated_execution_actor
    from mu_contract_api.modules.platform.permissions import (
        DocumentExecutionPermissionError, SHIPMENT_OFFICIAL_EXPORT_READ_PERMISSION,
        require_document_execution_permission,
    )
    from .order_trace import locate, trace

    response.headers["Cache-Control"] = "private, no-store"
    try:
        actor = authenticated_execution_actor(request)
    except RuntimeError:
        raise HTTPException(401, "请先登录") from None
    if sum(value is not None for value in (query, pi_id, batch_id)) != 1:
        raise HTTPException(422, "请指定唯一的查询条件")
    with session_factory() as session:
        account = session.get(Account, actor.account_id)
        if (not account or not account.is_active or account.account_kind != AccountKind.INTERNAL
                or actor.account_kind != account.account_kind or account.internal_role != actor.internal_role
                or actor.customer_id is not None):
            raise HTTPException(403, "无权查看跨单据追踪")
        try:
            require_document_execution_permission(
                actor=actor, requested_by_account_id=actor.account_id,
                action=SHIPMENT_OFFICIAL_EXPORT_READ_PERMISSION, target_customer_id=None,
                object_type="order_trace", object_id=pi_id or batch_id or "search",
            )
        except DocumentExecutionPermissionError:
            raise HTTPException(403, "无权查看跨单据追踪") from None
        if query is not None:
            return {"matches": locate(session, query)}
        result = trace(session, pi_id=pi_id, batch_id=batch_id)
        if result is None:
            raise HTTPException(404, "未找到对应单据")
        return result


@router.post("/pi/generate")
@storage_access("file_write")
def real_flow_pi_generate(
    payload: BusinessFileGenerateRequest,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
    storage: LocalStorageService = Depends(get_storage_service),
    file_service: DurableFileService = Depends(get_durable_file_service),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    try:
        return generate_pi_file(
            payload,
            session_factory=session_factory,
            storage=storage,
            file_service=file_service,
            settings=settings,
        ).model_dump(mode="json")
    except BusinessPiConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except MasterMarkUnavailable as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/pi-records")
def real_flow_pi_record_list(
    limit: int = 100,
    query: str | None = Query(default=None),
    statuses: list[str] | None = Query(default=None),
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict[str, Any]:
    return list_pi_records(
        session_factory=session_factory,
        limit=limit,
        query=query,
        statuses=statuses,
    ).model_dump(mode="json")


@router.get("/pi-records/page")
def real_flow_pi_record_page(
    limit: int = Query(default=50, ge=1, le=100),
    cursor: str | None = Query(default=None),
    query: str | None = Query(default=None),
    statuses: list[str] | None = Query(default=None),
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict[str, Any]:
    return list_pi_record_page(
        session_factory=session_factory,
        limit=limit,
        cursor=cursor,
        query=query,
        statuses=statuses,
    ).model_dump(mode="json")


@router.get("/pi-records/summary")
def real_flow_pi_record_summary(
    query: str | None = Query(default=None),
    statuses: list[str] | None = Query(default=None),
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict[str, Any]:
    return get_pi_record_summary(
        session_factory=session_factory,
        query=query,
        statuses=statuses,
    ).model_dump(mode="json")


@router.get("/pi-records/identity")
def real_flow_pi_record_identity(
    pi_id: str | None = Query(default=None),
    order_no: str | None = Query(default=None),
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict[str, Any]:
    return get_pi_record_identity(
        session_factory=session_factory,
        pi_id=pi_id,
        order_no=order_no,
    ).model_dump(mode="json")


@router.get("/pi-records/product-images")
def real_flow_pi_record_product_images(
    product_id: str | None = None,
    item_no: str | None = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=10, ge=1, le=50),
    customer_id: str = "",
    muledger_customer_id: str = "",
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict[str, Any]:
    return list_recent_pi_product_images(
        product_id,
        item_no,
        page,
        page_size,
        session_factory=session_factory,
        customer_id=customer_id,
        muledger_customer_id=muledger_customer_id,
    ).model_dump(mode="json")


@router.get("/pi-records/{pi_id}")
def real_flow_pi_record_detail(
    pi_id: str,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict[str, Any]:
    try:
        return get_pi_record(pi_id, session_factory=session_factory).model_dump(mode="json")
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/pi-records/{pi_id}/pdf")
@storage_access("file_read")
def real_flow_pi_record_pdf(
    pi_id: str,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
    storage: LocalStorageService = Depends(get_storage_service),
    file_service: DurableFileService = Depends(get_durable_file_service),
) -> dict[str, Any]:
    try:
        return get_pi_record_pdf(
            pi_id,
            session_factory=session_factory,
            storage=storage,
            file_service=file_service,
        ).model_dump(mode="json")
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ReplicaUnavailableError as exc:
        raise HTTPException(status_code=503, detail="PI 文件副本暂时不可用") from exc


@router.get("/pi-records/{pi_id}/files/{kind}")
@storage_access("file_read")
def real_flow_pi_record_file(
    pi_id: str,
    kind: Literal["pdf", "xlsx"],
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
    storage: LocalStorageService = Depends(get_storage_service),
    file_service: DurableFileService = Depends(get_durable_file_service),
) -> dict[str, Any]:
    try:
        return get_pi_record_file(
            pi_id,
            kind,
            session_factory=session_factory,
            storage=storage,
            file_service=file_service,
        ).model_dump(mode="json")
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ReplicaUnavailableError as exc:
        raise HTTPException(status_code=503, detail="PI 文件副本暂时不可用") from exc


@router.patch("/pi-records/{pi_id}/directory-fields")
def real_flow_pi_record_directory_fields_update(
    pi_id: str,
    payload: BusinessPiRecordDirectoryFieldsUpdate,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict[str, Any]:
    try:
        return update_pi_record_directory_fields(
            pi_id,
            payload,
            session_factory=session_factory,
        ).model_dump(mode="json")
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.patch("/pi-records/{pi_id}/lines/{line_id}/prices")
def real_flow_pi_record_line_prices_update(
    pi_id: str,
    line_id: str,
    payload: BusinessPiLinePriceUpdate,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict[str, Any]:
    try:
        return update_pi_line_prices(
            pi_id=pi_id,
            line_id=line_id,
            payload=payload,
            session_factory=session_factory,
        ).model_dump(mode="json")
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except BusinessPiValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/pi-records/{pi_id}/lines/{line_id}/refresh-product-source")
def real_flow_pi_record_line_product_source_refresh(
    pi_id: str,
    line_id: str,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict[str, Any]:
    try:
        return refresh_pi_line_product_source(
            pi_id,
            line_id,
            session_factory=session_factory,
        ).model_dump(mode="json")
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except BusinessPiValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/pi-records/{pi_id}/lines/{line_id}/images/attach")
def real_flow_pi_line_images_attach(
    pi_id: str,
    line_id: str,
    payload: BusinessPiLineImagesAttachRequest,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict[str, Any]:
    try:
        return attach_pi_line_images(
            pi_id,
            line_id,
            payload,
            session_factory=session_factory,
        ).model_dump(mode="json")
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except BusinessPiValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.delete("/pi-records/{pi_id}")
@storage_access("file_write")
def real_flow_pi_record_delete(
    pi_id: str,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
    storage: LocalStorageService = Depends(get_storage_service),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    try:
        return delete_pi_record(
            pi_id,
            session_factory=session_factory,
            storage=storage,
            requested_by_account_id="ops-1",
            recovery_days=settings.file_recovery_days,
        ).model_dump(mode="json")
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.patch("/pi-records/{pi_id}")
@storage_access("database_write")
def real_flow_pi_record_patch(
    pi_id: str,
    payload: BusinessPiRecordPatchRequest,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict[str, Any]:
    from mu_contract_api.modules.real_flow.service import patch_pi_record
    from mu_contract_api.core.request_metrics import mark_pi_save_handler, measure_pi_save_stage
    mark_pi_save_handler(line_count=len(payload.lines),
        image_count=sum(len(line.fields.get("image_paths", [])) for line in payload.lines
                        if isinstance(line.fields.get("image_paths", []), list)))
    try:
        with measure_pi_save_stage("handler"):
            return patch_pi_record(pi_id, payload, session_factory=session_factory)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except BusinessPiConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except CustomerProfileError as exc:
        raise HTTPException(status_code=exc.status, detail=str(exc)) from exc
    except BusinessPiValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.put("/pi-records/{pi_id}")
def real_flow_pi_record_save(
    pi_id: str,
    payload: BusinessPiRecordSaveRequest,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict[str, Any]:
    from mu_contract_api.core.request_metrics import mark_pi_save_handler, measure_pi_save_stage

    mark_pi_save_handler(line_count=len(payload.pi.lines),
                         image_count=sum(len(line.image_paths) for line in payload.pi.lines))
    if payload.pi_id != pi_id:
        raise HTTPException(
            status_code=400, detail="PI 保存失败：页面 PI 编号与请求地址不一致，请刷新后重试"
        )
    try:
        with measure_pi_save_stage("handler"):
            result = save_pi_record(payload, session_factory=session_factory)
        from mu_contract_api.modules.customers.mark_projections import pi_payload
        from mu_contract_api.modules.real_flow.service import _pi_save_baseline
        projected = pi_payload(result.pi, pi_id=pi_id, session_factory=session_factory)
        return result.model_copy(update={"pi":projected,"save_baseline":_pi_save_baseline(result.pi,projected)}).model_dump(mode="json")
    except BusinessPiConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except CustomerProfileError as exc:
        raise HTTPException(status_code=exc.status, detail=str(exc)) from exc
    except BusinessPiValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/pi/pdf-preview")
@storage_access("file_read")
def real_flow_pi_pdf_preview(
    payload: BusinessFileGenerateRequest,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
    storage: LocalStorageService = Depends(get_storage_service),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    try:
        return generate_pi_pdf_preview(
            payload,
            session_factory=session_factory,
            storage=storage,
            settings=settings,
        ).model_dump(mode="json")
    except OfficePdfConversionError as exc:
        raise HTTPException(
            status_code=409, detail=f"PI PDF preview conversion failed: {exc}"
        ) from exc
    except MasterMarkUnavailable as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
