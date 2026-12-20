from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, load_only

from mu_contract_api.modules.orders.models import (
    ContractAttachmentFileLineRecord,
    PurchaseOrderLineRecord,
    PurchaseOrderRecord,
)
from mu_contract_api.modules.real_flow.models import BusinessPiRecord
from mu_contract_api.modules.shipments.models import ShipmentWorklistRowRecord


@dataclass(frozen=True)
class WorklistIdentityIssue:
    row_id: str
    reason: str

    def to_dict(self) -> dict[str, str]:
        return {"row_id": self.row_id, "reason": self.reason}


@dataclass(frozen=True)
class WorklistIdentityReport:
    scanned_count: int
    planned_count: int
    updated_count: int
    unresolved: list[dict[str, str]]

    def to_dict(self) -> dict[str, Any]:
        return {
            "scanned_count": self.scanned_count,
            "planned_count": self.planned_count,
            "updated_count": self.updated_count,
            "unresolved": list(self.unresolved),
        }


class WorklistIdentityBackfillError(ValueError):
    pass


@dataclass(frozen=True)
class _ResolvedWorklistIdentity:
    purchase_order_line_id: str
    source_pi_line_id: str | None
    source_pi_sequence: int
    purchase_order_id: str
    customer_id: str | None
    product_id: str | None


@dataclass(frozen=True)
class _WorklistIdentityUpdate:
    row: ShipmentWorklistRowRecord
    identity: _ResolvedWorklistIdentity


def inspect_worklist_identities(session: Session) -> WorklistIdentityReport:
    report, _updates = _resolve_worklist_identity_updates(session)
    return report


def apply_worklist_identity_backfill(session: Session) -> WorklistIdentityReport:
    report, updates = _resolve_worklist_identity_updates(session)
    if report.unresolved:
        raise WorklistIdentityBackfillError("配货行来源关系存在无法唯一确认的数据，未执行回填")
    updated_at = datetime.now(UTC).isoformat()
    for update in updates:
        row = update.row
        identity = update.identity
        row.source_purchase_order_line_id = identity.purchase_order_line_id
        row.source_pi_line_id = identity.source_pi_line_id
        row.source_pi_sequence = identity.source_pi_sequence
        row.purchase_order_id = identity.purchase_order_id
        row.customer_id = identity.customer_id
        row.product_id = identity.product_id
        row.snapshot = {
            **(row.snapshot if isinstance(row.snapshot, dict) else {}),
            "source_purchase_order_line_id": identity.purchase_order_line_id,
            "source_pi_line_id": identity.source_pi_line_id,
            "source_pi_sequence": identity.source_pi_sequence,
            "purchase_order_id": identity.purchase_order_id,
            "customer_id": identity.customer_id,
            "product_id": identity.product_id,
        }
        row.row_version += 1
        row.updated_at = updated_at
    session.flush()
    return replace(report, updated_count=len(updates))


def source_pi_sequence_for_purchase_line(line: PurchaseOrderLineRecord | None) -> int | None:
    if line is None:
        return None
    snapshot = line.snapshot if isinstance(line.snapshot, dict) else {}
    return _source_pi_sequence(snapshot)


def _resolve_worklist_identity_updates(
    session: Session,
) -> tuple[WorklistIdentityReport, list[_WorklistIdentityUpdate]]:
    loaded_rows = session.scalars(
        select(ShipmentWorklistRowRecord)
        .options(
            load_only(
                ShipmentWorklistRowRecord.id,
                ShipmentWorklistRowRecord.source_attachment_file_id,
                ShipmentWorklistRowRecord.source_purchase_order_line_id,
                ShipmentWorklistRowRecord.source_pi_line_id,
                ShipmentWorklistRowRecord.source_pi_sequence,
                ShipmentWorklistRowRecord.purchase_order_id,
                ShipmentWorklistRowRecord.customer_id,
                ShipmentWorklistRowRecord.product_id,
                ShipmentWorklistRowRecord.row_version,
                ShipmentWorklistRowRecord.updated_at,
                ShipmentWorklistRowRecord.snapshot,
            )
        )
        .order_by(ShipmentWorklistRowRecord.id)
    ).all()
    rows = [row for row in loaded_rows if not _is_manual_worklist_snapshot(row.snapshot)]
    issues: list[WorklistIdentityIssue] = []
    updates: list[_WorklistIdentityUpdate] = []
    for row in rows:
        resolved = _resolve_row_identity(session, row)
        if isinstance(resolved, WorklistIdentityIssue):
            issues.append(resolved)
            continue
        if _row_needs_identity_update(row, resolved):
            updates.append(_WorklistIdentityUpdate(row=row, identity=resolved))

    unresolved = [issue.to_dict() for issue in issues]
    return (
        WorklistIdentityReport(
            scanned_count=len(rows),
            planned_count=len(updates),
            updated_count=0,
            unresolved=unresolved,
        ),
        updates,
    )


def _is_manual_worklist_snapshot(snapshot: Any) -> bool:
    if not isinstance(snapshot, dict):
        return False
    return (
        _text(snapshot.get("source_kind")) == "manual"
        or _text(snapshot.get("source")) == "manual_shipment_worklist"
    )


def _resolve_row_identity(
    session: Session,
    row: ShipmentWorklistRowRecord,
) -> _ResolvedWorklistIdentity | WorklistIdentityIssue:
    line_id_or_issue = _purchase_line_id_for_row(row)
    if isinstance(line_id_or_issue, WorklistIdentityIssue):
        return line_id_or_issue
    line_id = line_id_or_issue

    source_file_id = _text(row.source_attachment_file_id) or _snapshot_text(row.snapshot, "source_attachment_file_id")
    if not source_file_id:
        return WorklistIdentityIssue(row.id, "配货行缺少来源附页文件")

    relation = session.scalar(
        select(ContractAttachmentFileLineRecord)
        .where(
            ContractAttachmentFileLineRecord.file_id == source_file_id,
            ContractAttachmentFileLineRecord.purchase_order_line_id == line_id,
        )
        .limit(1)
    )
    if relation is None:
        return WorklistIdentityIssue(row.id, "配货行来源附页未包含该采购明细")

    line = session.get(PurchaseOrderLineRecord, line_id)
    if line is None:
        return WorklistIdentityIssue(row.id, "采购明细行不存在")
    order = session.get(PurchaseOrderRecord, line.purchase_order_id)
    if order is None:
        return WorklistIdentityIssue(row.id, "采购订单不存在")

    source_pi_line_id = _text(line.source_pi_line_id) or _text(relation.source_pi_line_id) or None
    sequence = source_pi_sequence_for_purchase_line(line)
    if not sequence:
        sequence = _source_pi_sequence_from_record(session, order.source_pi_id, source_pi_line_id)
    if not sequence:
        return WorklistIdentityIssue(row.id, "PI 行序号无法唯一确认")

    return _ResolvedWorklistIdentity(
        purchase_order_line_id=line.id,
        source_pi_line_id=source_pi_line_id,
        source_pi_sequence=sequence,
        purchase_order_id=order.id,
        customer_id=order.customer_id,
        product_id=line.product_id,
    )


def _purchase_line_id_for_row(row: ShipmentWorklistRowRecord) -> str | WorklistIdentityIssue:
    direct = _text(row.source_purchase_order_line_id)
    snapshot_ids = _snapshot_line_ids(row.snapshot)
    if direct:
        if snapshot_ids and direct not in snapshot_ids:
            return WorklistIdentityIssue(row.id, "配货行直接来源与快照来源不一致")
        return direct
    if len(snapshot_ids) != 1:
        return WorklistIdentityIssue(row.id, "配货行快照必须且只能关联一条采购明细")
    return snapshot_ids[0]


def _snapshot_line_ids(snapshot: Any) -> list[str]:
    if not isinstance(snapshot, dict):
        return []
    candidates: list[Any] = []
    explicit = snapshot.get("line_ids")
    if isinstance(explicit, list):
        candidates.extend(explicit)
    lines = snapshot.get("lines")
    if isinstance(lines, list):
        for line in lines:
            if isinstance(line, dict):
                candidates.append(
                    line.get("source_purchase_order_line_id")
                    or line.get("purchase_order_line_id")
                    or line.get("line_id")
                    or line.get("lineId")
                    or line.get("id")
                )
    purchase_line = snapshot.get("source_purchase_order_line_id") or snapshot.get("purchase_order_line_id")
    if purchase_line:
        candidates.append(purchase_line)
    return _unique_texts(candidates)


def _row_needs_identity_update(
    row: ShipmentWorklistRowRecord,
    identity: _ResolvedWorklistIdentity,
) -> bool:
    return any(
        (
            row.source_purchase_order_line_id != identity.purchase_order_line_id,
            row.source_pi_line_id != identity.source_pi_line_id,
            row.source_pi_sequence != identity.source_pi_sequence,
            row.purchase_order_id != identity.purchase_order_id,
            row.customer_id != identity.customer_id,
            row.product_id != identity.product_id,
        )
    )


def _source_pi_sequence_from_record(
    session: Session,
    source_pi_id: str | None,
    source_pi_line_id: str | None,
) -> int | None:
    if not source_pi_id or not source_pi_line_id:
        return None
    record = session.get(BusinessPiRecord, source_pi_id)
    if record is None:
        return None
    for index, line in enumerate(_record_source_lines(record), start=1):
        if _payload_text(line, "line_id", "lineId", "id") == source_pi_line_id:
            return _source_pi_sequence(line, fallback=index)
    return None


def _record_source_lines(record: BusinessPiRecord) -> list[dict[str, Any]]:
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


def _source_pi_sequence(payload: dict[str, Any], *, fallback: int = 0) -> int | None:
    value = _payload_text(
        payload,
        "source_pi_sequence",
        "sourcePiSequence",
        "pi_sequence",
        "piSequence",
        "sequence",
        "seq",
    )
    try:
        parsed = int(Decimal(str(value))) if value else int(fallback)
    except (InvalidOperation, ValueError):
        parsed = int(fallback)
    return parsed if parsed > 0 else None


def _snapshot_text(snapshot: Any, *keys: str) -> str:
    return _payload_text(snapshot, *keys) if isinstance(snapshot, dict) else ""


def _payload_text(payload: dict[str, Any], *keys: str) -> str:
    for key in keys:
        value = payload.get(key)
        if value is None and isinstance(payload.get("snapshot"), dict):
            value = payload["snapshot"].get(key)
        text = _text(value)
        if text:
            return text
    return ""


def _unique_texts(values: list[Any]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for value in values:
        text = _text(value)
        if text and text not in seen:
            seen.add(text)
            result.append(text)
    return result


def _text(value: Any) -> str:
    return str(value or "").strip()
