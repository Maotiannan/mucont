from __future__ import annotations

import base64
import binascii
import hashlib
import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import PurePosixPath
from typing import Any, Literal, cast
from uuid import uuid4

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, Response, UploadFile
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from mu_contract_api.core.config import Settings, get_settings
from mu_contract_api.core.dependencies import (
    get_database_session_factory,
    get_durable_file_service,
    get_file_storage_runtime,
)
from mu_contract_api.modules.file_storage.models import (
    StorageFileInspectionRecord,
    StorageFileVersionRecord,
    StorageObjectLinkRecord,
    StorageSyncJobRecord,
    StorageUploadPartRecord,
    StorageUploadSessionRecord,
)
from mu_contract_api.modules.file_storage.nas_placement import archive_nas_locator
from mu_contract_api.modules.file_storage.repository import (
    FileLedgerConflict,
    FileLedgerNotFound,
    confirm_version,
    prepare_version,
)
from mu_contract_api.modules.file_storage.responses import serve_version_response
from mu_contract_api.modules.file_storage.runtime import FileStorageRuntime
from mu_contract_api.modules.file_storage.schemas import (
    FileMetadata,
    FileOwner,
    ReplicaIntegrityError,
    ReplicaReceipt,
    ReplicaUnavailableError,
    ReplicaWriteUnknownError,
)
from mu_contract_api.modules.file_storage.service import DurableFileService
from mu_contract_api.modules.platform.auth import AuthSessionOutput
from mu_contract_api.modules.platform.auth_dependency import require_operator
from mu_contract_api.modules.platform.models import StorageObjectRecord
from mu_contract_api.modules.platform.storage_access import storage_access
from mu_contract_api.modules.real_flow.errors import BusinessPiValidationError
from mu_contract_api.modules.real_flow.models import BusinessPiRecord
from mu_contract_api.modules.real_flow.service import attach_pi_line_images_in_session

router = APIRouter(prefix="/files", tags=["files"])
UploadKind = Literal[
    "pi_image",
    "shipment_image",
    "product_image",
    "contract_attachment_image",
    "contract_graphic",
    "factory_attachment",
    "inbound_source",
    "packing_detail",
    "signed_contract",
]
IMAGE_TYPES = frozenset({"image/png", "image/jpeg", "image/webp", "image/svg+xml"})
HEX_64 = re.compile(r"^[0-9a-f]{64}$")
HEX_32 = re.compile(r"^[0-9a-f]{32}$")


class UploadSessionCreate(BaseModel):
    upload_kind: UploadKind
    owner: FileOwner
    file_name: str = Field(min_length=1, max_length=255)
    content_type: str = Field(min_length=1, max_length=128)
    byte_size: int = Field(gt=0)
    sha256: str
    content_md5: str
    client_upload_id: str = Field(min_length=1, max_length=191)

    @field_validator("sha256")
    @classmethod
    def validate_sha256(cls, value: str) -> str:
        normalized = value.strip().lower()
        if not HEX_64.fullmatch(normalized):
            raise ValueError("sha256 must be 64 lowercase hexadecimal characters")
        return normalized

    @field_validator("content_md5")
    @classmethod
    def validate_md5(cls, value: str) -> str:
        normalized = value.strip().lower()
        if not HEX_32.fullmatch(normalized):
            raise ValueError("content_md5 must be 32 lowercase hexadecimal characters")
        return normalized


class UploadPartAuthorize(BaseModel):
    byte_size: int = Field(gt=0)
    checksum_sha256: str = Field(min_length=44, max_length=44)

    @field_validator("checksum_sha256")
    @classmethod
    def validate_checksum(cls, value: str) -> str:
        try:
            decoded = base64.b64decode(value, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise ValueError("checksum_sha256 must be valid base64") from exc
        if len(decoded) != 32:
            raise ValueError("checksum_sha256 must contain one SHA-256 digest")
        return value


class UploadCompletedPart(BaseModel):
    part_number: int = Field(ge=1, le=10_000)
    byte_size: int = Field(gt=0)
    checksum_sha256: str = Field(min_length=44, max_length=44)
    etag: str = Field(min_length=1, max_length=256)


class UploadCompletion(BaseModel):
    parts: list[UploadCompletedPart] = Field(default_factory=list, max_length=10_000)


@dataclass(frozen=True)
class UploadPolicy:
    prefix: str
    max_bytes: int
    content_types: frozenset[str]


@dataclass(frozen=True)
class UploadContext:
    session_id: str
    version_id: str
    storage_object_id: str
    actor_account_id: str | None
    upload_kind: str
    owner: FileOwner
    client_upload_id: str
    target_replica: str
    transfer_kind: str
    provider_upload_id: str | None
    state: str
    expires_at: datetime
    logical_path: str
    object_key: str
    metadata: FileMetadata
    parts: tuple[dict[str, object], ...]


@router.post("/upload-sessions")
@storage_access("file_write")
def create_upload_session(
    payload: UploadSessionCreate,
    operator: AuthSessionOutput = Depends(require_operator),
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
    service: DurableFileService = Depends(get_durable_file_service),
    runtime: FileStorageRuntime = Depends(get_file_storage_runtime),
    settings: Settings = Depends(get_settings),
) -> dict[str, object]:
    try:
        context, created = _prepare_upload_session(
            payload,
            actor_account_id=operator.account_id,
            session_factory=session_factory,
            service=service,
            runtime=runtime,
            settings=settings,
        )
        if created and context.transfer_kind == "multipart":
            context = _start_multipart_or_fallback(
                context,
                session_factory=session_factory,
                service=service,
            )
        return _session_view(context, service=service, settings=settings,
                             new_single_session=created and context.transfer_kind == "single")
    except UploadSessionError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    except FileLedgerConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.get("/upload-sessions/{session_id}")
@storage_access("file_read")
def inspect_upload_session(
    session_id: str,
    operator: AuthSessionOutput = Depends(require_operator),
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
    service: DurableFileService = Depends(get_durable_file_service),
    settings: Settings = Depends(get_settings),
) -> dict[str, object]:
    try:
        context = _upload_context_for_actor(
            session_factory,
            session_id=session_id,
            actor_account_id=operator.account_id,
        )
        return _session_view(context, service=service, settings=settings)
    except UploadSessionError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc


@router.post("/upload-sessions/{session_id}/parts/{part_number}/authorize")
@storage_access("file_write")
def authorize_upload_part(
    session_id: str,
    part_number: int,
    payload: UploadPartAuthorize,
    operator: AuthSessionOutput = Depends(require_operator),
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
    service: DurableFileService = Depends(get_durable_file_service),
    settings: Settings = Depends(get_settings),
) -> dict[str, object]:
    try:
        with session_factory() as session:
            upload = _upload_for_actor(
                session,
                session_id=session_id,
                actor_account_id=operator.account_id,
                lock=True,
            )
            _assert_upload_open(upload)
            if upload.target_replica != "r2" or upload.transfer_kind != "multipart":
                raise UploadSessionError(409, "upload session is not multipart R2")
            part = session.scalar(
                select(StorageUploadPartRecord).where(
                    StorageUploadPartRecord.upload_session_id == upload.id,
                    StorageUploadPartRecord.part_number == part_number,
                )
            )
            if part is None:
                raise UploadSessionError(404, "upload part was not found")
            if part.byte_size != payload.byte_size:
                raise UploadSessionError(409, "upload part size does not match the session")
            part.checksum = payload.checksum_sha256
            part.updated_at = datetime.now(UTC)
            version = session.get(StorageFileVersionRecord, upload.version_id)
            if version is None or not upload.provider_upload_id:
                raise UploadSessionError(409, "multipart upload is not initialized")
            object_key = version.object_key
            provider_upload_id = upload.provider_upload_id
            session.commit()
        adapter = _direct_r2_adapter(service)
        authorization = adapter.authorize_multipart_part(
            key=object_key,
            upload_id=provider_upload_id,
            part_number=part_number,
            checksum_sha256=payload.checksum_sha256,
            expires_seconds=settings.r2_presign_seconds,
        )
        return {"part_number": part_number, "upload": authorization}
    except UploadSessionError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    except ReplicaUnavailableError as exc:
        raise HTTPException(status_code=503, detail=exc.reason_code) from exc


@router.post("/upload-sessions/{session_id}/complete")
@storage_access("file_write")
def complete_upload_session(
    session_id: str,
    payload: UploadCompletion,
    operator: AuthSessionOutput = Depends(require_operator),
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
    service: DurableFileService = Depends(get_durable_file_service),
) -> dict[str, object]:
    try:
        context = _upload_context_for_actor(
            session_factory,
            session_id=session_id,
            actor_account_id=operator.account_id,
        )
        if context.state == "confirmed":
            return _confirmed_result(session_factory, context.session_id)
        _assert_context_open(context)
        if context.target_replica != "r2":
            raise UploadSessionError(409, "use NAS fallback for this upload session")
        adapter = _direct_r2_adapter(service)
        receipt = adapter.head(key=context.object_key)
        if not _receipt_matches(receipt, context.metadata, require_md5=context.transfer_kind == "single"):
            if context.transfer_kind != "multipart":
                raise UploadSessionError(409, "R2 upload has not been verified")
            parts = _validated_completed_parts(context, payload.parts)
            try:
                adapter.complete_multipart_upload(
                    key=context.object_key,
                    upload_id=context.provider_upload_id or "",
                    parts=parts,
                )
            except ReplicaWriteUnknownError:
                pass
            receipt = adapter.head(key=context.object_key)
            if not _receipt_matches(receipt, context.metadata, require_md5=False):
                raise UploadSessionError(503, "R2 multipart completion could not be verified")
            _record_completed_parts(session_factory, context.session_id, payload.parts)
        return _confirm_upload_session(
            session_factory,
            session_id=context.session_id,
            first_replica="r2",
        )
    except UploadSessionError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    except (ReplicaUnavailableError, ReplicaWriteUnknownError) as exc:
        raise HTTPException(status_code=503, detail=exc.reason_code) from exc


@router.post("/upload-sessions/{session_id}/nas-fallback")
@storage_access("file_write")
def upload_session_nas_fallback(
    session_id: str,
    file: UploadFile = File(...),
    operator: AuthSessionOutput = Depends(require_operator),
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
    service: DurableFileService = Depends(get_durable_file_service),
) -> dict[str, object]:
    try:
        context = _upload_context_for_actor(
            session_factory,
            session_id=session_id,
            actor_account_id=operator.account_id,
        )
        if context.state == "confirmed":
            return _confirmed_result(session_factory, context.session_id)
        _assert_context_open(context)
        r2 = service.adapters["r2"]
        if r2 is not None:
            try:
                receipt = r2.head(key=context.object_key)
            except ReplicaUnavailableError:
                receipt = None
            if _receipt_matches(receipt, context.metadata, require_md5=True):
                return _confirm_upload_session(
                    session_factory,
                    session_id=context.session_id,
                    first_replica="r2",
                )

        nas = service.adapters["nas"]
        if nas is None:
            raise UploadSessionError(503, "NAS replica is not configured")
        nas_locator = archive_nas_locator(
            context.storage_object_id,
            context.version_id,
            context.metadata.file_name,
        )
        receipt = nas.put(
            key=nas_locator,
            source=file.file,
            size=context.metadata.byte_size,
            metadata=context.metadata,
        )
        if not _receipt_matches(receipt, context.metadata, require_md5=False):
            raise UploadSessionError(409, "NAS upload verification failed")
        return _confirm_upload_session(
            session_factory,
            session_id=context.session_id,
            first_replica="nas",
            replica_locator=nas_locator,
        )
    except UploadSessionError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    except (ReplicaUnavailableError, ReplicaIntegrityError, ValueError) as exc:
        detail = getattr(exc, "reason_code", str(exc))
        raise HTTPException(status_code=503, detail=detail) from exc


@router.post("/upload-sessions/{session_id}/cancel")
@storage_access("file_write")
def cancel_upload_session(
    session_id: str,
    operator: AuthSessionOutput = Depends(require_operator),
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
    service: DurableFileService = Depends(get_durable_file_service),
) -> dict[str, object]:
    try:
        context = _upload_context_for_actor(
            session_factory,
            session_id=session_id,
            actor_account_id=operator.account_id,
        )
        if context.state == "confirmed":
            raise UploadSessionError(409, "a confirmed upload cannot be cancelled")
        if context.target_replica == "r2":
            adapter = _direct_r2_adapter(service)
            if context.transfer_kind == "multipart" and context.provider_upload_id:
                adapter.abort_multipart_upload(
                    key=context.object_key,
                    upload_id=context.provider_upload_id,
                )
            else:
                adapter.delete(key=context.object_key)
        with session_factory() as session:
            upload = _upload_for_actor(
                session,
                session_id=session_id,
                actor_account_id=operator.account_id,
                lock=True,
            )
            version = session.get(StorageFileVersionRecord, upload.version_id)
            upload.state = "cancelled"
            upload.updated_at = datetime.now(UTC)
            if version is not None and version.status == "pending":
                version.status = "cancelled"
            session.commit()
        return {"session_id": session_id, "state": "cancelled"}
    except UploadSessionError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    except ReplicaUnavailableError as exc:
        raise HTTPException(status_code=503, detail=exc.reason_code) from exc


class DeletedFileRestoreRequest(BaseModel):
    link_id: str = Field(min_length=1, max_length=36)
    version_id: str = Field(min_length=1, max_length=36)


@router.get("/deleted")
@storage_access("database_read")
def list_deleted_files(
    limit: int = Query(default=100, ge=1, le=500),
    _operator: AuthSessionOutput = Depends(require_operator),
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
    service: DurableFileService = Depends(get_durable_file_service),
    settings: Settings = Depends(get_settings),
) -> dict[str, object]:
    with session_factory() as session:
        items = service.deleted_files(
            session,
            recovery_days=settings.file_recovery_days,
            now=_utc_now(),
            limit=limit,
        )
    return {"items": [_deleted_file_payload(item) for item in items]}


@router.delete("/{storage_object_id}/links/{link_id}")
@storage_access("file_write")
def delete_file_link(
    storage_object_id: str,
    link_id: str,
    _operator: AuthSessionOutput = Depends(require_operator),
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
    service: DurableFileService = Depends(get_durable_file_service),
    settings: Settings = Depends(get_settings),
) -> dict[str, object]:
    timestamp = _utc_now()
    try:
        with session_factory() as session:
            link = session.get(StorageObjectLinkRecord, link_id)
            if link is None or link.storage_object_id != storage_object_id:
                raise FileLedgerNotFound("file link not found")
            service.soft_delete(
                session,
                link.id,
                recovery_days=settings.file_recovery_days,
                now=timestamp,
            )
            deleted = next(
                (
                    item
                    for item in service.deleted_files(
                        session,
                        recovery_days=settings.file_recovery_days,
                        now=timestamp,
                        limit=500,
                    )
                    if item.link_id == link_id
                ),
                None,
            )
            if deleted is None:
                raise FileLedgerConflict("deleted file recovery metadata is unavailable")
            return {"deleted": True, **_deleted_file_payload(deleted)}
    except FileLedgerNotFound as exc:
        raise HTTPException(status_code=404, detail="文件关联不存在") from exc
    except FileLedgerConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/{storage_object_id}/restore")
@storage_access("file_write")
def restore_deleted_file(
    storage_object_id: str,
    payload: DeletedFileRestoreRequest,
    _operator: AuthSessionOutput = Depends(require_operator),
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
    service: DurableFileService = Depends(get_durable_file_service),
    settings: Settings = Depends(get_settings),
) -> dict[str, object]:
    try:
        with session_factory() as session:
            link = service.restore_deleted(
                session,
                storage_object_id=storage_object_id,
                link_id=payload.link_id,
                version_id=payload.version_id,
                recovery_days=settings.file_recovery_days,
                now=_utc_now(),
            )
            return {
                "restored": True,
                "storage_object_id": storage_object_id,
                "link_id": link.id,
                "version_id": link.version_id,
            }
    except FileLedgerNotFound as exc:
        raise HTTPException(status_code=404, detail="已删除文件不存在") from exc
    except FileLedgerConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.get("/{storage_object_id}/versions/{version_id}/content")
@storage_access("file_read")
def read_file_version(
    storage_object_id: str,
    version_id: str,
    request: Request,
    disposition: Literal["inline", "attachment"] = "inline",
    download_name: str | None = Query(default=None, min_length=1, max_length=255, pattern=r"^[^/\\\r\n]+$"),
    _operator: AuthSessionOutput = Depends(require_operator),
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
    service: DurableFileService = Depends(get_durable_file_service),
    settings: Settings = Depends(get_settings),
) -> Response:
    return serve_version_response(
        request=request,
        session_factory=session_factory,
        service=service,
        storage_object_id=storage_object_id,
        version_id=version_id,
        disposition=disposition,
        expires_seconds=settings.r2_presign_seconds,
        download_name=download_name if disposition == "attachment" else None,
    )


class UploadSessionError(RuntimeError):
    def __init__(self, status_code: int, detail: str) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


def _prepare_upload_session(
    payload: UploadSessionCreate,
    *,
    actor_account_id: str,
    session_factory: sessionmaker[Session],
    service: DurableFileService,
    runtime: FileStorageRuntime,
    settings: Settings,
) -> tuple[UploadContext, bool]:
    from ..accounts.attachment_access import check_upload_target
    if session_factory.kw.get("info", {}).get("staff"):
        with session_factory() as db:
            check_upload_target(db, payload.upload_kind, payload.owner.object_type, payload.owner.object_id, payload.owner.role)
    policy = _upload_policy(payload.upload_kind, settings=settings)
    safe_file_name = _safe_file_name(payload.file_name)
    if payload.byte_size > policy.max_bytes:
        raise UploadSessionError(413, f"file exceeds the {policy.max_bytes} byte limit")
    if payload.content_type not in policy.content_types:
        raise UploadSessionError(400, "file content type is not allowed for this upload")
    with session_factory() as session:
        existing = session.scalar(
            select(StorageUploadSessionRecord).where(
                StorageUploadSessionRecord.actor_account_id == actor_account_id,
                StorageUploadSessionRecord.client_upload_id == payload.client_upload_id,
            )
        )
        if existing is not None:
            context = _context_from_upload(session, existing)
            _assert_same_create_request(context, payload)
            return context, False

        session_id = str(uuid4())
        logical_path = _logical_upload_path(
            policy,
            owner=payload.owner,
            session_id=session_id,
            file_name=safe_file_name,
        )
        version = prepare_version(
            session,
            logical_path=logical_path,
            file_name=safe_file_name,
            byte_size=payload.byte_size,
            sha256=payload.sha256,
            content_md5=payload.content_md5,
            content_type=payload.content_type,
            operation_scope=_upload_operation_scope(actor_account_id, payload.owner),
            idempotency_key=payload.client_upload_id,
            actor_account_id=actor_account_id,
        )
        target_replica = _initial_replica(
            service=service,
            runtime=runtime,
            settings=settings,
        )
        transfer_kind = (
            "nas_proxy"
            if target_replica == "nas"
            else "multipart"
            if payload.byte_size >= settings.multipart_threshold_bytes
            else "single"
        )
        timestamp = datetime.now(UTC)
        upload = StorageUploadSessionRecord(
            id=session_id,
            version_id=version.id,
            actor_account_id=actor_account_id,
            upload_kind=payload.upload_kind,
            owner_type=payload.owner.object_type,
            owner_id=payload.owner.object_id,
            owner_role=payload.owner.role,
            owner_link_key=payload.owner.link_key,
            owner_link_kind=payload.owner.link_kind,
            client_upload_id=payload.client_upload_id,
            max_bytes=policy.max_bytes,
            target_replica=target_replica,
            transfer_kind=transfer_kind,
            provider_upload_id=None,
            state="uploading",
            expected_byte_size=payload.byte_size,
            expected_sha256=payload.sha256,
            content_md5=payload.content_md5,
            expires_at=timestamp + timedelta(seconds=settings.upload_session_seconds),
            created_at=timestamp,
            updated_at=timestamp,
        )
        session.add(upload)
        if transfer_kind == "multipart":
            remaining = payload.byte_size
            part_number = 1
            while remaining > 0:
                part_bytes = min(remaining, settings.multipart_part_bytes)
                session.add(
                    StorageUploadPartRecord(
                        id=str(uuid4()),
                        upload_session_id=session_id,
                        part_number=part_number,
                        byte_size=part_bytes,
                        checksum="",
                        etag=None,
                        state="pending",
                        updated_at=timestamp,
                    )
                )
                remaining -= part_bytes
                part_number += 1
        try:
            session.commit()
        except IntegrityError:
            session.rollback()
            existing = session.scalar(
                select(StorageUploadSessionRecord).where(
                    StorageUploadSessionRecord.actor_account_id == actor_account_id,
                    StorageUploadSessionRecord.client_upload_id == payload.client_upload_id,
                )
            )
            if existing is None:
                raise
            context = _context_from_upload(session, existing)
            _assert_same_create_request(context, payload)
            return context, False
        return _context_from_upload(session, upload), True


def _start_multipart_or_fallback(
    context: UploadContext,
    *,
    session_factory: sessionmaker[Session],
    service: DurableFileService,
) -> UploadContext:
    adapter = _direct_r2_adapter(service)
    try:
        upload_id = adapter.create_multipart_upload(
            key=context.object_key,
            metadata=context.metadata,
        )
    except ReplicaUnavailableError:
        return _switch_session_to_nas(session_factory, context.session_id)
    with session_factory() as session:
        upload = session.get(StorageUploadSessionRecord, context.session_id)
        if upload is None:
            raise UploadSessionError(404, "upload session was not found")
        upload.provider_upload_id = upload_id
        upload.updated_at = datetime.now(UTC)
        session.commit()
        return _context_from_upload(session, upload)


def _session_view(
    context: UploadContext,
    *,
    service: DurableFileService,
    settings: Settings,
    new_single_session: bool = False,
) -> dict[str, object]:
    verified = False
    upload_authorization: dict[str, object] | None = None
    if context.target_replica == "r2":
        adapter = _direct_r2_adapter(service)
        # No upload authorization has been issued by this fresh create call.
        # A concurrent resume may have uploaded the same immutable, checksum-bound
        # bytes; issuing the same PUT remains safe and completion is idempotent.
        receipt = None if new_single_session else adapter.head(key=context.object_key)
        verified = _receipt_matches(
            receipt,
            context.metadata,
            require_md5=context.transfer_kind == "single",
        )
        if not verified and context.transfer_kind == "single":
            upload_authorization = adapter.authorize_single_put(
                key=context.object_key,
                metadata=context.metadata,
                expires_seconds=settings.r2_presign_seconds,
            )
    return {
        "session_id": context.session_id,
        "version_id": context.version_id,
        "storage_object_id": context.storage_object_id,
        "logical_path": context.logical_path,
        "state": context.state,
        "target_replica": context.target_replica,
        "transfer_kind": context.transfer_kind,
        "r2_object_verified": verified,
        "parts": list(context.parts),
        **({"upload": upload_authorization} if upload_authorization else {}),
    }


def _confirm_upload_session(
    session_factory: sessionmaker[Session],
    *,
    session_id: str,
    first_replica: Literal["r2", "nas"],
    replica_locator: str | None = None,
) -> dict[str, object]:
    with session_factory() as session:
        upload = session.scalar(
            select(StorageUploadSessionRecord)
            .where(StorageUploadSessionRecord.id == session_id)
            .with_for_update()
        )
        if upload is None:
            raise UploadSessionError(404, "upload session was not found")
        if upload.state == "confirmed":
            session.commit()
            return _confirmed_result(session_factory, session_id)
        _assert_upload_open(upload)
        owner = FileOwner(
            object_type=upload.owner_type,
            object_id=upload.owner_id,
            role=upload.owner_role,
            link_key=upload.owner_link_key,
            link_kind=cast(Any, upload.owner_link_kind),
        )
        confirmation_owner = (
            owner
            if upload.upload_kind == "pi_image"
            else owner.model_copy(update={"link_kind": "snapshot"})
        )
        confirmed = confirm_version(
            session,
            upload.version_id,
            first_replica=first_replica,
            owner=confirmation_owner,
            first_replica_locator=replica_locator,
        )
        if upload.owner_type == "pi_line":
            pi_id, line_id = _pi_owner_identity(upload.owner_id)
            try:
                pi = session.scalar(select(BusinessPiRecord).where(
                    BusinessPiRecord.id == pi_id).with_for_update())
                previous_updated_at = pi.updated_at.isoformat() if pi is not None else None
                owner_update = attach_pi_line_images_in_session(
                    session,
                    pi_id=pi_id,
                    line_id=line_id,
                    storage_paths=[confirmed.object.storage_path],
                    now=datetime.now(UTC).replace(tzinfo=None),
                )
                # Freeze this mutation's revision in the same transaction. A replay
                # must not return a later writer's revision and bypass PI conflicts.
                session.add(StorageFileInspectionRecord(
                    id=str(uuid4()), version_id=upload.version_id,
                    inspection_kind="pi_owner_confirmation", status="confirmed",
                    details={"pi_id": pi_id, "line_id": line_id,
                             "previous_updated_at": previous_updated_at,
                             "updated_at": owner_update.updated_at},
                    inspected_at=datetime.now(UTC),
                ))
            except (LookupError, BusinessPiValidationError) as exc:
                raise UploadSessionError(409, str(exc)) from exc
        upload.target_replica = first_replica
        upload.state = "confirmed"
        upload.updated_at = datetime.now(UTC)
        session.commit()
    return _confirmed_result(session_factory, session_id)


def _confirmed_result(
    session_factory: sessionmaker[Session],
    session_id: str,
) -> dict[str, object]:
    with session_factory() as session:
        upload = session.get(StorageUploadSessionRecord, session_id)
        if upload is None or upload.state != "confirmed":
            raise UploadSessionError(409, "upload session is not confirmed")
        version = session.get(StorageFileVersionRecord, upload.version_id)
        if version is None:
            raise UploadSessionError(409, "upload version is missing")
        storage_object = session.get(StorageObjectRecord, version.storage_object_id)
        job = session.scalar(
            select(StorageSyncJobRecord).where(StorageSyncJobRecord.version_id == version.id)
        )
        link = session.scalar(
            select(StorageObjectLinkRecord)
            .where(StorageObjectLinkRecord.version_id == version.id)
            .order_by(StorageObjectLinkRecord.created_at, StorageObjectLinkRecord.id)
        )
        if storage_object is None or link is None:
            raise UploadSessionError(409, "upload object is missing")
        owner_receipt = session.scalar(select(StorageFileInspectionRecord).where(
            StorageFileInspectionRecord.version_id == version.id,
            StorageFileInspectionRecord.inspection_kind == "pi_owner_confirmation",
        )) if upload.owner_type == "pi_line" else None
        return {
            "session_id": upload.id,
            "version_id": version.id,
            "storage_object_id": storage_object.id,
            "link_id": link.id,
            "logical_path": storage_object.storage_path,
            "first_replica": upload.target_replica,
            "synchronization_state": job.state if job is not None else "complete",
            **({"owner_update": owner_receipt.details} if owner_receipt is not None else {}),
        }


def _upload_context_for_actor(
    session_factory: sessionmaker[Session],
    *,
    session_id: str,
    actor_account_id: str,
) -> UploadContext:
    with session_factory() as session:
        upload = _upload_for_actor(
            session,
            session_id=session_id,
            actor_account_id=actor_account_id,
        )
        return _context_from_upload(session, upload)


def _upload_for_actor(
    session: Session,
    *,
    session_id: str,
    actor_account_id: str,
    lock: bool = False,
) -> StorageUploadSessionRecord:
    statement = select(StorageUploadSessionRecord).where(
        StorageUploadSessionRecord.id == session_id
    )
    if lock:
        statement = statement.with_for_update()
    upload = session.scalar(statement)
    if upload is None:
        raise UploadSessionError(404, "upload session was not found")
    if upload.actor_account_id != actor_account_id:
        raise UploadSessionError(403, "upload session belongs to another actor")
    from ..accounts.attachment_access import check_upload_target
    check_upload_target(session, upload.upload_kind, upload.owner_type, upload.owner_id, upload.owner_role)
    return upload


def _context_from_upload(
    session: Session,
    upload: StorageUploadSessionRecord,
) -> UploadContext:
    version = session.get(StorageFileVersionRecord, upload.version_id)
    if version is None:
        raise UploadSessionError(409, "upload version is missing")
    storage_object = session.get(StorageObjectRecord, version.storage_object_id)
    if storage_object is None:
        raise UploadSessionError(409, "upload object is missing")
    parts = tuple(
        {
            "part_number": part.part_number,
            "byte_size": part.byte_size,
            "checksum_sha256": part.checksum or None,
            "etag": part.etag,
            "state": part.state,
        }
        for part in session.scalars(
            select(StorageUploadPartRecord)
            .where(StorageUploadPartRecord.upload_session_id == upload.id)
            .order_by(StorageUploadPartRecord.part_number)
        ).all()
    )
    return UploadContext(
        session_id=upload.id,
        version_id=version.id,
        storage_object_id=storage_object.id,
        actor_account_id=upload.actor_account_id,
        upload_kind=upload.upload_kind,
        owner=FileOwner(
            object_type=upload.owner_type,
            object_id=upload.owner_id,
            role=upload.owner_role,
            link_key=upload.owner_link_key,
            link_kind=cast(Any, upload.owner_link_kind),
        ),
        client_upload_id=upload.client_upload_id,
        target_replica=upload.target_replica,
        transfer_kind=upload.transfer_kind,
        provider_upload_id=upload.provider_upload_id,
        state=upload.state,
        expires_at=upload.expires_at,
        logical_path=storage_object.storage_path,
        object_key=version.object_key,
        metadata=FileMetadata(
            file_name=version.file_name,
            content_type=version.content_type,
            byte_size=version.byte_size,
            sha256=version.sha256,
            content_md5=version.content_md5,
        ),
        parts=parts,
    )


def _initial_replica(
    *,
    service: DurableFileService,
    runtime: FileStorageRuntime,
    settings: Settings,
) -> Literal["r2", "nas"]:
    status = runtime.capabilities()
    if (
        service.mode == "dual"
        and settings.direct_r2_upload_enabled
        and service.adapters["r2"] is not None
        and status.r2.state != "unavailable"
    ):
        return "r2"
    if service.adapters["nas"] is not None and status.nas.state != "unavailable":
        return "nas"
    raise UploadSessionError(503, "no durable file replica is available")


def _upload_policy(upload_kind: UploadKind, *, settings: Settings) -> UploadPolicy:
    image_policy = UploadPolicy(
        prefix="generated/product-attachment-assets",
        max_bytes=25 * 1024 * 1024,
        content_types=IMAGE_TYPES,
    )
    policies: dict[str, UploadPolicy] = {
        "pi_image": image_policy,
        "shipment_image": image_policy,
        "product_image": image_policy,
        "contract_attachment_image": image_policy,
        "contract_graphic": UploadPolicy(
            prefix="generated/contract-graphic-assets",
            max_bytes=50 * 1024 * 1024,
            content_types=IMAGE_TYPES | {"application/pdf"},
        ),
        "factory_attachment": UploadPolicy(
            prefix="generated/factory-attachments",
            max_bytes=20 * 1024 * 1024,
            content_types=IMAGE_TYPES
            | {
                "application/pdf",
                "application/octet-stream",
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            },
        ),
        "inbound_source": UploadPolicy(
            prefix="uploads/inbound-orders",
            max_bytes=settings.inbound_order_max_upload_bytes,
            content_types=frozenset(
                {
                    "text/csv",
                    "application/vnd.ms-excel",
                    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    "application/octet-stream",
                }
            ),
        ),
        "packing_detail": UploadPolicy(
            prefix="uploads/packing-details",
            max_bytes=settings.inbound_order_max_output_bytes,
            content_types=frozenset(
                {
                    "application/pdf",
                    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    "application/octet-stream",
                }
            ),
        ),
        "signed_contract": UploadPolicy(
            prefix="uploads/signed-contracts",
            max_bytes=50 * 1024 * 1024,
            content_types=frozenset({"application/pdf", "application/octet-stream"}),
        ),
    }
    return policies[upload_kind]


def _logical_upload_path(
    policy: UploadPolicy,
    *,
    owner: FileOwner,
    session_id: str,
    file_name: str,
) -> str:
    owner_key = hashlib.sha256(
        f"{owner.object_type}:{owner.object_id}:{owner.role}:{owner.link_key}".encode("utf-8")
    ).hexdigest()[:20]
    return f"{policy.prefix}/{owner_key}/{session_id}/{file_name}"


def _upload_operation_scope(actor_account_id: str, owner: FileOwner) -> str:
    digest = hashlib.sha256(
        f"{actor_account_id}:{owner.object_type}:{owner.object_id}:{owner.role}:{owner.link_key}".encode(
            "utf-8"
        )
    ).hexdigest()
    return f"browser-upload:{digest}"


def _safe_file_name(value: str) -> str:
    normalized = value.strip()
    path = PurePosixPath(normalized)
    if (
        not normalized
        or "\\" in normalized
        or path.name != normalized
        or path.name in {".", ".."}
    ):
        raise UploadSessionError(400, "file_name must be a plain file name")
    return normalized


def _deleted_file_payload(item) -> dict[str, object]:
    owner_names = {
        "business_pi": "PI",
        "contract_attachment": "合同附页",
        "contract_attachment_batch": "合同附页批次",
        "factory_attachment": "厂商附件",
        "invoice_batch": "发票批次",
        "invoice_set": "发票集合",
        "product": "产品",
        "product_photo": "产品图片",
    }
    owner_name = owner_names.get(item.owner_type, item.owner_type)
    return {
        "storage_object_id": item.storage_object_id,
        "link_id": item.link_id,
        "version_id": item.version_id,
        "file_name": item.file_name,
        "owner_label": f"{owner_name} {item.owner_id}",
        "deleted_at": item.deleted_at.isoformat(),
        "recovery_until": item.recovery_until.isoformat(),
        "nas_available": item.nas_available,
        "r2_available": item.r2_available,
    }


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _assert_same_create_request(context: UploadContext, payload: UploadSessionCreate) -> None:
    if (
        context.upload_kind != payload.upload_kind
        or context.owner != payload.owner
        or context.metadata.file_name != _safe_file_name(payload.file_name)
        or context.metadata.content_type != payload.content_type
        or context.metadata.byte_size != payload.byte_size
        or context.metadata.sha256 != payload.sha256
        or context.metadata.content_md5 != payload.content_md5
    ):
        raise UploadSessionError(409, "client upload id already belongs to another file")


def _assert_upload_open(upload: StorageUploadSessionRecord) -> None:
    _assert_context_state(upload.state, upload.expires_at)


def _assert_context_open(context: UploadContext) -> None:
    _assert_context_state(context.state, context.expires_at)


def _assert_context_state(state: str, expires_at: datetime) -> None:
    if state == "cancelled":
        raise UploadSessionError(409, "upload session was cancelled")
    if _as_utc(expires_at) <= datetime.now(UTC):
        raise UploadSessionError(410, "upload session expired")


def _direct_r2_adapter(service: DurableFileService) -> Any:
    adapter = service.adapters["r2"]
    required = (
        "authorize_single_put",
        "create_multipart_upload",
        "authorize_multipart_part",
        "complete_multipart_upload",
        "abort_multipart_upload",
    )
    if adapter is None or any(not hasattr(adapter, name) for name in required):
        raise UploadSessionError(503, "direct R2 upload is not configured")
    return adapter


def _receipt_matches(
    receipt: ReplicaReceipt | None,
    metadata: FileMetadata,
    *,
    require_md5: bool,
) -> bool:
    if (
        receipt is None
        or receipt.byte_size != metadata.byte_size
        or receipt.sha256 != metadata.sha256
    ):
        return False
    if require_md5 and metadata.content_md5 and receipt.etag:
        return receipt.etag.lower() == metadata.content_md5.lower()
    return True


def _validated_completed_parts(
    context: UploadContext,
    completed: list[UploadCompletedPart],
) -> list[dict[str, object]]:
    expected = {int(part["part_number"]): part for part in context.parts}
    received = {part.part_number: part for part in completed}
    if set(received) != set(expected):
        raise UploadSessionError(409, "multipart completion must include every exact part")
    result: list[dict[str, object]] = []
    for part_number in sorted(expected):
        part = received[part_number]
        expected_part = expected[part_number]
        if (
            part.byte_size != expected_part["byte_size"]
            or not expected_part["checksum_sha256"]
            or part.checksum_sha256 != expected_part["checksum_sha256"]
        ):
            raise UploadSessionError(409, "multipart part does not match its authorization")
        result.append(part.model_dump(mode="python"))
    return result


def _record_completed_parts(
    session_factory: sessionmaker[Session],
    session_id: str,
    completed: list[UploadCompletedPart],
) -> None:
    by_number = {part.part_number: part for part in completed}
    with session_factory() as session:
        for record in session.scalars(
            select(StorageUploadPartRecord).where(
                StorageUploadPartRecord.upload_session_id == session_id
            )
        ).all():
            part = by_number[record.part_number]
            record.etag = part.etag
            record.state = "uploaded"
            record.updated_at = datetime.now(UTC)
        session.commit()


def _switch_session_to_nas(
    session_factory: sessionmaker[Session],
    session_id: str,
) -> UploadContext:
    with session_factory() as session:
        upload = session.get(StorageUploadSessionRecord, session_id)
        if upload is None:
            raise UploadSessionError(404, "upload session was not found")
        upload.target_replica = "nas"
        upload.transfer_kind = "nas_proxy"
        upload.provider_upload_id = None
        upload.updated_at = datetime.now(UTC)
        session.commit()
        return _context_from_upload(session, upload)


def _pi_owner_identity(owner_id: str) -> tuple[str, str]:
    pi_id, separator, line_id = owner_id.rpartition(":")
    if not separator or not pi_id or not line_id:
        raise UploadSessionError(400, "PI line upload owner is invalid")
    return pi_id, line_id


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)
