from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

ASSET_ROOT = Path(__file__).with_name("assets")
RENDERER_LAYOUT_VERSION = "layout-v4"
InboundOrderTemplateId = Literal["warehouse-2026", "legacy-2026"]
DEFAULT_TEMPLATE_ID: InboundOrderTemplateId = "warehouse-2026"
TEMPLATE_CATALOG = (
    {"id": "warehouse-2026", "name": "标准进仓单", "differences": ["单组四列，四行填写区。"]},
    {"id": "legacy-2026", "name": "紧凑进仓单", "differences": ["双组八列，三行填写区。"]},
)


@dataclass(frozen=True)
class InboundOrderTemplate:
    version: str
    background_pdf: Path
    font_path: Path
    content: dict[str, Any]
    template_id: InboundOrderTemplateId = DEFAULT_TEMPLATE_ID


def load_default_inbound_order_template() -> InboundOrderTemplate:
    return load_inbound_order_template(DEFAULT_TEMPLATE_ID)


def template_asset_directory(template_id: str) -> Path:
    if template_id not in {item["id"] for item in TEMPLATE_CATALOG}:
        raise ValueError("进仓单模板不存在")
    return ASSET_ROOT / "legacy" if template_id == "legacy-2026" else ASSET_ROOT


def template_preview_png(template_id: str) -> bytes:
    return (template_asset_directory(template_id) / "preview.png").read_bytes()


def load_inbound_order_template(template_id: str) -> InboundOrderTemplate:
    asset_directory = template_asset_directory(template_id)
    template_path = asset_directory / "default-template.json"
    background_pdf = asset_directory / "default-background.pdf"
    font_path = ASSET_ROOT / "NotoSansSC-Regular.ttf"
    required = (
        template_path,
        background_pdf,
        font_path,
        ASSET_ROOT / "OFL.txt",
    )
    missing = [str(path) for path in required if not path.is_file()]
    if missing:
        raise FileNotFoundError(f"进仓单模板资源不完整：{', '.join(missing)}")
    content = json.loads(template_path.read_text(encoding="utf-8"))
    output_files = (
        template_path,
        background_pdf,
        font_path,
        Path(__file__).with_name("rendering.py"),
        Path(__file__),
    )
    digest = template_digest(output_files, layout_version=RENDERER_LAYOUT_VERSION)
    return InboundOrderTemplate(
        version=f"{template_id}-{digest[:16]}",
        background_pdf=background_pdf,
        font_path=font_path,
        content=content,
        template_id=template_id,
    )


def template_digest(paths: Sequence[Path], *, layout_version: str) -> str:
    digest = hashlib.sha256()
    digest.update(layout_version.encode("utf-8"))
    for path in sorted(paths, key=lambda item: item.name.casefold()):
        digest.update(path.name.encode("utf-8"))
        digest.update(path.read_bytes())
    return digest.hexdigest()
