from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from mu_contract_api.core.database import session_scope
from mu_contract_api.core.ids import new_compact_id
from mu_contract_api.modules.orders.models import (
    ContractAttachmentFileLineRecord,
    ContractAttachmentFileRecord,
    PurchaseOrderLineRecord,
    PurchaseOrderRecord,
)
from mu_contract_api.modules.real_flow.models import BusinessPiRecord
from mu_contract_api.modules.real_flow.pi_status import build_pi_status_context, derive_pi_status


MATCH_ORDER = (
    "existing_source_pi_line_id",
    "legacy_source_pi_line_key",
    "unique_source_sequence",
    "unique_product_and_item_no",
)


@dataclass
class PiLineIdentityBackfillReport:
    pi_lines_assigned: int = 0
    purchase_lines_linked: int = 0
    attachment_relations_created: int = 0
    statuses_changed: int = 0
    unresolved: list[dict[str, Any]] = field(default_factory=list)

    @property
    def changed(self) -> int:
        return (
            self.pi_lines_assigned
            + self.purchase_lines_linked
            + self.attachment_relations_created
            + self.statuses_changed
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "pi_lines_assigned": self.pi_lines_assigned,
            "purchase_lines_linked": self.purchase_lines_linked,
            "attachment_relations_created": self.attachment_relations_created,
            "statuses_changed": self.statuses_changed,
            "changed": self.changed,
            "unresolved": self.unresolved,
        }


class PiLineIdentityBackfillBlocked(RuntimeError):
    def __init__(self, report: PiLineIdentityBackfillReport):
        self.report = report
        super().__init__("PI line identity backfill has unresolved legacy rows")


@dataclass(frozen=True)
class _PiLineCandidate:
    pi_id: str
    index: int
    line_id: str
    had_line_id: bool
    source_key: str
    sequence: int
    natural_key: str


def backfill_pi_line_identity(
    session_factory: sessionmaker[Session],
    *,
    apply: bool = False,
) -> PiLineIdentityBackfillReport:
    with session_scope(session_factory) as session:
        report, state = _inspect_backfill_state(session, apply=apply)
        if report.unresolved:
            if apply:
                raise PiLineIdentityBackfillBlocked(report)
            return report
        if not apply:
            return report
        _apply_pi_line_ids(session, state)
        _apply_purchase_line_links(session, state)
        _apply_attachment_relations(session, state)
        _apply_statuses(session, state, report)
        return report


def _inspect_backfill_state(session: Session, *, apply: bool) -> tuple[PiLineIdentityBackfillReport, dict[str, Any]]:
    report = PiLineIdentityBackfillReport()
    pi_records = session.scalars(select(BusinessPiRecord)).all()
    candidates_by_pi: dict[str, list[_PiLineCandidate]] = {}
    proposed_line_ids: dict[tuple[str, int], str] = {}
    for record in pi_records:
        candidates: list[_PiLineCandidate] = []
        for index, line in enumerate(_record_source_lines(record)):
            existing_line_id = _payload_text(line, "line_id", "lineId", "id")
            proposed_line_id = existing_line_id or (new_compact_id("pi-line") if apply else f"dry-run:{record.id}:{index + 1}")
            if not existing_line_id:
                report.pi_lines_assigned += 1
                proposed_line_ids[(record.id, index)] = proposed_line_id
            candidates.append(
                _PiLineCandidate(
                    pi_id=record.id,
                    index=index,
                    line_id=proposed_line_id,
                    had_line_id=bool(existing_line_id),
                    source_key=_payload_text(line, "source_pi_line_key", "pi_line_key", "line_key"),
                    sequence=_source_sequence(line, fallback=index + 1),
                    natural_key=_natural_key(line),
                )
            )
        candidates_by_pi[record.id] = candidates

    purchase_orders = session.scalars(select(PurchaseOrderRecord)).all()
    orders_by_id = {order.id: order for order in purchase_orders}
    purchase_lines = session.scalars(select(PurchaseOrderLineRecord)).all()
    purchase_link_updates: dict[str, tuple[PurchaseOrderLineRecord, _PiLineCandidate]] = {}
    resolved_purchase_lines: dict[str, tuple[PurchaseOrderLineRecord, PurchaseOrderRecord, _PiLineCandidate]] = {}
    for line in purchase_lines:
        order = orders_by_id.get(line.purchase_order_id)
        if order is None or not order.source_pi_id:
            continue
        candidates = candidates_by_pi.get(order.source_pi_id, [])
        match_result = _match_purchase_line(line, candidates)
        if match_result is None:
            report.unresolved.append(_unresolved_purchase_line(order, line, candidates, reason="no_match"))
            continue
        if isinstance(match_result, list):
            report.unresolved.append(_unresolved_purchase_line(order, line, match_result, reason="ambiguous"))
            continue
        resolved_purchase_lines[line.id] = (line, order, match_result)
        if line.source_pi_line_id != match_result.line_id:
            report.purchase_lines_linked += 1
            purchase_link_updates[line.id] = (line, match_result)

    existing_relation_keys = {
        (relation.file_id, relation.purchase_order_line_id)
        for relation in session.scalars(select(ContractAttachmentFileLineRecord)).all()
    }
    attachment_relation_creates: list[tuple[ContractAttachmentFileRecord, PurchaseOrderLineRecord, PurchaseOrderRecord, _PiLineCandidate]] = []
    attachment_files = session.scalars(select(ContractAttachmentFileRecord)).all()
    for file_record in attachment_files:
        for line_id in _attachment_file_line_ids(file_record):
            if (file_record.id, line_id) in existing_relation_keys:
                continue
            resolved = resolved_purchase_lines.get(line_id)
            if resolved is None:
                continue
            line, order, candidate = resolved
            attachment_relation_creates.append((file_record, line, order, candidate))
    report.attachment_relations_created = len(attachment_relation_creates)

    state = {
        "pi_records": {record.id: record for record in pi_records},
        "proposed_line_ids": proposed_line_ids,
        "purchase_link_updates": purchase_link_updates,
        "attachment_relation_creates": attachment_relation_creates,
        "touched_pi_ids": sorted(
            {
                candidate.pi_id
                for _line, candidate in purchase_link_updates.values()
            }
            | {
                candidate.pi_id
                for _file, _line, _order, candidate in attachment_relation_creates
            }
            | {pi_id for pi_id, _index in proposed_line_ids}
        ),
    }
    return report, state


def _apply_pi_line_ids(session: Session, state: dict[str, Any]) -> None:
    pi_records: dict[str, BusinessPiRecord] = state["pi_records"]
    for (pi_id, index), line_id in state["proposed_line_ids"].items():
        record = pi_records.get(pi_id)
        if record is None:
            continue
        payload = deepcopy(record.pi_payload if isinstance(record.pi_payload, dict) else {})
        payload_lines = _payload_source_lines(payload)
        if index < len(payload_lines):
            payload_lines[index]["line_id"] = line_id
        record.pi_payload = payload
        snapshot = deepcopy(record.snapshot if isinstance(record.snapshot, dict) else {})
        snapshot_lines = _payload_source_lines(snapshot)
        if index < len(snapshot_lines):
            snapshot_lines[index]["line_id"] = line_id
            record.snapshot = snapshot


def _apply_purchase_line_links(session: Session, state: dict[str, Any]) -> None:
    for line, candidate in state["purchase_link_updates"].values():
        line.source_pi_line_id = candidate.line_id
        snapshot = dict(line.snapshot or {})
        snapshot["source_pi_line_id"] = candidate.line_id
        line.snapshot = snapshot
    session.flush()


def _apply_attachment_relations(session: Session, state: dict[str, Any]) -> None:
    for file_record, line, order, candidate in state["attachment_relation_creates"]:
        session.add(
            ContractAttachmentFileLineRecord(
                id=new_compact_id("attachment-file-line"),
                file_id=file_record.id,
                purchase_order_line_id=line.id,
                source_pi_id=order.source_pi_id,
                source_pi_line_id=candidate.line_id,
            )
        )
    session.flush()


def _apply_statuses(session: Session, state: dict[str, Any], report: PiLineIdentityBackfillReport) -> None:
    pi_ids = state["touched_pi_ids"]
    if not pi_ids:
        return
    context = build_pi_status_context(session, pi_ids)
    for pi_id in pi_ids:
        record = session.get(BusinessPiRecord, pi_id)
        if record is None:
            continue
        status = derive_pi_status(record, context=context)
        if record.status != status:
            report.statuses_changed += 1
            record.status = status
    session.flush()


def _match_purchase_line(
    line: PurchaseOrderLineRecord,
    candidates: list[_PiLineCandidate],
) -> _PiLineCandidate | list[_PiLineCandidate] | None:
    snapshot = line.snapshot if isinstance(line.snapshot, dict) else {}
    existing_source_pi_line_id = str(line.source_pi_line_id or "").strip() or _payload_text(
        snapshot,
        "source_pi_line_id",
        "sourcePiLineId",
        "line_id",
        "lineId",
        "id",
    )
    if existing_source_pi_line_id:
        matches = [candidate for candidate in candidates if candidate.line_id == existing_source_pi_line_id]
        if len(matches) == 1:
            return matches[0]
        if len(matches) > 1:
            return matches

    legacy_source_key = _payload_text(snapshot, "source_pi_line_key", "pi_line_key", "line_key")
    if legacy_source_key:
        matches = [candidate for candidate in candidates if candidate.source_key == legacy_source_key]
        if len(matches) == 1:
            return matches[0]
        if len(matches) > 1:
            return matches

    sequence = _source_sequence(snapshot, fallback=0)
    if sequence:
        matches = [candidate for candidate in candidates if candidate.sequence == sequence]
        if len(matches) == 1:
            return matches[0]
        if len(matches) > 1:
            return matches

    natural_key = _purchase_line_natural_key(line)
    if natural_key:
        matches = [candidate for candidate in candidates if candidate.natural_key == natural_key]
        if len(matches) == 1:
            return matches[0]
        if len(matches) > 1:
            return matches
    return None


def _unresolved_purchase_line(
    order: PurchaseOrderRecord,
    line: PurchaseOrderLineRecord,
    candidates: list[_PiLineCandidate],
    *,
    reason: str,
) -> dict[str, Any]:
    return {
        "reason": reason,
        "pi_id": order.source_pi_id,
        "purchase_order_id": order.id,
        "purchase_line_id": line.id,
        "item_no": line.item_no,
        "candidate_line_ids": [candidate.line_id for candidate in candidates],
    }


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


def _attachment_file_line_ids(file_record: ContractAttachmentFileRecord) -> list[str]:
    snapshot = file_record.snapshot if isinstance(file_record.snapshot, dict) else {}
    explicit = snapshot.get("line_ids")
    if isinstance(explicit, list):
        return _unique_texts(explicit)
    draft = snapshot.get("draft")
    if not isinstance(draft, dict):
        return []
    line_ids: list[str] = []
    groups = draft.get("groups")
    if isinstance(groups, list):
        for group in groups:
            if not isinstance(group, dict):
                continue
            lines = group.get("lines")
            if not isinstance(lines, list):
                continue
            for line in lines:
                if isinstance(line, dict):
                    line_ids.append(str(line.get("line_id") or "").strip())
    return _unique_texts(line_ids)


def _payload_text(payload: dict[str, Any], *keys: str) -> str:
    for key in keys:
        value = payload.get(key)
        if value is None and isinstance(payload.get("snapshot"), dict):
            value = payload["snapshot"].get(key)
        text = str(value).strip() if value is not None else ""
        if text:
            return text
    return ""


def _source_sequence(payload: dict[str, Any], *, fallback: int = 0) -> int:
    value = _payload_text(payload, "sequence", "seq", "source_pi_sequence", "sourcePiSequence")
    try:
        return max(int(Decimal(str(value))) if value else int(fallback), 0)
    except (InvalidOperation, ValueError):
        return int(fallback)


def _natural_key(line: dict[str, Any]) -> str:
    return "|".join(
        [
            _normalized_match_text(_payload_text(line, "product_id", "productId")),
            _normalized_match_text(_payload_text(line, "item_no", "itemNo")),
        ]
    )


def _purchase_line_natural_key(line: PurchaseOrderLineRecord) -> str:
    snapshot = line.snapshot if isinstance(line.snapshot, dict) else {}
    return "|".join(
        [
            _normalized_match_text(
                _payload_text(snapshot, "product_id", "productId")
                or str(line.product_id or "").strip()
            ),
            _normalized_match_text(
                _payload_text(snapshot, "item_no", "itemNo")
                or str(line.item_no or "").strip()
            ),
        ]
    )


def _normalized_match_text(value: str) -> str:
    return str(value or "").strip().casefold()


def _unique_texts(values) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for value in values:
        text = str(value or "").strip()
        if text and text not in seen:
            seen.add(text)
            result.append(text)
    return result
