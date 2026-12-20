"""Identity-only history filtering and shipment-image read projection; never writes."""

from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from mu_contract_api.modules.customers.models import Customer
from mu_contract_api.modules.orders.models import PurchaseOrderRecord
from mu_contract_api.modules.real_flow.models import BusinessPiRecord
from mu_contract_api.modules.shipments.models import (
    ShipmentAllocationRecord,
    ShipmentRecord,
    ShipmentWorklistRowRecord,
)


def customer_identity(
    session: Session, *, customer_id: str = "", muledger_customer_id: str = ""
) -> tuple[set[str], set[str]]:
    ids = (
        {customer_id.strip()} if customer_id.strip() and not muledger_customer_id.strip() else set()
    )
    ledger_ids = {muledger_customer_id.strip()} if muledger_customer_id.strip() else set()
    if ids or ledger_ids:
        customers = session.scalars(
            select(Customer).where(
                Customer.id.in_(ids) | Customer.muledger_customer_id.in_(ledger_ids)
            )
        ).all()
        for customer in customers:
            ids.add(customer.id)
            if customer.muledger_customer_id:
                ledger_ids.add(customer.muledger_customer_id)
    return ids, ledger_ids


def matches_customer(payload: Any, identity: tuple[set[str], set[str]]) -> bool:
    customer = payload.get("customer", {}) if isinstance(payload, dict) else {}
    if not isinstance(customer, dict):
        return False
    ids, ledger_ids = identity
    ledger_id = str(customer.get("muledger_customer_id") or "").strip()
    if ledger_id and ledger_ids:
        return ledger_id in ledger_ids
    return str(customer.get("customer_id") or "").strip() in ids


def shipment_image_groups(
    session: Session, *, product_id: str, item_no: str, identity: tuple[set[str], set[str]] | None
) -> list[dict[str, Any]]:
    if not product_id:
        return []
    statement = (
        select(
            ShipmentAllocationRecord,
            ShipmentWorklistRowRecord,
            ShipmentRecord,
            BusinessPiRecord.created_at,
        )
        .join(ShipmentRecord, ShipmentRecord.id == ShipmentAllocationRecord.shipment_id)
        .outerjoin(
            ShipmentWorklistRowRecord,
            ShipmentWorklistRowRecord.id == ShipmentAllocationRecord.worklist_row_id,
        )
        .outerjoin(
            PurchaseOrderRecord,
            PurchaseOrderRecord.id == ShipmentWorklistRowRecord.purchase_order_id,
        )
        .outerjoin(BusinessPiRecord, BusinessPiRecord.id == PurchaseOrderRecord.source_pi_id)
    )
    # Item numbers are not stable product identities; legacy PI matching stays
    # compatible, while shipment supplements require an explicit product ID.
    statement = statement.where(ShipmentAllocationRecord.product_id == product_id)
    statement = statement.where(
        ShipmentAllocationRecord.source_snapshot["shipment_images"].as_string().is_not(None)
    )
    if identity is not None:
        statement = statement.where(ShipmentAllocationRecord.customer_id.in_(identity[0]))
    groups: dict[tuple[str, str, str], dict[str, Any]] = {}
    for allocation, row, shipment, pi_created_at in session.execute(statement):
        snapshot = allocation.source_snapshot or {}
        refs = (snapshot.get("shipment_images") or {}).get("images", [])
        if not refs:
            continue
        order_no = str(snapshot.get("order_no") or (row.order_no if row else "") or "").strip()
        key = (shipment.id, allocation.customer_id, order_no)
        created = (
            pi_created_at.isoformat()
            if pi_created_at
            else (row.created_at if row else shipment.shipped_at)
        )
        if not created:
            # Shipment numbers include their immutable creation timestamp.
            try:
                created = datetime.strptime(
                    shipment.shipment_no.split("-")[1], "%Y%m%d%H%M%S"
                ).isoformat()
            except (ValueError, IndexError):
                created = "1970-01-01T00:00:00"
        group = groups.setdefault(
            key,
            {
                "pi_id": f"shipment:{shipment.id}:{allocation.customer_id}:{order_no}",
                "order_no": order_no,
                "created_at": created,
                "source_kind": "shipment",
                "invoice_no": shipment.invoice_no,
                "image_paths": [],
            },
        )
        group["created_at"] = min(group["created_at"], created)
        group["image_paths"].extend(ref["logical_path"] for ref in refs)
    return list(groups.values())
