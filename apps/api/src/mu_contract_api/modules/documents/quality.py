from __future__ import annotations

from collections.abc import Iterable, Sequence
from io import BytesIO
from pathlib import Path
from typing import Any

from docx import Document
from docx.document import Document as DocxDocument
from docx.text.paragraph import Paragraph
from docx.text.run import Run
from openpyxl import load_workbook
from openpyxl.cell.cell import Cell
from openpyxl.styles import Font

from mu_contract_api.modules.documents.schemas import (
    DocumentQualityCheck,
    DocumentQualityIssue,
    DocumentQualityPreviewResult,
)

_TOTAL_MARKERS = ("total amount", "total", "合计", "小计")


class DocumentQualityError(ValueError):
    pass


def inspect_office_document_quality(
    *,
    file_name: str,
    content: bytes,
    required_font_name: str = "Arial",
    require_total_rows_bold: bool = True,
    require_images: bool = False,
    generated_file_id: str | None = None,
) -> DocumentQualityPreviewResult:
    extension = Path(file_name).suffix.casefold()
    if extension == ".xlsx":
        return _inspect_xlsx(
            file_name=file_name,
            content=content,
            required_font_name=required_font_name.strip() or "Arial",
            require_total_rows_bold=require_total_rows_bold,
            require_images=require_images,
            generated_file_id=generated_file_id,
        )
    if extension == ".docx":
        return _inspect_docx(
            file_name=file_name,
            content=content,
            required_font_name=required_font_name.strip() or "Arial",
            require_total_rows_bold=require_total_rows_bold,
            require_images=require_images,
            generated_file_id=generated_file_id,
        )
    if extension == ".pdf":
        return _inspect_pdf(
            file_name=file_name,
            content=content,
            generated_file_id=generated_file_id,
        )
    raise DocumentQualityError("只支持检查 .xlsx、.docx 和 .pdf 文件")


def _inspect_pdf(
    *,
    file_name: str,
    content: bytes,
    generated_file_id: str | None,
) -> DocumentQualityPreviewResult:
    if not content.startswith(b"%PDF"):
        return _unreadable_result(
            file_name=file_name,
            file_type="pdf",
            generated_file_id=generated_file_id,
            detail="文件头不是有效 PDF",
        )
    return DocumentQualityPreviewResult(
        status="pass",
        checks=[
            DocumentQualityCheck(
                check="PDF 文件",
                status="pass",
                message="正式 PDF 文件可读取；字体、合计行和图片规则由生成前的结构化渲染测试覆盖",
                count=1,
                details={"file_size": len(content)},
            )
        ],
        errors=[],
        warnings=[],
        next_actions=[],
        summary={
            "file_name": file_name,
            "generated_file_id": generated_file_id,
            "file_type": "pdf",
            "image_count": 0,
            "text_unit_count": 0,
            "total_row_count": 0,
            "visible_container_count": 1,
        },
    )


def _inspect_xlsx(
    *,
    file_name: str,
    content: bytes,
    required_font_name: str,
    require_total_rows_bold: bool,
    require_images: bool,
    generated_file_id: str | None,
) -> DocumentQualityPreviewResult:
    try:
        workbook = load_workbook(BytesIO(content), data_only=False)
    except Exception as exc:
        return _unreadable_result(
            file_name=file_name,
            file_type="xlsx",
            generated_file_id=generated_file_id,
            detail=str(exc),
        )

    visible_sheets = [sheet for sheet in workbook.worksheets if sheet.sheet_state == "visible"]
    image_count = sum(len(getattr(sheet, "_images", [])) for sheet in visible_sheets)
    text_cell_count = 0
    font_violations: list[dict[str, Any]] = []
    total_row_count = 0
    total_bold_violations: list[dict[str, Any]] = []

    for sheet in visible_sheets:
        for row in sheet.iter_rows():
            populated_cells = [cell for cell in row if _visible_text(cell.value)]
            if not populated_cells:
                continue
            row_text = " ".join(str(cell.value) for cell in populated_cells)
            for cell in populated_cells:
                text_cell_count += 1
                font_name = _xlsx_font_name(cell.font)
                if not _font_matches(font_name, required_font_name):
                    font_violations.append(
                        {
                            "sheet": sheet.title,
                            "cell": cell.coordinate,
                            "font": font_name or "",
                            "text": _trimmed_text(cell.value),
                        }
                    )
            if require_total_rows_bold and _contains_total_marker(row_text):
                total_row_count += 1
                unbold_cells = [
                    cell.coordinate for cell in populated_cells if not _xlsx_cell_is_bold(cell)
                ]
                if unbold_cells:
                    total_bold_violations.append(
                        {
                            "sheet": sheet.title,
                            "row": populated_cells[0].row,
                            "cells": unbold_cells,
                        }
                    )

    return _quality_result(
        file_name=file_name,
        file_type="xlsx",
        generated_file_id=generated_file_id,
        required_font_name=required_font_name,
        require_total_rows_bold=require_total_rows_bold,
        require_images=require_images,
        text_unit_count=text_cell_count,
        visible_container_count=len(visible_sheets),
        image_count=image_count,
        total_row_count=total_row_count,
        font_violations=font_violations,
        total_bold_violations=total_bold_violations,
    )


def _inspect_docx(
    *,
    file_name: str,
    content: bytes,
    required_font_name: str,
    require_total_rows_bold: bool,
    require_images: bool,
    generated_file_id: str | None,
) -> DocumentQualityPreviewResult:
    try:
        document = Document(BytesIO(content))
    except Exception as exc:
        return _unreadable_result(
            file_name=file_name,
            file_type="docx",
            generated_file_id=generated_file_id,
            detail=str(exc),
        )

    normal_font_name = _normal_style_font_name(document)
    font_violations: list[dict[str, Any]] = []
    total_bold_violations: list[dict[str, Any]] = []
    text_unit_count = 0
    total_row_count = 0

    for context, paragraph in _docx_paragraphs(document):
        visible_runs = _visible_runs(paragraph)
        if not visible_runs:
            continue
        paragraph_text = paragraph.text.strip()
        if not paragraph_text:
            continue
        for run in visible_runs:
            text_unit_count += 1
            font_name = _docx_run_font_name(run, paragraph, normal_font_name)
            if not _font_matches(font_name, required_font_name):
                font_violations.append(
                    {
                        "context": context,
                        "font": font_name or "",
                        "text": _trimmed_text(run.text),
                    }
                )
        if (
            require_total_rows_bold
            and not context.startswith("table:")
            and _contains_total_marker(paragraph_text)
        ):
            total_row_count += 1
            if any(not _docx_run_is_bold(run, paragraph) for run in visible_runs):
                total_bold_violations.append(
                    {"context": context, "text": _trimmed_text(paragraph_text)}
                )

    if require_total_rows_bold:
        for context, row_paragraphs in _docx_table_rows(document):
            row_text = " ".join(paragraph.text.strip() for paragraph in row_paragraphs)
            visible_row_runs = [
                (paragraph, run)
                for paragraph in row_paragraphs
                for run in _visible_runs(paragraph)
            ]
            if not row_text.strip() or not visible_row_runs:
                continue
            if _contains_total_marker(row_text):
                total_row_count += 1
                if any(
                    not _docx_run_is_bold(run, paragraph)
                    for paragraph, run in visible_row_runs
                ):
                    total_bold_violations.append(
                        {"context": context, "text": _trimmed_text(row_text)}
                    )

    image_count = _docx_image_count(document)
    return _quality_result(
        file_name=file_name,
        file_type="docx",
        generated_file_id=generated_file_id,
        required_font_name=required_font_name,
        require_total_rows_bold=require_total_rows_bold,
        require_images=require_images,
        text_unit_count=text_unit_count,
        visible_container_count=len(document.paragraphs) + sum(len(table.rows) for table in document.tables),
        image_count=image_count,
        total_row_count=total_row_count,
        font_violations=font_violations,
        total_bold_violations=total_bold_violations,
    )


def _quality_result(
    *,
    file_name: str,
    file_type: str,
    generated_file_id: str | None,
    required_font_name: str,
    require_total_rows_bold: bool,
    require_images: bool,
    text_unit_count: int,
    visible_container_count: int,
    image_count: int,
    total_row_count: int,
    font_violations: Sequence[dict[str, Any]],
    total_bold_violations: Sequence[dict[str, Any]],
) -> DocumentQualityPreviewResult:
    checks: list[DocumentQualityCheck] = []
    errors: list[DocumentQualityIssue] = []
    warnings: list[DocumentQualityIssue] = []

    if font_violations:
        _add_error(
            checks=checks,
            errors=errors,
            check="字体",
            message=f"存在不是 {required_font_name} 的可见文本",
            next_action=f"打开文件，把客户可见文字统一改成 {required_font_name}。",
            details={"violations": list(font_violations[:20]), "violation_count": len(font_violations)},
        )
    else:
        checks.append(
            DocumentQualityCheck(
                check="字体",
                status="pass",
                message=f"可见文本字体均为 {required_font_name}",
                count=text_unit_count,
            )
        )

    if require_total_rows_bold:
        if total_bold_violations:
            _add_error(
                checks=checks,
                errors=errors,
                check="合计行加粗",
                message="Total/合计/小计 行没有全部加粗",
                next_action="把 Total/TOTAL/合计/小计 所在行全部加粗。",
                details={
                    "violations": list(total_bold_violations[:20]),
                    "violation_count": len(total_bold_violations),
                },
            )
        else:
            checks.append(
                DocumentQualityCheck(
                    check="合计行加粗",
                    status="pass",
                    message="Total/TOTAL/合计/小计 行已加粗",
                    count=total_row_count,
                )
            )

    if require_images:
        if image_count <= 0:
            _add_error(
                checks=checks,
                errors=errors,
                check="图片嵌入",
                message="文件里没有检测到嵌入图片",
                next_action="补充真实产品图、唛头图或签章图片，不能只显示文件名。",
                details={"image_count": image_count},
            )
        else:
            checks.append(
                DocumentQualityCheck(
                    check="图片嵌入",
                    status="pass",
                    message="已检测到嵌入图片",
                    count=image_count,
                )
            )

    next_actions = _next_actions(errors, warnings)
    return DocumentQualityPreviewResult(
        status="needs_attention" if errors else "pass",
        checks=checks,
        errors=errors,
        warnings=warnings,
        next_actions=next_actions,
        summary={
            "file_name": file_name,
            "generated_file_id": generated_file_id,
            "file_type": file_type,
            "required_font_name": required_font_name,
            "visible_container_count": visible_container_count,
            "text_unit_count": text_unit_count,
            "total_row_count": total_row_count,
            "image_count": image_count,
        },
    )


def _unreadable_result(
    *,
    file_name: str,
    file_type: str,
    generated_file_id: str | None,
    detail: str,
) -> DocumentQualityPreviewResult:
    issue = DocumentQualityIssue(
        check="文件读取",
        message="文件无法读取",
        next_action="重新生成文件或检查上传内容是否为有效 Office/PDF 文件。",
        details={"detail": detail},
    )
    return DocumentQualityPreviewResult(
        status="needs_attention",
        checks=[
            DocumentQualityCheck(
                check="文件读取",
                status="error",
                message="文件无法读取",
                count=1,
                details={"detail": detail},
            )
        ],
        errors=[issue],
        warnings=[],
        next_actions=[issue.next_action],
        summary={
            "file_name": file_name,
            "generated_file_id": generated_file_id,
            "file_type": file_type,
            "image_count": 0,
            "text_unit_count": 0,
            "total_row_count": 0,
            "visible_container_count": 0,
        },
    )


def _add_error(
    *,
    checks: list[DocumentQualityCheck],
    errors: list[DocumentQualityIssue],
    check: str,
    message: str,
    next_action: str,
    details: dict[str, Any],
) -> None:
    checks.append(
        DocumentQualityCheck(
            check=check,
            status="error",
            message=message,
            count=int(details.get("violation_count", details.get("image_count", 1))),
            details=details,
        )
    )
    errors.append(
        DocumentQualityIssue(
            check=check,
            message=message,
            next_action=next_action,
            details=details,
        )
    )


def _next_actions(
    errors: Iterable[DocumentQualityIssue],
    warnings: Iterable[DocumentQualityIssue],
) -> list[str]:
    actions: list[str] = []
    seen: set[str] = set()
    for issue in [*errors, *warnings]:
        if issue.next_action not in seen:
            seen.add(issue.next_action)
            actions.append(issue.next_action)
    return actions


def _visible_text(value: Any) -> bool:
    return value is not None and str(value).strip() != ""


def _trimmed_text(value: Any, *, limit: int = 80) -> str:
    text = str(value).strip().replace("\n", " ")
    return text if len(text) <= limit else f"{text[: limit - 1]}..."


def _contains_total_marker(text: str) -> bool:
    normalized = text.casefold()
    return any(marker in normalized for marker in _TOTAL_MARKERS)


def _xlsx_font_name(font: Font | None) -> str | None:
    if font is None:
        return None
    return font.name


def _xlsx_cell_is_bold(cell: Cell) -> bool:
    return bool(cell.font and cell.font.bold)


def _font_matches(actual: str | None, expected: str) -> bool:
    return (actual or "").casefold() == expected.casefold()


def _docx_paragraphs(document: DocxDocument) -> Iterable[tuple[str, Paragraph]]:
    for index, paragraph in enumerate(document.paragraphs, start=1):
        yield f"paragraph:{index}", paragraph
    for table_index, table in enumerate(document.tables, start=1):
        for row_index, row in enumerate(table.rows, start=1):
            for cell_index, cell in enumerate(row.cells, start=1):
                for paragraph_index, paragraph in enumerate(cell.paragraphs, start=1):
                    yield (
                        f"table:{table_index}:row:{row_index}:cell:{cell_index}:paragraph:{paragraph_index}",
                        paragraph,
                    )


def _docx_table_rows(document: DocxDocument) -> Iterable[tuple[str, list[Paragraph]]]:
    for table_index, table in enumerate(document.tables, start=1):
        for row_index, row in enumerate(table.rows, start=1):
            paragraphs = [
                paragraph
                for cell in row.cells
                for paragraph in cell.paragraphs
            ]
            yield f"table:{table_index}:row:{row_index}", paragraphs


def _visible_runs(paragraph: Paragraph) -> list[Run]:
    return [run for run in paragraph.runs if run.text.strip()]


def _docx_run_font_name(run: Run, paragraph: Paragraph, normal_font_name: str | None) -> str | None:
    if run.font.name:
        return run.font.name
    if paragraph.style is not None and paragraph.style.font.name:
        return paragraph.style.font.name
    return normal_font_name


def _docx_run_is_bold(run: Run, paragraph: Paragraph) -> bool:
    if run.bold is not None:
        return bool(run.bold)
    if paragraph.style is not None and paragraph.style.font.bold is not None:
        return bool(paragraph.style.font.bold)
    return False


def _normal_style_font_name(document: DocxDocument) -> str | None:
    try:
        normal_style = document.styles["Normal"]
    except KeyError:
        return None
    return normal_style.font.name


def _docx_image_count(document: DocxDocument) -> int:
    return sum(1 for rel in document.part.rels.values() if "image" in rel.reltype)
