"""Writes lock the shipment root, then its batch/lines; shared worklist IDs are sorted.

Root-owned allocations and file slots cannot contend across shipment roots.
Worklist-only writes never acquire a shipment root after their row locks.
"""
from collections.abc import Iterable

from sqlalchemy import select
from sqlalchemy.orm import Session

from mu_contract_api.modules.shipments.models import (
    InvoiceBatchRecord, ShipmentRecord, ShipmentWorklistRowRecord,
)


def lock_shipment(session: Session, shipment_id: str) -> ShipmentRecord | None:
    return session.scalar(select(ShipmentRecord).where(ShipmentRecord.id == shipment_id)
        .with_for_update().execution_options(populate_existing=True))


def lock_invoice_batch(session: Session, batch_id: str, *, deleting: bool = False) -> InvoiceBatchRecord | None:
    shipment_id = session.scalar(select(InvoiceBatchRecord.shipment_id).where(InvoiceBatchRecord.id == batch_id))
    if shipment_id is None:
        return None
    lock_shipment(session, shipment_id)
    batch = session.scalar(select(InvoiceBatchRecord).where(InvoiceBatchRecord.id == batch_id)
        .with_for_update().execution_options(populate_existing=True))

    if not deleting and batch and (batch.header_snapshot or {}).get("whole_invoice_deletion"):
        from fastapi import HTTPException
        raise HTTPException(409, "整票删除正在核对账务，请在发票目录继续处理")
    return batch


def lock_worklist_rows(session: Session, row_ids: Iterable[str]) -> dict[str, ShipmentWorklistRowRecord]:
    ids = sorted({row_id for row_id in row_ids if row_id})
    if not ids:
        return {}
    return {row.id: row for row in session.scalars(select(ShipmentWorklistRowRecord)
        .where(ShipmentWorklistRowRecord.id.in_(ids)).order_by(ShipmentWorklistRowRecord.id)
        .with_for_update().execution_options(populate_existing=True)).all()}
