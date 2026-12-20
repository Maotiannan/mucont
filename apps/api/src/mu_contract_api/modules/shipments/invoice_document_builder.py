"""Database-to-model boundary for confirmed invoice generation."""
from __future__ import annotations

from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from mu_contract_api.modules.customers.models import Customer

from mu_contract_api.modules.orders.models import PurchaseOrderLineRecord, PurchaseOrderRecord
from mu_contract_api.modules.shipments.invoice_document_model import (
    InvoiceBatchDocumentModel,
    InvoiceCustomerDocumentContext,
    InvoiceDocumentLine,
    InvoiceFreightSummaryLine,
)
from mu_contract_api.modules.shipments.models import (
    InvoiceBatchRecord,
    InvoiceCustomerFreightRecord,
    InvoiceDraftLineRecord,
    ShipmentWorklistRowRecord,
)
from mu_contract_api.modules.shipments.invoice_ordering import ordered_invoice_lines
from mu_contract_api.modules.shipments.invoice_packing import resolve_invoice_packings

_MARK_TEXT_KEYS = ("shipping_mark", "shippingMark", "mark", "mark_text", "markText")


def build_invoice_document_model(session: Session, batch: InvoiceBatchRecord) -> InvoiceBatchDocumentModel:
    """Resolve all business facts once, using explicit row and PI relationships."""
    lines = session.scalars(
        select(InvoiceDraftLineRecord)
        .where(InvoiceDraftLineRecord.invoice_batch_id == batch.id)
    ).all()
    lines = ordered_invoice_lines(batch.header_snapshot or {}, lines)
    positions = {line.id:index for index, line in enumerate(lines)}
    packings = resolve_invoice_packings(session, lines)
    def source_id(line):
        return None if (line.snapshot or {}).get("shared_source") else line.source_worklist_row_id

    worklist_ids = [key for line in lines if (key := source_id(line))]
    worklist_rows = (
        {
            row.id: row
            for row in session.scalars(
                select(ShipmentWorklistRowRecord).where(ShipmentWorklistRowRecord.id.in_(worklist_ids))
            ).all()
        }
        if worklist_ids
        else {}
    )
    purchase_line_ids = [row.source_purchase_order_line_id for row in worklist_rows.values() if row.source_purchase_order_line_id]
    purchase_lines = (
        {
            line.id: line
            for line in session.scalars(
                select(PurchaseOrderLineRecord).where(PurchaseOrderLineRecord.id.in_(purchase_line_ids))
            ).all()
        }
        if purchase_line_ids
        else {}
    )
    order_ids = list({line.purchase_order_id for line in purchase_lines.values()})
    purchase_orders = (
        {
            order.id: order
            for order in session.scalars(select(PurchaseOrderRecord).where(PurchaseOrderRecord.id.in_(order_ids))).all()
        }
        if order_ids
        else {}
    )
    source_pi_ids = [order.source_pi_id for order in purchase_orders.values() if order.source_pi_id]
    freight_records = {
        record.customer_id: record
        for record in session.scalars(
            select(InvoiceCustomerFreightRecord).where(InvoiceCustomerFreightRecord.invoice_batch_id == batch.id)
        ).all()
    }
    grouped: dict[str, list[InvoiceDraftLineRecord]] = {}
    for line in lines:
        grouped.setdefault(line.customer_id, []).append(line)
    customers = {c.id:c for c in session.scalars(select(Customer).where(Customer.id.in_(grouped))).all()} if grouped else {}
    freight_summary = _freight_summary_lines(lines, freight_records,
        (batch.header_snapshot or {}).get('freight_summary_overrides') or {})
    contexts: list[InvoiceCustomerDocumentContext] = []
    for customer_lines in grouped.values():
        profile = ((batch.header_snapshot or {}).get("customer_profiles") or {}).get(customer_lines[0].customer_id) or {}
        text = profile.get("text") or {}
        refreshed = set(profile.get("refreshed_fields") or []) | set(profile.get("overridden_fields") or [])
        freight = freight_records.get(customer_lines[0].customer_id)
        document_lines = [
            InvoiceDocumentLine(
                line_id=line.id,
                shipment_allocation_id=line.shipment_allocation_id,
                source_worklist_row_id=line.source_worklist_row_id,
                source_pi_line_id=line.source_pi_line_id,
                order_no=line.order_no,
                item_no=line.item_no,
                product_name=line.product_name or "",
                specification=line.specification,
                packing=packings[line.id],
                quantity=line.quantity,
                unit=line.unit,
                unit_price=line.sales_unit_price,
                packages=line.packages,
                gross_weight=line.gross_weight,
                net_weight=line.net_weight,
                cbm=line.cbm,
                image_path=line.image_path,
                shipping_mark=(text.get("mark") if "mark" in refreshed else
                    _resolved_shipping_mark(line, worklist_rows.get(source_id(line)),
                        customers.get(line.customer_id), text)),
                shipment_entry_key=_invoice_line_entry_key(line, worklist_rows.get(source_id(line))),
                display_position=positions[line.id],
            )
            for line in customer_lines
        ]
        contexts.append(
            InvoiceCustomerDocumentContext(
                invoice_batch_id=batch.id,
                confirmed_version=batch.confirmed_version,
                invoice_number=batch.invoice_number or batch.id,
                customer_id=customer_lines[0].customer_id,
                customer_name=customer_lines[0].customer_name,
                customer_address=text.get("address"), customer_phone=text.get("phone"),
                muledger_customer_id=profile.get("muledger_customer_id"),
                customer_profile_read_id=profile.get("read_id"),
                order_numbers=_unique_text([line.order_no for line in customer_lines]),
                order_display_numbers=dict(
                    ((batch.header_snapshot or {}).get("order_labels_by_customer") or {}).get(
                        customer_lines[0].customer_id, (batch.header_snapshot or {}).get("order_display_numbers") or {}
                    )
                ),
                invoice_date=batch.invoice_date,
                currency=batch.freight_currency or "USD",
                container_no=batch.container_no,
                carrier=(batch.header_snapshot or {}).get("carrier"),
                consignee=(text.get("consignee") if "consignee" in refreshed else batch.consignee or text.get("consignee")),
                freight_allocation=freight.freight_allocation if freight is not None else Decimal("0.00"),
                order_fees={order: Decimal(amount)
                    for order, amount in ((batch.header_snapshot or {}).get("order_fees") or {}).items()
                    if order in {line.order_no.strip() for line in customer_lines}},
                freight_summary=freight_summary,
                lines=document_lines,
                shipment_entry_key=min(
                    (line.shipment_entry_key or "" for line in document_lines if line.shipment_entry_key),
                    default=None,
                ),
            )
        )
    return InvoiceBatchDocumentModel.from_customer_contexts(
        invoice_batch_id=batch.id,
        invoice_number=batch.invoice_number or batch.id,
        confirmed_version=batch.confirmed_version,
        contexts=contexts,
        source_pi_ids=source_pi_ids,
    )


def _snapshot_lookup(snapshot: Any, *keys: str) -> Any:
    if isinstance(snapshot, dict):
        for key in keys:
            if key in snapshot and snapshot[key] not in (None, ""):
                return snapshot[key]
        for value in snapshot.values():
            result = _snapshot_lookup(value, *keys)
            if result not in (None, ""):
                return result
    if isinstance(snapshot, list):
        for value in snapshot:
            result = _snapshot_lookup(value, *keys)
            if result not in (None, ""):
                return result
    return None


def _mark_field(snapshot):
    """Presence is significant: an explicit blank must not fall back to a source."""
    if isinstance(snapshot, dict):
        for key in _MARK_TEXT_KEYS:
            if key in snapshot:
                return True, str(snapshot[key] or "").strip()
        for value in snapshot.values():
            found, mark = _mark_field(value)
            if found:
                return found, mark
    elif isinstance(snapshot, list):
        for value in snapshot:
            found, mark = _mark_field(value)
            if found:
                return found, mark
    return False, None


def _invoice_line_shipping_mark(line, worklist_row) -> str | None:
    snapshots = [line.snapshot, worklist_row.snapshot if worklist_row else None]
    for snapshot in snapshots:
        found, value = _mark_field(snapshot)
        if found:
            return value
    return None


def _resolved_shipping_mark(line, worklist_row, customer, profile_text) -> str | None:
    inherited = _invoice_line_shipping_mark(line, worklist_row)
    if inherited is not None:
        return inherited
    if "mark" in profile_text:
        return profile_text["mark"]
    # Pre-profile manual entries carried the stable Ledger identity but omitted
    # the mark entirely. Capture that customer's local mark once into generation
    # input. Never infer from ORDER NO or read a network source during rendering.
    snapshots = [line.snapshot or {}, (worklist_row.snapshot or {}) if worklist_row else {}]
    manual = any(s.get("source_kind") == "manual" for s in snapshots)
    identities = {str(s["muledger_customer_id"]) for s in snapshots if s.get("muledger_customer_id")}
    if manual and customer is not None and identities == {customer.muledger_customer_id}:
        found, mark = _mark_field(customer.source_payload or {})
        if found:
            return mark
    return None


def _invoice_line_entry_key(line, worklist_row) -> str:
    if worklist_row and worklist_row.created_at:
        return worklist_row.created_at
    snapshot = line.snapshot if isinstance(line.snapshot, dict) else {}
    return str(snapshot.get("worklist_created_at") or line.updated_at or line.id)


def _freight_summary_lines(lines, freight_records, overrides=None) -> list[InvoiceFreightSummaryLine]:
    overrides = overrides or {}
    grouped: dict[str, dict[str, Any]] = {}
    for line in lines:
        bucket = grouped.setdefault(line.customer_id, {"order_numbers": [], "volume": Decimal(0), "packages": Decimal(0)})
        bucket["order_numbers"].append(line.order_no)
        bucket["volume"] += Decimal(line.cbm)
        bucket["packages"] += Decimal(line.packages)
    return sorted(
        [
            InvoiceFreightSummaryLine(
                order_numbers=_unique_text(bucket["order_numbers"]),
                freight_allocation=freight_records[customer_id].freight_allocation
                if customer_id in freight_records else Decimal("0.00"),
                volume=Decimal(overrides.get(customer_id, {}).get('volume', bucket["volume"])),
                packages=Decimal(overrides.get(customer_id, {}).get('packages', bucket["packages"])),
            )
            for customer_id, bucket in grouped.items()
        ],
        key=lambda row: -row.volume,
    )


def _context_entry_key(context: InvoiceCustomerDocumentContext, *, fallback_index: int) -> str:
    values = [line.shipment_entry_key for line in context.lines if line.shipment_entry_key]
    if context.shipment_entry_key:
        values.append(context.shipment_entry_key)
    return min(values) if values else f"{fallback_index:08d}"


def _unique_text(values: list[str]) -> list[str]:
    result: list[str] = []
    for value in values:
        text = str(value).strip()
        if text and text not in result:
            result.append(text)
    return result
