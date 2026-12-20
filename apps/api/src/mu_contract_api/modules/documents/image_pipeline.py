from __future__ import annotations

import hashlib
import json
import math
import os
import time
import uuid
from dataclasses import asdict, dataclass
from functools import lru_cache
from io import BytesIO
from pathlib import Path
from typing import Literal

from PIL import Image, ImageChops, ImageDraw, ImageFont, ImageOps, UnidentifiedImageError

from mu_contract_api.modules.platform.storage import LocalStorageService
from mu_contract_api.modules.platform.storage_runtime import StorageUnavailableError

DocumentImageModule = Literal["pi", "contract_attachment"]

DOCUMENT_IMAGE_CACHE_ROOT = "generated/document-image-cache"
DOCUMENT_IMAGE_PIPELINE_VERSION = "document-image-v1"
DOCUMENT_IMAGE_QUALITY_SAMPLE_VERSION = "document-image-quality-sample-v2"
DOCUMENT_IMAGE_QUALITY_SAMPLE_WIDTH = 3200
DOCUMENT_IMAGE_QUALITY_SAMPLE_HEIGHT = 2000
DOCUMENT_IMAGE_QUALITY_SAMPLE_MAX_WIDTH_INCHES = 8
DOCUMENT_IMAGE_QUALITY_SAMPLE_MAX_HEIGHT_INCHES = 5
_PROFILE_ANCHORS = (
    (0, 96, 45),
    (20, 150, 60),
    (80, 300, 88),
    (100, 360, 95),
)
_SUPPORTED_MODULES = {"pi", "contract_attachment"}


class DocumentImageProcessingError(RuntimeError):
    pass


@dataclass(frozen=True)
class DocumentImageProfile:
    module: DocumentImageModule
    percentage: int
    target_dpi: int
    jpeg_quality: int
    pipeline_version: str = DOCUMENT_IMAGE_PIPELINE_VERSION

    def to_snapshot(self) -> dict[str, str | int]:
        return asdict(self)


@dataclass(frozen=True)
class PreparedDocumentImage:
    path: Path | None
    content: bytes
    source_path: Path
    width_px: int
    height_px: int
    layout_width_px: int
    layout_height_px: int
    output_format: Literal["JPEG", "PNG"]
    cache_hit: bool
    profile: DocumentImageProfile


def document_image_quality_config() -> dict[str, object]:
    return {
        "pipeline_version": DOCUMENT_IMAGE_PIPELINE_VERSION,
        "sample_version": DOCUMENT_IMAGE_QUALITY_SAMPLE_VERSION,
        "profile_anchors": [
            {
                "percentage": percentage,
                "target_dpi": target_dpi,
                "jpeg_quality": jpeg_quality,
            }
            for percentage, target_dpi, jpeg_quality in _PROFILE_ANCHORS
        ],
        "sample": {
            "width": DOCUMENT_IMAGE_QUALITY_SAMPLE_WIDTH,
            "height": DOCUMENT_IMAGE_QUALITY_SAMPLE_HEIGHT,
            "mime_type": "image/jpeg",
            "max_width_inches": DOCUMENT_IMAGE_QUALITY_SAMPLE_MAX_WIDTH_INCHES,
            "max_height_inches": DOCUMENT_IMAGE_QUALITY_SAMPLE_MAX_HEIGHT_INCHES,
        },
    }


def resolve_document_image_profile(
    module: DocumentImageModule,
    percentage: int,
) -> DocumentImageProfile:
    if module not in _SUPPORTED_MODULES:
        raise ValueError(f"document image module 不支持：{module}")
    if isinstance(percentage, bool) or not isinstance(percentage, int):
        raise ValueError("文档图片清晰度必须是整数")
    if percentage < 0 or percentage > 100:
        raise ValueError("文档图片清晰度必须在 0 到 100 之间")
    target_dpi = _interpolate_anchor_value(percentage, value_index=1)
    jpeg_quality = _interpolate_anchor_value(percentage, value_index=2)
    return DocumentImageProfile(
        module=module,
        percentage=percentage,
        target_dpi=target_dpi,
        jpeg_quality=jpeg_quality,
    )


class DocumentImageProcessor:
    def __init__(
        self,
        *,
        storage_root: Path | str | None = None,
        storage: LocalStorageService | None = None,
    ) -> None:
        if storage is None and storage_root is None:
            raise ValueError("storage_root or storage is required")
        self.storage = storage
        self.storage_root = (
            storage.root if storage is not None else Path(storage_root or ".").resolve()
        )
        self.cache_root = self.storage_root / DOCUMENT_IMAGE_CACHE_ROOT
        self.cache_hits = 0
        self.cache_misses = 0
        self.image_prepare_seconds = 0.0

    def prepare(
        self,
        source_path: Path | str,
        profile: DocumentImageProfile,
        max_width_inches: float,
        max_height_inches: float,
        trim_white: bool,
        flatten_white: bool,
    ) -> PreparedDocumentImage:
        started = time.perf_counter()
        source = Path(source_path).resolve()
        stage = "校验"
        try:
            _validate_profile(profile)
            max_width = _positive_dimension(max_width_inches, field_name="max_width_inches")
            max_height = _positive_dimension(max_height_inches, field_name="max_height_inches")
            if not source.is_file():
                raise FileNotFoundError("原图不存在")

            stage = "读取"
            source_content = source.read_bytes()
            source_hash = hashlib.sha256(source_content).hexdigest()
            with Image.open(BytesIO(source_content)) as opened:
                source_format = (opened.format or "").upper()
                output_format, extension = _output_format(source_format)
                cache_path = self._cache_path(
                    source_hash=source_hash,
                    output_format=output_format,
                    extension=extension,
                    profile=profile,
                    max_width_inches=max_width,
                    max_height_inches=max_height,
                    trim_white=trim_white,
                    flatten_white=flatten_white,
                )
                cached_size = _read_cached_size(cache_path)
                cached_layout_size = (
                    _read_cached_layout_size(cache_path)
                    if cached_size is not None
                    else None
                )
                if cached_size is not None and cached_layout_size is not None:
                    cached_content = _read_cache_content(cache_path)
                    if cached_content is not None:
                        self.cache_hits += 1
                        return PreparedDocumentImage(
                            path=cache_path,
                            content=cached_content,
                            source_path=source,
                            width_px=cached_size[0],
                            height_px=cached_size[1],
                            layout_width_px=cached_layout_size[0],
                            layout_height_px=cached_layout_size[1],
                            output_format=output_format,
                            cache_hit=True,
                            profile=profile,
                        )

                stage = "处理"
                image = ImageOps.exif_transpose(opened)
                image.load()
                if trim_white:
                    image = _trim_white_border(image)
                layout_size = image.size
                if cached_size is not None:
                    cached_content = _read_cache_content(cache_path)
                    if cached_content is not None:
                        if self._cache_writes_available():
                            try:
                                _atomic_write_cached_layout_size(cache_path, layout_size)
                            except OSError as exc:
                                self._record_cache_failure(exc)
                        self.cache_hits += 1
                        return PreparedDocumentImage(
                            path=cache_path,
                            content=cached_content,
                            source_path=source,
                            width_px=cached_size[0],
                            height_px=cached_size[1],
                            layout_width_px=layout_size[0],
                            layout_height_px=layout_size[1],
                            output_format=output_format,
                            cache_hit=True,
                            profile=profile,
                        )

                self.cache_misses += 1
                image = _prepare_mode(
                    image,
                    output_format=output_format,
                    flatten_white=flatten_white,
                )
                max_width_px = max(1, _round_half_up(max_width * profile.target_dpi))
                max_height_px = max(1, _round_half_up(max_height * profile.target_dpi))
                image = _downscale_only(
                    image,
                    max_width_px=max_width_px,
                    max_height_px=max_height_px,
                )

                content = _encode_image(
                    image,
                    output_format=output_format,
                    target_dpi=profile.target_dpi,
                    jpeg_quality=profile.jpeg_quality,
                )
                published_cache_path: Path | None = None
                if self._cache_writes_available():
                    try:
                        _atomic_save(cache_path=cache_path, content=content)
                        published_cache_path = cache_path
                        _atomic_write_cached_layout_size(cache_path, layout_size)
                    except OSError as exc:
                        self._record_cache_failure(exc)
                return PreparedDocumentImage(
                    path=published_cache_path,
                    content=content,
                    source_path=source,
                    width_px=image.width,
                    height_px=image.height,
                    layout_width_px=layout_size[0],
                    layout_height_px=layout_size[1],
                    output_format=output_format,
                    cache_hit=False,
                    profile=profile,
                )
        except DocumentImageProcessingError:
            raise
        except OSError as exc:
            if self.storage is not None and self.storage.runtime is not None:
                self.storage.runtime.mark_io_failure(exc)
                raise StorageUnavailableError.public() from exc
            raise DocumentImageProcessingError(
                f"文档图片{stage}失败：{source}（{exc}）"
            ) from exc
        except (ValueError, UnidentifiedImageError) as exc:
            raise DocumentImageProcessingError(
                f"文档图片{stage}失败：{source}（{exc}）"
            ) from exc
        finally:
            self.image_prepare_seconds += time.perf_counter() - started

    def _cache_writes_available(self) -> bool:
        if self.storage is None or self.storage.runtime is None:
            return True
        return bool(self.storage.runtime.status().writes_available)

    def _record_cache_failure(self, error: OSError) -> None:
        if self.storage is not None and self.storage.runtime is not None:
            self.storage.runtime.mark_io_failure(error)

    def metrics_snapshot(self) -> dict[str, int | float]:
        return {
            "image_prepare_seconds": round(self.image_prepare_seconds, 6),
            "image_cache_hits": self.cache_hits,
            "image_cache_misses": self.cache_misses,
        }

    def _cache_path(
        self,
        *,
        source_hash: str,
        output_format: str,
        extension: str,
        profile: DocumentImageProfile,
        max_width_inches: float,
        max_height_inches: float,
        trim_white: bool,
        flatten_white: bool,
    ) -> Path:
        identity = {
            "source_hash": source_hash,
            "output_format": output_format,
            "profile": profile.to_snapshot(),
            "max_width_inches": _normalized_dimension_text(max_width_inches),
            "max_height_inches": _normalized_dimension_text(max_height_inches),
            "trim_white": trim_white,
            "flatten_white": flatten_white,
        }
        digest = hashlib.sha256(
            json.dumps(identity, ensure_ascii=True, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest()
        return self.cache_root / digest[:2] / f"{digest}{extension}"


@lru_cache(maxsize=1)
def document_image_quality_sample_bytes() -> bytes:
    width = DOCUMENT_IMAGE_QUALITY_SAMPLE_WIDTH
    height = DOCUMENT_IMAGE_QUALITY_SAMPLE_HEIGHT
    image = Image.new("RGB", (width, height), "white")
    draw = ImageDraw.Draw(image)
    draw.rectangle((1, 1, width - 2, height - 2), outline=(20, 35, 55), width=4)

    for x in range(0, width, 40):
        color = (218, 224, 232) if x % 200 else (170, 182, 198)
        draw.line((x, 0, x, height), fill=color, width=1)
    for y in range(0, height, 40):
        color = (218, 224, 232) if y % 200 else (170, 182, 198)
        draw.line((0, y, width, y), fill=color, width=1)

    title_font = _sample_font(72)
    body_fonts = (
        (_sample_font(36), "8 PT SAMPLE"),
        (_sample_font(45), "10 PT SAMPLE"),
        (_sample_font(54), "12 PT SAMPLE"),
    )
    draw.text((120, 100), "DOCUMENT IMAGE QUALITY", fill=(16, 32, 50), font=title_font)
    y = 260
    for font, label in body_fonts:
        draw.text((120, y), f"{label}  ABCDEFGHIJKLMNOPQRSTUVWXYZ  0123456789", fill=(20, 30, 45), font=font)
        y += 120

    swatches = ((35, 92, 160), (23, 132, 95), (220, 72, 72), (238, 174, 45), (130, 82, 170))
    for index, color in enumerate(swatches):
        left = 120 + index * 360
        draw.rectangle((left, 720, left + 300, 1040), fill=color, outline=(20, 30, 45), width=3)
        draw.line((left, 720, left + 300, 1040), fill="white", width=2)
        draw.line((left + 300, 720, left, 1040), fill="white", width=2)

    for index, line_width in enumerate((1, 2, 3, 5, 8)):
        line_y = 1180 + index * 90
        draw.line((120, line_y, 1900, line_y), fill=(12, 24, 38), width=line_width)
        draw.text((1960, line_y - 28), f"{line_width}px line", fill=(20, 30, 45), font=_sample_font(34))

    pattern_left = 2350
    pattern_top = 700
    pattern_size = 720
    texture_size = 360
    texture = Image.new("RGB", (texture_size, texture_size))
    texture.putdata(
        [
            (
                35 + ((x * 37 + y * 19 + x * y) % 180),
                45 + ((x * 11 + y * 43 + x * y * 3) % 170),
                55 + ((x * 29 + y * 23 + x * y * 5) % 160),
            )
            for y in range(texture_size)
            for x in range(texture_size)
        ]
    )
    image.paste(texture, (pattern_left, pattern_top))
    draw.rectangle(
        (pattern_left, pattern_top, pattern_left + pattern_size, pattern_top + pattern_size),
        outline=(20, 30, 45),
        width=3,
    )
    for offset in range(0, pattern_size, 8):
        tone = 40 + (offset // 8) % 8 * 22
        draw.line(
            (pattern_left + offset, pattern_top, pattern_left + offset, pattern_top + pattern_size),
            fill=(tone, tone, tone),
            width=1,
        )
        draw.line(
            (pattern_left, pattern_top + offset, pattern_left + pattern_size, pattern_top + offset),
            fill=(180, 195, 210),
            width=1,
        )
    draw.text((2350, 1500), "Fine grid and color edges", fill=(20, 30, 45), font=_sample_font(42))

    buffer = BytesIO()
    image.save(buffer, format="JPEG", quality=98, subsampling=0, optimize=True)
    return buffer.getvalue()


def _interpolate_anchor_value(percentage: int, *, value_index: int) -> int:
    for lower, upper in zip(_PROFILE_ANCHORS, _PROFILE_ANCHORS[1:]):
        if lower[0] <= percentage <= upper[0]:
            if percentage == lower[0]:
                return lower[value_index]
            if percentage == upper[0]:
                return upper[value_index]
            ratio = (percentage - lower[0]) / (upper[0] - lower[0])
            interpolated = lower[value_index] + ratio * (upper[value_index] - lower[value_index])
            return _round_half_up(interpolated)
    return _PROFILE_ANCHORS[-1][value_index]


def _round_half_up(value: float) -> int:
    return int(math.floor(value + 0.5))


def _validate_profile(profile: DocumentImageProfile) -> None:
    if profile.module not in _SUPPORTED_MODULES:
        raise ValueError(f"document image module 不支持：{profile.module}")
    if not 0 <= profile.percentage <= 100:
        raise ValueError("文档图片清晰度必须在 0 到 100 之间")
    if profile.target_dpi <= 0:
        raise ValueError("target_dpi 必须大于 0")
    if not 1 <= profile.jpeg_quality <= 100:
        raise ValueError("jpeg_quality 必须在 1 到 100 之间")
    if not profile.pipeline_version.strip():
        raise ValueError("pipeline_version 不能为空")


def _positive_dimension(value: float, *, field_name: str) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{field_name} 必须是正数") from exc
    if not math.isfinite(number) or number <= 0:
        raise ValueError(f"{field_name} 必须是正数")
    return number


def _normalized_dimension_text(value: float) -> str:
    return format(value, ".6f").rstrip("0").rstrip(".")


def _output_format(source_format: str) -> tuple[Literal["JPEG", "PNG"], str]:
    if source_format == "PNG":
        return "PNG", ".png"
    if source_format in {"JPEG", "WEBP"}:
        return "JPEG", ".jpg"
    raise ValueError(f"不支持的业务图片格式：{source_format or '未知'}")


def _read_cached_size(cache_path: Path) -> tuple[int, int] | None:
    if not cache_path.is_file():
        return None
    try:
        with Image.open(cache_path) as cached:
            cached.verify()
        with Image.open(cache_path) as cached:
            return cached.size
    except (OSError, UnidentifiedImageError):
        cache_path.unlink(missing_ok=True)
        return None


def _read_cache_content(cache_path: Path) -> bytes | None:
    try:
        return cache_path.read_bytes()
    except OSError:
        return None


def _cached_layout_metadata_path(cache_path: Path) -> Path:
    return cache_path.with_name(f"{cache_path.name}.layout.json")


def _read_cached_layout_size(cache_path: Path) -> tuple[int, int] | None:
    metadata_path = _cached_layout_metadata_path(cache_path)
    try:
        payload = json.loads(metadata_path.read_text(encoding="utf-8"))
        width = payload.get("width_px")
        height = payload.get("height_px")
        if (
            isinstance(width, bool)
            or not isinstance(width, int)
            or width <= 0
            or isinstance(height, bool)
            or not isinstance(height, int)
            or height <= 0
        ):
            return None
        return width, height
    except (OSError, json.JSONDecodeError, AttributeError):
        return None


def _atomic_write_cached_layout_size(cache_path: Path, size: tuple[int, int]) -> None:
    metadata_path = _cached_layout_metadata_path(cache_path)
    metadata_path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = metadata_path.with_name(f".{metadata_path.name}.{uuid.uuid4().hex}.tmp")
    try:
        temporary_path.write_text(
            json.dumps(
                {"width_px": int(size[0]), "height_px": int(size[1])},
                ensure_ascii=True,
                sort_keys=True,
                separators=(",", ":"),
            ),
            encoding="utf-8",
        )
        os.replace(temporary_path, metadata_path)
    finally:
        temporary_path.unlink(missing_ok=True)


def _trim_white_border(image: Image.Image) -> Image.Image:
    flattened = _flatten_to_white(image)
    white = Image.new("RGB", flattened.size, "white")
    difference = ImageChops.difference(flattened, white).convert("L")
    threshold = difference.point(lambda value: 255 if value > 8 else 0)
    bounding_box = threshold.getbbox()
    return image.crop(bounding_box) if bounding_box else image


def _prepare_mode(
    image: Image.Image,
    *,
    output_format: Literal["JPEG", "PNG"],
    flatten_white: bool,
) -> Image.Image:
    if flatten_white or output_format == "JPEG":
        return _flatten_to_white(image)
    if "A" in image.getbands():
        return image.convert("RGBA")
    return image.convert("RGB")


def _flatten_to_white(image: Image.Image) -> Image.Image:
    if "A" not in image.getbands():
        return image.convert("RGB")
    rgba = image.convert("RGBA")
    background = Image.new("RGB", rgba.size, "white")
    background.paste(rgba, mask=rgba.getchannel("A"))
    return background


def _downscale_only(image: Image.Image, *, max_width_px: int, max_height_px: int) -> Image.Image:
    scale = min(1.0, max_width_px / image.width, max_height_px / image.height)
    if scale >= 1:
        return image.copy()
    target_size = (
        max(1, _round_half_up(image.width * scale)),
        max(1, _round_half_up(image.height * scale)),
    )
    return image.resize(target_size, resample=Image.Resampling.LANCZOS)


def _encode_image(
    image: Image.Image,
    *,
    output_format: Literal["JPEG", "PNG"],
    target_dpi: int,
    jpeg_quality: int,
) -> bytes:
    buffer = BytesIO()
    if output_format == "PNG":
        image.save(
            buffer,
            format="PNG",
            compress_level=6,
            dpi=(target_dpi, target_dpi),
        )
    else:
        image.save(
            buffer,
            format="JPEG",
            quality=jpeg_quality,
            dpi=(target_dpi, target_dpi),
            optimize=False,
        )
    return buffer.getvalue()


def _atomic_save(*, cache_path: Path, content: bytes) -> None:
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = cache_path.with_name(f".{cache_path.name}.{uuid.uuid4().hex}.tmp")
    try:
        temporary_path.write_bytes(content)
        os.replace(temporary_path, cache_path)
    finally:
        temporary_path.unlink(missing_ok=True)


def _sample_font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    try:
        return ImageFont.truetype("DejaVuSans.ttf", size=size)
    except OSError:
        return ImageFont.load_default()
