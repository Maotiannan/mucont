"""Per-request directory facts. Global warnings and completion span all pages;
only visible groups/rows need full commercial amounts and serialized detail."""

from dataclasses import dataclass

from sqlalchemy.orm import Session

from mu_contract_api.modules.common.pagination import decode_cursor, encode_cursor

from .models import ShipmentWorklistGroupOrderRecord, ShipmentWorklistRowRecord
from .workflow_schemas import (
    CursorPage,
    WorklistGroupPageRequest,
    WorklistGroupSummary,
    WorklistRowOutput,
)
from .workflow_state import WorklistStatus
from .worklist_flow import (
    WorklistRemainingValues,
    WorklistRowInput,
    _batch_created_at_map,
    _derived_worklist_status,
    _group_summary,
    _matching_worklist_rows,
    _worklist_group_cursor,
    _worklist_group_id,
    _worklist_group_order_records,
    _worklist_group_sort_key_from_cursor,
    _worklist_group_sort_key_values,
    remaining_values_for_row,
    worklist_row_inputs,
)


@dataclass
class DirectoryLine:
    source: WorklistRowInput
    remaining: WorklistRemainingValues
    status: str

    def output(self) -> WorklistRowOutput:
        return self.source.output(remaining=self.remaining)

    @property
    def selectable(self) -> bool:
        return (
            not self.source.row.force_completed
            and self.remaining.quantity > 0
            and self.remaining.packages > 0
            and self.status not in (WorklistStatus.SHIPPED.value, WorklistStatus.INVOICED.value)
        )


@dataclass
class DirectoryGroup:
    order: ShipmentWorklistGroupOrderRecord
    rows: list[ShipmentWorklistRowRecord]
    lines: dict[str, DirectoryLine]
    order_no: str
    purchase_contract_no: str
    completed: bool

    def sort_key(self):
        return _worklist_group_sort_key_values(
            is_pinned=bool(self.order.pinned_at),
            pinned_at=self.order.pinned_at,
            purchase_contract_no=self.purchase_contract_no,
            entered_at=self.order.entered_at,
            order_no=self.order_no,
            group_id=self.order.group_id,
        )

    def summary(self, batch_dates: dict[str, str]) -> WorklistGroupSummary:
        return _group_summary(
            group_id=self.order.group_id,
            rows=self.rows,
            order_record=self.order,
            outputs_by_id={key: line.output() for key, line in self.lines.items()},
            batch_created_at=batch_dates,
        )


def read_groups(session: Session, share_scope="all"):
    if session.info.get("staff"):
        from .shared_rows import directory_rows
        rows=directory_rows(session,share_scope)
    else:
        rows = _matching_worklist_rows(session, query=None, statuses=[], strict_remaining=False)
    group_rows: dict[str, list[ShipmentWorklistRowRecord]] = {}
    lines = {}
    warnings, alerts = {}, {}
    for source in worklist_row_inputs(session, rows):
        row = source.row
        remaining = remaining_values_for_row(row, source.usage, source_line=source.source_line, strict=False)
        lines[row.id] = DirectoryLine(source, remaining, _derived_worklist_status(row, source.usage))
        group_rows.setdefault(_worklist_group_id(row), []).append(row)
        warnings.update(dict.fromkeys(remaining.warnings))
        alerts.update(dict.fromkeys(remaining.alerts))
    orders = _worklist_group_order_records(session, group_rows)
    groups = []
    for key, members in group_rows.items():
        by_id = {row.id: lines[row.id] for row in members}
        numbers = dict.fromkeys(
            line.source.purchase_contract_no for line in by_id.values() if line.source.purchase_contract_no
        )
        groups.append(
            DirectoryGroup(
                orders[key],
                members,
                by_id,
                next((r.order_no for r in members if r.order_no), key),
                " / ".join(numbers),
                not any(line.selectable for line in by_id.values()),
            )
        )
    summary = {"calculation_warnings": list(warnings), "calculation_alerts": list(alerts)} if warnings else {}
    return groups, summary


def group_page(session: Session, request: WorklistGroupPageRequest):
    groups, summary = read_groups(session,request.share_scope)
    matched = None
    if (request.query or "").strip():
        matched = {row.id for row in _matching_worklist_rows(session, query=request.query, statuses=[])}
    statuses = set(request.statuses)
    completed_filter = request.include_completed_groups and WorklistStatus.SHIPPED.value in statuses
    if completed_filter:
        statuses.remove(WorklistStatus.SHIPPED.value)

    def matches(group):
        if group.completed and not request.include_completed_groups:
            return False
        eligible = [line for key, line in group.lines.items() if matched is None or key in matched]
        if group.completed and completed_filter:
            return bool(eligible)
        return any(line.status in statuses for line in eligible) if request.statuses else bool(eligible)

    eligible = sorted((g for g in groups if matches(g)), key=DirectoryGroup.sort_key)
    summary["group_count"] = len(eligible)
    cursor = _worklist_group_sort_key_from_cursor(decode_cursor(request.cursor))
    if cursor is not None:
        eligible = [g for g in eligible if g.sort_key() > cursor]
    window = eligible[: request.page_size]
    batch_dates = _batch_created_at_map(session, [r for g in window for r in g.rows])
    items = [group.summary(batch_dates) for group in window]
    more = len(eligible) > len(window)
    return CursorPage[WorklistGroupSummary](
        items=items,
        summary=summary,
        hasMore=more,
        nextCursor=encode_cursor(_worklist_group_cursor(items[-1])) if more else None,
    )
