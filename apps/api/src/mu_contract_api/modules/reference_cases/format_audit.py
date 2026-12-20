from __future__ import annotations

import csv
import re
import struct
from collections import Counter, defaultdict
from pathlib import Path, PurePosixPath
from typing import Any

from docx import Document
from openpyxl import load_workbook
from sqlalchemy.orm import Session

from mu_contract_api.modules.reference_cases.schemas import (
    ReferenceCaseFile,
    ReferenceCaseFormatAudit,
    ReferenceCaseFormatFile,
    ReferenceCaseFormatPattern,
    ReferenceCasePathSignature,
)
from mu_contract_api.modules.reference_cases.service import (
    DEFAULT_REFERENCE_CASE_ROOTS,
    _case_file_entry,
    _iter_case_files,
    _parse_configured_roots,
    _persisted_reference_case_rows,
    _workflow_for_case_file,
)

_SPREADSHEET_EXTENSIONS = {"xlsx"}
_DOCX_EXTENSIONS = {"docx"}
_LEGACY_DOC_EXTENSIONS = {"doc"}
_PDF_EXTENSIONS = {"pdf"}
_IMAGE_EXTENSIONS = {"jpg", "jpeg", "png", "webp"}
_CSV_EXTENSIONS = {"csv"}
_TEXT_EXTENSIONS = {"md", "txt", "ps1"}
_OLE_COMPOUND_MAGIC = bytes.fromhex("d0cf11e0a1b11ae1")


def build_reference_case_format_audit(
    *,
    project_root: Path,
    configured_roots: str | list[str] = DEFAULT_REFERENCE_CASE_ROOTS,
    include_files: bool = False,
    limit: int = 50,
) -> ReferenceCaseFormatAudit:
    root_names = _parse_configured_roots(configured_roots)
    bounded_limit = max(0, min(limit, 500))
    project_root = project_root.resolve()

    missing_roots: list[str] = []
    entries: list[ReferenceCaseFormatFile] = []

    for root_name in root_names:
        root_path = (project_root / root_name).resolve()
        if not root_path.exists() or not root_path.is_dir():
            missing_roots.append(root_name)
            continue

        for path in _iter_case_files(root_path):
            if path.name.startswith("."):
                continue
            catalog_entry = _case_file_entry(project_root, root_name, path)
            entries.append(_inspect_case_file(catalog_entry, path))

    sorted_entries = sorted(entries, key=lambda entry: entry.relative_path)
    selected_entries = sorted_entries[:bounded_limit] if include_files else []
    status_counts = Counter(entry.inspection_status for entry in sorted_entries)
    family_counts = Counter(entry.format_family for entry in sorted_entries)
    workflow_counts = Counter(entry.workflow for entry in sorted_entries)

    return ReferenceCaseFormatAudit(
        configured_roots=root_names,
        missing_roots=missing_roots,
        total_files=len(sorted_entries),
        inspected_files=sum(
            count for status, count in status_counts.items() if status in {"inspected", "limited"}
        ),
        limited_files=status_counts.get("limited", 0),
        failed_files=status_counts.get("failed", 0),
        family_counts=dict(sorted(family_counts.items())),
        status_counts=dict(sorted(status_counts.items())),
        workflow_counts=dict(sorted(workflow_counts.items())),
        patterns=_build_patterns(sorted_entries),
        files=selected_entries,
        files_truncated=include_files and len(sorted_entries) > bounded_limit,
    )


def build_persisted_reference_case_format_audit(
    session: Session,
    *,
    configured_roots: str | list[str] = DEFAULT_REFERENCE_CASE_ROOTS,
    include_files: bool = False,
    limit: int = 50,
) -> ReferenceCaseFormatAudit:
    root_names = _parse_configured_roots(configured_roots)
    bounded_limit = max(0, min(limit, 500))
    rows = _persisted_reference_case_rows(session, root_names)
    roots_with_files = {root_name for root_name, *_ in rows}
    missing_roots = [root_name for root_name in root_names if root_name not in roots_with_files]
    entries: list[ReferenceCaseFormatFile] = []
    for root_name, storage_object, version, inspection in rows:
        extension = PurePosixPath(storage_object.storage_path).suffix.lower().lstrip(".") or "[no_ext]"
        details = inspection.details if inspection is not None else {}
        status = inspection.status if inspection is not None else "failed"
        entries.append(
            ReferenceCaseFormatFile(
                root_name=root_name,
                relative_path=storage_object.storage_path,
                file_name=version.file_name,
                extension=extension,
                workflow=str(details.get("workflow") or "").strip()
                or _workflow_for_case_file(root_name, extension, storage_object.storage_path),
                size_bytes=version.byte_size,
                format_family=str(details.get("format_family") or "unknown"),
                inspection_status=status,
                layout_signature=str(details.get("layout_signature") or "uninspected"),
                observations=(
                    dict(details.get("observations", {}))
                    if isinstance(details.get("observations", {}), dict)
                    else {}
                ),
                error=(
                    str(details["error"])
                    if details.get("error")
                    else inspection.safe_error_code
                    if inspection is not None
                    else "reference_case_inspection_missing"
                ),
            )
        )

    sorted_entries = sorted(entries, key=lambda entry: entry.relative_path)
    selected_entries = sorted_entries[:bounded_limit] if include_files else []
    status_counts = Counter(entry.inspection_status for entry in sorted_entries)
    family_counts = Counter(entry.format_family for entry in sorted_entries)
    workflow_counts = Counter(entry.workflow for entry in sorted_entries)
    return ReferenceCaseFormatAudit(
        configured_roots=root_names,
        missing_roots=missing_roots,
        total_files=len(sorted_entries),
        inspected_files=sum(
            count for status, count in status_counts.items() if status in {"inspected", "limited"}
        ),
        limited_files=status_counts.get("limited", 0),
        failed_files=status_counts.get("failed", 0),
        family_counts=dict(sorted(family_counts.items())),
        status_counts=dict(sorted(status_counts.items())),
        workflow_counts=dict(sorted(workflow_counts.items())),
        patterns=_build_patterns(sorted_entries),
        files=selected_entries,
        files_truncated=include_files and len(sorted_entries) > bounded_limit,
    )


def inspect_reference_case_paths(
    *,
    project_root: Path,
    configured_roots: str | list[str],
    relative_paths: list[str],
) -> list[ReferenceCasePathSignature]:
    project_root = project_root.resolve()
    root_names = _parse_configured_roots(configured_roots)
    configured_root_lookup = {root_name.lower(): root_name for root_name in root_names}
    return [
        _inspect_reference_case_path(
            project_root=project_root,
            configured_root_lookup=configured_root_lookup,
            raw_relative_path=relative_path,
        )
        for relative_path in relative_paths
    ]


def _inspect_reference_case_path(
    *,
    project_root: Path,
    configured_root_lookup: dict[str, str],
    raw_relative_path: str,
) -> ReferenceCasePathSignature:
    relative_path, parts, validation_error = _normalize_reference_case_path(raw_relative_path)
    if validation_error is not None:
        return ReferenceCasePathSignature(
            relative_path=relative_path,
            exists=False,
            configured=False,
            error=validation_error,
        )

    root_name = parts[0]
    configured_root = configured_root_lookup.get(root_name.lower())
    path = (project_root / relative_path).resolve()
    if not path.is_relative_to(project_root):
        return ReferenceCasePathSignature(
            relative_path=relative_path,
            exists=False,
            configured=bool(configured_root),
            root_name=root_name,
            error="reference path escapes project root",
        )
    if not path.exists():
        return ReferenceCasePathSignature(
            relative_path=relative_path,
            exists=False,
            configured=bool(configured_root),
            root_name=root_name,
            error="reference path was not found",
        )
    if not path.is_file():
        return ReferenceCasePathSignature(
            relative_path=relative_path,
            exists=False,
            configured=bool(configured_root),
            root_name=root_name,
            error="reference path is not a file",
        )
    if configured_root is None:
        return ReferenceCasePathSignature(
            relative_path=relative_path,
            exists=True,
            configured=False,
            root_name=root_name,
            file_name=path.name,
            extension=path.suffix.lower().lstrip(".") or "[no_ext]",
            size_bytes=path.stat().st_size,
            error="reference path root is not configured",
        )

    catalog_entry = _case_file_entry(project_root, configured_root, path)
    inspected = _inspect_case_file(catalog_entry, path)
    return ReferenceCasePathSignature(
        relative_path=inspected.relative_path,
        exists=True,
        configured=True,
        root_name=inspected.root_name,
        file_name=inspected.file_name,
        extension=inspected.extension,
        workflow=inspected.workflow,
        size_bytes=inspected.size_bytes,
        format_family=inspected.format_family,
        inspection_status=inspected.inspection_status,
        layout_signature=inspected.layout_signature,
        error=inspected.error,
    )


def _normalize_reference_case_path(raw_relative_path: str) -> tuple[str, list[str], str | None]:
    normalized = raw_relative_path.replace("\\", "/").strip()
    parts = [part for part in PurePosixPath(normalized).parts if part not in {"", "."}]
    relative_path = "/".join(parts)
    if not relative_path:
        return "", [], "reference path is required"
    if any(part == ".." for part in parts):
        return relative_path, parts, "reference path cannot contain parent segments"
    return relative_path, parts, None


def _inspect_case_file(entry: ReferenceCaseFile, path: Path) -> ReferenceCaseFormatFile:
    try:
        if entry.extension in _SPREADSHEET_EXTENSIONS:
            family, status, signature, observations = _inspect_xlsx(path)
        elif entry.extension in _DOCX_EXTENSIONS:
            family, status, signature, observations = _inspect_docx(path)
        elif entry.extension in _LEGACY_DOC_EXTENSIONS:
            family, status, signature, observations = _inspect_legacy_doc(path)
        elif entry.extension in _PDF_EXTENSIONS:
            family, status, signature, observations = _inspect_pdf(path)
        elif entry.extension in _IMAGE_EXTENSIONS:
            family, status, signature, observations = _inspect_image(path)
        elif entry.extension in _CSV_EXTENSIONS:
            family, status, signature, observations = _inspect_csv(path)
        elif entry.extension in _TEXT_EXTENSIONS:
            family, status, signature, observations = _inspect_text(path)
        else:
            family = "unknown"
            status = "limited"
            signature = f"unknown:extension={entry.extension}"
            observations = {"extension": entry.extension}
        error = None
    except Exception as exc:  # pragma: no cover - exercised by malformed real files.
        family = _family_for_extension(entry.extension)
        status = "failed"
        signature = f"failed:{entry.extension}:{exc.__class__.__name__}"
        observations = {}
        error = str(exc)

    return ReferenceCaseFormatFile(
        root_name=entry.root_name,
        relative_path=entry.relative_path,
        file_name=entry.file_name,
        extension=entry.extension,
        workflow=entry.workflow,
        size_bytes=entry.size_bytes,
        format_family=family,
        inspection_status=status,
        layout_signature=signature,
        observations=observations,
        error=error,
    )


def _inspect_xlsx(path: Path) -> tuple[str, str, str, dict[str, Any]]:
    workbook = load_workbook(path, read_only=False, data_only=False)
    sheet_summaries: list[dict[str, Any]] = []
    orientation_counts: Counter[str] = Counter()
    sheet_count = len(workbook.worksheets)
    max_row = 0
    max_column = 0
    merged_cell_count = 0
    formula_count = 0
    image_count = 0
    chart_count = 0
    table_count = 0
    print_area_count = 0
    hidden_gridline_count = 0
    style_ids: set[int] = set()

    for sheet in workbook.worksheets:
        max_row = max(max_row, sheet.max_row)
        max_column = max(max_column, sheet.max_column)
        merged_count = len(sheet.merged_cells.ranges)
        merged_cell_count += merged_count
        sheet_image_count = len(getattr(sheet, "_images", []))
        image_count += sheet_image_count
        sheet_chart_count = len(getattr(sheet, "_charts", []))
        chart_count += sheet_chart_count
        sheet_table_count = len(sheet.tables)
        table_count += sheet_table_count
        print_area = bool(sheet.print_area)
        if print_area:
            print_area_count += 1
        if sheet.sheet_view.showGridLines is False:
            hidden_gridline_count += 1

        orientation = sheet.page_setup.orientation or "unspecified"
        orientation_counts[orientation] += 1
        sheet_formula_count = 0
        non_empty_count = 0
        for row in sheet.iter_rows():
            for cell in row:
                if cell.value is None:
                    continue
                non_empty_count += 1
                style_ids.add(cell.style_id)
                if isinstance(cell.value, str) and cell.value.startswith("="):
                    formula_count += 1
                    sheet_formula_count += 1

        sheet_summaries.append(
            {
                "title": sheet.title,
                "max_row": sheet.max_row,
                "max_column": sheet.max_column,
                "non_empty_cell_count": non_empty_count,
                "formula_count": sheet_formula_count,
                "merged_cell_count": merged_count,
                "image_count": sheet_image_count,
                "chart_count": sheet_chart_count,
                "table_count": sheet_table_count,
                "print_area": print_area,
                "orientation": orientation,
                "paper_size": sheet.page_setup.paperSize,
                "fit_to_width": sheet.page_setup.fitToWidth,
                "fit_to_height": sheet.page_setup.fitToHeight,
                "custom_column_width_count": sum(
                    1 for dimension in sheet.column_dimensions.values() if dimension.width
                ),
                "custom_row_height_count": sum(
                    1 for dimension in sheet.row_dimensions.values() if dimension.height
                ),
            }
        )

    dominant_orientation = _dominant_key(orientation_counts)
    signature = (
        f"xlsx:sheets={sheet_count};max={max_row}x{max_column};"
        f"merged={_size_bucket(merged_cell_count)};images={_presence(image_count)};"
        f"formulas={_presence(formula_count)};orientation={dominant_orientation}"
    )
    return (
        "spreadsheet",
        "inspected",
        signature,
        {
            "sheet_count": sheet_count,
            "max_row": max_row,
            "max_column": max_column,
            "merged_cell_count": merged_cell_count,
            "formula_count": formula_count,
            "image_count": image_count,
            "chart_count": chart_count,
            "table_count": table_count,
            "print_area_count": print_area_count,
            "hidden_gridline_count": hidden_gridline_count,
            "style_count": len(style_ids),
            "orientation_counts": dict(sorted(orientation_counts.items())),
            "sheets": sheet_summaries,
        },
    )


def _inspect_docx(path: Path) -> tuple[str, str, str, dict[str, Any]]:
    document = Document(path)
    paragraph_count = len(document.paragraphs)
    table_count = len(document.tables)
    inline_shape_count = len(document.inline_shapes)
    section_count = len(document.sections)
    table_cell_count = sum(len(row.cells) for table in document.tables for row in table.rows)
    section_summaries = [
        {
            "page_width_twips": section.page_width.twips if section.page_width else None,
            "page_height_twips": section.page_height.twips if section.page_height else None,
            "left_margin_twips": section.left_margin.twips if section.left_margin else None,
            "right_margin_twips": section.right_margin.twips if section.right_margin else None,
            "top_margin_twips": section.top_margin.twips if section.top_margin else None,
            "bottom_margin_twips": section.bottom_margin.twips if section.bottom_margin else None,
        }
        for section in document.sections
    ]
    signature = (
        f"docx:sections={section_count};paragraphs={paragraph_count};tables={table_count};"
        f"images={_presence(inline_shape_count)};cells={_size_bucket(table_cell_count)}"
    )
    return (
        "word_docx",
        "inspected",
        signature,
        {
            "section_count": section_count,
            "paragraph_count": paragraph_count,
            "table_count": table_count,
            "table_cell_count": table_cell_count,
            "inline_shape_count": inline_shape_count,
            "sections": section_summaries,
        },
    )


def _inspect_legacy_doc(path: Path) -> tuple[str, str, str, dict[str, Any]]:
    prefix = path.read_bytes()[:8]
    is_compound = prefix == _OLE_COMPOUND_MAGIC
    signature = f"doc:legacy_word_binary;compound={int(is_compound)}"
    return (
        "legacy_word_doc",
        "limited",
        signature,
        {
            "compound_file_binary": is_compound,
            "parser_note": "Legacy .doc requires PDF rendering for visual layout review.",
        },
    )


def _inspect_pdf(path: Path) -> tuple[str, str, str, dict[str, Any]]:
    data = path.read_bytes()
    page_count = len(re.findall(rb"/Type\s*/Page\b", data))
    media_match = re.search(rb"/MediaBox\s*\[\s*0\s+0\s+([0-9.]+)\s+([0-9.]+)\s*\]", data)
    media_width = float(media_match.group(1)) if media_match else None
    media_height = float(media_match.group(2)) if media_match else None
    media_signature = (
        f"{media_width:g}x{media_height:g}" if media_width is not None and media_height is not None else "unknown"
    )
    signature = f"pdf:pages={page_count};media={media_signature}"
    return (
        "pdf",
        "inspected",
        signature,
        {
            "page_count_estimate": page_count,
            "media_width_points": media_width,
            "media_height_points": media_height,
        },
    )


def _inspect_image(path: Path) -> tuple[str, str, str, dict[str, Any]]:
    data = path.read_bytes()
    width, height = _image_dimensions(data)
    orientation = "landscape" if width >= height else "portrait"
    signature = f"image:{path.suffix.lower().lstrip('.')};{width}x{height};{orientation}"
    return (
        "image",
        "inspected",
        signature,
        {
            "pixel_width": width,
            "pixel_height": height,
            "orientation": orientation,
        },
    )


def _inspect_csv(path: Path) -> tuple[str, str, str, dict[str, Any]]:
    rows: list[list[str]] = []
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.reader(handle)
        for index, row in enumerate(reader):
            if index >= 50:
                break
            rows.append(row)
    column_count = max((len(row) for row in rows), default=0)
    signature = f"csv:columns={column_count};sample_rows={len(rows)}"
    return (
        "csv",
        "inspected",
        signature,
        {
            "sample_row_count": len(rows),
            "max_column_count": column_count,
            "header": rows[0] if rows else [],
        },
    )


def _inspect_text(path: Path) -> tuple[str, str, str, dict[str, Any]]:
    text = path.read_text(encoding="utf-8", errors="replace")
    lines = text.splitlines()
    heading_count = sum(1 for line in lines if line.lstrip().startswith("#"))
    signature = f"text:{path.suffix.lower().lstrip('.')};lines={_size_bucket(len(lines))};headings={heading_count}"
    return (
        "text",
        "inspected",
        signature,
        {
            "line_count": len(lines),
            "non_empty_line_count": sum(1 for line in lines if line.strip()),
            "heading_count": heading_count,
        },
    )


def _build_patterns(entries: list[ReferenceCaseFormatFile]) -> list[ReferenceCaseFormatPattern]:
    grouped: dict[tuple[str, str], list[ReferenceCaseFormatFile]] = defaultdict(list)
    for entry in entries:
        grouped[(entry.format_family, entry.layout_signature)].append(entry)

    patterns = [
        ReferenceCaseFormatPattern(
            format_family=family,
            layout_signature=signature,
            file_count=len(pattern_entries),
            examples=[entry.relative_path for entry in pattern_entries[:5]],
            workflow_counts=dict(sorted(Counter(entry.workflow for entry in pattern_entries).items())),
        )
        for (family, signature), pattern_entries in grouped.items()
    ]
    return sorted(patterns, key=lambda pattern: (-pattern.file_count, pattern.layout_signature))


def _image_dimensions(data: bytes) -> tuple[int, int]:
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return struct.unpack(">II", data[16:24])
    if data.startswith(b"\xff\xd8"):
        return _jpeg_dimensions(data)
    raise ValueError("unsupported image header")


def _jpeg_dimensions(data: bytes) -> tuple[int, int]:
    index = 2
    sof_markers = {
        0xC0,
        0xC1,
        0xC2,
        0xC3,
        0xC5,
        0xC6,
        0xC7,
        0xC9,
        0xCA,
        0xCB,
        0xCD,
        0xCE,
        0xCF,
    }
    while index < len(data) - 9:
        if data[index] != 0xFF:
            index += 1
            continue
        marker = data[index + 1]
        index += 2
        if marker in {0xD8, 0xD9}:
            continue
        if index + 2 > len(data):
            break
        segment_length = int.from_bytes(data[index : index + 2], "big")
        if marker in sof_markers:
            height = int.from_bytes(data[index + 3 : index + 5], "big")
            width = int.from_bytes(data[index + 5 : index + 7], "big")
            return width, height
        index += max(segment_length, 2)
    raise ValueError("missing jpeg dimensions")


def _family_for_extension(extension: str) -> str:
    if extension in _SPREADSHEET_EXTENSIONS:
        return "spreadsheet"
    if extension in _DOCX_EXTENSIONS:
        return "word_docx"
    if extension in _LEGACY_DOC_EXTENSIONS:
        return "legacy_word_doc"
    if extension in _PDF_EXTENSIONS:
        return "pdf"
    if extension in _IMAGE_EXTENSIONS:
        return "image"
    if extension in _CSV_EXTENSIONS:
        return "csv"
    if extension in _TEXT_EXTENSIONS:
        return "text"
    return "unknown"


def _dominant_key(counter: Counter[str]) -> str:
    if not counter:
        return "unspecified"
    return sorted(counter.items(), key=lambda item: (-item[1], item[0]))[0][0]


def _presence(value: int) -> str:
    return "yes" if value else "no"


def _size_bucket(value: int) -> str:
    if value == 0:
        return "0"
    if value <= 5:
        return str(value)
    if value <= 20:
        return "6-20"
    if value <= 100:
        return "21-100"
    return "100+"
