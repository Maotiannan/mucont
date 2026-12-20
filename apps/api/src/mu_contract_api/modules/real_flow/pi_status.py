from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, load_only

from mu_contract_api.modules.orders.models import (
    ContractAttachmentBatchRecord,
    ContractAttachmentFileLineRecord,
    ContractAttachmentFileRecord,
    PurchaseOrderLineRecord,
    PurchaseOrderRecord,
)
from mu_contract_api.modules.real_flow.models import BusinessPiRecord
from mu_contract_api.modules.shipments.models import (
    ShipmentAllocationRecord,
    ShipmentRecord,
    ShipmentWorklistRowRecord,
)


@dataclass(frozen=True)
class PiStatusContext:
    purchase_order_ids_by_pi: dict[str, set[str]]
    purchase_line_ids_by_pi_line: dict[tuple[str, str], set[str]]
    active_attachment_pi_lines: set[tuple[str, str]]
    shipped_quantity_by_pi: dict[str, Decimal]
    completed_quantity_by_pi: dict[str, Decimal]
    planned_quantity_by_pi: dict[str, Decimal]


def build_pi_status_context(session: Session, pi_ids: list[str]) -> PiStatusContext:
    normalized_pi_ids = _unique_texts(pi_ids)
    purchase_order_ids_by_pi: dict[str, set[str]] = defaultdict(set)
    purchase_line_ids_by_pi_line: dict[tuple[str, str], set[str]] = defaultdict(set)
    planned_quantity_by_pi: dict[str, Decimal] = defaultdict(lambda: Decimal("0"))
    shipped_quantity_by_pi: dict[str, Decimal] = defaultdict(lambda: Decimal("0"))
    completed_quantity_by_pi: dict[str, Decimal] = defaultdict(lambda: Decimal("0"))
    active_attachment_pi_lines: set[tuple[str, str]] = set()
    if not normalized_pi_ids:
        return PiStatusContext(
            purchase_order_ids_by_pi={},
            purchase_line_ids_by_pi_line={},
            active_attachment_pi_lines=set(),
            shipped_quantity_by_pi={},
            completed_quantity_by_pi={},
            planned_quantity_by_pi={},
        )

    purchase_orders = session.scalars(
        select(PurchaseOrderRecord)
        .options(load_only(PurchaseOrderRecord.id, PurchaseOrderRecord.source_pi_id))
        .where(PurchaseOrderRecord.source_pi_id.in_(normalized_pi_ids))
    ).all()
    orders_by_id = {order.id: order for order in purchase_orders}
    for order in purchase_orders:
        if order.source_pi_id:
            purchase_order_ids_by_pi[order.source_pi_id].add(order.id)

    purchase_order_ids = list(orders_by_id)
    if purchase_order_ids:
        purchase_lines = session.scalars(
            select(PurchaseOrderLineRecord)
            .options(
                load_only(
                    PurchaseOrderLineRecord.id,
                    PurchaseOrderLineRecord.purchase_order_id,
                    PurchaseOrderLineRecord.quantity,
                    PurchaseOrderLineRecord.source_pi_line_id,
                    PurchaseOrderLineRecord.snapshot,
                )
            )
            .where(PurchaseOrderLineRecord.purchase_order_id.in_(purchase_order_ids))
        ).all()
        for line in purchase_lines:
            order = orders_by_id.get(line.purchase_order_id)
            if order is None or not order.source_pi_id:
                continue
            planned_quantity_by_pi[order.source_pi_id] += _decimal_status_value(line.quantity)
            source_pi_line_id = _purchase_line_source_pi_line_id(line)
            if source_pi_line_id:
                purchase_line_ids_by_pi_line[(order.source_pi_id, source_pi_line_id)].add(line.id)

        purchase_line_to_pi = {
            line.id: order.source_pi_id
            for line in purchase_lines
            for order in [orders_by_id.get(line.purchase_order_id)]
            if order is not None and order.source_pi_id
        }
        if purchase_line_to_pi:
            allocation_rows = session.execute(
                select(
                    ShipmentWorklistRowRecord.source_purchase_order_line_id,
                    ShipmentAllocationRecord.reserved_quantity,
                    ShipmentAllocationRecord.actual_quantity,
                    ShipmentRecord.status,
                )
                .join(
                    ShipmentAllocationRecord,
                    ShipmentAllocationRecord.worklist_row_id == ShipmentWorklistRowRecord.id,
                )
                .join(ShipmentRecord, ShipmentRecord.id == ShipmentAllocationRecord.shipment_id)
                .where(
                    ShipmentWorklistRowRecord.source_purchase_order_line_id.in_(
                        list(purchase_line_to_pi)
                    )
                )
            ).all()
            for (
                purchase_line_id,
                reserved_quantity,
                actual_quantity,
                shipment_status,
            ) in allocation_rows:
                pi_id = purchase_line_to_pi.get(purchase_line_id)
                if not pi_id:
                    continue
                quantity = _decimal_status_value(reserved_quantity) or _decimal_status_value(
                    actual_quantity
                )
                shipped_quantity_by_pi[pi_id] += quantity
                if shipment_status == "已完成":
                    completed_quantity_by_pi[pi_id] += quantity

    relations = session.scalars(
        select(ContractAttachmentFileLineRecord)
        .options(
            load_only(
                ContractAttachmentFileLineRecord.file_id,
                ContractAttachmentFileLineRecord.source_pi_id,
                ContractAttachmentFileLineRecord.source_pi_line_id,
            )
        )
        .where(ContractAttachmentFileLineRecord.source_pi_id.in_(normalized_pi_ids))
    ).all()
    file_ids = _unique_texts(relation.file_id for relation in relations)
    if file_ids:
        files_by_id = {
            file_record.id: file_record
            for file_record in session.scalars(
                select(ContractAttachmentFileRecord)
                .options(
                    load_only(
                        ContractAttachmentFileRecord.id,
                        ContractAttachmentFileRecord.batch_id,
                        ContractAttachmentFileRecord.snapshot,
                    )
                )
                .where(ContractAttachmentFileRecord.id.in_(file_ids))
            ).all()
        }
        batch_ids = _unique_texts(file_record.batch_id for file_record in files_by_id.values())
        batches_by_id = (
            {
                batch.id: batch
                for batch in session.scalars(
                    select(ContractAttachmentBatchRecord)
                    .options(
                        load_only(
                            ContractAttachmentBatchRecord.id, ContractAttachmentBatchRecord.status
                        )
                    )
                    .where(ContractAttachmentBatchRecord.id.in_(batch_ids))
                ).all()
            }
            if batch_ids
            else {}
        )
        for relation in relations:
            file_record = files_by_id.get(relation.file_id)
            if file_record is None:
                continue
            if (
                _contract_attachment_file_status(
                    file_record, batches_by_id.get(file_record.batch_id)
                )
                != "active"
            ):
                continue
            source_pi_id = str(relation.source_pi_id or "").strip()
            source_pi_line_id = str(relation.source_pi_line_id or "").strip()
            if source_pi_id and source_pi_line_id:
                active_attachment_pi_lines.add((source_pi_id, source_pi_line_id))

    return PiStatusContext(
        purchase_order_ids_by_pi={
            key: set(value) for key, value in purchase_order_ids_by_pi.items()
        },
        purchase_line_ids_by_pi_line={
            key: set(value) for key, value in purchase_line_ids_by_pi_line.items()
        },
        active_attachment_pi_lines=active_attachment_pi_lines,
        shipped_quantity_by_pi=dict(shipped_quantity_by_pi),
        completed_quantity_by_pi=dict(completed_quantity_by_pi),
        planned_quantity_by_pi=dict(planned_quantity_by_pi),
    )


def derive_pi_status(record: BusinessPiRecord, *, context: PiStatusContext) -> str:
    pi_id = record.id
    planned = context.planned_quantity_by_pi.get(pi_id, Decimal("0"))
    shipped = context.shipped_quantity_by_pi.get(pi_id, Decimal("0"))
    completed = context.completed_quantity_by_pi.get(pi_id, Decimal("0"))
    if completed > 0:
        return (
            "出货发票（已生成）"
            if _shipment_is_complete(planned, completed)
            else "部分出货发票（已生成）"
        )
    if shipped > 0:
        return (
            "出货发票（编辑中）"
            if _shipment_is_complete(planned, shipped)
            else "部分出货发票（编辑中）"
        )

    source_pi_line_ids = _pi_record_status_source_line_ids(record)
    has_purchase_order = bool(context.purchase_order_ids_by_pi.get(pi_id))
    if not source_pi_line_ids:
        return "采购订单（编辑中）" if has_purchase_order else _base_pi_edit_status(record)

    total_line_count = len(source_pi_line_ids)
    attachment_coverage = sum(
        1
        for source_pi_line_id in source_pi_line_ids
        if (pi_id, source_pi_line_id) in context.active_attachment_pi_lines
    )
    if attachment_coverage >= total_line_count:
        return "合同附页（已生成）"
    if attachment_coverage > 0:
        return "合同附页（部分生成）"

    purchase_order_coverage = sum(
        1
        for source_pi_line_id in source_pi_line_ids
        if context.purchase_line_ids_by_pi_line.get((pi_id, source_pi_line_id))
    )
    if purchase_order_coverage >= total_line_count:
        return "采购订单（已生成）"
    if purchase_order_coverage > 0:
        return "采购订单（部分生成）"
    return "采购订单（编辑中）" if has_purchase_order else _base_pi_edit_status(record)


def derive_and_store_pi_status(session: Session, pi_id: str) -> str | None:
    record = session.get(BusinessPiRecord, pi_id)
    if record is None:
        return None
    status = derive_pi_status(record, context=build_pi_status_context(session, [pi_id]))
    record.status = status
    record.updated_at = datetime.now()
    return status


def _pi_record_status_source_line_ids(record: BusinessPiRecord) -> list[str]:
    result: list[str] = []
    for index, line in enumerate(_pi_record_source_lines(record)):
        if line.get("enabled") is False:
            continue
        source_pi_line_id = (
            _payload_text(line, "line_id", "lineId", "id") or f"{record.id}-line-{index + 1}"
        )
        if source_pi_line_id and source_pi_line_id not in result:
            result.append(source_pi_line_id)
    return result


def _pi_record_source_lines(record: BusinessPiRecord) -> list[dict[str, Any]]:
    payload = record.pi_payload if isinstance(record.pi_payload, dict) else {}
    snapshot = record.snapshot if isinstance(record.snapshot, dict) else {}
    return _payload_source_lines(payload) or _payload_source_lines(snapshot)


def _payload_source_lines(payload: dict[str, Any]) -> list[dict[str, Any]]:
    for key in ("lines", "items"):
        values = payload.get(key)
        if isinstance(values, list):
            return [value for value in values if isinstance(value, dict)]
    source_pi = payload.get("source_pi")
    if isinstance(source_pi, dict):
        return _payload_source_lines(source_pi)
    pi = payload.get("pi")
    if isinstance(pi, dict):
        return _payload_source_lines(pi)
    return []


def _purchase_line_source_pi_line_id(line: PurchaseOrderLineRecord) -> str:
    explicit = str(line.source_pi_line_id or "").strip()
    if explicit:
        return explicit
    snapshot = line.snapshot if isinstance(line.snapshot, dict) else {}
    return _payload_text(
        snapshot,
        "source_pi_line_id",
        "sourcePiLineId",
        "line_id",
        "lineId",
        "id",
        "source_pi_line_key",
        "pi_line_key",
        "line_key",
    )


def _payload_text(payload: dict[str, Any], *keys: str) -> str:
    for key in keys:
        value = payload.get(key)
        if value is None and isinstance(payload.get("snapshot"), dict):
            value = payload["snapshot"].get(key)
        text = str(value).strip() if value is not None else ""
        if text:
            return text
    return ""


def _contract_attachment_file_status(
    file_record: ContractAttachmentFileRecord, batch: ContractAttachmentBatchRecord | None
) -> str:
    snapshot = file_record.snapshot or {}
    raw_status = (
        str(snapshot.get("attachment_status") or snapshot.get("status") or "").strip().lower()
    )
    batch_status = str(batch.status if batch is not None else "").strip().lower()
    if raw_status in {"invalid", "附页失效", "invalidated", "obsolete"}:
        return "invalid"
    if batch_status in {"invalid", "附页失效", "invalidated", "obsolete"}:
        return "invalid"
    return "active"


def _decimal_status_value(value: Any) -> Decimal:
    if value is None:
        return Decimal("0")
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError):
        return Decimal("0")


def _shipment_is_complete(planned: Decimal, shipped: Decimal) -> bool:
    return planned > 0 and shipped >= planned


def _base_pi_edit_status(record: BusinessPiRecord) -> str:
    status = record.status or "编辑中"
    return "编辑中" if status.startswith(DOWNSTREAM_PREFIXES) else status


DOWNSTREAM_PREFIXES = (
    "采购订单（",
    "合同附页（",
    "出货发票（",
    "部分出货发票（",
)


def _unique_texts(values) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for value in values:
        text = str(value or "").strip()
        if text and text not in seen:
            seen.add(text)
            result.append(text)
    return result
