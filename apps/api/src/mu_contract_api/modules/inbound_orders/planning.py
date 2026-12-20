from __future__ import annotations

from dataclasses import replace
from decimal import Decimal
import hashlib
import json
import re
from typing import Any, Sequence

from mu_contract_api.modules.inbound_orders.schemas import (
    InboundOrderDocumentPlan,
    InboundOrderPlan,
    InboundOrderPlanIssue,
    InboundOrderSettingsSnapshot,
    InboundOrderSourceRow,
    InboundOrderTriggerKind,
)
from mu_contract_api.modules.orders.attachment_grouping import (
    AttachmentGroupSignature,
    attachment_group_signatures_are_compatible,
    merge_attachment_group_signatures,
)


_UNSAFE_FILE_NAME = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_MAX_FILE_NAME_BYTES = 240
_MAX_FILE_NAME_CHARACTERS = 255


def plan_inbound_orders(
    rows: Sequence[InboundOrderSourceRow],
    *,
    settings: InboundOrderSettingsSnapshot,
    template_version: str,
    trigger_kind: InboundOrderTriggerKind,
    trigger_id: str,
) -> InboundOrderPlan:
    normalized_rows = tuple(_normalize_row(row) for row in rows)
    if trigger_kind == "worklist_child":
        # Row actions group by the displayed inbound fields, not attachment terms.
        normalized_rows = tuple(replace(
            row, attachment_signature=AttachmentGroupSignature(
                packing_text="", quality_text="", other_requirements=(),
            ),
        ) for row in normalized_rows)
    issues: list[InboundOrderPlanIssue] = []
    eligible_rows: list[InboundOrderSourceRow] = []
    for row in normalized_rows:
        if row.cartons > 0 and not row.force_completed:
            eligible_rows.append(row)
            for code, label, value in (
                ("missing_factory", "工厂", row.factory),
                ("missing_category", "品类名称", row.category),
                ("missing_order_no", "ORDER NO", row.order_no),
            ):
                if not value:
                    issues.append(
                        InboundOrderPlanIssue(
                            code=code,
                            message=f"第 {row.source_row_id} 行未填写{label}",
                            order_no=row.order_no,
                            source_row_ids=(row.source_row_id,),
                        )
                    )
        elif row.force_completed and trigger_kind != "worklist_parent":
            issues.append(
                InboundOrderPlanIssue(
                    code="force_completed",
                    message=f"ORDER NO {row.order_no or '未填写'} 已强制完成，无法生成进仓单",
                    order_no=row.order_no,
                    source_row_ids=(row.source_row_id,),
                )
            )
        elif trigger_kind in ("worklist_child", "import", "manual"):
            issues.append(
                InboundOrderPlanIssue(
                    code="zero_cartons",
                    message=f"ORDER NO {row.order_no or '未填写'} 当前剩余外箱数为 0，无法生成进仓单",
                    order_no=row.order_no,
                    source_row_ids=(row.source_row_id,),
                )
            )

    if trigger_kind == "worklist_parent" and not eligible_rows:
        issues.append(
            InboundOrderPlanIssue(
                code="no_eligible_rows",
                message="该配货母行当前没有剩余外箱数大于 0 的可生成行",
                source_row_ids=tuple(row.source_row_id for row in normalized_rows),
            )
        )

    buckets: list[_Bucket] = []
    for row in eligible_rows:
        bucket = next(
            (
                candidate
                for candidate in buckets
                if candidate.factory == row.factory
                and candidate.category == row.category
                and candidate.order_no == row.order_no
                and attachment_group_signatures_are_compatible(
                    candidate.attachment_signature,
                    row.attachment_signature,
                )
            ),
            None,
        )
        if bucket is None:
            buckets.append(_Bucket.from_row(row))
        else:
            bucket.add(row)

    documents = [_document_from_bucket(bucket, settings) for bucket in buckets]
    for bucket in buckets:
        issues.extend(_validate_bucket(bucket))

    documents, filename_issues = _resolve_file_names(documents)
    issues.extend(filename_issues)
    payload = {
        "trigger_kind": trigger_kind,
        "trigger_id": _text(trigger_id),
        "template_version": _text(template_version),
        "settings": {
            "salesperson": _text(settings.salesperson),
            "contact_phone": _text(settings.contact_phone),
        },
        "rows": [_row_payload(row) for row in sorted(normalized_rows, key=lambda item: item.source_row_id)],
        # The attachment merge is intentionally performed in source order. Include the
        # resolved documents so a source-order change cannot reuse a stale preview
        # fingerprint when it changes bucket membership or collision-resolved names.
        "documents": [_document_payload(document) for document in documents],
    }
    return InboundOrderPlan(
        fingerprint=_fingerprint(payload),
        trigger_kind=trigger_kind,
        trigger_id=_text(trigger_id),
        template_version=_text(template_version),
        source_row_count=len(normalized_rows),
        documents=tuple(documents),
        issues=tuple(issues),
    )


class _Bucket:
    def __init__(self, row: InboundOrderSourceRow) -> None:
        self.factory = row.factory
        self.category = row.category
        self.order_no = row.order_no
        self.cartons = row.cartons
        self.source_row_ids = [row.source_row_id]
        self.purchase_contract_nos = {row.purchase_contract_no} if row.purchase_contract_no else set()
        self.marks = {row.mark} if row.mark else set()
        self.attachment_signature = row.attachment_signature
        self.plate_numbers = {row.plate_number} if row.plate_number else set()
        self.driver_phones = {row.driver_phone} if row.driver_phone else set()
        self.sender_factories = {row.sender_factory} if row.sender_factory else set()

    @classmethod
    def from_row(cls, row: InboundOrderSourceRow) -> _Bucket:
        return cls(row)

    def add(self, row: InboundOrderSourceRow) -> None:
        self.cartons += row.cartons
        self.source_row_ids.append(row.source_row_id)
        if row.purchase_contract_no:
            self.purchase_contract_nos.add(row.purchase_contract_no)
        if row.mark:
            self.marks.add(row.mark)
        if row.plate_number:
            self.plate_numbers.add(row.plate_number)
        if row.driver_phone:
            self.driver_phones.add(row.driver_phone)
        if row.sender_factory:
            self.sender_factories.add(row.sender_factory)
        self.attachment_signature = merge_attachment_group_signatures(
            self.attachment_signature,
            row.attachment_signature,
        )


def _validate_bucket(bucket: _Bucket) -> list[InboundOrderPlanIssue]:
    output: list[InboundOrderPlanIssue] = []
    row_ids = tuple(bucket.source_row_ids)
    if not bucket.purchase_contract_nos:
        output.append(
            InboundOrderPlanIssue(
                code="missing_purchase_contract_no",
                message=f"ORDER NO {bucket.order_no or '未填写'} 未填写采购合同号，无法生成进仓单",
                order_no=bucket.order_no,
                source_row_ids=row_ids,
            )
        )
    elif len(bucket.purchase_contract_nos) > 1:
        output.append(
            InboundOrderPlanIssue(
                code="multiple_purchase_contract_nos",
                message=f"ORDER NO {bucket.order_no or '未填写'} 对应多个采购合同号，无法生成进仓单",
                order_no=bucket.order_no,
                source_row_ids=row_ids,
            )
        )
    if len(bucket.marks) > 1:
        output.append(
            InboundOrderPlanIssue(
                code="multiple_marks",
                message=f"ORDER NO {bucket.order_no or '未填写'} 对应多个不同唛头，无法生成进仓单",
                order_no=bucket.order_no,
                source_row_ids=row_ids,
            )
        )
    for values, code, label in (
        (bucket.plate_numbers, "multiple_plate_numbers", "车牌号"),
        (bucket.driver_phones, "multiple_driver_phones", "司机电话"),
        (bucket.sender_factories, "multiple_sender_factories", "送货工厂"),
    ):
        if len(values) > 1:
            output.append(
                InboundOrderPlanIssue(
                    code=code,
                    message=f"ORDER NO {bucket.order_no or '未填写'} 对应多个不同{label}，无法生成进仓单",
                    order_no=bucket.order_no,
                    source_row_ids=row_ids,
                )
            )
    return output


def _document_from_bucket(
    bucket: _Bucket,
    settings: InboundOrderSettingsSnapshot,
) -> InboundOrderDocumentPlan:
    inbound_number = _single_value(bucket.purchase_contract_nos)
    values = {
        "source_row_ids": sorted(bucket.source_row_ids),
        "factory": bucket.factory,
        "category": bucket.category,
        "order_no": bucket.order_no,
        "inbound_number": inbound_number,
        "cartons": _decimal_text(bucket.cartons),
        "mark": _single_value(bucket.marks),
        "attachment_signature": _signature_payload(bucket.attachment_signature),
        "salesperson": _text(settings.salesperson),
        "contact_phone": _text(settings.contact_phone),
        "plate_number": _single_value(bucket.plate_numbers),
        "driver_phone": _single_value(bucket.driver_phones),
        "sender_factory": _single_value(bucket.sender_factories),
    }
    return InboundOrderDocumentPlan(
        fingerprint=_fingerprint(values),
        source_row_ids=tuple(bucket.source_row_ids),
        factory=bucket.factory,
        category=bucket.category,
        order_no=bucket.order_no,
        inbound_number=inbound_number,
        cartons=bucket.cartons,
        mark=_single_value(bucket.marks),
        attachment_signature=bucket.attachment_signature,
        salesperson=_text(settings.salesperson),
        contact_phone=_text(settings.contact_phone),
        plate_number=_single_value(bucket.plate_numbers),
        driver_phone=_single_value(bucket.driver_phones),
        sender_factory=_single_value(bucket.sender_factories),
        file_name=_file_name(bucket.factory, bucket.order_no, inbound_number),
    )


def _resolve_file_names(
    documents: list[InboundOrderDocumentPlan],
) -> tuple[list[InboundOrderDocumentPlan], list[InboundOrderPlanIssue]]:
    default_counts: dict[str, int] = {}
    for document in documents:
        default_counts[document.file_name.casefold()] = default_counts.get(document.file_name.casefold(), 0) + 1
    resolved = [
        replace(
            document,
            file_name=_file_name(
                document.factory,
                document.order_no,
                document.inbound_number,
                category=document.category,
            ),
        )
        if default_counts[document.file_name.casefold()] > 1
        else document
        for document in documents
    ]
    unique: list[InboundOrderDocumentPlan] = []
    seen: set[str] = set()
    for document in resolved:
        file_name = document.file_name
        sequence = 2
        while file_name.casefold() in seen:
            file_name = _file_name(
                document.factory,
                document.order_no,
                f"{document.inbound_number} ({sequence})",
                category=document.category,
            )
            sequence += 1
        seen.add(file_name.casefold())
        unique.append(replace(document, file_name=file_name))
    return unique, []


def _normalize_row(row: InboundOrderSourceRow) -> InboundOrderSourceRow:
    return replace(
        row,
        source_row_id=_text(row.source_row_id),
        source_row_version=row.source_row_version,
        force_completed=bool(row.force_completed),
        factory=_text(row.factory),
        category=_text(row.category),
        order_no=_text(row.order_no),
        cartons=Decimal(str(row.cartons)),
        purchase_contract_no=_text(row.purchase_contract_no),
        mark=_text(row.mark),
        plate_number=_text(row.plate_number),
        driver_phone=_text(row.driver_phone),
        sender_factory=_text(row.sender_factory),
    )


def _row_payload(row: InboundOrderSourceRow) -> dict[str, Any]:
    return {
        "source_row_id": row.source_row_id,
        "source_row_version": row.source_row_version,
        "force_completed": row.force_completed,
        "factory": row.factory,
        "category": row.category,
        "order_no": row.order_no,
        "cartons": _decimal_text(row.cartons),
        "purchase_contract_no": row.purchase_contract_no,
        "mark": row.mark,
        **({"mark_customer_id": row.mark_customer_id} if row.mark_customer_id else {}),
        "attachment_signature": _signature_payload(row.attachment_signature),
        "plate_number": row.plate_number,
        "driver_phone": row.driver_phone,
        "sender_factory": row.sender_factory,
    }


def _document_payload(document: InboundOrderDocumentPlan) -> dict[str, Any]:
    return {
        "fingerprint": document.fingerprint,
        "source_row_ids": list(document.source_row_ids),
        "factory": document.factory,
        "category": document.category,
        "order_no": document.order_no,
        "inbound_number": document.inbound_number,
        "cartons": _decimal_text(document.cartons),
        "mark": document.mark,
        "attachment_signature": _signature_payload(document.attachment_signature),
        "salesperson": document.salesperson,
        "contact_phone": document.contact_phone,
        "plate_number": document.plate_number,
        "driver_phone": document.driver_phone,
        "sender_factory": document.sender_factory,
        "file_name": document.file_name,
    }


def _signature_payload(signature: AttachmentGroupSignature) -> dict[str, Any]:
    return {
        "packing_text": signature.packing_text,
        "quality_text": signature.quality_text,
        "other_requirements": [list(requirement) for requirement in signature.other_requirements],
    }


def _file_name(factory: str, order_no: str, inbound_number: str, *, category: str = "") -> str:
    parts = [_safe_file_part(part) for part in (factory, category, order_no, inbound_number) if _text(part)]
    file_name = f"{' '.join(parts)} 进仓单.pdf"
    if len(file_name) <= _MAX_FILE_NAME_CHARACTERS and len(file_name.encode("utf-8")) <= _MAX_FILE_NAME_BYTES:
        return file_name
    digest = hashlib.sha256(file_name.encode("utf-8")).hexdigest()[:12]
    fixed_suffix = f" ~{digest} 进仓单.pdf"
    available = _MAX_FILE_NAME_BYTES - len(fixed_suffix.encode("utf-8")) - max(0, len(parts) - 1)
    part_budget = max(4, available // max(1, len(parts)))
    shortened = [_shorten_utf8_middle(part, part_budget) for part in parts]
    bounded = f"{' '.join(shortened)}{fixed_suffix}"
    if len(bounded) > _MAX_FILE_NAME_CHARACTERS:
        bounded = _shorten_characters_before_suffix(bounded, fixed_suffix)
    return bounded


def _safe_file_part(value: str) -> str:
    return _UNSAFE_FILE_NAME.sub("_", _text(value)).rstrip(". ")


def _shorten_utf8_middle(value: str, max_bytes: int) -> str:
    if len(value.encode("utf-8")) <= max_bytes:
        return value
    marker = "~"
    marker_bytes = len(marker.encode("utf-8"))
    remaining = max(0, max_bytes - marker_bytes)
    prefix_budget = (remaining + 1) // 2
    suffix_budget = remaining - prefix_budget
    return f"{_utf8_prefix(value, prefix_budget)}{marker}{_utf8_suffix(value, suffix_budget)}"


def _utf8_prefix(value: str, max_bytes: int) -> str:
    output: list[str] = []
    used = 0
    for character in value:
        width = len(character.encode("utf-8"))
        if used + width > max_bytes:
            break
        output.append(character)
        used += width
    return "".join(output)


def _utf8_suffix(value: str, max_bytes: int) -> str:
    output: list[str] = []
    used = 0
    for character in reversed(value):
        width = len(character.encode("utf-8"))
        if used + width > max_bytes:
            break
        output.append(character)
        used += width
    return "".join(reversed(output))


def _shorten_characters_before_suffix(value: str, suffix: str) -> str:
    prefix_length = max(0, _MAX_FILE_NAME_CHARACTERS - len(suffix))
    return f"{value[:prefix_length].rstrip()}{suffix}"


def _single_value(values: set[str]) -> str:
    return next(iter(values)) if len(values) == 1 else ""


def _text(value: object) -> str:
    return str(value or "").strip()


def _decimal_text(value: Decimal) -> str:
    normalized = value.normalize()
    return format(normalized, "f") if normalized else "0"


def _fingerprint(payload: object) -> str:
    encoded = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()
