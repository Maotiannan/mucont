"""Explicit historical negative-fee classification; never guesses or publishes money.

The private operator supplies a reviewed selection. The caller owns one transaction;
normal confirmation/generation later creates a new V2 version from the corrected
editable facts. Existing frozen inputs, successful files and publications stay intact.
"""

from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy import select

from mu_contract_api.modules.accounts.models import Account, AccountKind, InternalRole
from mu_contract_api.modules.platform.models import DocumentJobRecord
from mu_contract_api.modules.shipments.invoice_amounts import invoice_amounts
from mu_contract_api.modules.shipments.invoice_batches import mark_invoice_batch_dirty
from mu_contract_api.modules.shipments.invoice_document_builder import build_invoice_document_model
from mu_contract_api.modules.shipments.invoice_document_model import InvoiceBatchDocumentModel
from mu_contract_api.modules.shipments.models import InvoiceBatchRecord
from mu_contract_api.modules.shipments.workflow_audit import (
    audit_workflow_change,
    workflow_snapshot,
)
from mu_contract_api.modules.shipments.workflow_locks import lock_invoice_batch
from .history import preview_batch
from .legacy_identity import binding_records
from .snapshot import digest

OPERATION = "explicit_historical_prepayment_classification"


def preview_selection(session, selection):
    items = selection["items"]
    ids = [i["invoiceBatchId"] for i in items]
    if not ids or len(ids) != len(set(ids)):
        raise ValueError("Select nonempty unique invoice batches")
    rows = []
    for item in items:
        batch = session.get(InvoiceBatchRecord, item["invoiceBatchId"])
        if batch is None:
            raise ValueError("Selected invoice unavailable")
        if session.scalar(
            select(DocumentJobRecord.id)
            .where(
                DocumentJobRecord.object_id == batch.id,
                DocumentJobRecord.job_type == "invoice",
                DocumentJobRecord.status.in_(("queued", "running")),
            )
            .limit(1)
        ):
            raise ValueError("Wait for active invoice generation before classification")
        model = InvoiceBatchDocumentModel.model_validate(batch.header_snapshot["generation_input"])
        contexts = {context.customer_id: context for context in model.customers}
        if len(contexts) != len(model.customers) or item["billingGroupId"] not in contexts:
            raise ValueError("Selected customer group is not unique in the frozen invoice")
        records = binding_records(session, contexts)
        bindings = {customer_id: record.muledger_customer_id for customer_id, record in records.items()}
        if bindings.get(item["billingGroupId"]) != item["ledgerCustomerId"]:
            raise ValueError("Selected customer binding changed")
        old = preview_batch(session, batch, legacy_bindings=bindings)
        if old["status"] != "ready":
            raise ValueError("Selected original generation cannot be proven")
        if (
            old["generationId"] != item["generationId"]
            or old["inputSha256"] != item["inputSha256"]
            or batch.invoice_number != item["invoiceNo"]
            or batch.row_version != item["expectedRowVersion"]
            or batch.working_version != batch.confirmed_version
            or batch.confirmed_version != batch.published_version
        ):
            raise ValueError("Selected original facts changed")
        context = contexts[item["billingGroupId"]]
        order = item["sourceOrderNo"]
        fee = Decimal(item["currentFee"])
        if (
            not fee.is_finite()
            or fee >= 0
            or fee != fee.quantize(Decimal(".01"))
            or context.customer_id != item["billingGroupId"]
            or order not in context.order_numbers
            or context.order_fees.get(order) != fee
            or Decimal((batch.header_snapshot.get("order_fees") or {}).get(order, "0")) != fee
        ):
            raise ValueError("Explicit negative adjustment does not match")
        corrected = context.model_copy(
            update={"order_fees": {k: v for k, v in context.order_fees.items() if k != order}}
        )
        current = build_invoice_document_model(session, batch)
        current_contexts = {customer.customer_id: customer for customer in current.customers}
        if (
            set(current_contexts) != set(contexts)
            or any(
                invoice_amounts(current_contexts[key]) != invoice_amounts(original)
                or current_contexts[key].order_fees != original.order_fees
                or current_contexts[key].order_numbers != original.order_numbers
                for key, original in contexts.items()
            )
            or invoice_amounts(corrected).total != Decimal(item["receivable"])
            or invoice_amounts(context).total != Decimal(item["remaining"])
            or -fee != Decimal(item["prepayment"])
        ):
            raise ValueError("Reviewed receivable or prepayment changed")
        rows.append(
            {
                "selection": item,
                "proofSha256": old["proofSha256"],
                "files": old["evidence"]["files"],
                "feesBefore": batch.header_snapshot.get("order_fees") or {},
                "customerBindings": dict(sorted(bindings.items())),
                "customerAmountsBefore": {
                    key: str(invoice_amounts(original).total) for key, original in sorted(contexts.items())
                },
                "invoiceReceivableAfter": str(sum(
                    (invoice_amounts(original).total for original in model.customers), Decimal("0.00")
                ) - fee),
                "status": "ready",
            }
        )
    report = {"schemaVersion": 1, "operation": OPERATION, "items": rows}
    return {**report, "planSha256": digest(report)}


def apply_plan(session, report, *, expected_plan_sha256, actor_account_id, reason):
    body = {k: v for k, v in report.items() if k != "planSha256"}
    if (
        body.get("schemaVersion") != 1
        or body.get("operation") != OPERATION
        or report.get("planSha256") != expected_plan_sha256
        or digest(body) != expected_plan_sha256
        or not str(reason or "").strip()
    ):
        raise ValueError("Reviewed classification fingerprint or reason missing")
    actor = session.get(Account, actor_account_id)
    if (
        actor is None
        or not actor.is_active
        or actor.account_kind != AccountKind.INTERNAL
        or actor.internal_role != InternalRole.ROOT_ADMIN
    ):
        raise ValueError("Historical classification requires an active root administrator")
    items = report["items"]
    expected = {i["selection"]["invoiceBatchId"]: i for i in items}
    if not items or len(expected) != len(items) or any(i["status"] != "ready" for i in items):
        raise ValueError("Every selected invoice must be ready and unique")
    batches = list(
        session.scalars(
            select(InvoiceBatchRecord)
            .where(InvoiceBatchRecord.id.in_(expected))
            .order_by(InvoiceBatchRecord.shipment_id, InvoiceBatchRecord.id)
        )
    )
    if len(batches) != len(items):
        raise ValueError("Selected invoice unavailable")
    for batch in batches:
        lock_invoice_batch(session, batch.id)
    bindings = {key: value for item in items for key, value in item["customerBindings"].items()}
    binding_records(session, bindings, lock=True)
    pending, results = [], []
    for batch in batches:
        item = expected[batch.id]
        record = (batch.header_snapshot.get("prepayment_classifications") or {}).get(
            item["selection"]["sourceOrderNo"]
        )
        if record:
            if (
                record["planSha256"] != expected_plan_sha256
                or record["selection"] != item["selection"]
            ):
                raise ValueError("A different classification already exists")
            results.append({"invoiceBatchId": batch.id, "result": "already_classified"})
            continue
        current = preview_selection(session, {"items": [item["selection"]]})["items"][0]
        if current != item:
            raise ValueError("Classification preview changed; no changes written")
        pending.append((batch, item))
    for batch, item in pending:
        before = workflow_snapshot(batch)
        order = item["selection"]["sourceOrderNo"]
        record = {
            **item,
            "classification": "PREPAYMENT_CONFIRMED_BY_USER",
            "planSha256": expected_plan_sha256,
            "actorAccountId": actor_account_id,
            "reason": reason.strip(),
            "at": datetime.now(UTC).isoformat(),
        }
        fees = dict(batch.header_snapshot.get("order_fees") or {})
        del fees[order]
        batch.header_snapshot = {
            **batch.header_snapshot,
            "order_fees": fees,
            "prepayment_classifications": {
                **(batch.header_snapshot.get("prepayment_classifications") or {}),
                order: record,
            },
        }
        mark_invoice_batch_dirty(batch)
        audit_workflow_change(
            session,
            action="invoice.prepayment.classified",
            record=batch,
            object_type="invoice_batch",
            before=before,
            actor_account_id=actor_account_id,
            source="explicit_historical_prepayment_classification",
            metadata=record,
        )
        results.append(
            {
                "invoiceBatchId": batch.id,
                "result": "classified",
                "next": "normal_confirmation_and_v2_generation",
            }
        )
    return results
