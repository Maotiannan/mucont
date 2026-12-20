"""The caller holds the invoice root lock and commits file success with the outbox."""
from datetime import UTC, datetime

from sqlalchemy import func, select, text

from mu_contract_api.modules.documents.models import GeneratedFileRecord
from mu_contract_api.modules.invoice_sync.models import InvoiceGenerationPublication as Publication
from mu_contract_api.modules.invoice_sync.snapshot import build_snapshot, digest, model_digest
from mu_contract_api.modules.shipments.models import InvoiceFileSlotRecord
from mu_contract_api.modules.shipments.workflow_state import InvoiceEditState, InvoiceFileStatus, required_invoice_output_kinds


def publish_completed_generation(session, *, batch, task, model, correction_id=None):
    """PD, reads, corrections, partial failures and superseded work cannot publish finance."""
    if correction_id or batch.edit_state == InvoiceEditState.DIRTY.value:
        return None
    if batch.working_version != model.confirmed_version or batch.confirmed_version != model.confirmed_version:
        return None
    from .prepayment_publication import generation_funding
    funding = generation_funding(session, task.task_id)
    cancelling = bool(funding and funding["snapshot"].get("groupChanges", {}).get("cancelInvoice") and not model.customers)
    requested = [file for file in task.files if file.output_kind != "pd_xlsx"]
    if (not requested and not cancelling) or any(file.status != "succeeded" for file in requested):
        return None
    existing = session.get(Publication, task.task_id)
    if existing is not None:
        return existing
    required = set()
    if not cancelling:
        plan = required_invoice_output_kinds(customer_count=len(model.customers))
        required = {(customer.customer_id, kind) for customer in model.customers for kind in plan.customer_blocking}
        required.update(("general", kind) for kind in plan.general_blocking)
    session.flush()
    rows = session.execute(select(InvoiceFileSlotRecord, GeneratedFileRecord)
        .outerjoin(GeneratedFileRecord, GeneratedFileRecord.id == InvoiceFileSlotRecord.generated_file_id)
        .where(InvoiceFileSlotRecord.invoice_batch_id == batch.id,
               InvoiceFileSlotRecord.version_number == model.confirmed_version)).all()
    files = {(slot.scope_key, slot.output_kind): (slot, file) for slot, file in rows}
    if any(key not in files or files[key][0].status != InvoiceFileStatus.SUCCEEDED.value
           or files[key][1] is None for key in required):
        return None
    selected = [files[key][1] for key in sorted(required)]
    if funding and any(file.status in {'queued', 'running'} for file in task.files):
        return None
    input_hash = model_digest(model)
    evidence = {"files": [{"id": file.id, "versionId": file.version_id, "sha256": file.file_hash,
                          "outputKind": file.output_kind} for file in selected],
                "inputSha256": input_hash}
    error = None
    if any(file.version_number != model.confirmed_version or file.object_id != batch.id
           or (file.snapshot or {}).get("invoice_input_sha256") != input_hash for file in selected):
        error = "unverified_generation_input"
    now = datetime.now(UTC)
    sequence = (session.scalar(select(func.max(Publication.publication_sequence))
        .where(Publication.invoice_batch_id == batch.id)) or 0) + 1
    payload = None
    if not error:
        try:
            if funding:
                from .prepayment_publication import build_generation_payload
                if any((file.snapshot or {}).get('payment_plan') != funding['plan']['plan'] for file in selected):
                    raise ValueError('unverified_payment_generation_input')
                payload = build_generation_payload(model, funding, generation_id=task.task_id,
                    publication_sequence=sequence, generated_at=now)
            else:
                payload = build_snapshot(model, generation_id=task.task_id,
                                         publication_sequence=sequence, generated_at=now)
        except ValueError as exc:
            error = str(exc)  # Pure validation uses fixed codes, never customer text or credentials.
    position = None
    if payload is not None:
        # Hold until COMMIT so a visible watermark never skips an earlier uncommitted publication.
        # Root locks are always taken first; the short global lock is the last acquired lock.
        position = allocate_cursor_position(session)
    record = Publication(generation_id=task.task_id, invoice_batch_id=batch.id,
        document_version=model.confirmed_version, publication_sequence=sequence if payload else None,
        cursor_position=position, input_sha256=input_hash, payload=payload,
        payload_sha256=digest(payload) if payload else None, evidence=evidence, created_at=now,
        delivery_state="pending" if payload else "blocked", attempts=0,
        next_attempt_at=now if payload else None, last_error_code=error)
    session.add(record)
    if funding and error:
        from mu_contract_api.modules.platform.models import DocumentJobRecord
        job = session.get(DocumentJobRecord, task.task_id)
        job.payload_snapshot = {**job.payload_snapshot, 'invoice_execution': {
            **job.payload_snapshot['invoice_execution'], 'prepayment': {
                **funding, 'state': 'cancel_pending', 'cancel_reason': 'invalid_publication', 'last_error_code': error}}}
    session.flush()
    return record


def allocate_cursor_position(session):
    if session.get_bind().dialect.name == "postgresql":
        session.execute(text("SELECT pg_advisory_xact_lock(7450032165)"))
    return (session.scalar(select(func.max(Publication.cursor_position))) or 0) + 1
