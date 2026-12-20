"""Single-statement read on the original batch key, never a display number."""

from datetime import UTC, datetime

from sqlalchemy import literal, select

from ..platform.models import AuditLogRecord as Audit
from ..shipments.models import InvoiceBatchRecord as Batch
from .cancellation_contract import applied_key
from .models import InvoiceGenerationPublication as Publication


def _utc(value):
    if isinstance(value, str):
        value = datetime.fromisoformat(value)
    return value.astimezone(UTC) if value.tzinfo else value.replace(tzinfo=UTC)


def deletion_evidence(session, batch_id):
    anchor = select(literal(batch_id).label("batch_id")).subquery()
    # Publication and audit must be from the same MVCC snapshot as the absence check.
    rows = session.execute(
        select(Batch.id, Publication, Audit)
        .select_from(anchor)
        .outerjoin(Batch, Batch.id == anchor.c.batch_id)
        .outerjoin(Publication, Publication.invoice_batch_id == anchor.c.batch_id)
        .outerjoin(
            Audit,
            (Audit.object_type == "invoice_batch")
            & (Audit.object_id == anchor.c.batch_id)
            & (Audit.action == "invoice.deleted"),
        )
        .order_by(Publication.publication_sequence.desc().nulls_last())
    ).all()
    live, latest, audit = rows[0]
    result = {
        "invoiceBatchId": batch_id,
        "sourceState": "PRESENT" if live else "UNKNOWN",
        "publication": None,
        "deletionAuditId": None,
    }
    if not latest or any(
        not row.publication_sequence or row.delivery_state != "delivered" for _, row, _ in rows
    ):
        return result
    key = applied_key(latest)
    if live:
        result["publication"] = key
        return result
    if not key or not audit or len({a.id for _, _, a in rows}) != 1:
        return result
    before, meta = audit.before, audit.event_metadata
    if (
        not isinstance(before, dict)
        or not isinstance(meta, dict)
        or before.get("id") != batch_id
        or audit.after is not None
        or meta.get("source") not in ("invoice_delete", "shipment_delete")
    ):
        return result
    try:
        when = _utc(audit.created_at)
        if any(
            _utc(row.created_at) > when or not row.delivered_at or _utc(row.delivered_at) > when
            for _, row, _ in rows
        ):
            return result
    except (ValueError, TypeError, AttributeError):
        return result
    if "publication" in meta:
        if meta["publication"] != key or not meta.get("receiptId"):
            return result
    elif before.get("confirmed_version") != latest.document_version:
        return result
    return {**result, "sourceState": "DELETED", "publication": key, "deletionAuditId": audit.id}
