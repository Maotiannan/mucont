from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sqlalchemy.orm import Session, sessionmaker

from mu_contract_api.core.database import session_scope
from mu_contract_api.modules.common.pagination import decode_cursor, encode_cursor
from mu_contract_api.modules.shipments.workflow_schemas import (
    WorklistSearchGroupItem,
    WorklistSearchPage,
    WorklistSearchRequest,
    WorklistSearchRowItem,
)

from .workflow_state import WorklistStatus
from .worklist_directory import DirectoryGroup, read_groups
from .worklist_flow import _batch_created_at_map, _sort_worklist_child_rows
from .worklist_matching import (
    child_fields_match,
    normalize_worklist_search_query,
    worklist_parent_matches,
)


@dataclass
class _SearchEntry:
    group: DirectoryGroup
    sort_key: tuple
    row_id: str | None = None
    matched_children: tuple[str, ...] = ()


def search_worklist(
    payload: WorklistSearchRequest,
    *,
    session_factory: sessionmaker[Session],
) -> WorklistSearchPage:
    query = normalize_worklist_search_query(payload.query)
    if not query:
        return WorklistSearchPage(
            items=[],
            cursorConsistency="live_cursor",
            summary={"result_count": 0, "group_count": 0, "row_count": 0},
        )
    with session_scope(session_factory) as session:
        groups, summary = read_groups(session,payload.share_scope)
        entries = []
        statuses = {status for status in payload.statuses if status}
        for group in groups:
            if group.completed and not payload.include_completed_groups:
                continue
            entries.extend(_group_entries(session, group, query, statuses))
        entries.sort(key=lambda entry: entry.sort_key)
        parent_count = sum(entry.row_id is None for entry in entries)
        summary.update(
            result_count=len(entries), group_count=parent_count, row_count=len(entries) - parent_count
        )
        cursor = _cursor_sort_key(decode_cursor(payload.cursor))
        if cursor is not None:
            entries = [entry for entry in entries if entry.sort_key > cursor]
        window = entries[: payload.page_size]
        dates = _batch_created_at_map(
            session, [row for e in window if e.row_id is None for row in e.group.rows]
        )
        items = []
        for entry in window:
            if entry.row_id is None:
                items.append(
                    WorklistSearchGroupItem(
                        group=entry.group.summary(dates),
                        child_mode="matched" if entry.matched_children else "all",
                        matched_child_ids=list(entry.matched_children),
                    )
                )
            else:
                items.append(
                    WorklistSearchRowItem(
                        group_id=entry.group.order.group_id, row=entry.group.lines[entry.row_id].output()
                    )
                )
        more = len(entries) > len(window)
        return WorklistSearchPage(
            items=items,
            hasMore=more,
            cursorConsistency="live_cursor",
            summary=summary,
            nextCursor=encode_cursor(_cursor_values(window[-1].sort_key)) if more else None,
        )


def _group_entries(
    session: Session, group: DirectoryGroup, query: str, statuses: set[str]
) -> list[_SearchEntry]:
    if group.completed and WorklistStatus.SHIPPED.value in statuses:
        statuses = set()
    eligible = [line for line in group.lines.values() if not statuses or line.status in statuses]
    if not eligible:
        return []
    hits = set()
    for line in eligible:
        source = line.source
        row = source.row
        item_no = (row.snapshot or {}).get("item_no") or (
            source.source_line.item_no if source.source_line else ""
        )
        if child_fields_match(
            query, source.product_facts.chinese_name, item_no, row.factory, row.inbound_operation_no
        ):
            hits.add(row.id)
    parent = worklist_parent_matches(
        query, order_no=group.order_no, purchase_contract_no=group.purchase_contract_no
    )
    if not parent and not hits:
        return []
    ordered = _sort_worklist_child_rows(session, group.rows) if hits else []
    key = group.sort_key()
    if parent:
        return [
            _SearchEntry(
                group, (*key, 0, -1, ""), matched_children=tuple(r.id for r in ordered if r.id in hits)
            )
        ]
    return [
        _SearchEntry(group, (*key, 1, index, row.id), row.id)
        for index, row in enumerate(ordered)
        if row.id in hits
    ]


def _cursor_values(
    key: tuple[int, float, int, str, float, str, str, int, int, str],
) -> dict[str, Any]:
    return {
        "sort_bucket": key[0],
        "pinned_sort": key[1],
        "contract_empty": key[2],
        "contract_desc": key[3],
        "entered_sort": key[4],
        "order_no": key[5],
        "group_id": key[6],
        "entry_kind": key[7],
        "child_index": key[8],
        "row_id": key[9],
    }


def _cursor_sort_key(
    cursor: dict[str, str],
) -> tuple[int, float, int, str, float, str, str, int, int, str] | None:
    if not cursor.get("group_id") or cursor.get("entry_kind") is None:
        return None
    try:
        return (
            int(cursor.get("sort_bucket") or 0),
            float(cursor.get("pinned_sort") or 0),
            int(cursor.get("contract_empty") or 0),
            cursor.get("contract_desc") or "",
            float(cursor.get("entered_sort") or 0),
            cursor.get("order_no") or "",
            cursor["group_id"],
            int(cursor["entry_kind"]),
            int(cursor.get("child_index") or 0),
            cursor.get("row_id") or "",
        )
    except ValueError:
        return None
