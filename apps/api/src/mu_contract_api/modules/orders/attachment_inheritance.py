"""Pure attachment inheritance: preserve maintained values and refresh linked fields."""
from copy import deepcopy
from dataclasses import dataclass, field
from typing import Any

from pydantic import ValidationError

from mu_contract_api.modules.orders.schemas import (
    ContractAttachmentFromPurchaseOrderOutput,
    ContractAttachmentProductGroup,
    ContractAttachmentRequirementRow,
    ContractAttachmentSpecificationLine,
)
from mu_contract_api.modules.orders.snapshot_edits import _edited_field_key, _unique_texts

ATTACHMENT_SOURCE_BASELINE_GROUP_KEYS = (
    "packing_text",
    "quality_text",
    "side_mark_text",
    "other_requirements",
    "mark_text",
    "mark_image_path",
)


ATTACHMENT_SOURCE_BASELINE_LINE_REQUIREMENTS_KEY = "line.requirements"


CONTRACT_ATTACHMENT_REFRESH_GROUP_FIELDS = (
    "factory",
    "product_name",
    "product_category",
    "delivery_date",
    "delivery_place",
    "color_quantity_note",
    "show_color_quantity_note",
    "mark_text",
    "mark_image_path",
    "mark_image_paths",
    "side_mark_image_path",
    "side_mark_text",
    "side_mark_candidates",
    "side_mark_image_candidates",
    "total_quantity",
    "unit",
    "subtotal_text",
    "packing_text",
    "packing_image_paths",
    "quality_text",
    "other_requirements",
)


CONTRACT_ATTACHMENT_REFRESH_LINE_FIELDS = (
    "purchase_order_no",
    "order_no",
    "specification",
    "chinese_packing",
    "quantity",
    "unit",
    "outer_count",
    "mark",
    "mark_image_path",
    "image_paths",
    "image_urls",
    "requirements",
    "color_detail",
    "subtotal_text",
    "moq_remark",
    "estimated_gross_weight",
    "estimated_net_weight",
    "source_pi_sequence",
    "readded_at",
)


CONTRACT_ATTACHMENT_REFRESH_GROUP_FIELD_LABELS = {
    "factory": "工厂",
    "product_name": "产品名称",
    "product_category": "品类",
    "delivery_date": "交货期",
    "delivery_place": "交货地点",
    "color_quantity_note": "颜色数量说明",
    "show_color_quantity_note": "颜色数量显示",
    "mark_text": "主唛文字",
    "mark_image_path": "主唛图片",
    "mark_image_paths": "主唛图片",
    "side_mark_image_path": "侧唛图片",
    "side_mark_text": "侧唛文字",
    "side_mark_candidates": "侧唛选项",
    "side_mark_image_candidates": "侧唛图片选项",
    "total_quantity": "合计数量",
    "unit": "单位",
    "subtotal_text": "小计",
    "packing_text": "包装",
    "packing_image_paths": "包装图片",
    "quality_text": "品质",
    "other_requirements": "七、其他要求",
}


CONTRACT_ATTACHMENT_REFRESH_LINE_FIELD_LABELS = {
    "purchase_order_no": "采购订单号",
    "order_no": "ORDER NO",
    "specification": "中文规格",
    "chinese_packing": "中文包装",
    "quantity": "数量",
    "unit": "单位",
    "outer_count": "外箱数",
    "mark": "唛头",
    "mark_image_path": "唛头图片",
    "image_paths": "产品图片",
    "image_urls": "产品图片",
    "requirements": "产品要求",
    "color_detail": "颜色清单",
    "subtotal_text": "小计",
    "moq_remark": "MOQ 说明",
    "estimated_gross_weight": "预估毛重",
    "estimated_net_weight": "预估净重",
    "source_pi_sequence": "PI 行序号",
    "readded_at": "重新排入时间",
}


@dataclass(slots=True)
class _ContractAttachmentRefreshStats:
    updated_fields: int = 0
    preserved_fields: int = 0
    updated_field_labels: list[str] = field(default_factory=list)
    preserved_field_labels: list[str] = field(default_factory=list)

    def add(self, other: "_ContractAttachmentRefreshStats") -> None:
        self.updated_fields += other.updated_fields
        self.preserved_fields += other.preserved_fields
        self.updated_field_labels = _unique_texts([*self.updated_field_labels, *other.updated_field_labels])
        self.preserved_field_labels = _unique_texts([*self.preserved_field_labels, *other.preserved_field_labels])

    def add_updated(self, label: str) -> None:
        self.updated_fields += 1
        self.updated_field_labels = _unique_texts([*self.updated_field_labels, label])

    def add_preserved(self, label: str) -> None:
        self.preserved_fields += 1
        self.preserved_field_labels = _unique_texts([*self.preserved_field_labels, label])


def _draft_with_preserved_source_baselines(
    draft: ContractAttachmentFromPurchaseOrderOutput,
    *,
    existing_payload: dict[str, Any] | None = None,
) -> ContractAttachmentFromPurchaseOrderOutput:
    existing_baselines = _source_baselines_by_line_signature(existing_payload)
    groups: list[ContractAttachmentProductGroup] = []
    changed = False
    for group in draft.groups:
        incoming_baseline = group.source_baseline if isinstance(group.source_baseline, dict) else {}
        baseline = incoming_baseline or existing_baselines.get(_contract_attachment_group_line_signature(group))
        normalized = _normalize_contract_attachment_source_baseline(baseline, fallback_group=group)
        if normalized != group.source_baseline:
            changed = True
            groups.append(group.model_copy(update={"source_baseline": normalized}))
        else:
            groups.append(group)
    return draft.model_copy(update={"groups": groups}) if changed else draft


def _contract_attachment_group_with_refreshed_links(
    group: ContractAttachmentProductGroup,
    *,
    fresh_group: ContractAttachmentProductGroup,
) -> tuple[ContractAttachmentProductGroup, _ContractAttachmentRefreshStats]:
    stats = _ContractAttachmentRefreshStats()
    updates: dict[str, Any] = {}
    for key in CONTRACT_ATTACHMENT_REFRESH_GROUP_FIELDS:
        current_value = getattr(group, key)
        fresh_value = getattr(fresh_group, key)
        label = CONTRACT_ATTACHMENT_REFRESH_GROUP_FIELD_LABELS[key]
        if _attachment_group_field_is_maintained(group, key):
            if current_value != fresh_value:
                stats.add_preserved(label)
            continue
        if current_value != fresh_value:
            updates[key] = fresh_value
            stats.add_updated(label)

    fresh_lines_by_id = {line.line_id: line for line in fresh_group.lines if line.line_id}
    updated_lines: list[ContractAttachmentSpecificationLine] = []
    lines_changed = False
    for line in group.lines:
        fresh_line = fresh_lines_by_id.get(line.line_id)
        if fresh_line is None:
            updated_lines.append(line)
            continue
        line_updates: dict[str, Any] = {}
        for key in CONTRACT_ATTACHMENT_REFRESH_LINE_FIELDS:
            current_value = getattr(line, key)
            fresh_value = getattr(fresh_line, key)
            label = CONTRACT_ATTACHMENT_REFRESH_LINE_FIELD_LABELS[key]
            if _attachment_line_field_is_maintained(group, line, key):
                if current_value != fresh_value:
                    stats.add_preserved(label)
                continue
            if current_value != fresh_value:
                line_updates[key] = fresh_value
                stats.add_updated(label)
        updated_line = line.model_copy(update=line_updates) if line_updates else line
        lines_changed = lines_changed or updated_line != line
        updated_lines.append(updated_line)
    if lines_changed:
        updates["lines"] = updated_lines
    updates["source_baseline"] = _contract_attachment_group_source_baseline(fresh_group)
    refreshed = group.model_copy(update=updates)
    return refreshed, stats


def _attachment_field_is_edited(fields: list[str], field_key: str) -> bool:
    normalized = _edited_field_key(field_key)
    return bool(normalized and normalized in {_edited_field_key(field) for field in fields})


def _attachment_group_field_is_maintained(group: ContractAttachmentProductGroup, field_key: str) -> bool:
    if _attachment_field_is_edited(group.edited_fields, field_key):
        return True
    baseline = group.source_baseline or {}
    if field_key not in baseline:
        return False
    current_value = getattr(group, field_key)
    if field_key == "other_requirements":
        return not _baseline_requirements_equal(current_value, baseline[field_key])
    return not _baseline_text_equal(current_value, baseline[field_key])


def _attachment_line_field_is_maintained(
    group: ContractAttachmentProductGroup,
    line: ContractAttachmentSpecificationLine,
    field_key: str,
) -> bool:
    if _attachment_field_is_edited(line.edited_fields, field_key):
        return True
    if field_key != "requirements" or not line.line_id:
        return False
    baseline_by_line_id = _baseline_line_requirements_by_line_id(group.source_baseline or {})
    if line.line_id not in baseline_by_line_id:
        return False
    return not _baseline_requirements_equal(line.requirements, baseline_by_line_id[line.line_id])


def _contract_attachment_group_source_baseline(
    group: ContractAttachmentProductGroup,
    *,
    field_sources: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if field_sources is None and isinstance(group.source_baseline, dict):
        existing_sources = group.source_baseline.get("field_sources")
        field_sources = existing_sources if isinstance(existing_sources, dict) else {}
    return {
        "packing_text": _baseline_text_value(group.packing_text),
        "quality_text": _baseline_text_value(group.quality_text),
        "side_mark_text": _baseline_text_value(group.side_mark_text),
        "mark_text": _baseline_text_value(group.mark_text),
        "mark_image_path": _baseline_text_value(group.mark_image_path),
        "mark_image_paths": [_baseline_text_value(path) for path in group.mark_image_paths if _baseline_text_value(path)],
        "other_requirements": _requirements_baseline_payload(group.other_requirements),
        ATTACHMENT_SOURCE_BASELINE_LINE_REQUIREMENTS_KEY: {
            line.line_id: _requirements_baseline_payload(line.requirements)
            for line in group.lines
            if line.line_id
        },
        "field_sources": deepcopy(field_sources or {}),
    }


def _normalize_contract_attachment_source_baseline(
    baseline: dict[str, Any] | None,
    *,
    fallback_group: ContractAttachmentProductGroup,
) -> dict[str, Any]:
    fallback = _contract_attachment_group_source_baseline(fallback_group)
    source = baseline if isinstance(baseline, dict) else {}
    normalized = {
        "packing_text": _baseline_text_value(source.get("packing_text", fallback["packing_text"])),
        "quality_text": _baseline_text_value(source.get("quality_text", fallback["quality_text"])),
        "side_mark_text": _baseline_text_value(source.get("side_mark_text", fallback["side_mark_text"])),
        "mark_text": _baseline_text_value(source.get("mark_text", fallback["mark_text"])),
        "mark_image_path": _baseline_text_value(source.get("mark_image_path", fallback["mark_image_path"])),
        "mark_image_paths": _unique_texts(
            _baseline_text_value(path)
            for path in (
                source.get("mark_image_paths", fallback["mark_image_paths"])
                if isinstance(source.get("mark_image_paths", fallback["mark_image_paths"]), list)
                else [source.get("mark_image_paths", fallback["mark_image_paths"])]
            )
        ),
        "other_requirements": _requirements_baseline_payload(
            source.get("other_requirements", fallback["other_requirements"])
        ),
    }
    raw_line_requirements = source.get(ATTACHMENT_SOURCE_BASELINE_LINE_REQUIREMENTS_KEY)
    line_requirements: dict[str, list[dict[str, Any]]] = {}
    fallback_line_requirements = fallback[ATTACHMENT_SOURCE_BASELINE_LINE_REQUIREMENTS_KEY]
    if isinstance(raw_line_requirements, dict):
        for line_id, requirements in raw_line_requirements.items():
            line_requirements[str(line_id)] = _requirements_baseline_payload(requirements)
    for line_id, requirements in fallback_line_requirements.items():
        line_requirements.setdefault(line_id, requirements)
    normalized[ATTACHMENT_SOURCE_BASELINE_LINE_REQUIREMENTS_KEY] = line_requirements
    raw_field_sources = source.get("field_sources", fallback.get("field_sources", {}))
    normalized["field_sources"] = deepcopy(raw_field_sources) if isinstance(raw_field_sources, dict) else {}
    return normalized


def _source_baselines_by_line_signature(
    draft_payload: dict[str, Any] | None,
) -> dict[tuple[str, ...], dict[str, Any]]:
    if not isinstance(draft_payload, dict):
        return {}
    groups = draft_payload.get("groups")
    if not isinstance(groups, list):
        return {}
    baselines: dict[tuple[str, ...], dict[str, Any]] = {}
    for group in groups:
        if not isinstance(group, dict):
            continue
        baseline = group.get("source_baseline")
        if not isinstance(baseline, dict) or not baseline:
            continue
        signature = _contract_attachment_payload_group_line_signature(group)
        if signature:
            baselines[signature] = baseline
    return baselines


def _contract_attachment_group_line_signature(group: ContractAttachmentProductGroup) -> tuple[str, ...]:
    return tuple(sorted(_unique_texts(line.line_id for line in group.lines if line.line_id)))


def _contract_attachment_payload_group_line_signature(group: dict[str, Any]) -> tuple[str, ...]:
    lines = group.get("lines")
    if not isinstance(lines, list):
        return ()
    return tuple(
        sorted(
            _unique_texts(
                str(line.get("line_id") or "")
                for line in lines
                if isinstance(line, dict) and str(line.get("line_id") or "").strip()
            )
        )
    )


def _baseline_text_value(value: object) -> str:
    return str(value if value is not None else "")


def _baseline_text_equal(current: object, baseline: object) -> bool:
    return _baseline_text_value(current) == _baseline_text_value(baseline)


def _baseline_requirements_equal(current: object, baseline: object) -> bool:
    return _requirements_baseline_payload(current) == _requirements_baseline_payload(baseline)


def _baseline_line_requirements_by_line_id(baseline: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    raw = baseline.get(ATTACHMENT_SOURCE_BASELINE_LINE_REQUIREMENTS_KEY)
    if not isinstance(raw, dict):
        return {}
    return {str(line_id): _requirements_baseline_payload(requirements) for line_id, requirements in raw.items()}


def _requirements_baseline_payload(value: object) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        return []
    rows: list[dict[str, Any]] = []
    for item in value:
        try:
            row = (
                item
                if isinstance(item, ContractAttachmentRequirementRow)
                else ContractAttachmentRequirementRow.model_validate(item)
            )
        except (ValidationError, TypeError, ValueError):
            row = ContractAttachmentRequirementRow(text=str(item))
        if row.text.strip():
            rows.append(row.model_dump(mode="json"))
    return rows
