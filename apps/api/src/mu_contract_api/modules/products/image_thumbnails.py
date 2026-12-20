from __future__ import annotations

import hashlib
import os
import uuid
from contextlib import nullcontext
from io import BytesIO
from pathlib import Path
from typing import Callable

from PIL import Image, ImageOps

from mu_contract_api.modules.platform.storage import LocalStorageService, normalize_storage_path
from mu_contract_api.modules.platform.storage_runtime import StorageUnavailableError
from mu_contract_api.modules.products.attachment_assets import ATTACHMENT_ASSET_ROOT

ATTACHMENT_THUMBNAIL_ROOT = "generated/product-attachment-thumbnails"
ATTACHMENT_THUMBNAIL_PIPELINE_VERSION = "attachment-thumb-v1"
ATTACHMENT_THUMBNAIL_SIZES = (160, 320, 640, 960)
PRODUCT_PHOTO_THUMBNAIL_ROOT = "generated/product-photo-thumbnails"
PRODUCT_PHOTO_THUMBNAIL_PIPELINE_VERSION = "product-photo-thumb-v1"


class AttachmentAssetThumbnailError(ValueError):
    pass


def attachment_asset_thumbnail_path(
    *,
    storage: LocalStorageService,
    storage_path: str,
    width: int,
    height: int,
) -> Path:
    relative_path, _content = _attachment_asset_thumbnail(
        storage=storage,
        storage_path=storage_path,
        width=width,
        height=height,
    )
    thumbnail_path = storage._full_path(relative_path)
    if not thumbnail_path.is_file():
        raise StorageUnavailableError.public(
            reason_code=storage.runtime.status().reason_code if storage.runtime is not None else "storage_io_failed"
        )
    return thumbnail_path


def attachment_asset_thumbnail_bytes(
    *,
    storage: LocalStorageService,
    storage_path: str,
    width: int,
    height: int,
    source_content: bytes | None = None,
    source_sha256: str | None = None,
    source_loader: Callable[[], bytes] | None = None,
) -> bytes:
    _relative_path, content = _attachment_asset_thumbnail(
        storage=storage,
        storage_path=storage_path,
        width=width,
        height=height,
        source_content=source_content,
        source_sha256=source_sha256,
        source_loader=source_loader,
    )
    return content


def _attachment_asset_thumbnail(
    *,
    storage: LocalStorageService,
    storage_path: str,
    width: int,
    height: int,
    source_content: bytes | None = None,
    source_sha256: str | None = None,
    source_loader: Callable[[], bytes] | None = None,
) -> tuple[str, bytes]:
    try:
        normalized_path = normalize_storage_path(storage_path.strip())
    except ValueError as exc:
        raise AttachmentAssetThumbnailError("storage_path 不是有效的上传图片路径") from exc
    if not normalized_path.startswith(f"{ATTACHMENT_ASSET_ROOT}/"):
        raise AttachmentAssetThumbnailError("storage_path 不是上传图片资产")
    if source_sha256 is None:
        try:
            if source_content is None:
                source_content = source_loader() if source_loader else storage.read_file(normalized_path)
        except FileNotFoundError:
            raise FileNotFoundError("上传图片资产不存在")
        source_sha256 = hashlib.sha256(source_content).hexdigest()
    target_size = _thumbnail_size(width=width, height=height)
    cache_identity = ":".join(
        (
            ATTACHMENT_THUMBNAIL_PIPELINE_VERSION,
            normalized_path,
            source_sha256,
            str(target_size),
        )
    )
    digest = hashlib.sha256(cache_identity.encode("utf-8")).hexdigest()
    thumbnail_storage_path = f"{ATTACHMENT_THUMBNAIL_ROOT}/{digest[:2]}/{digest}-{target_size}.webp"
    try:
        return thumbnail_storage_path, storage.read_file(thumbnail_storage_path)
    except (FileNotFoundError, StorageUnavailableError):
        if source_content is None:
            source_content = source_loader() if source_loader else storage.read_file(normalized_path)
        content = _render_attachment_thumbnail(source_content, target_size=target_size)

    runtime = storage.runtime
    if runtime is None or runtime.status().writes_available or runtime.in_write_scope():
        try:
            storage.write_file(
                thumbnail_storage_path,
                content,
                file_name=Path(thumbnail_storage_path).name,
            )
        except StorageUnavailableError:
            if runtime is None or not runtime.status().files_available:
                raise
    return thumbnail_storage_path, content


def _render_attachment_thumbnail(source_content: bytes, *, target_size: int) -> bytes:
    output = BytesIO()
    try:
        with Image.open(BytesIO(source_content)) as source:
            image = ImageOps.exif_transpose(source)
            if "A" in image.getbands():
                image = image.convert("RGBA")
            else:
                image = image.convert("RGB")
            image.thumbnail(
                (target_size, target_size),
                resample=Image.Resampling.LANCZOS,
            )
            image.save(output, format="WEBP", quality=78, method=4)
    except OSError as exc:
        raise AttachmentAssetThumbnailError("生成上传图片缩略图失败") from exc
    return output.getvalue()


def product_photo_thumbnail_path(
    *,
    storage: LocalStorageService,
    storage_path: str,
    source_path: Path,
    width: int,
    height: int,
) -> Path | None:
    if storage.runtime is not None:
        storage.runtime.assert_access("file_read")
    try:
        source_stat = source_path.stat()
    except OSError:
        return None
    digest = hashlib.sha256(
        f"{storage_path}:{source_path}:{source_stat.st_mtime_ns}:{source_stat.st_size}".encode(
            "utf-8"
        )
    ).hexdigest()[:24]
    thumbnail_path = storage._full_path(
        f"{PRODUCT_PHOTO_THUMBNAIL_ROOT}/{digest[:2]}/{digest}-{width}x{height}.webp"
    )
    if thumbnail_path.exists():
        return thumbnail_path
    if (
        storage.runtime is not None
        and not storage.runtime.status().writes_available
        and not storage.runtime.in_write_scope()
    ):
        return None

    temporary_path = thumbnail_path.with_name(
        f".{thumbnail_path.name}.{uuid.uuid4().hex}.tmp"
    )
    write_scope = storage.runtime.track_write() if storage.runtime is not None else nullcontext()
    try:
        with write_scope:
            thumbnail_path.parent.mkdir(parents=True, exist_ok=True)
            with Image.open(source_path) as source:
                image = source.convert("RGB")
                image.thumbnail((width, height), resample=Image.Resampling.LANCZOS)
                image.save(temporary_path, format="WEBP", quality=78, method=4)
            os.replace(temporary_path, thumbnail_path)
        return thumbnail_path
    except StorageUnavailableError:
        return None
    except OSError as exc:
        if storage.runtime is not None:
            storage.runtime.mark_io_failure(exc)
        return None
    finally:
        temporary_path.unlink(missing_ok=True)


def product_photo_thumbnail_bytes(
    *,
    storage: LocalStorageService,
    storage_path: str,
    width: int,
    height: int,
    source_content: bytes | None = None,
    source_sha256: str | None = None,
    source_loader: Callable[[], bytes] | None = None,
) -> bytes:
    if source_sha256 is None:
        if source_content is None:
            if source_loader is None:
                raise ValueError("product thumbnail requires an original source")
            source_content = source_loader()
        source_sha256 = hashlib.sha256(source_content).hexdigest()
    digest = hashlib.sha256(
        ":".join(
            (
                PRODUCT_PHOTO_THUMBNAIL_PIPELINE_VERSION,
                storage_path,
                source_sha256,
                str(width),
                str(height),
            )
        ).encode("utf-8")
    ).hexdigest()
    cache_path = f"{PRODUCT_PHOTO_THUMBNAIL_ROOT}/{digest[:2]}/{digest}-{width}x{height}.webp"
    try:
        return storage.read_file(cache_path)
    except (FileNotFoundError, StorageUnavailableError):
        if source_content is None:
            if source_loader is None:
                raise ValueError("product thumbnail requires an original source")
            source_content = source_loader()
        content = _render_product_photo_thumbnail(
            source_content,
            width=width,
            height=height,
        )

    runtime = storage.runtime
    if runtime is None or runtime.status().writes_available or runtime.in_write_scope():
        try:
            storage.write_file(cache_path, content, file_name=Path(cache_path).name)
        except StorageUnavailableError:
            pass
    return content


def _render_product_photo_thumbnail(
    source_content: bytes,
    *,
    width: int,
    height: int,
) -> bytes:
    output = BytesIO()
    try:
        with Image.open(BytesIO(source_content)) as source:
            image = ImageOps.exif_transpose(source).convert("RGB")
            image.thumbnail((width, height), resample=Image.Resampling.LANCZOS)
            image.save(output, format="WEBP", quality=78, method=4)
    except OSError as exc:
        raise AttachmentAssetThumbnailError("生成产品图片缩略图失败") from exc
    return output.getvalue()


def _thumbnail_size(*, width: int, height: int) -> int:
    requested = max(1, width, height)
    return next(
        (size for size in ATTACHMENT_THUMBNAIL_SIZES if size >= requested),
        ATTACHMENT_THUMBNAIL_SIZES[-1],
    )
