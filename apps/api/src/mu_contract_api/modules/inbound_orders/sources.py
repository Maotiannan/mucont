from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import replace
from decimal import Decimal
from typing import Any

from sqlalchemy import or_, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session, sessionmaker

from mu_contract_api.modules.customers import master_marks
from mu_contract_api.modules.shipments.worklist_document_customers import worklist_customer_refs, worklist_pi_sources

from mu_contract_api.modules.inbound_orders.schemas import (
    InboundOrderSourceRow,
    ResolvedInboundOrderSource,
    WorklistInboundOrderSourceRequest,
)
from mu_contract_api.modules.orders.attachment_grouping import AttachmentGroupSignature, normalize_attachment_text
from mu_contract_api.modules.orders.models import (
    ContractAttachmentFileRecord,
    PurchaseOrderLineRecord,
    PurchaseOrderRecord,
)
from mu_contract_api.modules.platform.models import PlatformSettingValueRecord
from mu_contract_api.modules.real_flow.models import BusinessPiRecord
from mu_contract_api.modules.shipments.models import (
    ShipmentAllocationRecord,
    ShipmentRecord,
    ShipmentWorklistRowRecord,
)
from mu_contract_api.modules.shipments.worklist_flow import (
    worklist_group_filter,
    worklist_row_matches_group,
    worklist_row_outputs_for_records,
)


class InboundOrderSourceNotFoundError(LookupError):
    pass


class InboundOrderSourceLockUnavailableError(RuntimeError):
    pass


def lock_inbound_order_settings(*, session: Session) -> None:
    if session.get_bind().dialect.name == "postgresql":
        _lock_tables_nowait(session, (PlatformSettingValueRecord.__table__.name,))
        return
    session.scalars(select(PlatformSettingValueRecord).with_for_update()).all()


def resolve_worklist_source(
    request: WorklistInboundOrderSourceRequest,
    *,
    session: Session,
) -> ResolvedInboundOrderSource:
    resolved = resolve_worklist_sources([request], session=session).get(
        (request.trigger_kind, request.trigger_id.strip())
    )
    if resolved is None:
        trigger_id = request.trigger_id.strip()
        if request.trigger_kind == "worklist_child":
            raise InboundOrderSourceNotFoundError(f"配货行不存在：{trigger_id}")
        raise InboundOrderSourceNotFoundError(f"配货 ORDER NO 分组不存在：{trigger_id}")
    return resolved


def lock_worklist_source(
    request: WorklistInboundOrderSourceRequest,
    *,
    session: Session,
) -> None:
    if session.get_bind().dialect.name == "postgresql":
        source_tables = (
            ShipmentWorklistRowRecord.__table__.name,
            ShipmentAllocationRecord.__table__.name,
            ShipmentRecord.__table__.name,
            PurchaseOrderLineRecord.__table__.name,
            PurchaseOrderRecord.__table__.name,
            BusinessPiRecord.__table__.name,
            ContractAttachmentFileRecord.__table__.name,
            PlatformSettingValueRecord.__table__.name,
        )
        _lock_tables_nowait(session, source_tables)
        return

    # SQLite ignores FOR UPDATE, but retaining the scoped query keeps local tests portable.
    if request.trigger_kind == "worklist_child":
        statement = select(ShipmentWorklistRowRecord).where(
            ShipmentWorklistRowRecord.id == request.trigger_id.strip()
        )
    else:
        statement = select(ShipmentWorklistRowRecord).where(worklist_group_filter(request.trigger_id))
    session.scalars(statement.with_for_update()).all()


def _lock_tables_nowait(session: Session, table_names: Sequence[str]) -> None:
    try:
        session.connection().execute(text(f"LOCK TABLE {', '.join(table_names)} IN SHARE MODE NOWAIT"))
    except DBAPIError as error:
        if getattr(error.orig, "sqlstate", None) == "55P03":
            raise InboundOrderSourceLockUnavailableError from error
        raise


def resolve_worklist_sources(
    requests: Sequence[WorklistInboundOrderSourceRequest],
    *,
    session: Session,
    master_mark_state: dict | None = None,
) -> dict[tuple[str, str], ResolvedInboundOrderSource]:
    normalized = _unique_requests(requests)
    if not normalized:
        return {}
    child_ids = [request.trigger_id for request in normalized if request.trigger_kind == "worklist_child"]
    conditions = [worklist_group_filter(request.trigger_id) for request in normalized if request.trigger_kind == "worklist_parent"]
    if child_ids:
        conditions.append(ShipmentWorklistRowRecord.id.in_(child_ids))
    rows = session.scalars(select(ShipmentWorklistRowRecord).where(or_(*conditions))).all()
    if child_ids:
        child_order_nos = {
            str(row.order_no or "").strip()
            for row in rows
            if row.id in child_ids and str(row.order_no or "").strip()
        }
        if child_order_nos:
            sibling_rows = session.scalars(
                select(ShipmentWorklistRowRecord).where(
                    ShipmentWorklistRowRecord.order_no.in_(child_order_nos)
                )
            ).all()
            rows_by_id = {row.id: row for row in rows}
            rows_by_id.update({row.id: row for row in sibling_rows})
            rows = list(rows_by_id.values())
    rows = sorted(rows, key=lambda row: (row.source_pi_sequence or 0, row.created_at, row.id))
    pi_sources = worklist_pi_sources(rows, session=session)
    current_pi_contract_numbers = {
        key: info.purchase_contract_no
        for key, info in pi_sources.items() if info.purchase_contract_no is not None
    }
    manual_contract_numbers = _manual_contract_numbers(
        rows,
        session=session,
        current_pi_contract_numbers=current_pi_contract_numbers,
    )
    outputs = {
        output.row_id: output
        for output in worklist_row_outputs_for_records(
            session,
            rows,
            include_snapshot=True,
            strict_remaining=False,
        )
    }
    file_ids = {row.source_attachment_file_id for row in rows if row.source_attachment_file_id}
    files = {
        record.id: record
        for record in (
            session.scalars(
                select(ContractAttachmentFileRecord).where(ContractAttachmentFileRecord.id.in_(file_ids))
            ).all()
            if file_ids
            else []
        )
    }
    resolved_rows = _resolved_rows(
        rows, outputs=outputs, files=files, current_pi_contract_numbers=current_pi_contract_numbers,
        manual_contract_numbers=manual_contract_numbers,
    )
    projected = {row.source_row_id: row for row in resolved_rows}
    eligible = {key for key, row in projected.items() if row.cartons > 0 and not row.force_completed}
    siblings = defaultdict(list)

    def group_key(row):
        return row.order_no, row.factory, row.category, row.purchase_contract_no

    for key, row in projected.items():
        if key in eligible:
            siblings[group_key(row)].append(key)
    candidates = {}
    for request in normalized:
        key = (request.trigger_kind, request.trigger_id)
        if request.trigger_kind == "worklist_child":
            target = projected.get(request.trigger_id)
            if target is not None:
                candidates[key] = siblings[group_key(target)] if request.trigger_id in eligible else [request.trigger_id]
        else:
            requested_rows = [row for row in rows if worklist_row_matches_group(row, request.trigger_id)]
            if requested_rows:
                candidates[key] = [row.id for row in requested_rows if row.id in eligible]

    needed = {row_id for group in candidates.values() for row_id in group if row_id in eligible}
    refs = worklist_customer_refs([row for row in rows if row.id in needed], session=session, pi_sources=pi_sources)
    state = master_mark_state if master_mark_state is not None else {}
    if "marks" not in state:
        read = master_marks.generation_marks if state.get("strict") else master_marks.local_customer_marks
        if session.info.get("staff"):
            state["marks"] = master_marks.staff_marks(session, refs)
        else:
            state["marks"] = read(refs, session_factory=sessionmaker(bind=session.get_bind()))
        state["row_refs"] = refs
    marks = state["marks"]
    if marks is not None:
        for row_id, ref in refs.items():
            if state["row_refs"].get(row_id) != ref:
                raise InboundOrderSourceNotFoundError("进仓单客户来源已变化，请重新核对客户并预览")
            if marks[row_id].available:
                projected[row_id] = replace(
                    projected[row_id], mark=marks[row_id].mark or "",
                    mark_customer_id=marks[row_id].customer_id if session.info.get("staff") else "",
                )
    result = {}
    for (kind, identity), row_ids in candidates.items():
        selected = tuple(projected[row_id] for row_id in row_ids
                         if kind != "worklist_child" or projected[row_id].mark == projected[identity].mark)
        result[(kind, identity)] = ResolvedInboundOrderSource(trigger_kind=kind, trigger_id=identity, rows=selected)
    return result


def _resolved_rows(
    rows: Sequence[ShipmentWorklistRowRecord],
    *,
    outputs: dict[str, Any],
    files: dict[str, ContractAttachmentFileRecord],
    current_pi_contract_numbers: dict[str, str],
    manual_contract_numbers: dict[str, str],
) -> list[InboundOrderSourceRow]:
    resolved: list[InboundOrderSourceRow] = []
    for row in rows:
        output = outputs[row.id]
        cartons = Decimal(output.remaining_packages)
        snapshot = row.snapshot if isinstance(row.snapshot, dict) else {}
        attachment_group = _attachment_group_for_row(row, files.get(row.source_attachment_file_id or ""))
        resolved_factory = str(output.factory or "").strip()
        purchase_contract_no = (
            current_pi_contract_numbers[row.id]
            if row.id in current_pi_contract_numbers
            else _purchase_contract_number(row)
        )
        if not purchase_contract_no and row.source_kind == "manual":
            purchase_contract_no = manual_contract_numbers.get(str(row.order_no or "").strip(), "")
        resolved.append(
            InboundOrderSourceRow(
                source_row_id=row.id,
                factory=resolved_factory,
                category=str(output.product_category or "").strip(),
                order_no=str(output.order_no or "").strip(),
                cartons=cartons,
                source_row_version=row.row_version,
                force_completed=bool(row.force_completed),
                purchase_contract_no=purchase_contract_no,
                mark=_attachment_mark_for_row(row, attachment_group)
                or _first_text(
                    snapshot,
                    "mark",
                    "mark_text",
                    "shipping_mark",
                    nested=("purchase_order_line_snapshot", "purchase_order_snapshot", "ledger_defaults"),
                ),
                attachment_signature=_attachment_signature(attachment_group),
                sender_factory=resolved_factory,
            )
        )
    return resolved


def _manual_contract_numbers(
    rows: Sequence[ShipmentWorklistRowRecord],
    *,
    session: Session,
    current_pi_contract_numbers: dict[str, str],
) -> dict[str, str]:
    order_nos = {
        str(row.order_no or "").strip()
        for row in rows
        if row.source_kind == "manual"
        and row.id not in current_pi_contract_numbers
        and not _purchase_contract_number(row)
    }
    order_nos.discard("")
    if not order_nos:
        return {}
    group_rows = session.scalars(
        select(ShipmentWorklistRowRecord).where(ShipmentWorklistRowRecord.order_no.in_(order_nos))
    ).all()
    group_pi_sources = worklist_pi_sources(group_rows, session=session)
    group_current_numbers = {
        key: info.purchase_contract_no
        for key, info in group_pi_sources.items() if info.purchase_contract_no is not None
    }
    candidates: dict[str, set[str]] = {order_no: set() for order_no in order_nos}
    for row in group_rows:
        if row.source_kind == "manual":
            continue
        order_no = str(row.order_no or "").strip()
        purchase_contract_no = (
            group_current_numbers[row.id]
            if row.id in group_current_numbers
            else _purchase_contract_number(row)
        )
        if order_no in candidates and purchase_contract_no:
            candidates[order_no].add(purchase_contract_no)
    return {
        order_no: next(iter(values))
        for order_no, values in candidates.items()
        if len(values) == 1
    }


def _purchase_contract_number(row: ShipmentWorklistRowRecord) -> str:
    snapshot = row.snapshot if isinstance(row.snapshot, dict) else {}
    return _first_text(
        snapshot,
        "purchase_contract_no",
        nested=("purchase_order_line_snapshot", "purchase_order_snapshot", "purchase_order"),
    )


def _unique_requests(
    requests: Sequence[WorklistInboundOrderSourceRequest],
) -> list[WorklistInboundOrderSourceRequest]:
    output: list[WorklistInboundOrderSourceRequest] = []
    seen: set[tuple[str, str]] = set()
    for request in requests:
        normalized = WorklistInboundOrderSourceRequest(
            trigger_kind=request.trigger_kind,
            trigger_id=request.trigger_id.strip(),
        )
        key = (normalized.trigger_kind, normalized.trigger_id)
        if not normalized.trigger_id or key in seen:
            continue
        seen.add(key)
        output.append(normalized)
    return output


def _attachment_group_for_row(
    row: ShipmentWorklistRowRecord,
    file_record: ContractAttachmentFileRecord | None,
) -> dict[str, Any]:
    if file_record is None or not isinstance(file_record.snapshot, dict):
        return {}
    draft = file_record.snapshot.get("draft")
    groups = draft.get("groups") if isinstance(draft, dict) else None
    if not isinstance(groups, list):
        return {}
    identities = {row.id, str(row.source_purchase_order_line_id or "").strip()}
    identities.discard("")
    for group in groups:
        if not isinstance(group, dict):
            continue
        line_ids = {str(value or "").strip() for value in group.get("line_ids") or []}
        lines = group.get("lines")
        if isinstance(lines, list):
            line_ids.update(
                str(line.get("line_id") or "").strip()
                for line in lines
                if isinstance(line, dict)
            )
        line_ids.discard("")
        if identities & line_ids:
            return group
    return groups[0] if len(groups) == 1 and isinstance(groups[0], dict) else {}


def _attachment_signature(group: dict[str, Any]) -> AttachmentGroupSignature:
    requirements: list[tuple[str, float | None, bool, str]] = []
    for value in group.get("other_requirements") or []:
        if not isinstance(value, dict):
            continue
        font_size = value.get("font_size")
        requirements.append(
            (
                normalize_attachment_text(value.get("text")),
                float(font_size) if font_size is not None else None,
                bool(value.get("bold")),
                str(value.get("alignment") or "").strip(),
            )
        )
    return AttachmentGroupSignature(
        packing_text=normalize_attachment_text(_group_text(group, "packing_text")),
        quality_text=normalize_attachment_text(_group_text(group, "quality_text")),
        other_requirements=tuple(requirements),
    )


def _attachment_mark_for_row(
    row: ShipmentWorklistRowRecord,
    group: dict[str, Any],
) -> str:
    identities = {row.id, str(row.source_purchase_order_line_id or "").strip()}
    identities.discard("")
    lines = group.get("lines")
    if isinstance(lines, list):
        for line in lines:
            if not isinstance(line, dict):
                continue
            line_id = str(line.get("line_id") or "").strip()
            if line_id in identities:
                line_mark = _group_text(line, "mark", "mark_text", "shipping_mark")
                if line_mark:
                    return line_mark
    return _group_text(group, "mark_text", "mark", "shipping_mark")


def _first_text(
    snapshot: dict[str, Any],
    *keys: str,
    nested: tuple[str, ...] = (),
) -> str:
    for source in (snapshot, *(_nested_dict(snapshot, key) for key in nested)):
        for key in keys:
            value = source.get(key)
            text = str(value or "").strip()
            if text:
                return text
    return ""


def _nested_dict(snapshot: dict[str, Any], key: str) -> dict[str, Any]:
    value = snapshot.get(key)
    return value if isinstance(value, dict) else {}


def _group_text(group: dict[str, Any], *keys: str) -> str:
    for key in keys:
        text = str(group.get(key) or "").strip()
        if text:
            return text
    return ""
