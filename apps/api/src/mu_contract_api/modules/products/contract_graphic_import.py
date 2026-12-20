from __future__ import annotations

import base64
import re
import unicodedata
import zipfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from mu_contract_api.modules.file_storage.service import DurableFileService
from mu_contract_api.modules.platform.storage import LocalStorageService
from mu_contract_api.modules.products.contract_graphics import (
    ContractGraphicAssetError,
    upsert_contract_graphic_asset,
)
from mu_contract_api.modules.products.models import ContractGraphicAsset
from mu_contract_api.modules.products.schemas import ContractGraphicAssetUpsertInput


SUPPORTED_IMPORT_SUFFIXES = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".svg": "image/svg+xml",
    ".pdf": "application/pdf",
}


@dataclass(frozen=True)
class ContractGraphicAssetImportRow:
    file_name: str
    reference_name: str
    status: str
    asset_id: str | None = None
    reason: str = ""


@dataclass(frozen=True)
class ContractGraphicAssetImportResult:
    rows: list[ContractGraphicAssetImportRow]

    @property
    def imported_count(self) -> int:
        return sum(1 for row in self.rows if row.status == "imported")

    @property
    def skipped_count(self) -> int:
        return sum(1 for row in self.rows if row.status == "skipped")

    @property
    def failed_count(self) -> int:
        return sum(1 for row in self.rows if row.status == "failed")

    @property
    def planned_count(self) -> int:
        return sum(1 for row in self.rows if row.status == "planned")


def import_contract_graphic_assets_from_zip(
    zip_path: Path | str,
    *,
    session_factory: sessionmaker[Session],
    storage: LocalStorageService,
    file_service: DurableFileService,
    default_asset_type: str = "其它图",
    default_category: str = "待分类",
    now: str | None = None,
    dry_run: bool = False,
) -> ContractGraphicAssetImportResult:
    archive_path = Path(zip_path)
    if not archive_path.exists():
        raise FileNotFoundError(f"图片资产压缩包不存在：{archive_path}")
    rows: list[ContractGraphicAssetImportRow] = []
    used_references = _existing_reference_names(session_factory)
    with zipfile.ZipFile(archive_path) as package:
        for member in package.infolist():
            if member.is_dir():
                continue
            display_name = _zip_member_display_name(member.filename)
            if not display_name or display_name.startswith(".") or member.filename.startswith("__MACOSX/"):
                continue
            suffix = Path(display_name).suffix.casefold()
            content_type = SUPPORTED_IMPORT_SUFFIXES.get(suffix)
            reference_name = _unique_reference_name(_reference_name_from_file_name(display_name), used_references)
            used_references.add(reference_name)
            if not content_type:
                rows.append(
                    ContractGraphicAssetImportRow(
                        file_name=display_name,
                        reference_name=reference_name,
                        status="skipped",
                        reason="不支持的文件类型",
                    )
                )
                continue
            if dry_run:
                rows.append(
                    ContractGraphicAssetImportRow(
                        file_name=display_name,
                        reference_name=reference_name,
                        status="planned",
                        reason="dry-run",
                    )
                )
                continue
            try:
                output = upsert_contract_graphic_asset(
                    ContractGraphicAssetUpsertInput(
                        reference_name=reference_name,
                        display_name=display_name,
                        asset_type=default_asset_type,
                        categories=[default_category],
                        product_ids=[],
                        item_nos=[],
                        customer_keys=[],
                        is_active=True,
                        notes="",
                        file_name=display_name,
                        content_type=content_type,
                        content_base64=base64.b64encode(package.read(member)).decode("ascii"),
                    ),
                    session_factory=session_factory,
                    storage=storage,
                    file_service=file_service,
                    now=now,
                )
            except ContractGraphicAssetError as exc:
                rows.append(
                    ContractGraphicAssetImportRow(
                        file_name=display_name,
                        reference_name=reference_name,
                        status="failed",
                        reason=str(exc),
                    )
                )
                continue
            rows.append(
                ContractGraphicAssetImportRow(
                    file_name=display_name,
                    reference_name=output.reference_name,
                    status="imported",
                    asset_id=output.asset_id,
                )
            )
    return ContractGraphicAssetImportResult(rows=rows)


def _existing_reference_names(session_factory: sessionmaker[Session]) -> set[str]:
    with session_factory() as session:
        return set(session.scalars(select(ContractGraphicAsset.reference_name)).all())


def _zip_member_display_name(member_name: str) -> str:
    return PurePosixPath(member_name).name.strip()


def _reference_name_from_file_name(file_name: str) -> str:
    stem = unicodedata.normalize("NFKC", Path(file_name).stem)
    normalized = re.sub(r"[^A-Za-z0-9_\-\u4e00-\u9fff]+", "-", stem).strip("-_")
    return normalized[:80] or "图片资产"


def _unique_reference_name(base_name: str, used_references: set[str]) -> str:
    if base_name not in used_references:
        return base_name
    index = 2
    while True:
        candidate = f"{base_name}-{index}"
        if candidate not in used_references:
            return candidate
        index += 1
