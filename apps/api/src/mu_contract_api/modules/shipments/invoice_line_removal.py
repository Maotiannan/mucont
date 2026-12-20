"""Invoice line deletion and its durable, explicit next-publication intent."""
from copy import deepcopy

from pydantic import BaseModel, Field
from sqlalchemy import select

from mu_contract_api.core.database import session_scope
from mu_contract_api.modules.invoice_sync.models import InvoiceGenerationPublication as Publication
from mu_contract_api.modules.platform.repository import find_active_document_task
from mu_contract_api.modules.shipments.models import InvoiceCustomerFreightRecord, InvoiceDraftLineRecord, ShipmentAllocationRecord, ShipmentRecord
from mu_contract_api.modules.shipments.workflow_audit import audit_workflow_change, workflow_snapshot
from mu_contract_api.modules.shipments.workflow_locks import lock_invoice_batch, lock_worklist_rows


class InvoiceLineDeleteRequest(BaseModel):
    invoice_batch_id: str
    line_id: str
    expected_version: int = Field(ge=1)
    expected_line_version: int = Field(ge=1)
    actor_account_id: str | None = None


class InvoiceLineDeletePreview(BaseModel):
    line_id: str
    shipment_allocation_id: str
    released_quantity: str
    remaining_lines: int
    total_freight: str
    removed_customer_ids: list[str]
    ledger_sync_required: bool
    cancel_invoice: bool
    expected_version: int


def last_applied_publication(session, batch_id):
    return session.scalar(select(Publication).where(
        Publication.invoice_batch_id == batch_id,
        Publication.delivery_state == "delivered",
        Publication.receipt["result"].as_string().in_(("APPLIED", "DUPLICATE")),
    ).order_by(Publication.publication_sequence.desc()).limit(1))


def record_reassigned_customer_groups(session, batch, removed_customer_ids, current_customer_ids):
    """A published group that loses its final line must also leave the Ledger invoice."""
    if not removed_customer_ids:
        return
    from mu_contract_api.modules.shipments.invoice_batches import InvoiceBatchConflictError

    if session.scalar(select(Publication.generation_id).where(
        Publication.invoice_batch_id == batch.id,
        Publication.delivery_state.in_(("pending", "sending", "retry")),
    ).limit(1)):
        raise InvoiceBatchConflictError("上一版发票正在交付账务，请在收到回执后更换收款客户")
    applied = last_applied_publication(session, batch.id)
    if applied is None:
        return
    snapshot = (applied.payload or {}).get("snapshot", applied.payload or {})
    if removed_customer_ids.isdisjoint(group["billingGroupId"] for group in snapshot.get("customers", [])):
        return
    header = batch.header_snapshot or {}
    intent = header.get("line_removal_intent") or {
        "removed_line_ids": [], "expected_publication_sequence": applied.publication_sequence,
        "cancel_invoice": False,
    }
    batch.header_snapshot = {**header, "line_removal_intent": intent}
    pending_group_changes(session, batch, current_customer_ids)


def pending_group_changes(session, batch, customer_ids):
    if not (batch.header_snapshot or {}).get("line_removal_intent"):
        return None
    applied = last_applied_publication(session, batch.id)
    if applied is None:
        return None
    expected = batch.header_snapshot["line_removal_intent"].get("expected_publication_sequence")
    if expected != applied.publication_sequence:
        from mu_contract_api.modules.shipments.invoice_batches import InvoiceBatchConflictError
        raise InvoiceBatchConflictError("本次变更所依据的账务版本已变化，请核对账务后重新操作")
    payload = applied.payload or {}
    snapshot = payload.get("snapshot", payload)
    removed = {c["billingGroupId"] for c in snapshot.get("customers", [])} - customer_ids
    if not removed:
        return None
    return {"version": 1, "expectedPublicationSequence": applied.publication_sequence,
        "removedBillingGroupIds": sorted(removed), "cancelInvoice": not customer_ids}


def _check_release_scope(session, batch, line, allocation):
    staff = session.info.get("staff")
    if not staff:
        return
    from fastapi import HTTPException
    from ..accounts.models import BusinessOwnership
    from ..accounts.customer_workflow import may_handle

    targets = [
        ("invoice_batches", batch.id),
        ("shipments", batch.shipment_id),
        ("invoice_draft_lines", line.id),
        ("shipment_allocations", allocation.id),
    ]
    if not (allocation.source_snapshot or {}).get("shared_source"):
        targets.append(("shipment_worklist_rows", allocation.worklist_row_id))
    for target in targets:
        owner = session.get(BusinessOwnership, target, with_for_update=True)
        if not may_handle(session, owner):
            raise HTTPException(403, "无权释放该出货明细")


def remove_invoice_line(payload, *, session_factory, preview=False):
    from mu_contract_api.modules.shipments import invoice_batches as invoices
    from mu_contract_api.modules.shipments.invoice_order_labels import sync_batch_order_labels

    if not preview:
        # Validate before any financial side effect, release outside DB locks,
        # then recheck versions and outstanding work under the shipment root lock.
        remove_invoice_line(payload, session_factory=session_factory, preview=True)
        from mu_contract_api.modules.invoice_sync.prepayment_workflow import (
            PrepaymentError, PrepaymentPending, cancel_before_delete,
        )
        try:
            cancel_before_delete(payload.invoice_batch_id, session_factory=session_factory)
        except (PrepaymentError, PrepaymentPending) as exc:
            raise invoices.InvoiceBatchConflictError("预付款入账或释放尚未确认，请稍后重试删除；明细未改动") from exc

    with session_scope(session_factory) as session:
        batch = lock_invoice_batch(session, payload.invoice_batch_id)
        if batch is None:
            raise invoices.InvoiceBatchNotFoundError("发票不存在")
        if batch.row_version != payload.expected_version:
            raise invoices.InvoiceBatchConflictError("这张发票已被其他页面修改，请刷新后再操作")
        from mu_contract_api.modules.platform.models import DocumentJobRecord
        active = find_active_document_task(session, f"invoice:invoice_batch:{batch.id}:{batch.confirmed_version}")
        if active:
            job = session.get(DocumentJobRecord, active.task_id)
            funding = (job.payload_snapshot or {}).get("invoice_execution", {}).get("prepayment", {})
            publication = session.get(Publication, active.task_id)
            unpublished = publication is not None and publication.delivery_state != "sending" and not publication.attempts
            rejected = publication is not None and publication.delivery_state == "blocked" and (publication.last_error_code or "").split(":", 1)[0] in {"http_400", "http_401", "http_403", "http_409", "http_422"}
            if not funding or not (unpublished or rejected or funding.get("state") == "cancel_pending"):
                raise invoices.InvoiceBatchConflictError("当前发票正在生成或同步账务，请完成后再删除明细")
        for publication in session.scalars(select(Publication).where(
                Publication.invoice_batch_id == batch.id,
                Publication.delivery_state.in_(("pending", "sending", "retry")))):
            job = session.get(DocumentJobRecord, publication.generation_id)
            funding = (job.payload_snapshot or {}).get("invoice_execution", {}).get("prepayment") if job else None
            if publication.delivery_state == "sending" or publication.attempts or not funding:
                raise invoices.InvoiceBatchConflictError("当前发票账务交付尚未完成，请收到回执后再删除明细")
        lines = invoices._invoice_lines(session, batch.id)
        line = next((row for row in lines if row.id == payload.line_id), None)
        if line is None:
            raise invoices.InvoiceBatchNotFoundError("发票明细不存在或已删除")
        if line.row_version != payload.expected_line_version:
            raise invoices.InvoiceBatchConflictError("这行发票已被修改，请刷新后再删除")
        allocation = session.get(ShipmentAllocationRecord, line.shipment_allocation_id)
        if allocation is None or allocation.shipment_id != batch.shipment_id or allocation.worklist_row_id != line.source_worklist_row_id:
            raise invoices.InvoiceBatchValidationError("发票与出货明细关联不一致，不能删除")
        _check_release_scope(session, batch, line, allocation)
        others = session.scalar(select(InvoiceDraftLineRecord.id).where(
            InvoiceDraftLineRecord.shipment_allocation_id == allocation.id,
            InvoiceDraftLineRecord.id != line.id,
        ).limit(1))
        if others:
            raise invoices.InvoiceBatchValidationError("此出货明细关联多张发票，请先核对")
        remaining = [row for row in lines if row.id != line.id]
        customer_ids = {row.customer_id for row in remaining}
        header = deepcopy(batch.header_snapshot or {})
        applied = last_applied_publication(session, batch.id)
        impact = {"line_id": line.id, "shipment_allocation_id": allocation.id,
            "released_quantity": str(allocation.reserved_quantity), "remaining_lines": len(remaining),
            "total_freight": str(batch.total_freight or 0),
            "removed_customer_ids": sorted({row.customer_id for row in lines} - customer_ids),
            "ledger_sync_required": applied is not None,
            "cancel_invoice": not remaining, "expected_version": batch.row_version}
        if remaining:
            cbms = {}
            for record in remaining:
                cbms[record.customer_id] = cbms.get(record.customer_id, 0) + record.cbm
            invoices._auto_freight_rows(cbms, batch.total_freight or 0)
        if preview:
            return InvoiceLineDeletePreview.model_validate(impact)
        from mu_contract_api.modules.invoice_sync.prepayment_workflow import unfinished_funding_jobs
        if unfinished_funding_jobs(session, batch.id):
            raise invoices.InvoiceBatchConflictError("发票产生了新的预付款任务，请稍后重试删除")
        # A rejected legacy publication must not be manually requeued after its
        # source lines disappear. V2 reservations were released above.
        for publication in session.scalars(select(Publication).where(
                Publication.invoice_batch_id == batch.id, Publication.delivery_state == "blocked").with_for_update()):
            publication.delivery_state = "cancelled"
            publication.next_attempt_at = None
        if session.info.get("staff") and (allocation.source_snapshot or {}).get("shared_source"):
            # The authorised allocation already identifies the source. Return its reservation
            # even after grant revocation, without loading or editing the sender's goods.
            from .models import ShipmentWorklistRowRecord
            table = ShipmentWorklistRowRecord.__table__
            updated = session.connection().execute(
                table.update().where(table.c.id == allocation.worklist_row_id)
                .values(row_version=table.c.row_version + 1)
            )
            if updated.rowcount != 1:
                raise invoices.InvoiceBatchValidationError("共享配货行不存在，不能释放出货占用")
        else:
            row = lock_worklist_rows(session, [allocation.worklist_row_id]).get(allocation.worklist_row_id)
            if row is None:
                raise invoices.InvoiceBatchValidationError("配货行不存在，不能释放出货占用")
            row.row_version += 1
        before = workflow_snapshot(batch)
        metadata = {"invoice_batch_id": batch.id, "shipment_id": batch.shipment_id,
            "released_quantity": impact["released_quantity"]}
        for record, kind in ((line, "invoice_line"), (allocation, "shipment_line")):
            audit_workflow_change(session, action=f"{kind}.removed_from_invoice", record=record,
                object_type=kind, before=workflow_snapshot(record), actor_account_id=payload.actor_account_id,
                source="invoice_line_removal", metadata=metadata, deleted=True)
        session.delete(line)
        session.flush()
        session.delete(allocation)
        # Removing the allocation releases reserved amounts. Actual stock is unchanged.
        orders = {row.order_no.strip() for row in remaining}
        for key in ("customer_profiles", "prepayment_display", "freight_summary_overrides"):
            header[key] = {k: v for k, v in header.get(key, {}).items() if k in customer_ids}
        # Manual summary values describe the pre-deletion group. Drop only the
        # affected customer's volume/packages; unaffected overrides stay intact.
        header["freight_summary_overrides"].pop(line.customer_id, None)
        shipment = session.get(ShipmentRecord, batch.shipment_id)
        shipment.order_no_sequence = [order for order in (shipment.order_no_sequence or []) if order in orders]
        header["order_fees"] = {k: v for k, v in header.get("order_fees", {}).items() if k in orders}
        header["line_order"] = [key for key in header.get("line_order", [row.id for row in lines]) if key != line.id]
        if header.get("volume_adjustment"):
            adjustment = header["volume_adjustment"]
            adjustment["baseline"] = {k: v for k, v in adjustment.get("baseline", {}).items() if k != line.id}
            adjustment["target"] = str(sum(row.cbm for row in remaining))
        intent = header.get("line_removal_intent") or {"removed_line_ids": [],
            "expected_publication_sequence": applied.publication_sequence if applied else None}
        intent = {**intent, "removed_line_ids": [*intent["removed_line_ids"], line.id],
            "cancel_invoice": not remaining, "updated_at": invoices._now()}
        header["line_removal_intent"] = intent
        batch.header_snapshot = header
        session.flush()
        sync_batch_order_labels(session, batch)
        if remaining:
            invoices._replace_freight_allocations(session, batch, remaining, [])
        else:
            for freight in session.scalars(select(InvoiceCustomerFreightRecord).where(InvoiceCustomerFreightRecord.invoice_batch_id == batch.id)):
                session.delete(freight)
        invoices._mark_batch_dirty(batch)
        invoices._mark_shipment_waiting_after_invoice_change(session, batch)
        audit_workflow_change(session, action="invoice.line_removal", record=batch,
            object_type="invoice_batch", before=before, actor_account_id=payload.actor_account_id,
            source="invoice_line_removal", metadata=impact)
        return invoices._batch_detail(session, batch)


def complete_invoice_cancellation(session, batch, evidence):
    """Keep the cancelled batch and immutable files, and close its empty shipment."""
    from mu_contract_api.modules.shipments.invoice_batches import _now
    header = {**(batch.header_snapshot or {}), "invoice_cancelled": evidence}
    header.pop("line_removal_intent", None)
    batch.header_snapshot = header
    batch.status = "已取消"
    batch.edit_state = "正常"
    batch.updated_at = _now()
    batch.row_version += 1
    shipment = session.get(ShipmentRecord, batch.shipment_id)
    if shipment is not None:
        shipment.status = "已取消"
        shipment.row_version += 1
