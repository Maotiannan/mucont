"""Allocate once on membership changes; display and rendering only read snapshots.

Lock order: shipment roots -> label allocator. No root is acquired after the
allocator. SQL uniqueness is the final guard; cancelled occurrences release
their number without renumbering other documents.
"""
from __future__ import annotations

from datetime import datetime
from hashlib import sha256
import json
import re
from uuid import uuid4

from sqlalchemy import delete, func, select, text
from sqlalchemy.orm import Session

from mu_contract_api.modules.shipments.models import (
    InvoiceBatchRecord, InvoiceDraftLineRecord, InvoiceOrderLabelRecord,
)

LABEL_KEY = "order_display_numbers"
OVERRIDE_KEY = "order_display_number_overrides"


class OrderLabelConflictError(ValueError):
    pass


def order_key(value: str) -> str:
    return value.strip().upper()


def batch_suffix(ordinal: int) -> str:
    if ordinal < 1:
        raise ValueError("出运批次必须为正数")
    if ordinal == 1:
        return ""
    result = ""
    while ordinal:
        ordinal, remainder = divmod(ordinal - 1, 26)
        result = chr(65 + remainder) + result
    return result


def batch_display_orders(batch: InvoiceBatchRecord) -> dict[str, str]:
    return dict((batch.header_snapshot or {}).get(LABEL_KEY) or {})


def suffix_ordinal(order: str, display: str) -> int:
    """Only the shipment suffix is editable; genuine letters in the base stay."""
    if not display.startswith(order):
        raise ValueError(f"{order}只能修改出运后缀，不能修改原ORDER NO")
    suffix = display[len(order):]
    if not suffix:
        return 1
    if not re.fullmatch(r"[A-Z]{1,7}", suffix) or suffix == "A":
        raise ValueError(f"{order}后缀须为B、C…Z、AA…，首批请留空")
    ordinal = 0
    for char in suffix:
        ordinal = ordinal * 26 + ord(char) - 64
    if ordinal > 2147483647 or len(display) > 128:
        raise ValueError(f"{order}出运后缀超出允许范围")
    return ordinal


def _plan_label_changes(session: Session, batch: InvoiceBatchRecord, changes: dict[str, str]):
    """Read-only validation shared by preview and the locked save transaction."""
    records = session.scalars(select(InvoiceOrderLabelRecord).where(
        InvoiceOrderLabelRecord.invoice_batch_id == batch.id)).all()
    members = _members(session, batch.id)
    current = {record.order_key: record for record in records}
    if len(current) != len(records) or len({order for _, order in members}) != len(members):
        raise ValueError("同一发票的相同ORDER NO分属不同客户，请先核对客户归属")
    planned = []
    for order, value in changes.items():
        if not order or order != order_key(order) or len(order) > 64:
            raise ValueError("后缀必须指定规范的原ORDER NO")
        record = current.get(order)
        if record is None or (record.customer_id, order) not in members:
            raise ValueError(f"{order}不在当前发票的有效出运编号中，请刷新后重试")
        display = order_key(value)
        planned.append((record, suffix_ordinal(order, display), display))
    customers = {record.customer_id for record, _, _ in planned}
    targets = {display for _, _, display in planned}
    occupied = {(cid, display): record_id for cid, display, record_id in session.execute(select(
        InvoiceOrderLabelRecord.customer_id, InvoiceOrderLabelRecord.display_order_no, InvoiceOrderLabelRecord.id,
    ).where(InvoiceOrderLabelRecord.customer_id.in_(customers), InvoiceOrderLabelRecord.display_order_no.in_(targets)))}
    for record, _, display in planned:
        owner = occupied.get((record.customer_id, display))
        if owner is not None and owner != record.id:
            raise OrderLabelConflictError(f"出运编号 {display} 已被其他出运记录或真实订单占用，请选择未占用的后缀")
        occupied[(record.customer_id, display)] = record.id
    return records, planned


def preview_batch_order_labels(session: Session, batch: InvoiceBatchRecord, changes: dict[str, str]) -> dict[str, str]:
    _, planned = _plan_label_changes(session, batch, changes)
    return {**batch_display_orders(batch), **{record.order_key: display for record, _, display in planned}}


def edit_batch_order_labels(session: Session, batch: InvoiceBatchRecord, changes: dict[str, str]) -> bool:
    """Caller holds the invoice/shipment root lock and owns versioning/audit."""
    _lock(session)
    records, planned = _plan_label_changes(session, batch, changes)
    changed = False
    overrides = dict((batch.header_snapshot or {}).get(OVERRIDE_KEY) or {})
    for record, ordinal, display in planned:
        if record.ordinal != ordinal or record.display_order_no != display:
            record.ordinal = ordinal
            record.display_order_no = display
            overrides[record.order_key] = display
            changed = True
    if changed:
        _save_display_snapshot(batch, records)
        batch.header_snapshot = {**(batch.header_snapshot or {}), OVERRIDE_KEY: overrides}
        session.flush()
    return changed


def _lock(session: Session) -> None:
    if session.get_bind().dialect.name == "postgresql":
        session.connection().execute(text("SELECT pg_advisory_xact_lock(721393331064)"))


def _members(session: Session, batch_id: str) -> set[tuple[str, str]]:
    return {(cid, order_key(order)) for cid, order in session.execute(select(
        InvoiceDraftLineRecord.customer_id, InvoiceDraftLineRecord.order_no,
    ).where(InvoiceDraftLineRecord.invoice_batch_id == batch_id)) if order_key(order)}


def _new_record(batch_id, customer_id, order, used, displays, display_override=None):
    if display_override is not None:
        ordinal = suffix_ordinal(order, display_override)
        if (customer_id, order, ordinal) in used:
            raise ValueError(f"人工出运编号 {display_override} 与该客户已分配编号冲突，请先核对")
    else:
        ordinal = 1
        while (customer_id, order, ordinal) in used:
            ordinal += 1
    display = order + batch_suffix(ordinal)
    if (customer_id, display) in displays:
        raise ValueError(f"出运编号 {display} 与真实订单或已分配编号冲突，请先核对")
    used.add((customer_id, order, ordinal))
    displays.add((customer_id, display))
    return InvoiceOrderLabelRecord(id=str(uuid4()), invoice_batch_id=batch_id,
        customer_id=customer_id, order_key=order, ordinal=ordinal, display_order_no=display)


def _save_display_snapshot(batch, records):
    if (batch.header_snapshot or {}).get("requires_shared_v3"):
        grouped = {}
        for record in records:
            grouped.setdefault(record.customer_id,{})[record.order_key]=record.display_order_no
        from collections import Counter
        counts=Counter(r.order_key for r in records)
        batch.header_snapshot={**batch.header_snapshot,"order_labels_by_customer":grouped,
            LABEL_KEY:{r.order_key:r.display_order_no for r in records if counts[r.order_key]==1}}
        return
    mapping = {}
    for record in records:
        if record.order_key in mapping:
            raise ValueError("同一发票的相同ORDER NO分属不同客户，请先核对客户归属")
        mapping[record.order_key] = record.display_order_no
    if mapping != batch_display_orders(batch):
        batch.header_snapshot = {**(batch.header_snapshot or {}), LABEL_KEY:mapping}


def _plan_membership(session: Session, batch: InvoiceBatchRecord, members: set[tuple[str, str]]):
    """Calculate labels from current and historical memberships without changing either."""
    header = batch.header_snapshot or {}
    member_orders = {order for _, order in members}
    overrides = {order: value for order, value in (header.get(OVERRIDE_KEY) or {}).items()
        if order in member_orders}
    current = session.scalars(select(InvoiceOrderLabelRecord).where(
        InvoiceOrderLabelRecord.invoice_batch_id == batch.id)).all()
    kept = [r for r in current if (r.customer_id, r.order_key) in members]
    released = [r for r in current if (r.customer_id, r.order_key) not in members]
    missing = members - {(r.customer_id, r.order_key) for r in kept}
    created = []
    if missing:
        keys = sorted({order for _,order in missing})
        customers = sorted({cid for cid,_ in missing})
        relevant = session.scalars(select(InvoiceOrderLabelRecord).where(
            InvoiceOrderLabelRecord.customer_id.in_(customers))).all()
        known = {(r.invoice_batch_id,r.customer_id,r.order_key) for r in relevant}
        historical = session.execute(select(InvoiceDraftLineRecord.invoice_batch_id,
            InvoiceDraftLineRecord.customer_id,InvoiceDraftLineRecord.order_no).where(
                InvoiceDraftLineRecord.invoice_batch_id != batch.id,
                InvoiceDraftLineRecord.customer_id.in_(customers),
                func.upper(func.trim(InvoiceDraftLineRecord.order_no)).in_(keys))).all()
        if any((bid,cid,order_key(order)) not in known for bid,cid,order in historical
               if (cid,order_key(order)) in missing):
            raise ValueError("同ORDER NO的历史出运批次尚未初始化，请先完成历史编号核对")
        released_ids = {r.id for r in released}
        used = {(r.customer_id,r.order_key,r.ordinal) for r in relevant if r.id not in released_ids}
        displays = {(r.customer_id,r.display_order_no) for r in relevant if r.id not in released_ids}
        for cid,order in sorted(missing):
            created.append(_new_record(batch.id,cid,order,used,displays,overrides.get(order)))
    return kept, created, released, overrides


def preview_membership_labels(session: Session, batch: InvoiceBatchRecord, members: set[tuple[str, str]]) -> dict[str, str]:
    kept, created, _, _ = _plan_membership(session, batch, members)
    return {r.order_key: r.display_order_no for r in (*kept, *created)}


def sync_batch_order_labels(session: Session, batch: InvoiceBatchRecord) -> None:
    session.flush()
    _lock(session)
    kept, created, released, overrides = _plan_membership(session, batch, _members(session, batch.id))
    for record in released:
        session.delete(record)
    session.flush()
    session.add_all(created)
    header = batch.header_snapshot or {}
    if OVERRIDE_KEY in header and overrides != header[OVERRIDE_KEY]:
        batch.header_snapshot = {**header, OVERRIDE_KEY: overrides}
    _save_display_snapshot(batch, [*kept, *created])
    session.flush()


def release_batch_order_labels(session: Session, batch_id: str) -> None:
    _lock(session)
    from ..accounts.deletion import delete_children
    delete_children(session, InvoiceOrderLabelRecord, InvoiceOrderLabelRecord.invoice_batch_id == batch_id)


def preview_order_label_history(session: Session) -> dict:
    batches = session.scalars(select(InvoiceBatchRecord).order_by(InvoiceBatchRecord.created_at, InvoiceBatchRecord.id)).all()
    # Parse timestamps rather than letting differing ISO offsets affect chronology.
    batches.sort(key=lambda b:(datetime.fromisoformat(b.created_at).timestamp(),b.id))
    saved = session.scalars(select(InvoiceOrderLabelRecord)).all()
    existing = {(r.invoice_batch_id,r.customer_id,r.order_key):r for r in saved}
    used = {(r.customer_id,r.order_key,r.ordinal) for r in saved}
    displays = {(r.customer_id,r.display_order_no) for r in saved}
    assigned, changed, inputs = [], [], []
    first_dates = set()
    for batch in batches:
        members = _members(session,batch.id)
        if len({order for _,order in members}) != len(members):
            raise ValueError("同一发票的相同ORDER NO分属不同客户，请先核对客户归属")
        inputs.append([batch.id,batch.created_at,batch.row_version,batch.working_version,
            batch.confirmed_version,batch.published_version,sorted(members),batch_display_orders(batch)])
        for cid,order in sorted(members):
            record = existing.get((batch.id,cid,order))
            if record is None:
                date_key=(cid,order,datetime.fromisoformat(batch.created_at).timestamp())
                if date_key in first_dates:
                    raise ValueError(f"{order}历史入票时间相同，无法确定先后批次，请核对")
                first_dates.add(date_key)
                record = _new_record(batch.id,cid,order,used,displays)
            row = {"invoice_batch_id":batch.id,"invoice_number":batch.invoice_number,
                "customer_id":cid,"order_no":order,"display_order_no":record.display_order_no,"ordinal":record.ordinal}
            assigned.append(row)
            if batch_display_orders(batch).get(order,order) != record.display_order_no:
                changed.append(row)
    live={(r["invoice_batch_id"],r["customer_id"],r["order_no"]) for r in assigned}
    if set(existing)-live:
        raise ValueError("历史编号中存在没有明细的占号，请先核对并释放")
    digest = sha256(json.dumps({"batches":inputs,"assigned":assigned},sort_keys=True,ensure_ascii=False).encode()).hexdigest()
    return {"fingerprint":digest,"assignments":assigned,"changed_orders":changed,"batch_count":len(batches)}


def apply_order_label_history(session: Session, *, expected_fingerprint: str) -> dict:
    from mu_contract_api.modules.shipments.workflow_audit import audit_workflow_change, workflow_snapshot
    from mu_contract_api.modules.shipments.workflow_locks import lock_invoice_batch

    ids = session.scalars(select(InvoiceBatchRecord.id).order_by(InvoiceBatchRecord.shipment_id)).all()
    batches = {bid:lock_invoice_batch(session,bid) for bid in ids}
    _lock(session)
    preview = preview_order_label_history(session)
    if preview["fingerprint"] != expected_fingerprint:
        raise ValueError("发票或出运编号已变化，请重新预览")
    existing = {(r.invoice_batch_id,r.customer_id,r.order_key):r
        for r in session.scalars(select(InvoiceOrderLabelRecord)).all()}
    for bid,batch in batches.items():
        before = workflow_snapshot(batch)
        records = []
        for row in preview["assignments"]:
            if row["invoice_batch_id"] != bid:
                continue
            key=(bid,row["customer_id"],row["order_no"])
            record=existing.get(key)
            if record is None:
                record=InvoiceOrderLabelRecord(id=str(uuid4()),invoice_batch_id=bid,
                    customer_id=row["customer_id"],order_key=row["order_no"],
                    ordinal=row["ordinal"],display_order_no=row["display_order_no"])
                session.add(record)
            records.append(record)
        _save_display_snapshot(batch,records)
        if before != workflow_snapshot(batch):
            batch.row_version += 1
            audit_workflow_change(session,action="invoice.order_labels.initialized",record=batch,
                object_type="invoice_batch",before=before,actor_account_id=None,
                source="invoice_order_label_history",metadata={"preview_fingerprint":expected_fingerprint})
    session.flush()
    return preview
