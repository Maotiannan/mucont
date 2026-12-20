from __future__ import annotations

from typing import Iterator, Literal

from fastapi import HTTPException, Request, Response
from fastapi.responses import RedirectResponse, StreamingResponse
from sqlalchemy.orm import Session, sessionmaker

from mu_contract_api.modules.file_storage.schemas import (
    ReplicaIntegrityError,
    ReplicaUnavailableError,
    build_content_disposition,
)
from mu_contract_api.modules.file_storage.repository import get_active_version_by_storage_path
from mu_contract_api.modules.file_storage.service import (
    DurableFileService,
    FileVersionAccessDenied,
    InvalidByteRange,
    VersionServePlan,
)
from mu_contract_api.modules.platform.models import StorageObjectRecord


def serve_version_response(
    *,
    request: Request,
    session_factory: sessionmaker[Session],
    service: DurableFileService,
    storage_object_id: str,
    version_id: str,
    disposition: Literal["inline", "attachment"],
    expires_seconds: int,
    download_name: str | None = None,
) -> Response:
    try:
        with session_factory() as session:
            if staff := session.info.get("staff"):
                from ..accounts.files import check_file
                check_file(session,staff,storage_object_id,version_id)
            from mu_contract_api.modules.invoice_sync.prepayment_publication import require_download_acknowledgement
            require_download_acknowledgement(session, version_id)
            plan = service.serve_version(
                session,
                version_id,
                storage_object_id=storage_object_id,
                disposition=disposition,
                range_header=request.headers.get("range"),
                expires_seconds=expires_seconds,
                download_name=download_name,
            )
    except FileVersionAccessDenied as exc:
        raise HTTPException(status_code=403, detail="文件版本与业务记录不匹配") from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail="文件版本不存在") from exc
    except InvalidByteRange as exc:
        return Response(
            status_code=416,
            headers={"Content-Range": f"bytes */{exc.byte_size}", "Accept-Ranges": "bytes"},
        )
    except (ReplicaUnavailableError, ReplicaIntegrityError, OSError) as exc:
        raise HTTPException(status_code=503, detail="文件副本暂时不可用，请稍后重试") from exc

    headers = _version_response_headers(plan)
    if _etag_matches(request.headers.get("if-none-match"), plan.etag):
        return Response(status_code=304, headers=headers)
    if plan.redirect_url is not None:
        # Replica availability and the signed URL expire independently of the
        # immutable file bytes. Never cache the choice to use a remote replica.
        return RedirectResponse(plan.redirect_url, status_code=307, headers={
            **headers, "Cache-Control": "private, no-store",
        })
    if plan.stream is None:
        raise HTTPException(status_code=503, detail="文件副本暂时不可用，请稍后重试")
    return StreamingResponse(
        _stream_version(plan),
        status_code=206 if plan.byte_range is not None else 200,
        media_type=plan.content_type,
        headers={**headers, "Content-Length": str(plan.response_size)},
    )


def serve_active_object_response(
    *,
    request: Request,
    session_factory: sessionmaker[Session],
    service: DurableFileService,
    storage_object_id: str,
    disposition: Literal["inline", "attachment"],
    expires_seconds: int,
) -> Response:
    with session_factory() as session:
        storage_object = session.get(StorageObjectRecord, storage_object_id)
        version_id = storage_object.active_version_id if storage_object is not None else None
    if not version_id:
        raise HTTPException(status_code=404, detail="文件版本不存在")
    return serve_version_response(
        request=request,
        session_factory=session_factory,
        service=service,
        storage_object_id=storage_object_id,
        version_id=version_id,
        disposition=disposition,
        expires_seconds=expires_seconds,
    )


def serve_storage_path_response(
    *,
    request: Request,
    session_factory: sessionmaker[Session],
    service: DurableFileService,
    storage_path: str,
    disposition: Literal["inline", "attachment"],
    expires_seconds: int,
) -> Response:
    with session_factory() as session:
        resolved = get_active_version_by_storage_path(session, storage_path)
    if resolved is None:
        raise HTTPException(status_code=404, detail="文件版本不存在")
    return serve_version_response(
        request=request,
        session_factory=session_factory,
        service=service,
        storage_object_id=resolved.object.id,
        version_id=resolved.version.id,
        disposition=disposition,
        expires_seconds=expires_seconds,
    )


def _version_response_headers(plan: VersionServePlan) -> dict[str, str]:
    headers = {
        "Accept-Ranges": "bytes",
        "ETag": plan.etag,
        # version_id 指向不可变文件版本；允许浏览器复用已验证的版本，
        # 避免每次点击都重新执行副本探测和完整传输。private 保证不会进入共享缓存。
        "Cache-Control": "private, max-age=3600, immutable",
        "Content-Disposition": build_content_disposition(plan.disposition, plan.file_name),
    }
    if plan.byte_range is not None:
        headers["Content-Range"] = (
            f"bytes {plan.byte_range.start}-{plan.byte_range.end}/{plan.byte_size}"
        )
    return headers


def _stream_version(plan: VersionServePlan) -> Iterator[bytes]:
    if plan.stream is None:
        return
    with plan.stream as handle:
        while chunk := handle.read(1024 * 1024):
            yield chunk


def _etag_matches(header: str | None, etag: str) -> bool:
    if not header:
        return False
    return any(
        candidate.strip().removeprefix("W/") in {"*", etag}
        for candidate in header.split(",")
    )
