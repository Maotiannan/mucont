"""One INV NO owner across shipment and invoice writes, without rewriting history."""

from hashlib import sha256

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from mu_contract_api.modules.shipments.models import InvoiceBatchRecord, ShipmentRecord


class InvoiceNumberConflictError(ValueError):
    pass


def invoice_number_key(value: str | None) -> str:
    return (value or "").strip().upper()


def ensure_invoice_number_available(
    session: Session,
    value: str | None,
    *,
    shipment_id: str | None = None,
) -> None:
    key = invoice_number_key(value)
    if not key:
        return  # Multiple unnamed drafts are valid; only an assigned number is reserved.
    if session.get_bind().dialect.name == "postgresql":
        lock_id = int.from_bytes(
            sha256(("mucont:invoice-number:" + key).encode()).digest()[:8], "big", signed=True
        )
        session.connection().execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": lock_id})
    shipments = select(ShipmentRecord.id).where(
        func.upper(func.trim(ShipmentRecord.invoice_no)) == key
    )
    invoices = select(InvoiceBatchRecord.id).where(
        func.upper(func.trim(InvoiceBatchRecord.invoice_number)) == key
    )
    if shipment_id is not None:
        shipments = shipments.where(ShipmentRecord.id != shipment_id)
        invoices = invoices.where(InvoiceBatchRecord.shipment_id != shipment_id)
    # The uniqueness check is global, even when the other invoice is private.
    # Only return the existence bit to the scoped caller.
    if session.connection().scalar(select(shipments.exists() | invoices.exists())):
        raise InvoiceNumberConflictError(
            f"INV NO（发票号）{key} 已被其他出货单或发票使用，不能重复，请核对原单"
        )
