"""Freeze exact shipment portions. Shared lines never participate in source PI lookup."""

from decimal import Decimal

from sqlalchemy import select

from mu_contract_api.modules.shipments.invoice_amounts import money
from mu_contract_api.modules.shipments.models import ShipmentAllocationRecord

from .prepayment_contract import OwnedSnapshot
from .snapshot import amount


def shared_allocations(session, model):
    lines = [line for group in model.customers for line in group.lines]
    ids = {line.shipment_allocation_id for line in lines if line.shipment_allocation_id}
    if not ids:
        return {}
    allocations = session.scalars(
        select(ShipmentAllocationRecord).where(ShipmentAllocationRecord.id.in_(ids))
    )
    return {a.id: a for a in allocations if (a.source_snapshot or {}).get("shared_source")}


def with_portions(snapshot, model, allocations, owner):
    if not owner:
        raise ValueError("shared_invoice_owner_missing")
    contexts = {group.customer_id: group for group in model.customers}
    seen = set()
    for group in snapshot["customers"]:
        context = contexts[group["billingGroupId"]]
        group["receivableOwnerUserId"] = owner
        refs = {ref["sourceOrderNo"]: ref for ref in group["orderRefs"]}
        parts = {}
        for line in context.lines:
            order = line.order_no.strip()
            allocation = allocations.get(line.shipment_allocation_id)
            ref = dict(refs[order])
            if allocation is not None:
                origin = allocation.source_snapshot["shared_source"]
                if (
                    allocation.worklist_row_id != line.source_worklist_row_id
                    or origin["receivableOwnerUserId"] != owner
                    or origin["orderNo"] != order
                    or allocation.id in seen
                ):
                    raise ValueError("shared_source_mismatch")
                seen.add(allocation.id)
                ref["binding"] = {"type": "MUCONT_SHARED_ALLOCATION", "id": allocation.id}
                ref["sharedSource"] = {
                    "worklistRowId": allocation.worklist_row_id,
                    "sourceOwnerUserId": origin["sourceOwnerUserId"],
                    "prepaymentPolicy": "EXCLUDE_SOURCE",
                }
                key = ("shared", line.line_id)
            else:
                key = ("ordinary", order)
            current, subtotal = parts.get(key, (ref, Decimal(0)))
            current["portionId"] = min(current.get("portionId", line.line_id), line.line_id)
            parts[key] = current, subtotal + line.quantity * line.unit_price
        raw = Decimal(0)
        group["orderRefs"] = []
        for ref, subtotal in sorted(parts.values(), key=lambda x: x[0]["portionId"]):
            ref["goodsAmount"] = amount(money(raw + subtotal) - money(raw))
            raw += subtotal
            group["orderRefs"].append(ref)
    if seen != set(allocations):
        raise ValueError("shared_source_coverage")
    return OwnedSnapshot.model_validate(snapshot).model_dump(mode="json")
