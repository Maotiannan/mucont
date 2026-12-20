"""V2 financial projection beside the immutable V1 renderer input."""

from datetime import UTC, datetime

from sqlalchemy import select

from mu_contract_api.modules.customers.document_identity import (
    DocumentCustomerRef, pi_profile_evidence, resolve_document_customers,
)
from mu_contract_api.modules.orders.models import PurchaseOrderLineRecord, PurchaseOrderRecord
from mu_contract_api.modules.real_flow.models import BusinessPiRecord
from mu_contract_api.modules.shipments.models import ShipmentWorklistRowRecord

from .prepayment_contract import FinancialSnapshot
from .snapshot import build_snapshot


def source_bindings(session, model, *, previous_plan=None, shared=()):
    """Actual PI lineage or the prior Ledger source; manual rows may have neither."""
    prior = {}
    if previous_plan:
        for customer in previous_plan["snapshot"]["customers"]:
            for ref in customer["orderRefs"]:
                if ref.get("sharedSource"):
                    continue
                prior[(customer["muledgerCustomerId"], ref["sourceOrderNo"])] = ref["binding"]
    ids = [
        line.source_worklist_row_id
        for c in model.customers
        for line in c.lines
        if line.source_worklist_row_id and line.shipment_allocation_id not in shared
    ]
    query = (
        select(
            ShipmentWorklistRowRecord.id,
            PurchaseOrderRecord.source_pi_id,
            BusinessPiRecord.order_no,
            BusinessPiRecord.pi_payload["customer"]["customer_id"].as_string(),
            BusinessPiRecord.pi_payload["customer"]["muledger_customer_id"].as_string(),
            BusinessPiRecord.pi_payload["customer"]["profile_read_id"].as_string(),
            PurchaseOrderRecord.customer_id,
        )
        .outerjoin(
            PurchaseOrderLineRecord,
            PurchaseOrderLineRecord.id == ShipmentWorklistRowRecord.source_purchase_order_line_id,
        )
        .outerjoin(
            PurchaseOrderRecord, PurchaseOrderRecord.id == PurchaseOrderLineRecord.purchase_order_id
        )
        .outerjoin(BusinessPiRecord, BusinessPiRecord.id == PurchaseOrderRecord.source_pi_id)
        .where(ShipmentWorklistRowRecord.id.in_(ids))
    )
    rows = {}
    for row_id, pi_id, pi_order, pi_customer, pi_code, read_id, purchase_owner in (
        session.execute(query) if ids else ()
    ):
        if pi_id:
            ref = DocumentCustomerRef(
                pi_customer or "",
                pi_order or "",
                profile=pi_profile_evidence(pi_id, read_id, pi_code, pi_customer),
                source_customer_id=purchase_owner,
            )
            rows[row_id] = pi_id, ref
    matches = resolve_document_customers(session, {ref for _, ref in rows.values()})
    result = {}
    for customer in model.customers:
        for order in customer.order_numbers:
            pi_ids = set()
            for line in customer.lines:
                if line.shipment_allocation_id in shared or line.order_no.strip() != order.strip():
                    continue
                source = rows.get(line.source_worklist_row_id)
                if not source:
                    continue
                pi_id, ref = source
                if ref.order_no.strip().upper() != order.strip().upper():
                    continue
                # A legacy PI may resolve by its own ORDER NO. The billed
                # customer must still own that PI to inherit its prepayment.
                owner = matches[ref].customer
                if owner and owner.id == customer.customer_id and owner.muledger_customer_id == customer.muledger_customer_id:
                    pi_ids.add(pi_id)
            if len(pi_ids) > 1:
                raise ValueError("ambiguous_source_pi_binding")
            prior_binding = prior.get((customer.muledger_customer_id, order))
            result[(customer.customer_id, order)] = prior_binding or (
                {"type": "MUCONT_PI", "id": next(iter(pi_ids))} if pi_ids else None
            )
    return result


def build_financial_snapshot(model, bindings, *, group_changes=None):
    if not model.customers and group_changes and group_changes.get("cancelInvoice"):
        return FinancialSnapshot.model_validate({
            "invoiceBatchId": model.invoice_batch_id, "invoiceNo": model.invoice_number,
            "currency": "USD", "invoiceTotal": "0.00", "customers": [], "groupChanges": group_changes,
        }).model_dump(mode="json")
    payload = build_snapshot(
        model,
        generation_id="financial-projection",
        publication_sequence=1,
        generated_at=datetime.now(UTC),
    )
    customers = []
    for customer in payload["customers"]:
        customer = {key: value for key, value in customer.items() if key != "customerSnapshot"}
        customer["orderRefs"] = [
            {**ref, "binding": bindings.get((customer["billingGroupId"], ref["sourceOrderNo"]))}
            for ref in customer["orderRefs"]
        ]
        customers.append(customer)
    return FinancialSnapshot.model_validate(
        {key: payload[key] for key in ("invoiceBatchId", "invoiceNo", "currency", "invoiceTotal")}
        | {"customers": customers}
        | ({"groupChanges": group_changes} if group_changes else {})
    ).model_dump(mode="json")


def same_receivable(left, right):
    """Ledger may resolve binding, never change requested customer or receivable."""

    def projection(snapshot):
        return {
            **snapshot,
            "customers": sorted(
                [
                    {
                        **c,
                        "orderRefs": sorted(
                            [
                                {k: v for k, v in r.items() if k != "binding" or r.get("sharedSource")}
                                for r in c["orderRefs"]
                            ],
                            key=lambda r: r["sourceOrderNo"],
                        ),
                    }
                    for c in snapshot["customers"]
                ],
                key=lambda c: c["billingGroupId"],
            ),
        }

    return projection(left) == projection(right)
