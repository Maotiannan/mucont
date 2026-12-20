"""Page light directory rows first. Only downstream coverage requires PI line data."""

from collections import Counter, OrderedDict, defaultdict
from hashlib import sha256
from json import loads
from threading import Lock

from sqlalchemy import Text, case, cast, func, or_, select, tuple_
from sqlalchemy.orm import defer

from mu_contract_api.modules.orders.models import (
    ContractAttachmentFileLineRecord,
    PurchaseOrderRecord,
)

from .models import BusinessPiRecord as Pi
from .pi_status import DOWNSTREAM_PREFIXES, build_pi_status_context, derive_pi_status

# A digest includes every input used by derive_pi_status. Never key on updated_at:
# old attachment and allocation writes need not touch the PI. Retain no snapshots.
_statuses = OrderedDict()
_lock = Lock()


def _linked_statuses(session, rows):
    context = build_pi_status_context(session, [r.id for r in rows])
    purchased, attached = defaultdict(set), defaultdict(set)
    for pi_id, line in context.purchase_line_ids_by_pi_line:
        purchased[pi_id].add(line)
    for pi_id, line in context.active_attachment_pi_lines:
        attached[pi_id].add(line)
    pending, results = {}, {}
    for row in rows:
        key = row.id
        facts = (
            key,
            row.status,
            row.source_json,
            row.snapshot_json,
            bool(context.purchase_order_ids_by_pi.get(key)),
            sorted(purchased[key]),
            sorted(attached[key]),
            context.planned_quantity_by_pi.get(key),
            context.shipped_quantity_by_pi.get(key),
            context.completed_quantity_by_pi.get(key),
        )
        fingerprint = sha256(repr(facts).encode()).digest()
        with _lock:
            if fingerprint in _statuses:
                results[key] = _statuses[fingerprint]
                _statuses.move_to_end(fingerprint)
            else:
                pending[key] = fingerprint
    for row in rows:
        if row.id not in pending:
            continue
        record = Pi(
            id=row.id,
            status=row.status,
            pi_payload=loads(row.source_json),
            snapshot=loads(row.snapshot_json),
        )
        status = derive_pi_status(record, context=context)
        results[row.id] = status
        with _lock:
            _statuses[pending[row.id]] = status
            if len(_statuses) > 32768:
                _statuses.popitem(last=False)
    return results


def directory_page(session, *, limit, boundary, query, statuses, matches):
    linked = select(PurchaseOrderRecord.source_pi_id).union(
        select(ContractAttachmentFileLineRecord.source_pi_id).where(
            ContractAttachmentFileLineRecord.source_pi_id.is_not(None)
        )
    )
    base = case(
        (
            or_(Pi.status == "", *(Pi.status.startswith(prefix) for prefix in DOWNSTREAM_PREFIXES)),
            "编辑中",
        ),
        else_=Pi.status,
    ).label("base_status")
    standalone = ~Pi.id.in_(linked)
    if statuses:
        standalone &= base.in_(statuses)
    counts = Counter()
    candidates = []
    order = Pi.created_at.desc(), Pi.id.desc()
    if not (query or "").strip():
        counts.update(
            dict(session.execute(select(base, func.count()).where(standalone).group_by(base)).all())
        )
        if limit:
            page = select(Pi.created_at, Pi.id, base).where(standalone)
            if boundary is not None:
                page = page.where(tuple_(Pi.created_at, Pi.id) < boundary)
            candidates.extend(session.execute(page.order_by(*order).limit(limit + 1)))
    else:
        # Keep Unicode casefold and token semantics identical on SQLite and PostgreSQL.
        rows = (
            select(
                Pi.id,
                Pi.created_at,
                Pi.order_no,
                Pi.customer_name,
                Pi.remark,
                Pi.purchase_contract_no,
                base,
            )
            .where(standalone)
            .order_by(*order)
        )
        for row in session.execute(rows.execution_options(yield_per=500)):
            if matches(row, status=row.base_status, query=query, statuses=None):
                counts[row.base_status] += 1
                if (
                    limit
                    and len(candidates) <= limit
                    and (not boundary or (row.created_at, row.id) < boundary)
                ):
                    candidates.append((row.created_at, row.id, row.base_status))

    downstream = (
        select(
            Pi.id,
            Pi.created_at,
            Pi.order_no,
            Pi.customer_name,
            Pi.purchase_contract_no,
            Pi.remark,
            Pi.status,
            cast(Pi.pi_payload, Text).label("source_json"),
            cast(Pi.snapshot, Text).label("snapshot_json"),
        )
        .where(Pi.id.in_(linked))
        .order_by(*order)
    )
    taken = 0
    for records in session.execute(downstream.execution_options(yield_per=200)).partitions():
        derived = _linked_statuses(session, records)
        for record in records:
            status = derived[record.id]
            if statuses and status not in statuses:
                continue
            if not matches(record, status=status, query=query, statuses=None):
                continue
            counts[status] += 1
            if (
                limit
                and taken <= limit
                and (not boundary or (record.created_at, record.id) < boundary)
            ):
                candidates.append((record.created_at, record.id, status))
                taken += 1
    candidates.sort(key=lambda row: (row[0], row[1]), reverse=True)
    selected = candidates[:limit]
    if not selected:
        return counts, [], False
    rows = session.scalars(
        select(Pi).options(defer(Pi.generated_files)).where(Pi.id.in_([row[1] for row in selected]))
    )
    by_id = {r.id: r for r in rows}
    return (
        counts,
        [(by_id[key], status) for _, key, status in selected if key in by_id],
        len(candidates) > limit,
    )
