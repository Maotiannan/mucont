"""Read-only invoice preview. No network call holds the source transaction."""

from decimal import Decimal

from sqlalchemy import select

from mu_contract_api.modules.shipments.invoice_document_builder import build_invoice_document_model
from mu_contract_api.modules.shipments.models import (
    InvoiceBatchRecord,
    InvoiceCustomerFreightRecord,
)

from .prepayment_client import PrepaymentClient, PrepaymentError
from .staff_preview import interactive_reader, staff_payment_preview
from .prepayment_snapshot import same_receivable
from .prepayment_workflow import freeze_payment_intent


def preview_invoice_payments(batch_id, *, session_factory, settings, client=None):
    if not settings.muledger_prepayment_enabled:
        return {"enabled": False}
    with session_factory() as session:
        batch = session.get(InvoiceBatchRecord, batch_id)
        if batch is None:
            raise PrepaymentError("payment_invoice_not_found")
        if not batch.invoice_number:
            return {"enabled": True, "state": "unavailable", "message": "填写发票号后核对预付款"}
        model = build_invoice_document_model(session, batch)
        if not model.customers:
            return {
                "enabled": True,
                "state": "unavailable",
                "message": "添加有效客户和 ORDER NO 后核对预付款",
            }
        freight = list(
            session.scalars(
                select(InvoiceCustomerFreightRecord).where(
                    InvoiceCustomerFreightRecord.invoice_batch_id == batch_id
                )
            )
        )
        if not freight:
            from mu_contract_api.modules.shipments.invoice_batches import _auto_freight_rows

            cbm = {
                c.customer_id: sum((line.cbm for line in c.lines), Decimal(0))
                for c in model.customers
            }
            allocated = {
                row[0]: row[2] for row in _auto_freight_rows(cbm, batch.total_freight or Decimal(0))
            }
            model = model.model_copy(
                update={
                    "customers": tuple(
                        c.model_copy(update={"freight_allocation": allocated[c.customer_id]})
                        for c in model.customers
                    )
                }
            )
        elif {r.customer_id for r in freight} != {c.customer_id for c in model.customers} or sum(
            r.freight_allocation for r in freight
        ) != (batch.total_freight or Decimal(0)):
            return {
                "enabled": True,
                "state": "unavailable",
                "message": "确认本票运费分配后核对预付款",
            }
        if model.confirmed_version is None:
            model = model.model_copy(
                update={
                    "confirmed_version": batch.working_version,
                    "customers": tuple(
                        c.model_copy(update={"confirmed_version": batch.working_version})
                        for c in model.customers
                    ),
                }
            )
        funding = freeze_payment_intent(session, batch, model)
        version = batch.row_version
    read = interactive_reader(settings, session_factory)
    preview = (
        staff_payment_preview(read, funding["snapshot"])
        if read else (client or PrepaymentClient(settings)).preview(funding["snapshot"])
    )
    if not same_receivable(funding["snapshot"], preview["snapshot"]):
        raise PrepaymentError("payment_preview_scope_mismatch")
    plan = funding.get("previous_plan")
    if read and plan:
        # A previous plan can predate a buyer change. Only expose matching group totals.
        plan = {
            **{k: plan.get(k) for k in ("state", "paymentSnapshotAt", "financialHash")},
            "groups": [
                {k: group.get(k) for k in ("billingGroupId", "prepaymentAmount", "remainingAmount", "unusedAmount")}
                for group in plan.get("groups", [])
            ],
        } if plan.get("financialHash") == preview["financialHash"] else None
    return {
        "enabled": True,
        "state": "ready",
        "source_version": version,
        "preview": preview,
        "current_plan": plan,
    }
