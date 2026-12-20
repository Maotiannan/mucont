import hashlib
import json
import os
import subprocess
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path
from tempfile import TemporaryDirectory

from mu_contract_api.modules.documents.schemas import RenderedDocument


class OfficePdfConversionError(RuntimeError):
    pass


OfficePdfRunner = Callable[[Path, Path], None]
OfficePdfCommandBuilder = Callable[[Path, Path, "OfficePdfImageOptions | None"], list[str]]


@dataclass(frozen=True)
class OfficePdfImageOptions:
    max_image_resolution: int
    jpeg_quality: int

    def __post_init__(self) -> None:
        if self.max_image_resolution <= 0:
            raise ValueError("max_image_resolution must be greater than zero")
        if not 1 <= self.jpeg_quality <= 100:
            raise ValueError("jpeg_quality must be between 1 and 100")

    def to_snapshot(self) -> dict[str, int]:
        return asdict(self)


def convert_office_document_to_pdf(
    *,
    file_name: str,
    content: bytes,
    runner: OfficePdfRunner | None = None,
    image_options: OfficePdfImageOptions | None = None,
) -> RenderedDocument:
    source_file_name = Path(file_name).name or "document"
    pdf_file_name = f"{Path(source_file_name).stem}.pdf"
    if runner is None:
        def configured_runner(source_path: Path, output_dir: Path) -> None:
            _run_libreoffice_pdf_conversion(
                source_path,
                output_dir,
                image_options=image_options,
            )

        runner = configured_runner

    with TemporaryDirectory() as root:
        root_path = Path(root)
        source_path = root_path / source_file_name
        output_dir = root_path / "pdf"
        output_dir.mkdir()
        source_path.write_bytes(content)

        runner(source_path, output_dir)

        pdf_path = output_dir / pdf_file_name
        if not pdf_path.exists():
            generated_pdfs = list(output_dir.glob("*.pdf"))
            if len(generated_pdfs) == 1:
                pdf_path = generated_pdfs[0]
            else:
                raise OfficePdfConversionError(f"PDF output was not created for {source_file_name}")
        pdf_content = pdf_path.read_bytes()

    snapshot = {
        "source_file_name": source_file_name,
        "source_file_size": len(content),
        "conversion": "libreoffice_pdf",
    }
    if image_options is not None:
        snapshot["image_options"] = image_options.to_snapshot()
    return RenderedDocument(
        file_name=pdf_file_name,
        storage_path=f"generated/previews/{pdf_file_name}",
        mime_type="application/pdf",
        content=pdf_content,
        file_size=len(pdf_content),
        file_hash=hashlib.sha256(pdf_content).hexdigest(),
        snapshot=snapshot,
    )


def build_office_pdf_conversion_command(
    source_path: Path,
    output_dir: Path,
    image_options: OfficePdfImageOptions | None = None,
) -> list[str]:
    conversion_target = "pdf"
    if image_options is not None:
        filter_name = _pdf_export_filter_name(source_path)
        filter_options = json.dumps(
            {
                "ReduceImageResolution": {"type": "boolean", "value": "true"},
                "MaxImageResolution": {
                    "type": "long",
                    "value": str(image_options.max_image_resolution),
                },
                "Quality": {"type": "long", "value": str(image_options.jpeg_quality)},
            },
            separators=(",", ":"),
        )
        conversion_target = f"pdf:{filter_name}:{filter_options}"
    return [
        "soffice",
        "--headless",
        f"-env:UserInstallation={(output_dir / 'lo-profile').as_uri()}",
        "--convert-to",
        conversion_target,
        "--outdir",
        str(output_dir),
        str(source_path),
    ]


def _run_libreoffice_pdf_conversion(
    source_path: Path,
    output_dir: Path,
    *,
    image_options: OfficePdfImageOptions | None = None,
    command_builder: Callable[[Path, Path, OfficePdfImageOptions | None], list[str]] = build_office_pdf_conversion_command,
) -> None:
    if (
        os.getenv("MU_CONTRACT_ENV") == "test"
        and os.getenv("MU_CONTRACT_ALLOW_REAL_OFFICE_RENDERING") != "1"
    ):
        raise OfficePdfConversionError(
            "LibreOffice PDF conversion is disabled in test environment; "
            "inject a fake OfficePdfRunner or set MU_CONTRACT_ALLOW_REAL_OFFICE_RENDERING=1 "
            "for explicit office rendering tests."
        )
    result = subprocess.run(
        command_builder(source_path, output_dir, image_options),
        capture_output=True,
        check=False,
        text=True,
        timeout=120,
    )
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "LibreOffice conversion failed").strip()
        raise OfficePdfConversionError(detail)


def _pdf_export_filter_name(source_path: Path) -> str:
    if source_path.suffix.lower() in {".xls", ".xlsx", ".xlsm", ".ods"}:
        return "calc_pdf_Export"
    return "writer_pdf_Export"
