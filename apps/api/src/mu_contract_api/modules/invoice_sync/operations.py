"""Explicit maintenance of an existing delivery identity, never a replacement event."""
from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy import select

from mu_contract_api.modules.invoice_sync.models import InvoiceGenerationPublication as Publication
from mu_contract_api.modules.invoice_sync.snapshot import digest
from mu_contract_api.modules.platform.models import AuditLogRecord


def retry_delivery(session, generation_id, *, actor_account_id, reason):
    row = session.scalar(select(Publication).where(Publication.generation_id == generation_id).with_for_update())
    if row is None or row.payload is None or row.payload_sha256 != digest(row.payload):
        raise ValueError("No intact financial snapshot; verify input and create a new successful generation")
    if row.delivery_state == "delivered":
        return "already_delivered"
    if row.delivery_state == "sending":
        raise ValueError("Delivery lease is active; wait for its result or expiry")
    before = {"state":row.delivery_state,"error_code":row.last_error_code}
    row.delivery_state = "retry"
    row.next_attempt_at = datetime.now(UTC)
    row.lease_token = row.lease_expires_at = None
    session.add(AuditLogRecord(id=str(uuid4()),actor_account_id=actor_account_id,
        action="invoice.ledger.delivery_retry",object_type="invoice_generation",object_id=generation_id,
        before=before,after={"state":"retry"},event_metadata={"reason":reason,"payloadSha256":row.payload_sha256},
        correlation_id=generation_id,created_at=datetime.now(UTC).isoformat()))
    return "queued"
