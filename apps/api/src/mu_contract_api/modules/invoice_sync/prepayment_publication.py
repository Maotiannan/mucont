"""V2 publication facts and the local acknowledgement gate for new official files."""

from copy import deepcopy
from dataclasses import replace
from datetime import UTC, datetime

from sqlalchemy import select

from mu_contract_api.modules.documents.models import GeneratedFileRecord
from mu_contract_api.modules.platform.document_tasks import DocumentTaskSummary, derive_task_status
from mu_contract_api.modules.platform.models import DocumentJobRecord
from mu_contract_api.modules.platform.repository import persist_document_task_summary

from .prepayment_contract import GenerationRequest, financial_hash
from .snapshot import digest, model_digest


def generation_funding(session, task_id):
    job = session.get(DocumentJobRecord, task_id)
    return (
        (job.payload_snapshot or {}).get("invoice_execution", {}).get("prepayment") if job else None
    )


def build_generation_payload(model, funding, *, generation_id, publication_sequence, generated_at):
    if funding["state"] != "ready" or funding["input_sha256"] != model_digest(model):
        raise ValueError("payment_generation_input_mismatch")
    plan = funding["plan"]
    snapshot = deepcopy(plan["snapshot"])
    current = {c["billingGroupId"]: c for c in funding["snapshot"]["customers"]}
    snapshot["invoiceNo"] = model.invoice_number
    for group in snapshot["customers"]:
        now = current[group["billingGroupId"]]
        by_binding = {
            (r["binding"]["type"], r["binding"]["id"]): r for r in now["orderRefs"] if r["binding"]
        }
        by_order = {r["sourceOrderNo"]: r for r in now["orderRefs"]}
        for ref in group["orderRefs"]:
            binding = ref["binding"]
            actual = by_binding.get((binding["type"], binding["id"])) if binding else None
            if not ref.get("sharedSource") and actual is None:
                actual = by_order.get(ref["sourceOrderNo"])
            if ref.get("sharedSource") and actual != ref:
                raise ValueError("shared_source_changed")
            if actual is None:
                raise ValueError("payment_source_binding_missing")
            ref["sourceOrderNo"], ref["displayOrderNo"] = (
                actual["sourceOrderNo"],
                actual["displayOrderNo"],
            )
    if financial_hash(snapshot) != plan["financialHash"]:
        raise ValueError("payment_financial_hash_mismatch")
    customer_texts = []
    for context in model.customers:
        marks = dict.fromkeys(
            (line.shipping_mark or "").strip()
            for line in context.lines
            if (line.shipping_mark or "").strip()
        )
        customer_texts.append(
            {
                "billingGroupId": context.customer_id,
                "customerSnapshot": {
                    "mark": "\n".join(marks),
                    "name": context.customer_name,
                    "phone": context.customer_phone,
                    "city": None,
                },
            }
        )
    return GenerationRequest.model_validate(
        {
            "schemaVersion": plan["schemaVersion"],
            "source": "MUCONT",
            "generationId": generation_id,
            "publicationSequence": publication_sequence,
            "generatedAt": generated_at.astimezone(UTC).isoformat().replace("+00:00", "Z"),
            "documentVersion": model.confirmed_version,
            "snapshot": snapshot,
            "plan": plan["plan"],
            "customerSnapshots": customer_texts,
        }
    ).model_dump(mode="json")


def frozen_generation_matches(publication, payload):
    return (
        payload.get("generationId") == publication.generation_id
        and payload.get("publicationSequence") == publication.publication_sequence
        and payload.get("documentVersion") == publication.document_version
        and payload.get("snapshot", {}).get("invoiceBatchId") == publication.invoice_batch_id
        and digest(payload) == publication.payload_sha256
    )


def receipt_matches(payload, receipt):
    return (
        receipt.get("schemaVersion") == payload.get("schemaVersion") in (2, 3)
        and receipt.get("generationId") == payload["generationId"]
        and receipt.get("invoiceBatchId") == payload["snapshot"]["invoiceBatchId"]
        and receipt.get("publicationSequence") == payload["publicationSequence"]
        and receipt.get("plan") == payload["plan"]
        and (receipt.get("result") == "IGNORED_STALE" or (
            receipt.get("result") in {"APPLIED", "DUPLICATE"} and bool(receipt.get("ledgerInvoiceId"))
        ))
    )


def applied_plan_matches(receipt, plan):
    return (
        plan.get("state") == "APPLIED"
        and plan.get("schemaVersion", 2) == receipt["schemaVersion"]
        and plan.get("plan") == receipt["plan"]
        and plan.get("snapshot", {}).get("invoiceBatchId") == receipt["invoiceBatchId"]
        and plan.get("ledgerInvoiceId") == receipt["ledgerInvoiceId"]
    )


def acknowledge_files(session, publication, *, batch):
    """Only a matching accepted V2 receipt promotes the same frozen generation."""
    payload, receipt = publication.payload, publication.receipt
    if not payload or payload.get("schemaVersion") not in (2, 3):
        return
    if (not receipt or batch.id != publication.invoice_batch_id
            or publication.delivery_state != "delivered"
            or not frozen_generation_matches(publication, payload)
            or not receipt_matches(payload, receipt)
            or (receipt["result"] == "DUPLICATE" and (publication.evidence or {}).get(
                "verified_duplicate") != digest([publication.payload_sha256, receipt]))):
        return
    job = session.get(DocumentJobRecord, publication.generation_id)
    funding = generation_funding(session, publication.generation_id)
    if (
        job is None
        or funding is None
        or funding["state"] != "ready"
        or funding["plan"]["plan"] != payload["plan"]
    ):
        return
    if receipt.get("result") == "IGNORED_STALE":
        # Finish recovery in the existing worker, outside this source transaction.
        # The obsolete staged files never become official downloads.
        job.payload_snapshot = {
            **job.payload_snapshot,
            "invoice_execution": {
                **job.payload_snapshot["invoice_execution"],
                "prepayment": {
                    **funding,
                    "state": "cancel_pending",
                    "cancel_reason": "ignored_stale",
                },
            },
        }
        return
    if receipt.get("result") not in {"APPLIED", "DUPLICATE"}:
        return
    files = session.scalars(
        select(GeneratedFileRecord).where(
            GeneratedFileRecord.object_id == batch.id,
            GeneratedFileRecord.snapshot["generation_task_id"].as_string()
            == publication.generation_id,
        )
    ).all()
    if any((file.snapshot or {}).get("payment_plan") != payload["plan"] for file in files):
        return
    for file in files:
        file.snapshot = {**file.snapshot, "payment_state": "applied"}
    saved_plan = (batch.header_snapshot or {}).get("prepayment_plan")
    if saved_plan and saved_plan["plan"] == payload["plan"]:
        batch.header_snapshot = {
            **batch.header_snapshot,
            "prepayment_plan": {
                **saved_plan,
                "state": "APPLIED",
                "ledgerInvoiceId": receipt["ledgerInvoiceId"],
            },
        }
    job.payload_snapshot = {
        **job.payload_snapshot,
        "invoice_execution": {
            **job.payload_snapshot["invoice_execution"],
            "prepayment": {
                **funding,
                "plan": {
                    **funding["plan"],
                    "state": "APPLIED",
                    "ledgerInvoiceId": receipt["ledgerInvoiceId"],
                },
            },
        },
    }
    task = DocumentTaskSummary.from_dict(job.payload_snapshot["task_summary"])
    files_by_id = {f.version_id: f for f in files}
    # Task files carry the immutable staged version, while directory slots may show
    # an older officially published file until this transaction commits.
    updated = tuple(
        replace(f, downloadable=True) if f.version_id in files_by_id else f for f in task.files
    )
    cancelling = bool(payload["snapshot"].get("groupChanges", {}).get("cancelInvoice"))
    task = replace(task, status="succeeded" if cancelling else derive_task_status(updated),
        current_phase="cancelled_in_ledger" if cancelling else "completed", files=updated)
    if batch.confirmed_version == publication.document_version and batch.working_version == publication.document_version:
        header = {**batch.header_snapshot}
        header.pop("line_removal_intent", None)
        if cancelling:
            from mu_contract_api.modules.shipments.invoice_line_removal import complete_invoice_cancellation
            complete_invoice_cancellation(session, batch, {"generation_id": publication.generation_id,
                "publication_sequence": publication.publication_sequence})
        else:
            batch.header_snapshot = header
    persist_document_task_summary(
        session,
        task,
        now=datetime.now(UTC).isoformat(),
        requested_by_account_id=job.requested_by_account_id,
    )
    from mu_contract_api.modules.shipments.invoice_documents import _refresh_batch_completion

    _refresh_batch_completion(session, batch)


def require_download_acknowledgement(session, version_id):
    """Covers direct version/path downloads as well as the invoice-specific endpoint."""
    file = session.scalar(
        select(GeneratedFileRecord)
        .where(
            GeneratedFileRecord.version_id == version_id,
            GeneratedFileRecord.object_type == "invoice_batch",
        )
        .limit(1)
    )
    if file is not None and (file.snapshot or {}).get("payment_state") == "awaiting_ledger":
        from mu_contract_api.modules.file_storage.service import FileVersionAccessDenied

        raise FileVersionAccessDenied("invoice_payment_acknowledgement_pending")
