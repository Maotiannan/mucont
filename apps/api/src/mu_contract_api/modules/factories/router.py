from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from fastapi.responses import PlainTextResponse
from sqlalchemy.orm import Session, sessionmaker

from mu_contract_api.core.dependencies import (
    get_database_session_factory,
    get_durable_file_service,
    get_storage_service,
)
from mu_contract_api.core.config import Settings, get_settings
from mu_contract_api.modules.file_storage.responses import serve_active_object_response
from mu_contract_api.modules.file_storage.repository import (
    FileLedgerNotFound,
    FileUploadOwnershipError,
    FileUploadStateConflict,
)
from mu_contract_api.modules.file_storage.service import DurableFileService
from mu_contract_api.modules.factories.schemas import (
    ExternalFactoryProfileLookupInput,
    FactoryProfileAttachmentInput,
    FactoryProfileInput,
    FactoryRecognitionApplyInput,
)
from mu_contract_api.modules.factories.service import (
    FactoryLookupMultipleError,
    FactoryLookupNotFoundError,
    FactoryProfileConflictError,
    apply_factory_recognition_fields,
    create_factory_profile,
    delete_factory_attachment,
    change_factory_status,
    external_factory_field_value,
    external_factory_output,
    get_factory_attachment_record,
    get_factory_profile,
    list_factory_profiles,
    lookup_external_factory_profile,
    recognize_factory_attachment_fields,
    update_factory_profile,
    upload_factory_attachment,
)
from mu_contract_api.modules.platform.external_credentials import (
    FACTORY_PROFILE_READ_SCOPE,
    ExternalCredentialError,
    ExternalCredentialPermissionError,
    verify_external_api_token,
)
from mu_contract_api.modules.platform.storage import LocalStorageService
from mu_contract_api.modules.platform.storage_access import storage_access

router = APIRouter(tags=["factories"])
EXTERNAL_FACTORY_PROFILE_PATH = "/external/factory-profile"
EXTERNAL_FACTORY_LOOKUP_PATH = f"{EXTERNAL_FACTORY_PROFILE_PATH}/lookup"
FACTORY_CREDENTIAL_ROUTES = frozenset({("GET", EXTERNAL_FACTORY_PROFILE_PATH), ("POST", EXTERNAL_FACTORY_LOOKUP_PATH)})


@router.get("/factories")
def factory_profiles(
    query: str | None = Query(default=None),
    status: str = Query(default="active"),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict:
    return list_factory_profiles(
        session_factory=session_factory,
        query=query,
        status=status,
        limit=limit,
        offset=offset,
    ).model_dump(mode="json")


@router.post("/factories")
def factory_profile_create(
    payload: FactoryProfileInput,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict:
    try:
        return create_factory_profile(session_factory=session_factory, payload=payload).model_dump(mode="json")
    except FactoryProfileConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/factories/{factory_id}")
def factory_profile_detail(
    factory_id: str,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict:
    try:
        return get_factory_profile(session_factory=session_factory, factory_id=factory_id).model_dump(mode="json")
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.put("/factories/{factory_id}")
def factory_profile_update(
    factory_id: str,
    payload: FactoryProfileInput,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict:
    try:
        return update_factory_profile(session_factory=session_factory, factory_id=factory_id, payload=payload).model_dump(mode="json")
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except FactoryProfileConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.delete("/factories/{factory_id}")
def factory_profile_delete(
    factory_id: str,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict:
    try:
        return change_factory_status(session_factory=session_factory, factory_id=factory_id).model_dump(mode="json")
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/factories/{factory_id}/disable")
def factory_profile_disable(factory_id: str, session_factory: sessionmaker[Session] = Depends(get_database_session_factory)):
    try:
        return change_factory_status(session_factory=session_factory,factory_id=factory_id,status="disabled").model_dump(mode="json")
    except LookupError as exc:
        raise HTTPException(404,str(exc)) from exc


@router.post("/factories/{factory_id}/enable")
def factory_profile_enable(factory_id: str, session_factory: sessionmaker[Session] = Depends(get_database_session_factory)):
    try:
        return change_factory_status(session_factory=session_factory, factory_id=factory_id, status="active").model_dump(mode="json")
    except LookupError as exc:
        raise HTTPException(404,str(exc)) from exc


@router.post("/factories/{factory_id}/attachments")
@storage_access("file_write")
def factory_profile_attachment_upload(
    factory_id: str,
    payload: FactoryProfileAttachmentInput,
    request: Request,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
    file_service: DurableFileService = Depends(get_durable_file_service),
) -> dict:
    try:
        return upload_factory_attachment(
            session_factory=session_factory,
            file_service=file_service,
            factory_id=factory_id,
            payload=payload,
            actor_account_id=getattr(
                getattr(request.state, "operator", None),
                "account_id",
                None,
            ),
        ).model_dump(mode="json")
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FileLedgerNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except FileUploadOwnershipError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except FileUploadStateConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.delete("/factories/{factory_id}/attachments/{attachment_id}")
@storage_access("file_write")
def factory_profile_attachment_delete(
    factory_id: str,
    attachment_id: str,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
    settings: Settings = Depends(get_settings),
) -> dict[str, bool]:
    try:
        return delete_factory_attachment(
            session_factory=session_factory,
            factory_id=factory_id,
            attachment_id=attachment_id,
            recovery_days=settings.file_recovery_days,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/factories/{factory_id}/attachments/{attachment_id}/recognize")
@storage_access("file_write")
def factory_profile_attachment_recognize(
    factory_id: str,
    attachment_id: str,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
    storage: LocalStorageService = Depends(get_storage_service),
    file_service: DurableFileService = Depends(get_durable_file_service),
) -> dict:
    try:
        return recognize_factory_attachment_fields(
            session_factory=session_factory,
            storage=storage,
            file_service=file_service,
            factory_id=factory_id,
            attachment_id=attachment_id,
        ).model_dump(mode="json")
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except FactoryProfileConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/factories/{factory_id}/recognition-runs/{run_id}/apply")
def factory_profile_recognition_apply(
    factory_id: str,
    run_id: str,
    payload: FactoryRecognitionApplyInput,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict:
    try:
        return apply_factory_recognition_fields(
            session_factory=session_factory,
            factory_id=factory_id,
            run_id=run_id,
            payload=payload,
        ).model_dump(mode="json")
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except FactoryProfileConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/factories/{factory_id}/attachments/{attachment_id}/download")
@storage_access("file_read")
def factory_profile_attachment_download(
    factory_id: str,
    attachment_id: str,
    request: Request,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
    file_service: DurableFileService = Depends(get_durable_file_service),
    settings: Settings = Depends(get_settings),
):
    try:
        attachment = get_factory_attachment_record(
            session_factory=session_factory,
            factory_id=factory_id,
            attachment_id=attachment_id,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return serve_active_object_response(
        request=request,
        session_factory=session_factory,
        service=file_service,
        storage_object_id=attachment.storage_object_id,
        disposition="attachment",
        expires_seconds=settings.r2_presign_seconds,
    )


@router.get(EXTERNAL_FACTORY_PROFILE_PATH, response_model=None)
def external_factory_profile_lookup(
    name: str,
    field: str | None = None,
    token: str | None = None,
    authorization: str | None = Header(default=None),
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
):
    return _external_factory_profile_lookup_response(
        session_factory=session_factory,
        authorization=authorization,
        token=token,
        name=name,
        field=field,
    )


@router.post(EXTERNAL_FACTORY_LOOKUP_PATH, response_model=None)
@storage_access("database_read")
def external_factory_profile_lookup_post(
    payload: ExternalFactoryProfileLookupInput,
    authorization: str | None = Header(default=None),
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
):
    return _external_factory_profile_lookup_response(
        session_factory=session_factory,
        authorization=authorization,
        token=None,
        name=payload.name,
        field=payload.field,
    )


def _external_factory_profile_lookup_response(
    *,
    session_factory: sessionmaker[Session],
    authorization: str | None,
    token: str | None,
    name: str,
    field: str | None,
):
    try:
        verify_external_api_token(
            session_factory=session_factory,
            token=_extract_bearer_token(authorization) or token,
            required_scope=FACTORY_PROFILE_READ_SCOPE,
        )
        record = lookup_external_factory_profile(session_factory=session_factory, name=name)
        if field is not None:
            return PlainTextResponse(external_factory_field_value(record, field))
        return external_factory_output(record).model_dump(mode="json")
    except ExternalCredentialPermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ExternalCredentialError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    except FactoryLookupNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except FactoryLookupMultipleError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def _extract_bearer_token(authorization: str | None) -> str | None:
    value = (authorization or "").strip()
    if not value:
        return None
    prefix = "Bearer "
    if value.startswith(prefix):
        return value[len(prefix) :].strip()
    return value
