"""Frozen collaboration references and the user-authorized Ledger v1 boundary."""

from mu_contract_api.modules.invoice_sync.prepayment_publication import (
    frozen_generation_matches,
    receipt_matches,
)
from mu_contract_api.modules.invoice_sync.snapshot import digest


def packing_references(header, customer_id, purchase_line_id):
    selections = header.get("packing_selections")
    selection = selections.get(customer_id) if isinstance(selections, dict) else None
    if not isinstance(selection, dict) or not isinstance(selection.get("references"), list):
        return []
    if not purchase_line_id or selection.get("customerId", customer_id) != customer_id:
        return []
    references = []
    for ref in selection.get("references") or []:
        if not isinstance(ref, dict):
            continue
        kind = ref.get("sourceKind", "physical-packing")
        if kind == "category-workbook":
            ids = ref.get("purchaseOrderLineIds") or []
            if not isinstance(ids, list):
                continue
        elif kind == "physical-packing":
            packing = ref.get("packing")
            if not isinstance(packing, dict) or not isinstance(packing.get("boxes"), list):
                continue
            ids = [
                row.get("purchaseOrderLineId")
                for box in packing["boxes"]
                if isinstance(box, dict) and isinstance(box.get("rows"), list)
                for row in box.get("rows", [])
                if isinstance(row, dict)
            ]
        else:
            continue
        if (
            purchase_line_id in ids
            and type(ref.get("version")) is int
            and ref["version"] > 0
            and all(ref.get(k) for k in ("packingListId", "storedVersionId", "contentHash"))
        ):
            references.append(
                {
                    "sourceKind": kind,
                    **{
                        key: ref[key]
                        for key in ("packingListId", "version", "contentHash", "storedVersionId")
                    },
                }
            )
    return references


def finance_identity(batch, group, publication):
    if not publication or publication.delivery_state != "delivered":
        return None
    p, r = publication.payload or {}, publication.receipt or {}
    if (
        p.get("schemaVersion") != 2
        or batch.id != publication.invoice_batch_id
        or batch.published_version != publication.document_version
        or batch.working_version != batch.published_version
        or batch.status == "已取消"
        or r.get("result") not in ("APPLIED", "DUPLICATE")
        or not r.get("ledgerInvoiceId")
        or not frozen_generation_matches(publication, p)
        or not receipt_matches(p, r)
    ):
        return None
    if r["result"] == "DUPLICATE" and (publication.evidence or {}).get(
        "verified_duplicate"
    ) != digest([publication.payload_sha256, r]):
        return None
    if not any(c["billingGroupId"] == group for c in p["snapshot"]["customers"]):
        return None
    return {
        "invoiceBatchId": batch.id,
        "billingGroupId": group,
        "generationId": publication.generation_id,
        "publicationSequence": publication.publication_sequence,
    }


def finance_summary(identity, *, authorized_reader=None):
    """Only an already user-authorized reader may be injected; no service-token fallback."""
    if authorized_reader is None:
        return {"status": "forbidden"}
    names = ("invoiceBatchId", "billingGroupId", "generationId")
    if (
        not identity
        or not all(isinstance(identity.get(k), str) and identity[k].strip() for k in names)
        or type(identity.get("publicationSequence")) is not int
        or identity["publicationSequence"] <= 0
    ):
        return {"status": "stale"}
    try:
        response = authorized_reader(dict(identity))
    except (OSError, TimeoutError, ValueError):
        return {"status": "unavailable"}
    if not isinstance(response, dict):
        return {"status": "unavailable"}
    status = response.get("status")
    if status in ("forbidden", "not_found", "stale", "unavailable"):
        return {"status": status}
    if type(response.get("publicationSequence")) is not int or any(
        response.get(k) != identity[k] for k in (*names, "publicationSequence")
    ):
        return {"status": "stale"}
    keys = (
        "invoiceCents",
        "receivableCents",
        "prepaymentCents",
        "receivedCents",
        "transferredCents",
        "outstandingCents",
    )
    if (
        status != "available"
        or response.get("currency") != "USD"
        or not all(type(response.get(k)) is int and abs(response[k]) < 2**53 for k in keys)
    ):
        return {"status": "unavailable"}
    return {
        "status": status,
        "currency": "USD",
        **{k: response[k] for k in (*names, "publicationSequence", *keys)},
    }
