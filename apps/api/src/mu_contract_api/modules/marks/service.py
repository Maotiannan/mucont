from __future__ import annotations

import hashlib
from pathlib import Path
import re
import subprocess
import tempfile

from PIL import Image, ImageDraw, ImageFont

from mu_contract_api.core.config import Settings
from mu_contract_api.modules.marks.schemas import MarkImageOutput
from mu_contract_api.modules.platform.storage import LocalStorageService, normalize_storage_path
from mu_contract_api.modules.platform.storage_runtime import StorageUnavailableError

BORDER_RECT = (83.57, 65.51, 248.25, 152.45)
BORDER_WIDTH = 7.365
MU_BBOX = (120.0, 82.0, 210.0, 142.0)
TEXT_COLOR = (35, 31, 32)
INNER_PADDING = 6
WIDTH_RATIO = 0.95
HEIGHT_RATIO = 0.95
LETTER_SPACING_RATIO = 0.035
MIN_LETTER_SPACING_PER_SCALE = 2.0
DASH_TRANSLATION = str.maketrans(
    {
        "\u2010": "-",
        "\u2011": "-",
        "\u2012": "-",
        "\u2013": "-",
        "\u2014": "-",
        "\u2212": "-",
        "\uff0d": "-",
    }
)
CROP_LEFT = 80.0
CROP_TOP = 59.0
CROP_RIGHT = 251.75
CROP_BOTTOM = 156.0
CROP_TOP_EXTRA_PX = 2


class MarkImageGenerationError(RuntimeError):
    pass


class MarkImageService:
    def __init__(self, *, storage: LocalStorageService, settings: Settings) -> None:
        self.storage = storage
        self.settings = settings

    def generate(self, mark_text: str, *, kind: str = "main") -> MarkImageOutput:
        text, safe_kind, template_path, font_path, storage_path = self._render_parameters(
            mark_text,
            kind=kind,
        )
        try:
            content = self.storage.read_file(storage_path)
        except FileNotFoundError:
            content = self._render_content(text, template_path=template_path, font_path=font_path)
            stored = self.storage.write_file(
                storage_path,
                content,
                file_name=Path(storage_path).name,
            )
            return MarkImageOutput(
                mark_text=text,
                kind=safe_kind,
                file_name=stored.file_name,
                storage_path=stored.storage_path,
                file_size=stored.file_size,
                file_hash=stored.file_hash,
                asset_url=f"/marks/file?storage_path={stored.storage_path}",
            )
        return _output_from_content(text, safe_kind, storage_path, content)

    def render_for_read(self, mark_text: str, *, kind: str = "main") -> bytes:
        text, _safe_kind, template_path, font_path, storage_path = self._render_parameters(
            mark_text,
            kind=kind,
        )
        try:
            return self.storage.read_file(storage_path)
        except (FileNotFoundError, StorageUnavailableError):
            content = self._render_content(text, template_path=template_path, font_path=font_path)

        runtime = self.storage.runtime
        if runtime is None or runtime.status().writes_available:
            try:
                self.storage.write_file(
                    storage_path,
                    content,
                    file_name=Path(storage_path).name,
                )
            except StorageUnavailableError:
                pass
        return content

    def _render_parameters(
        self,
        mark_text: str,
        *,
        kind: str,
    ) -> tuple[str, str, Path, Path, str]:
        text = normalize_mark_text(mark_text)
        if not text:
            raise MarkImageGenerationError("唛头内容不能为空")
        safe_kind = _safe_segment(kind or "main")
        template_path = _resolve_reference_path(self.settings.mark_template_pdf_path, self.settings.project_root)
        font_path = _resolve_reference_path(self.settings.mark_font_path, self.settings.project_root)
        if not template_path.exists() or not template_path.is_file():
            raise MarkImageGenerationError(f"唛头 PDF 模板不存在：{template_path}")
        if not font_path.exists() or not font_path.is_file():
            raise MarkImageGenerationError(f"唛头字体文件不存在：{font_path}")

        storage_path = self._storage_path(
            mark_text=text,
            kind=safe_kind,
            template_path=template_path,
            font_path=font_path,
        )
        return text, safe_kind, template_path, font_path, storage_path

    def _render_content(self, text: str, *, template_path: Path, font_path: Path) -> bytes:
        return _render_mu_mark_png(
            text=text,
            pdf_path=template_path,
            font_path=font_path,
            scale=self.settings.mark_generation_scale,
            max_font_size_ratio=self.settings.mark_max_font_size_ratio,
        )

    def render_png_bytes(self, mark_text: str) -> bytes:
        # Render the proper MU mark image (MU.pdf template + Noto Sans SC) for any
        # text, including empty — an empty mark yields the template with a blank
        # content area, never a crude placeholder. Used by document renderers that
        # need a consistent mark even when no mark text is set. Not cached.
        text = normalize_mark_text(mark_text)
        template_path = _resolve_reference_path(self.settings.mark_template_pdf_path, self.settings.project_root)
        font_path = _resolve_reference_path(self.settings.mark_font_path, self.settings.project_root)
        if not template_path.exists() or not template_path.is_file():
            raise MarkImageGenerationError(f"唛头 PDF 模板不存在：{template_path}")
        if not font_path.exists() or not font_path.is_file():
            raise MarkImageGenerationError(f"唛头字体文件不存在：{font_path}")
        return _render_mu_mark_png(
            text=text,
            pdf_path=template_path,
            font_path=font_path,
            scale=self.settings.mark_generation_scale,
            max_font_size_ratio=self.settings.mark_max_font_size_ratio,
        )

    def _storage_path(self, *, mark_text: str, kind: str, template_path: Path, font_path: Path) -> str:
        template_hash = _file_digest(template_path)[:16]
        font_hash = _file_digest(font_path)[:16]
        source = "|".join(
            [
                "mu-mark-v3",
                kind,
                mark_text,
                str(self.settings.mark_generation_scale),
                f"{self.settings.mark_max_font_size_ratio:.6f}",
                template_hash,
                font_hash,
            ]
        )
        digest = hashlib.sha256(source.encode("utf-8")).hexdigest()[:16]
        slug = _safe_segment(mark_text.lower()) or "mark"
        return f"generated/marks/{kind}/{slug}-{digest}.png"


def normalize_mark_storage_path(storage_path: str) -> str:
    normalized = normalize_storage_path(storage_path.strip())
    if not normalized.startswith("generated/marks/"):
        raise MarkImageGenerationError("storage_path 不是唛头图片路径")
    return normalized


def _output_from_content(mark_text: str, kind: str, storage_path: str, content: bytes) -> MarkImageOutput:
    return MarkImageOutput(
        mark_text=mark_text,
        kind=kind,
        file_name=Path(storage_path).name,
        storage_path=storage_path,
        file_size=len(content),
        file_hash=hashlib.sha256(content).hexdigest(),
        asset_url=f"/marks/file?storage_path={storage_path}",
    )


def _render_mu_mark_png(
    *,
    text: str,
    pdf_path: Path,
    font_path: Path,
    scale: int,
    max_font_size_ratio: float,
) -> bytes:
    image = _render_pdf_to_image(pdf_path, scale)
    draw = ImageDraw.Draw(image)
    half_bw = BORDER_WIDTH / 2
    inner = (
        (BORDER_RECT[0] + half_bw + INNER_PADDING) * scale,
        (BORDER_RECT[1] + half_bw + INNER_PADDING) * scale,
        (BORDER_RECT[2] - half_bw - INNER_PADDING) * scale,
        (BORDER_RECT[3] - half_bw - INNER_PADDING) * scale,
    )
    max_w = inner[2] - inner[0]
    max_h = inner[3] - inner[1]
    erase = (
        int(MU_BBOX[0] * scale),
        int(MU_BBOX[1] * scale),
        int(MU_BBOX[2] * scale),
        int(MU_BBOX[3] * scale),
    )
    draw.rectangle(erase, fill=(255, 255, 255))
    font = _best_fit_font(
        text=text,
        font_path=font_path,
        max_w=max_w,
        max_h=max_h,
        scale=scale,
        max_size_ratio=max_font_size_ratio,
    )
    bbox = font.getbbox(text)
    text_w = _spaced_text_width(text, font, scale=scale)
    text_h = bbox[3] - bbox[1]
    center_x = (inner[0] + inner[2]) / 2
    center_y = (inner[1] + inner[3]) / 2
    if text:
        _draw_spaced_text(
            draw,
            text=text,
            position=(center_x - text_w / 2, center_y - text_h / 2 - bbox[1]),
            font=font,
            fill=TEXT_COLOR,
            scale=scale,
        )
    crop_box = (
        int(CROP_LEFT * scale),
        int(CROP_TOP * scale) - CROP_TOP_EXTRA_PX,
        int(CROP_RIGHT * scale) + 1,
        int(CROP_BOTTOM * scale) + 1,
    )
    cropped = image.crop(crop_box)
    with tempfile.NamedTemporaryFile(suffix=".png") as output:
        cropped.save(output.name, "PNG", optimize=True)
        output.seek(0)
        return output.read()


def _render_pdf_to_image(pdf_path: Path, scale: int) -> Image.Image:
    dpi = 72 * scale
    with tempfile.TemporaryDirectory() as tmpdir:
        output_prefix = str(Path(tmpdir) / "page")
        result = subprocess.run(
            ["pdftoppm", "-r", str(dpi), "-png", "-singlefile", str(pdf_path), output_prefix],
            capture_output=True,
            check=False,
        )
        if result.returncode != 0:
            message = result.stderr.decode("utf-8", errors="replace").strip()
            raise MarkImageGenerationError(f"唛头 PDF 渲染失败：{message or 'pdftoppm 执行失败'}")
        png_path = Path(f"{output_prefix}.png")
        if not png_path.exists():
            raise MarkImageGenerationError("唛头 PDF 渲染失败：未生成 PNG 文件")
        return Image.open(png_path).convert("RGB")


def _best_fit_font(
    *,
    text: str,
    font_path: Path,
    max_w: float,
    max_h: float,
    scale: int,
    max_size_ratio: float,
):
    low = 8
    high = int(900 * scale / 4)
    effective_max_h = max_h * max_size_ratio
    while low < high - 1:
        mid = (low + high) // 2
        font = ImageFont.truetype(str(font_path), mid)
        bbox = font.getbbox(text)
        width = _spaced_text_width(text, font, scale=scale)
        height = bbox[3] - bbox[1]
        if width <= max_w * WIDTH_RATIO and height <= effective_max_h * HEIGHT_RATIO:
            low = mid
        else:
            high = mid
    return ImageFont.truetype(str(font_path), low)


def _mark_letter_spacing(font: ImageFont.FreeTypeFont, *, scale: int) -> float:
    return max(MIN_LETTER_SPACING_PER_SCALE * scale, font.size * LETTER_SPACING_RATIO)


def _spaced_text_width(text: str, font: ImageFont.FreeTypeFont, *, scale: int) -> float:
    if not text:
        return 0
    char_width = sum(_glyph_advance_width(char, font) for char in text)
    return char_width + _mark_letter_spacing(font, scale=scale) * max(0, len(text) - 1)


def _glyph_advance_width(char: str, font: ImageFont.FreeTypeFont) -> float:
    bbox = font.getbbox(char)
    bbox_width = bbox[2] - bbox[0]
    return max(float(font.getlength(char)), float(bbox_width))


def _draw_spaced_text(
    draw: ImageDraw.ImageDraw,
    *,
    text: str,
    position: tuple[float, float],
    font: ImageFont.FreeTypeFont,
    fill: tuple[int, int, int],
    scale: int,
) -> None:
    x, y = position
    spacing = _mark_letter_spacing(font, scale=scale)
    for index, char in enumerate(text):
        char_bbox = font.getbbox(char)
        draw.text((x - char_bbox[0], y), char, fill=fill, font=font)
        x += _glyph_advance_width(char, font)
        if index < len(text) - 1:
            x += spacing


def _resolve_reference_path(path: Path, project_root: Path) -> Path:
    if path.is_absolute():
        candidates = [path]
    else:
        candidates = [(project_root / path).resolve(), path.resolve()]
    for candidate in candidates:
        if candidate.exists():
            return candidate
    packaged = _packaged_asset_path(path.name)
    if packaged.exists():
        return packaged
    return candidates[0]


def _packaged_asset_path(file_name: str) -> Path:
    return Path(__file__).parent / "assets" / file_name


def _file_digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def normalize_mark_text(mark_text: str) -> str:
    return " ".join(mark_text.strip().translate(DASH_TRANSLATION).split())


def _safe_segment(value: str) -> str:
    safe = re.sub(r"[^a-zA-Z0-9]+", "-", value.strip()).strip("-").lower()
    return safe[:48] or "mark"
