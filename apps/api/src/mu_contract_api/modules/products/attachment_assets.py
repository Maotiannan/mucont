from __future__ import annotations

import hashlib
import logging
import os
import re
import time
import uuid
from io import BytesIO
from pathlib import Path
from typing import BinaryIO
from urllib.parse import urlencode

from fastapi import UploadFile
from PIL import Image, UnidentifiedImageError
from pydantic import BaseModel

from mu_contract_api.modules.platform.storage import LocalStorageService, normalize_storage_path
from mu_contract_api.modules.platform.storage_runtime import StorageUnavailableError

logger = logging.getLogger(__name__)

ATTACHMENT_ASSET_MAX_BYTES = 10 * 1024 * 1024
ATTACHMENT_ASSET_READ_CHUNK_BYTES = 1024 * 1024
ATTACHMENT_ASSET_ROOT = "generated/product-attachment-assets"

_ALLOWED_CONTENT_TYPES = {
    "image/jpeg": ("JPEG", ".jpg"),
    "image/png": ("PNG", ".png"),
    "image/webp": ("WEBP", ".webp"),
}
_CONTENT_TYPE_BY_FORMAT = {
    image_format: content_type
    for content_type, (image_format, _suffix) in _ALLOWED_CONTENT_TYPES.items()
}


class AttachmentAssetError(ValueError):
    pass


class AttachmentAssetResult(BaseModel):
    storage_path: str
    file_name: str
    file_size: int
    file_hash: str
    asset_url: str
    thumbnail_url: str


def store_attachment_asset(
    upload_file: UploadFile,
    product_id: str,
    kind: str,
    storage: LocalStorageService,
    *,
    request_id: str | None = None,
) -> AttachmentAssetResult:
    return _store_attachment_asset_stream(
        stream=upload_file.file,
        file_name=upload_file.filename or "image",
        content_type=upload_file.content_type or "",
        product_id=product_id,
        kind=kind,
        storage=storage,
        request_id=request_id,
    )


def store_attachment_asset_bytes(
    content: bytes,
    *,
    file_name: str,
    content_type: str,
    product_id: str,
    kind: str,
    storage: LocalStorageService,
    request_id: str | None = None,
) -> AttachmentAssetResult:
    return _store_attachment_asset_stream(
        stream=BytesIO(content),
        file_name=file_name,
        content_type=content_type,
        product_id=product_id,
        kind=kind,
        storage=storage,
        request_id=request_id,
    )


def _store_attachment_asset_stream(
    *,
    stream: BinaryIO,
    file_name: str,
    content_type: str,
    product_id: str,
    kind: str,
    storage: LocalStorageService,
    request_id: str | None,
) -> AttachmentAssetResult:
    started = time.perf_counter()
    if storage.runtime is not None:
        storage.runtime.assert_access("file_write")
    request_id = request_id or uuid.uuid4().hex
    declared_content_type = content_type.strip().lower()
    if declared_content_type not in _ALLOWED_CONTENT_TYPES:
        raise AttachmentAssetError("只支持 PNG、JPG、WEBP 图片")
    safe_product_id = _safe_asset_segment(product_id or "product", field_name="product_id")
    safe_kind = _safe_asset_segment(kind or "attachment", field_name="kind")
    incoming_root = storage.root / ".incoming"
    temporary_path = incoming_root / f"attachment-{request_id}-{uuid.uuid4().hex}.part"
    file_size = 0
    content_hasher = hashlib.sha256()
    read_seconds = 0.0
    verify_seconds = 0.0
    store_seconds = 0.0

    try:
        incoming_root.mkdir(parents=True, exist_ok=True)
        stage_started = time.perf_counter()
        stream.seek(0)
        with temporary_path.open("xb") as target:
            while True:
                chunk = stream.read(ATTACHMENT_ASSET_READ_CHUNK_BYTES)
                if not chunk:
                    break
                file_size += len(chunk)
                if file_size > ATTACHMENT_ASSET_MAX_BYTES:
                    raise AttachmentAssetError("图片不能超过 10MB")
                content_hasher.update(chunk)
                target.write(chunk)
            target.flush()
            os.fsync(target.fileno())
        read_seconds = time.perf_counter() - stage_started
        if file_size <= 0:
            raise AttachmentAssetError("图片文件不能为空")

        stage_started = time.perf_counter()
        actual_content_type = _verified_image_content_type(temporary_path)
        verify_seconds = time.perf_counter() - stage_started
        if actual_content_type != declared_content_type:
            raise AttachmentAssetError("图片实际格式与文件类型不一致")

        content_hash = content_hasher.hexdigest()
        safe_file_name = _safe_asset_file_name(
            file_name,
            suffix=_ALLOWED_CONTENT_TYPES[actual_content_type][1],
        )
        safe_path = Path(safe_file_name)
        final_file_name = f"{safe_path.stem}-{content_hash[:12]}{safe_path.suffix}"
        storage_path = normalize_storage_path(
            f"{ATTACHMENT_ASSET_ROOT}/{safe_product_id}/{safe_kind}/{final_file_name}"
        )
        final_path = storage._full_path(storage_path)

        stage_started = time.perf_counter()
        final_path.parent.mkdir(parents=True, exist_ok=True)
        if final_path.exists() and _file_sha256(final_path) == content_hash:
            temporary_path.unlink(missing_ok=True)
        else:
            os.replace(temporary_path, final_path)
        store_seconds = time.perf_counter() - stage_started
        query = urlencode({"storage_path": storage_path})
        thumbnail_query = urlencode(
            {"storage_path": storage_path, "width": 640, "height": 640}
        )
        result = AttachmentAssetResult(
            storage_path=storage_path,
            file_name=final_file_name,
            file_size=file_size,
            file_hash=content_hash,
            asset_url=f"/products/attachment-assets/file?{query}",
            thumbnail_url=f"/products/attachment-assets/thumbnail?{thumbnail_query}",
        )
        logger.info(
            "Product attachment asset uploaded",
            extra={
                "attachment_asset_upload": {
                    "request_id": request_id,
                    "bytes": file_size,
                    "read_seconds": read_seconds,
                    "verify_seconds": verify_seconds,
                    "store_seconds": store_seconds,
                    "total_seconds": time.perf_counter() - started,
                }
            },
        )
        return result
    except OSError as exc:
        if storage.runtime is not None:
            storage.runtime.mark_io_failure(exc)
        raise StorageUnavailableError.public() from exc
    finally:
        temporary_path.unlink(missing_ok=True)


def _verified_image_content_type(path: Path) -> str:
    try:
        with Image.open(path) as image:
            image_format = str(image.format or "").upper()
            image.verify()
    except (OSError, UnidentifiedImageError) as exc:
        raise AttachmentAssetError("图片文件已损坏或格式不受支持") from exc
    content_type = _CONTENT_TYPE_BY_FORMAT.get(image_format)
    if content_type is None:
        raise AttachmentAssetError("只支持 PNG、JPG、WEBP 图片")
    return content_type


def _safe_asset_segment(value: str, *, field_name: str) -> str:
    stripped = value.strip()
    if "/" in stripped or "\\" in stripped or stripped in {".", ".."}:
        raise AttachmentAssetError(f"{field_name} 不能包含路径字符")
    safe_value = re.sub(r"[^a-zA-Z0-9_.-]+", "-", stripped).strip("-")[:80]
    return safe_value or "asset"


def _safe_asset_file_name(file_name: str, *, suffix: str) -> str:
    raw_name = file_name.strip().replace("\\", "/").rsplit("/", 1)[-1]
    raw_stem = Path(raw_name).stem or "image"
    safe_stem = _safe_asset_segment(raw_stem, field_name="file_name")
    return f"{safe_stem}{suffix}"


def _file_sha256(path: Path) -> str:
    hasher = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(ATTACHMENT_ASSET_READ_CHUNK_BYTES), b""):
            hasher.update(chunk)
    return hasher.hexdigest()
