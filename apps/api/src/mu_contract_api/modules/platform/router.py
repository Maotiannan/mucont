from pathlib import Path
from datetime import date
from tempfile import TemporaryDirectory
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session, sessionmaker
from mu_contract_api.modules.common.pagination import cursor_page, decode_cursor
from mu_contract_api.modules.platform.document_tasks import TaskStatus
from mu_contract_api.modules.platform.repository import list_document_job_records, document_job_list_item, get_document_job_projection

from mu_contract_api.core.config import Settings, get_settings
from mu_contract_api.core.dependencies import (
    get_database_session_factory,
    get_file_storage_runtime,
    get_storage_service,
)
from mu_contract_api.modules.documents.image_pipeline import (
    DOCUMENT_IMAGE_QUALITY_SAMPLE_MAX_HEIGHT_INCHES,
    DOCUMENT_IMAGE_QUALITY_SAMPLE_MAX_WIDTH_INCHES,
    DOCUMENT_IMAGE_QUALITY_SAMPLE_VERSION,
    DocumentImageProcessingError,
    DocumentImageProcessor,
    document_image_quality_config,
    document_image_quality_sample_bytes,
    resolve_document_image_profile,
)
from mu_contract_api.modules.file_storage.runtime import FileStorageRuntime
from mu_contract_api.modules.platform.ai_vision_settings import (
    AiVisionSettingsUpdateInput,
    get_ai_vision_settings,
    test_ai_vision_settings_config,
    update_ai_vision_settings,
)
from mu_contract_api.modules.platform.audit import record_audit_event
from mu_contract_api.modules.platform.auth import (
    AuthLoginInput,
    AuthLogoutOutput,
    AuthTokenError,
    AuthTokenInput,
    authenticate_operator,
    verify_auth_token,
)
from mu_contract_api.modules.platform.business_settings import (
    BusinessSettingsUpdateInput,
    get_business_settings,
    update_business_settings,
)
from mu_contract_api.modules.platform.documents import (
    create_document_job,
    mark_job_failed,
    mark_job_running,
    mark_job_succeeded,
)
from mu_contract_api.modules.platform.models import DocumentJobRecord
from mu_contract_api.modules.platform.exchange_rates import (
    ExchangeRateError,
    ExchangeRateManualInput,
    ExchangeRateRefreshInput,
    get_usd_cny_rate,
    refresh_usd_cny_rate,
    save_usd_cny_rate,
)
from mu_contract_api.modules.platform.external_credentials import (
    ExternalApiCredentialInput,
    create_external_api_credential,
    disable_external_api_credential,
    list_external_api_credentials,
    rotate_external_api_credential,
)
from mu_contract_api.modules.platform.manual_reviews import (
    ManualReviewEvidencePrefillRequest,
    ManualReviewEvidenceSubmitRequest,
    build_manual_review_evidence,
    build_manual_review_evidence_prefill,
    execute_manual_review_evidence,
    list_manual_review_checkpoints,
    list_manual_review_gates,
    list_manual_review_intervention_plan,
)
from mu_contract_api.modules.platform.notifications import render_notification_event
from mu_contract_api.modules.platform.operation_events import (
    create_operation_event,
    list_operation_events,
)
from mu_contract_api.modules.platform.schemas import (
    AuditEventInput,
    DocumentJobInput,
    NotificationRenderRequest,
    OperationEventInput,
    OperationEventResult,
    SettingDefinition,
    SettingOverride,
    StoredFile,
)
from mu_contract_api.modules.platform.settings import resolve_document_language, resolve_settings
from mu_contract_api.modules.platform.storage import LocalStorageService
from mu_contract_api.modules.platform.storage_access import storage_access
from mu_contract_api.modules.products.template_profiles import (
    build_template_reference_case_review_snapshot,
)

router = APIRouter(prefix="/platform", tags=["platform"])


class SettingsResolvePreviewRequest(BaseModel):
    definitions: list[SettingDefinition]
    overrides: list[SettingOverride] = []
    system_default_language: str = "en"
    customer_default_language: str | None = None
    document_language_override: str | None = None


class AuditEventPreviewRequest(BaseModel):
    event: AuditEventInput
    now: str


class StorageReplacePreviewRequest(BaseModel):
    previous_relative_path: str | None = None
    previous_file_name: str | None = None
    previous_content: str | None = None
    new_relative_path: str
    new_file_name: str
    new_content: str
    deleted_by_account_id: str | None = None
    deleted_at: str
    reason: str | None = None


class DocumentJobPreviewRequest(BaseModel):
    job: DocumentJobInput
    now: str
    result_file_path: str | None = None
    error_message: str | None = None


class DocumentImageQualityPreviewRequest(BaseModel):
    module: Literal["pi", "contract_attachment"]
    percentage: Annotated[int, Field(strict=True, ge=0, le=100)]


@router.get("/version")
def version() -> dict[str, str]:
    return {"version": get_settings().version}


@router.get("/storage/capabilities")
@storage_access("database_read")
def storage_capabilities(
    runtime: FileStorageRuntime = Depends(get_file_storage_runtime),
) -> dict[str, object]:
    return runtime.capabilities().model_dump(mode="json")


@router.get("/storage/status")
@storage_access("database_read")
def storage_status(
    runtime: FileStorageRuntime = Depends(get_file_storage_runtime),
) -> dict[str, object]:
    return runtime.status().model_dump(mode="json")


@router.post("/storage/recheck")
@storage_access("database_read")
def storage_recheck(
    runtime: FileStorageRuntime = Depends(get_file_storage_runtime),
) -> dict[str, object]:
    return runtime.recheck().model_dump(mode="json")


@router.post("/auth/login")
@storage_access("database_read")
def auth_login(
    request: Request,
    payload: AuthLoginInput,
    response: Response,
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    try:
        if settings.staff_enabled:
            raise HTTPException(403, "请通过统一账号登录")
        request.app.state.credential_limits.check(
            request.client.host if request.client else "gateway", payload.account.strip().casefold()
        )
        session = authenticate_operator(payload, settings=settings)
        if not session.token:
            raise RuntimeError("登录服务未签发会话")
        response.set_cookie(
            key=settings.auth_cookie_name,
            value=session.token,
            max_age=settings.auth_token_ttl_seconds,
            httponly=True,
            secure=settings.effective_auth_cookie_secure,
            samesite="lax",
            path=settings.auth_cookie_path,
        )
        return session.model_dump(mode="json", exclude_none=True, exclude={"token"})
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc


@router.post("/auth/verify")
@storage_access("database_read")
def auth_verify(
    request: Request,
    payload: AuthTokenInput | None = None,
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    try:
        if settings.staff_enabled:
            from ..accounts.router import authenticate
            session = authenticate(request, settings)
            return {**session.model_dump(exclude_none=True), "staff":True,
                    **({"loginAttemptConfirmed": True} if request.headers.get("X-MuCont-Login-Attempt") else {}),
                    "canManageStorage": request.state.staff.root_admin,
                    "canManageFactorySettings": request.state.staff.factory_settings,
                     "workspaceContext":request.state.workspace_context,
                    "features":[f for f in request.state.staff.features if request.state.staff.ledgerAccess or not f.startswith("finance.")],"directoryRevision":request.state.staff.directoryRevision}
        token = (payload.token if payload is not None else None) or request.cookies.get(settings.auth_cookie_name)
        if not token:
            raise AuthTokenError("登录已失效，请重新登录")
        return verify_auth_token(token, settings=settings).model_dump(mode="json", exclude_none=True, exclude={"token"})
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except AuthTokenError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc


@router.post("/auth/logout")
@storage_access("database_read")
def auth_logout(request: Request, response: Response, settings: Settings = Depends(get_settings)) -> dict[str, bool]:
    if settings.staff_enabled:
        from ..accounts.router import sign_out
        return sign_out(request,response,settings)
    response.delete_cookie(
        key=settings.auth_cookie_name,
        httponly=True,
        secure=settings.effective_auth_cookie_secure,
        samesite="lax",
        path=settings.auth_cookie_path,
    )
    return AuthLogoutOutput().model_dump(mode="json")


@router.get("/business-settings")
def business_settings(
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    value = get_business_settings(
        session_factory=session_factory,
        configured_default_customer_address=settings.business_default_customer_address,
    ).model_dump(mode="json")

    if (staff:=session_factory.kw.get("info",{}).get("staff")) and staff.level!=1:
        value["default_customer_address"] = ""
    return value


@router.put("/business-settings")
def business_settings_save(
    payload: BusinessSettingsUpdateInput,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    from .business_settings import CONTACT_KEYS, save_contact

    staff = session_factory.kw.get("info", {}).get("staff")
    if staff and payload.model_fields_set and payload.model_fields_set <= CONTACT_KEYS.keys():
        if not staff.allows("worklist"):
            raise HTTPException(403, "无权访问进仓单")
        save_contact(session_factory, payload)
        return business_settings(session_factory, settings)
    if staff and not (staff.root_admin and all(
        staff.allows(k, "write") for k in ("piTemplate", "contractTemplate", "packingTemplate")
    )):
        raise HTTPException(403, "无权修改公共设置")
    return update_business_settings(
        session_factory=session_factory,
        updated_by_account_id=session_factory.kw.get("info",{}).get("actor_id"),
        payload=payload,
        configured_default_customer_address=settings.business_default_customer_address,
    ).model_dump(mode="json")


@router.get("/document-image-quality/sample")
def document_image_quality_sample() -> Response:
    return Response(
        content=document_image_quality_sample_bytes(),
        media_type="image/jpeg",
        headers={
            "Cache-Control": "public, max-age=31536000, immutable",
            "ETag": f'"{DOCUMENT_IMAGE_QUALITY_SAMPLE_VERSION}"',
            "X-Document-Image-Sample-Version": DOCUMENT_IMAGE_QUALITY_SAMPLE_VERSION,
        },
    )


@router.get("/document-image-quality/config")
def document_image_quality_configuration(response: Response) -> dict[str, object]:
    response.headers["Cache-Control"] = "public, max-age=300, must-revalidate"
    return document_image_quality_config()


@router.post("/document-image-quality/preview")
@storage_access("file_write")
def document_image_quality_preview(
    payload: DocumentImageQualityPreviewRequest,
    storage: LocalStorageService = Depends(get_storage_service),
) -> Response:
    profile = resolve_document_image_profile(payload.module, payload.percentage)
    try:
        with TemporaryDirectory(prefix="mu-contract-document-image-preview-") as temporary_root:
            sample_path = Path(temporary_root) / "sample.jpg"
            sample_path.write_bytes(document_image_quality_sample_bytes())
            prepared = DocumentImageProcessor(storage=storage).prepare(
                sample_path,
                profile,
                max_width_inches=DOCUMENT_IMAGE_QUALITY_SAMPLE_MAX_WIDTH_INCHES,
                max_height_inches=DOCUMENT_IMAGE_QUALITY_SAMPLE_MAX_HEIGHT_INCHES,
                trim_white=False,
                flatten_white=True,
            )
            content = prepared.content
    except DocumentImageProcessingError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return Response(
        content=content,
        media_type="image/jpeg",
        headers={
            "Cache-Control": "no-store",
            "X-Document-Image-Percentage": str(profile.percentage),
            "X-Document-Image-DPI": str(profile.target_dpi),
            "X-Document-Image-JPEG-Quality": str(profile.jpeg_quality),
        },
    )


@router.get("/exchange-rates/usd-cny")
@storage_access("database_read")
def usd_cny_exchange_rate(
    beijing_date: str | None = None,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict[str, Any]:
    try:
        return get_usd_cny_rate(
            session_factory=session_factory,
            beijing_date=beijing_date,
        ).model_dump(mode="json")
    except ExchangeRateError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.post("/exchange-rates/usd-cny/refresh")
def usd_cny_exchange_rate_refresh(
    payload: ExchangeRateRefreshInput,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    try:
        return refresh_usd_cny_rate(
            session_factory=session_factory,
            beijing_date=payload.beijing_date,
            provider_url=settings.exchange_rate_provider_url,
            timeout_seconds=settings.exchange_rate_timeout_seconds,
        ).model_dump(mode="json")
    except ExchangeRateError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.put("/exchange-rates/usd-cny")
def usd_cny_exchange_rate_save(
    payload: ExchangeRateManualInput,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict[str, Any]:
    return save_usd_cny_rate(
        session_factory=session_factory,
        payload=payload,
        manual=True,
    ).model_dump(mode="json")


@router.get("/external-api-credentials")
def external_api_credentials(
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict[str, Any]:
    return list_external_api_credentials(session_factory=session_factory).model_dump(mode="json", exclude_none=True)


@router.post("/external-api-credentials")
def external_api_credential_create(
    payload: ExternalApiCredentialInput,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict[str, Any]:
    try:
        return create_external_api_credential(session_factory=session_factory, payload=payload).model_dump(
            mode="json",
            exclude_none=True,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/external-api-credentials/{credential_id}/disable")
def external_api_credential_disable(
    credential_id: str,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict[str, Any]:
    try:
        return disable_external_api_credential(session_factory=session_factory, credential_id=credential_id).model_dump(
            mode="json",
            exclude_none=True,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/external-api-credentials/{credential_id}/rotate")
def external_api_credential_rotate(
    credential_id: str,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict[str, Any]:
    try:
        return rotate_external_api_credential(session_factory=session_factory, credential_id=credential_id).model_dump(
            mode="json",
            exclude_none=True,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/ai-vision-settings")
def ai_vision_settings(
    reveal_api_key: bool = False,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict[str, Any]:
    return get_ai_vision_settings(
        session_factory=session_factory,
        reveal_api_key=reveal_api_key,
    ).model_dump(mode="json")


@router.put("/ai-vision-settings")
def ai_vision_settings_save(
    payload: AiVisionSettingsUpdateInput,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict[str, Any]:
    return update_ai_vision_settings(
        session_factory=session_factory,
        updated_by_account_id=session_factory.kw.get("info", {}).get("actor_id"),
        payload=payload,
    ).model_dump(mode="json")


@router.post("/ai-vision-settings/test")
def ai_vision_settings_test(
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict[str, Any]:
    try:
        return test_ai_vision_settings_config(session_factory=session_factory).model_dump(mode="json")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/settings/resolve/preview")
@storage_access("database_read")
def settings_resolve_preview(payload: SettingsResolvePreviewRequest) -> dict[str, Any]:
    resolved = resolve_settings(payload.definitions, payload.overrides)
    return {
        "settings": {
            key: setting.model_dump(mode="json") for key, setting in resolved.items()
        },
        "document_language": resolve_document_language(
            system_default_language=payload.system_default_language,
            customer_default_language=payload.customer_default_language,
            document_language_override=payload.document_language_override,
        ),
    }


@router.post("/audit/event/preview")
@storage_access("database_read")
def audit_event_preview(payload: AuditEventPreviewRequest) -> dict[str, Any]:
    return record_audit_event(payload.event, now=payload.now).model_dump(mode="json")


@router.post("/operation-events", status_code=201)
def operation_event_create(
    payload: OperationEventInput,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict[str, Any]:
    return create_operation_event(session_factory=session_factory, payload=payload).model_dump(
        mode="json",
        exclude_none=True,
    )


@router.get("/operation-events")
def operation_event_list(
    days: Annotated[int, Field(ge=1, le=365)] = 30,
    action: str | None = None,
    result: OperationEventResult | None = None,
    page: Annotated[int, Field(ge=1)] = 1,
    page_size: Annotated[int, Field(ge=1, le=100)] = 20,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict[str, Any]:
    return list_operation_events(
        session_factory=session_factory,
        days=days,
        action=action,
        result=result,
        page=page,
        page_size=page_size,
    ).model_dump(mode="json", exclude_none=True)


@router.post("/storage/replace/preview")
@storage_access("database_read")
def storage_replace_preview(payload: StorageReplacePreviewRequest) -> dict[str, Any]:
    with TemporaryDirectory() as root:
        storage = LocalStorageService(root=root)
        previous_file: StoredFile | None = None
        if (
            payload.previous_relative_path
            and payload.previous_file_name
            and payload.previous_content is not None
        ):
            previous_file = storage.write_file(
                payload.previous_relative_path,
                payload.previous_content.encode("utf-8"),
                file_name=payload.previous_file_name,
            )
        replacement = storage.replace_single_file(
            previous_file=previous_file,
            new_relative_path=payload.new_relative_path,
            new_content=payload.new_content.encode("utf-8"),
            new_file_name=payload.new_file_name,
            deleted_by_account_id=payload.deleted_by_account_id,
            deleted_at=payload.deleted_at,
            reason=payload.reason,
        )
        return replacement.model_dump(mode="json")


@router.post("/document-jobs/preview")
@storage_access("database_read")
def document_job_preview(payload: DocumentJobPreviewRequest) -> dict[str, Any]:
    job = create_document_job(payload.job, now=payload.now)
    running = mark_job_running(job, now=payload.now)
    if payload.error_message:
        result = mark_job_failed(running, error_message=payload.error_message, now=payload.now)
    else:
        result = mark_job_succeeded(
            running,
            result_file_path=payload.result_file_path or "",
            now=payload.now,
        )
    return result.model_dump(mode="json")


@router.get("/document-jobs")
@storage_access("database_read")
def document_job_list(
    status: TaskStatus | None = None,
    task_type: str | None = Query(None, max_length=64),
    object_type: str | None = Query(None, max_length=64),
    object_id: str | None = Query(None, max_length=64),
    created_on_or_after: date | None = None,
    created_on_or_before: date | None = None,
    limit: int = Query(25, ge=1, le=100),
    cursor: str | None = Query(None, max_length=1024),
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict[str, Any]:
    if created_on_or_after and created_on_or_before and created_on_or_after > created_on_or_before:
        raise HTTPException(status_code=422, detail="开始日期不能晚于结束日期")
    after = decode_cursor(cursor)
    if cursor is not None and (set(after) != {"created_at", "id"} or not all(after.values())):
        raise HTTPException(status_code=422, detail="任务分页游标无效")
    with session_factory() as session:
        records = list_document_job_records(
            session, status=status, task_type=task_type,
            object_type=object_type, object_id=object_id,
            created_on_or_after=created_on_or_after.isoformat() if created_on_or_after else None,
            created_on_or_before=created_on_or_before.isoformat() if created_on_or_before else None,
            after=after, limit=limit,
        )
        page, next_cursor, has_more = cursor_page(
            records, page_size=limit,
            cursor_factory=lambda job: {"created_at": job.created_at, "id": job.id},
        )
        return {"items": [document_job_list_item(job) for job in page],
                "next_cursor": next_cursor, "has_more": has_more}


@router.get("/document-jobs/{job_id}")
@storage_access("database_read")
def document_job_get(
    job_id: str,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict[str, Any]:
    """Return a persisted generation task without exposing its payload contents."""

    with session_factory() as session:
        job = get_document_job_projection(session, job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="找不到文档生成任务")
        metadata = (job.payload_snapshot or {}).get("_task_metadata") or {}
        if metadata.get("schema") == "generation_attempt_v1":
            result = {
                **job.payload_snapshot["task_summary"],
                "created_at": job.created_at,
                "updated_at": job.updated_at,
            }
            if job.job_type == "pi" and job.object_type == "business_pi" and job.status == "succeeded":
                from mu_contract_api.modules.real_flow.service import get_pi_generation_result
                result["pi_result"] = get_pi_generation_result(session, task=result)
            return result
        return {
            "task_id": job.id,
            "task_type": job.job_type,
            "object_type": job.object_type,
            "object_id": job.object_id,
            "status": job.status,
            "input_version": metadata.get("input_version"),
            "idempotency_key": metadata.get("idempotency_key"),
            "execution_mode": metadata.get("execution_mode", "inline"),
            "attempts": job.attempts,
            "max_attempts": job.max_attempts,
            "result_file_path": job.result_file_path,
            "result_storage_object_id": job.result_storage_object_id,
            "result_version_id": job.result_version_id,
            "error_message": job.error_message,
            "can_retry": job.status == "failed" and job.attempts < job.max_attempts,
            "created_at": job.created_at,
            "updated_at": job.updated_at,
        }


@router.post("/notifications/render/preview")
@storage_access("database_read")
def notification_render_preview(payload: NotificationRenderRequest) -> dict[str, Any]:
    return render_notification_event(payload).model_dump(mode="json")


@router.get("/manual-review-gates")
def manual_review_gates() -> dict[str, Any]:
    return {"gates": [gate.model_dump(mode="json") for gate in list_manual_review_gates()]}


@router.get("/manual-review-checkpoints")
def manual_review_checkpoints() -> dict[str, Any]:
    return {"checkpoints": [checkpoint.model_dump(mode="json") for checkpoint in list_manual_review_checkpoints()]}


@router.get("/manual-review-intervention-plan")
def manual_review_intervention_plan(
    workflow_id: str | None = None,
    gate_id: str | None = None,
) -> dict[str, Any]:
    return {
        "interventions": [
            step.model_dump(mode="json")
            for step in list_manual_review_intervention_plan(
                workflow_id=workflow_id,
                gate_id=gate_id,
            )
        ]
    }


@router.post("/manual-review-evidence/prefill/preview")
@storage_access("file_read")
def manual_review_evidence_prefill_preview(
    payload: ManualReviewEvidencePrefillRequest,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    try:
        hydrated_payload = _hydrate_template_reference_case_review(
            payload,
            session_factory=session_factory,
            settings=settings,
        )
        return build_manual_review_evidence_prefill(hydrated_payload).model_dump(mode="json")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/manual-review-evidence/preview")
@storage_access("file_read")
def manual_review_evidence_preview(payload: ManualReviewEvidenceSubmitRequest) -> dict[str, Any]:
    try:
        return build_manual_review_evidence(payload).model_dump(mode="json")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/manual-review-evidence/execute")
def manual_review_evidence_execute(
    payload: ManualReviewEvidenceSubmitRequest,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict[str, Any]:
    try:
        return execute_manual_review_evidence(
            payload,
            session_factory=session_factory,
        ).model_dump(mode="json")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def _hydrate_template_reference_case_review(
    payload: ManualReviewEvidencePrefillRequest,
    *,
    session_factory: sessionmaker[Session],
    settings: Settings,
) -> ManualReviewEvidencePrefillRequest:
    workflow_id = payload.workflow_id.strip()
    if workflow_id not in {
        "template_profile_upsert",
        "template_rule_upsert",
        "product_template_document_execute",
    }:
        return payload
    if "reference_case_review_snapshot" in payload.review_context:
        return payload

    with session_factory() as session:
        snapshot = build_template_reference_case_review_snapshot(
            session=session,
            workflow_id=workflow_id,
            object_id=payload.object_id,
            template_profile_id=payload.template_profile_id,
            project_root=settings.project_root,
            reference_case_roots=settings.reference_case_roots,
        )
    if snapshot is None:
        return payload

    review_context = dict(payload.review_context)
    review_context["reference_case_review_snapshot"] = snapshot
    return payload.model_copy(update={"review_context": review_context})
