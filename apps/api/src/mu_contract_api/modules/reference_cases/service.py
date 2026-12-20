from collections import Counter
from pathlib import Path
from pathlib import PurePosixPath
from typing import Iterable

from sqlalchemy import select
from sqlalchemy.orm import Session

from mu_contract_api.modules.file_storage.models import (
    StorageFileInspectionRecord,
    StorageFileVersionRecord,
)
from mu_contract_api.modules.platform.models import StorageObjectRecord
from mu_contract_api.modules.reference_cases.schemas import (
    ReferenceCaseCatalog,
    ReferenceCaseFile,
    ReferenceCaseFormatFile,
    ReferenceCaseReleaseReview,
    ReferenceCaseReviewIssue,
    ReferenceCaseRootSummary,
)

DEFAULT_REFERENCE_CASE_ROOTS = "PI,INV,Contract attach,PRODUCTS,mark"
REFERENCE_CASE_RELEASE_GATE_ID = "reference-case-layout-coverage"
REFERENCE_CASE_RELEASE_WORKFLOW_ID = "reference-case-layout-before-release"
REFERENCE_CASE_RELEASE_CHECKPOINT_IDS = ["rendered-layout"]
REFERENCE_CASE_FORMAT_INSPECTION_KIND = "reference_case_format"

_IMAGE_EXTENSIONS = {"jpg", "jpeg", "png", "webp"}
_PRODUCT_CATALOG_EXTENSIONS = {"csv", "xlsx"}
_PRODUCT_SUPPORT_EXTENSIONS = {"ps1", "txt"}
_SUPPLIER_ATTACHMENT_EXTENSIONS = {"doc", "docx"}


def build_reference_case_catalog(
    *,
    project_root: Path,
    configured_roots: str | Iterable[str] = DEFAULT_REFERENCE_CASE_ROOTS,
    include_files: bool = False,
    limit: int = 50,
) -> ReferenceCaseCatalog:
    root_names = _parse_configured_roots(configured_roots)
    bounded_limit = max(0, min(limit, 500))
    project_root = project_root.resolve()

    root_summaries: list[ReferenceCaseRootSummary] = []
    missing_roots: list[str] = []
    all_files: list[ReferenceCaseFile] = []
    total_extension_counts: Counter[str] = Counter()
    total_workflow_counts: Counter[str] = Counter()
    total_files = 0
    total_size_bytes = 0

    for root_name in root_names:
        root_path = (project_root / root_name).resolve()
        if not root_path.exists() or not root_path.is_dir():
            missing_roots.append(root_name)
            root_summaries.append(
                ReferenceCaseRootSummary(
                    root_name=root_name,
                    relative_path=root_name,
                    exists=False,
                )
            )
            continue

        root_files = [_case_file_entry(project_root, root_name, path) for path in _iter_case_files(root_path)]
        extension_counts = Counter(entry.extension for entry in root_files)
        workflow_counts = Counter(entry.workflow for entry in root_files)
        root_size = sum(entry.size_bytes for entry in root_files)

        root_summaries.append(
            ReferenceCaseRootSummary(
                root_name=root_name,
                relative_path=root_name,
                exists=True,
                file_count=len(root_files),
                total_size_bytes=root_size,
                extension_counts=dict(sorted(extension_counts.items())),
                workflow_counts=dict(sorted(workflow_counts.items())),
            )
        )
        total_files += len(root_files)
        total_size_bytes += root_size
        total_extension_counts.update(extension_counts)
        total_workflow_counts.update(workflow_counts)
        all_files.extend(root_files)

    sorted_files = sorted(all_files, key=lambda entry: entry.relative_path)
    selected_files = sorted_files[:bounded_limit] if include_files else []

    return ReferenceCaseCatalog(
        configured_roots=root_names,
        roots=root_summaries,
        missing_roots=missing_roots,
        total_files=total_files,
        total_size_bytes=total_size_bytes,
        extension_counts=dict(sorted(total_extension_counts.items())),
        workflow_counts=dict(sorted(total_workflow_counts.items())),
        files=selected_files,
        files_truncated=include_files and len(sorted_files) > bounded_limit,
    )


def build_persisted_reference_case_catalog(
    session: Session,
    *,
    configured_roots: str | Iterable[str] = DEFAULT_REFERENCE_CASE_ROOTS,
    include_files: bool = False,
    limit: int = 50,
) -> ReferenceCaseCatalog:
    root_names = _parse_configured_roots(configured_roots)
    bounded_limit = max(0, min(limit, 500))
    rows = _persisted_reference_case_rows(session, root_names)
    files_by_root: dict[str, list[ReferenceCaseFile]] = {root_name: [] for root_name in root_names}

    for root_name, storage_object, version, inspection in rows:
        details = inspection.details if inspection is not None else {}
        extension = PurePosixPath(storage_object.storage_path).suffix.lower().lstrip(".") or "[no_ext]"
        workflow = str(details.get("workflow") or "").strip() or _workflow_for_case_file(
            root_name,
            extension,
            storage_object.storage_path,
        )
        files_by_root[root_name].append(
            ReferenceCaseFile(
                root_name=root_name,
                relative_path=storage_object.storage_path,
                file_name=version.file_name,
                extension=extension,
                size_bytes=version.byte_size,
                workflow=workflow,
            )
        )

    root_summaries: list[ReferenceCaseRootSummary] = []
    missing_roots: list[str] = []
    all_files: list[ReferenceCaseFile] = []
    total_extension_counts: Counter[str] = Counter()
    total_workflow_counts: Counter[str] = Counter()
    total_size_bytes = 0
    for root_name in root_names:
        root_files = files_by_root[root_name]
        if not root_files:
            missing_roots.append(root_name)
            root_summaries.append(
                ReferenceCaseRootSummary(
                    root_name=root_name,
                    relative_path=root_name,
                    exists=False,
                )
            )
            continue
        extension_counts = Counter(entry.extension for entry in root_files)
        workflow_counts = Counter(entry.workflow for entry in root_files)
        root_size = sum(entry.size_bytes for entry in root_files)
        root_summaries.append(
            ReferenceCaseRootSummary(
                root_name=root_name,
                relative_path=root_name,
                exists=True,
                file_count=len(root_files),
                total_size_bytes=root_size,
                extension_counts=dict(sorted(extension_counts.items())),
                workflow_counts=dict(sorted(workflow_counts.items())),
            )
        )
        all_files.extend(root_files)
        total_size_bytes += root_size
        total_extension_counts.update(extension_counts)
        total_workflow_counts.update(workflow_counts)

    sorted_files = sorted(all_files, key=lambda entry: entry.relative_path)
    return ReferenceCaseCatalog(
        configured_roots=root_names,
        roots=root_summaries,
        missing_roots=missing_roots,
        total_files=len(sorted_files),
        total_size_bytes=total_size_bytes,
        extension_counts=dict(sorted(total_extension_counts.items())),
        workflow_counts=dict(sorted(total_workflow_counts.items())),
        files=sorted_files[:bounded_limit] if include_files else [],
        files_truncated=include_files and len(sorted_files) > bounded_limit,
    )


def build_reference_case_release_review(
    *,
    project_root: Path,
    configured_roots: str | Iterable[str] = DEFAULT_REFERENCE_CASE_ROOTS,
    limit: int = 50,
) -> ReferenceCaseReleaseReview:
    from mu_contract_api.modules.reference_cases.format_audit import build_reference_case_format_audit

    catalog = build_reference_case_catalog(
        project_root=project_root,
        configured_roots=configured_roots,
        include_files=False,
    )
    audit = build_reference_case_format_audit(
        project_root=project_root,
        configured_roots=configured_roots,
        include_files=True,
        limit=500,
    )

    return _build_release_review(catalog=catalog, audit=audit, limit=limit)


def build_persisted_reference_case_release_review(
    session: Session,
    *,
    configured_roots: str | Iterable[str] = DEFAULT_REFERENCE_CASE_ROOTS,
    limit: int = 50,
) -> ReferenceCaseReleaseReview:
    from mu_contract_api.modules.reference_cases.format_audit import (
        build_persisted_reference_case_format_audit,
    )

    catalog = build_persisted_reference_case_catalog(
        session,
        configured_roots=configured_roots,
        include_files=False,
    )
    audit = build_persisted_reference_case_format_audit(
        session,
        configured_roots=configured_roots,
        include_files=True,
        limit=500,
    )
    return _build_release_review(catalog=catalog, audit=audit, limit=limit)


def _build_release_review(
    *,
    catalog: ReferenceCaseCatalog,
    audit,
    limit: int,
) -> ReferenceCaseReleaseReview:
    bounded_limit = max(0, min(limit, 500))
    limited_samples = [_review_issue(file) for file in audit.files if file.inspection_status == "limited"][
        :bounded_limit
    ]
    failed_samples = [_review_issue(file) for file in audit.files if file.inspection_status == "failed"][
        :bounded_limit
    ]
    blocking_reasons = _release_review_reasons(
        missing_roots=audit.missing_roots,
        failed_files=audit.failed_files,
        limited_files=audit.limited_files,
    )

    return ReferenceCaseReleaseReview(
        gate_id=REFERENCE_CASE_RELEASE_GATE_ID,
        workflow_id=REFERENCE_CASE_RELEASE_WORKFLOW_ID,
        required_checkpoint_ids=REFERENCE_CASE_RELEASE_CHECKPOINT_IDS,
        manual_review_required=True,
        release_status=_release_status(
            missing_roots=audit.missing_roots,
            failed_files=audit.failed_files,
            limited_files=audit.limited_files,
        ),
        review_instructions_cn=(
            "发布或调整模板前，打开本复核包，人工查看 PI、INV、合同附页、产品图、唛头和支撑文档样例；"
            "重点确认 limited/failed 文件的 PDF 或原文件版式。确认后在 Manual Review Evidence 中提交 "
            "reference-case-layout-coverage / rendered-layout 记录。"
        ),
        blocking_reasons=blocking_reasons,
        configured_roots=audit.configured_roots,
        missing_roots=audit.missing_roots,
        catalog_total_files=catalog.total_files,
        format_audit_total_files=audit.total_files,
        inspected_files=audit.inspected_files,
        limited_files=audit.limited_files,
        failed_files=audit.failed_files,
        root_file_counts={root.root_name: root.file_count for root in catalog.roots},
        workflow_counts=audit.workflow_counts,
        family_counts=audit.family_counts,
        status_counts=audit.status_counts,
        limited_file_samples=limited_samples,
        failed_file_samples=failed_samples,
        files_truncated=audit.files_truncated or len(limited_samples) < audit.limited_files or len(failed_samples) < audit.failed_files,
    )


def _persisted_reference_case_rows(
    session: Session,
    root_names: list[str],
) -> list[
    tuple[
        str,
        StorageObjectRecord,
        StorageFileVersionRecord,
        StorageFileInspectionRecord | None,
    ]
]:
    configured_roots = {root_name.casefold(): root_name for root_name in root_names}
    records = session.execute(
        select(StorageObjectRecord, StorageFileVersionRecord, StorageFileInspectionRecord)
        .join(
            StorageFileVersionRecord,
            StorageFileVersionRecord.id == StorageObjectRecord.active_version_id,
        )
        .outerjoin(
            StorageFileInspectionRecord,
            (StorageFileInspectionRecord.version_id == StorageFileVersionRecord.id)
            & (
                StorageFileInspectionRecord.inspection_kind
                == REFERENCE_CASE_FORMAT_INSPECTION_KIND
            ),
        )
        .where(
            StorageObjectRecord.deleted_at.is_(None),
            StorageFileVersionRecord.status == "confirmed",
        )
    ).all()
    rows = []
    for storage_object, version, inspection in records:
        parts = PurePosixPath(storage_object.storage_path).parts
        root_name = configured_roots.get(parts[0].casefold()) if parts else None
        if root_name is not None:
            rows.append((root_name, storage_object, version, inspection))
    return sorted(rows, key=lambda item: item[1].storage_path)


def _release_status(*, missing_roots: list[str], failed_files: int, limited_files: int) -> str:
    if missing_roots or failed_files > 0:
        return "blocked"
    if limited_files > 0:
        return "needs_review"
    return "ready_for_human_gate"


def _release_review_reasons(*, missing_roots: list[str], failed_files: int, limited_files: int) -> list[str]:
    reasons: list[str] = []
    if missing_roots:
        reasons.append(f"缺少样例根目录：{', '.join(missing_roots)}")
    if failed_files > 0:
        reasons.append(f"有 {failed_files} 个样例文件自动检查失败，需要修复或人工确认。")
    if limited_files > 0:
        reasons.append(f"有 {limited_files} 个样例文件只能做受限检查，需要人工查看原文件或渲染版式。")
    return reasons


def _review_issue(file: ReferenceCaseFormatFile) -> ReferenceCaseReviewIssue:
    return ReferenceCaseReviewIssue(
        relative_path=file.relative_path,
        root_name=file.root_name,
        file_name=file.file_name,
        workflow=file.workflow,
        format_family=file.format_family,
        inspection_status=file.inspection_status,
        layout_signature=file.layout_signature,
        error=file.error,
    )


def _parse_configured_roots(configured_roots: str | Iterable[str]) -> list[str]:
    if isinstance(configured_roots, str):
        candidates = configured_roots.replace(";", ",").split(",")
    else:
        candidates = list(configured_roots)
    return [candidate.strip() for candidate in candidates if candidate.strip()]


def _iter_case_files(root_path: Path) -> list[Path]:
    return sorted(
        (path for path in root_path.rglob("*") if path.is_file() and not path.name.startswith(".")),
        key=lambda path: path.as_posix(),
    )


def _case_file_entry(project_root: Path, root_name: str, path: Path) -> ReferenceCaseFile:
    extension = path.suffix.lower().lstrip(".") or "[no_ext]"
    relative_path = path.relative_to(project_root).as_posix()
    return ReferenceCaseFile(
        root_name=root_name,
        relative_path=relative_path,
        file_name=path.name,
        extension=extension,
        size_bytes=path.stat().st_size,
        workflow=_workflow_for_case_file(root_name, extension, relative_path),
    )


def _workflow_for_case_file(root_name: str, extension: str, relative_path: str) -> str:
    normalized_root = root_name.lower()
    if normalized_root == "pi":
        return "proforma_invoice_examples"
    if normalized_root == "inv":
        return "commercial_invoice_examples"
    if normalized_root == "contract attach":
        if extension in _SUPPLIER_ATTACHMENT_EXTENSIONS:
            return "supplier_attachment_examples"
        if extension == "xlsx":
            return "supplier_attachment_index"
    if normalized_root == "products":
        if extension in _PRODUCT_CATALOG_EXTENSIONS:
            return "product_catalog_examples"
        if extension in _IMAGE_EXTENSIONS or "/mu-kaiyue_photos/" in relative_path.lower():
            return "product_photo_examples"
        if extension in _PRODUCT_SUPPORT_EXTENSIONS:
            return "product_source_support"
    if normalized_root == "mark":
        return "shipping_mark_examples"
    if normalized_root == "docs":
        return "reference_support_docs"
    return "reference_examples"
