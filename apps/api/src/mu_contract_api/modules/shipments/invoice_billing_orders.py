"""Move explicitly reassigned invoice goods as one group. Shipment lineage stays on each line."""
from sqlalchemy import select

from .invoice_order_labels import batch_display_orders, order_key, preview_membership_labels, sync_batch_order_labels
from .models import ShipmentAllocationRecord
from .workflow_audit import audit_workflow_change, workflow_snapshot


def editable_billing_orders(session, lines):
    manual = [line for line in lines if (line.snapshot or {}).get("invoice_customer_manual")]
    if not manual:
        return set()
    # Older invoices recorded a manual selection for both a refresh and a reassignment.
    legacy_ids = [line.shipment_allocation_id for line in manual if not line.snapshot.get("invoice_customer_reassigned")]
    owners = {}
    if legacy_ids:
        owners = dict(session.execute(select(
            ShipmentAllocationRecord.id, ShipmentAllocationRecord.customer_id,
        ).where(ShipmentAllocationRecord.id.in_(legacy_ids))).all())
    editable, locked = set(), set()
    for line in lines:
        owner = owners.get(line.shipment_allocation_id)
        changed = (line.snapshot or {}).get("invoice_customer_reassigned") or (owner is not None and owner != line.customer_id)
        (editable if changed else locked).add(order_key(line.order_no))
    return editable - locked


def plan_billing_order(session, batch, lines, request):
    source = order_key(request.source_order_no)
    target = order_key(request.order_no)
    moving = [line for line in lines if order_key(line.order_no) == source]
    if source not in editable_billing_orders(session, lines) or any(
        line.customer_id != request.customer_id for line in moving
    ):
        raise ValueError("只有整组已更换收款客户的 ORDER NO 可修改，请刷新后核对客户")
    labels = batch_display_orders(batch)
    if not target or len(target) > 128 or not target.isprintable():
        raise ValueError("请填写有效的开票 ORDER NO")
    other_numbers = set()
    for line in lines:
        base = order_key(line.order_no)
        if base != source:
            other_numbers.update((base, order_key(labels.get(base, base))))

    def require_independent(number):
        if number in other_numbers:
            raise ValueError(f"开票 ORDER NO {number} 已被本票其他订单使用，请填写独立的新单号")

    require_independent(target)
    current_display = labels.get(source, source)
    if target in (source, order_key(current_display)):
        return moving, moving[0].order_no.strip(), current_display
    if len(target) > 64:
        raise ValueError("新开票订单号最多 64 个字符")
    members = {(line.customer_id, order_key(line.order_no)) for line in lines}
    members.discard((request.customer_id, source))
    members.add((request.customer_id, target))
    display = preview_membership_labels(session, batch, members)[target]
    require_independent(order_key(display))
    return moving, target, display


def apply_billing_order(session, batch, lines, request, *, actor, now):
    moving, target, display = plan_billing_order(session, batch, lines, request)
    source = moving[0].order_no.strip()
    if target == source:
        return False
    for line in moving:
        before = workflow_snapshot(line)
        line.order_no = target
        line.row_version += 1
        line.updated_at = now
        audit_workflow_change(session, action="invoice.line.billing_order_changed", record=line,
            object_type="invoice_line", before=before, actor_account_id=actor, source="invoice",
            metadata={"invoice_batch_id": batch.id, "source_allocation_id": line.shipment_allocation_id})
    fees = dict((batch.header_snapshot or {}).get("order_fees") or {})
    if source in fees or target in fees:
        source_fee = fees.pop(source, None)
        if source_fee is None:
            fees.pop(target, None)
        else:
            fees[target] = source_fee
        batch.header_snapshot = {**(batch.header_snapshot or {}), "order_fees": fees}
    sync_batch_order_labels(session, batch)
    if batch_display_orders(batch).get(order_key(target)) != display:
        raise ValueError(f"自动分批后的编号与所填 {display} 不一致，请核对并填写可用的开票编号")
    return True
