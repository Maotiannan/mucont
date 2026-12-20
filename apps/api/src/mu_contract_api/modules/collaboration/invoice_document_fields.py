"""Read published packing marks without rebuilding from mutable business data."""
from collections import defaultdict

from sqlalchemy import or_, select, tuple_

from mu_contract_api.modules.documents.models import GeneratedFileRecord as File
from mu_contract_api.modules.invoice_sync.snapshot import model_digest
from mu_contract_api.modules.platform.models import DocumentJobRecord as Job
from mu_contract_api.modules.shipments.invoice_document_model import InvoiceBatchDocumentModel
from mu_contract_api.modules.shipments.invoice_documents import (
    _largest_volume_context,
    _shipping_mark,
)
from mu_contract_api.modules.shipments.models import InvoiceFileSlotRecord as Slot
from mu_contract_api.modules.shipments.workflow_state import InvoiceFileStatus

_PACKING_SOURCES = ("general_pl_xlsx", "ci_xlsx", "pl_xlsx")


def _mark(model_data, *, batch_id, version, expected_hash=None, single_customer_id=None):
    try:
        model = InvoiceBatchDocumentModel.model_validate(model_data)
        if model.invoice_batch_id != batch_id or model.confirmed_version != version:
            return None
        if any(c.invoice_batch_id != batch_id or c.confirmed_version != version for c in model.customers):
            return None
        if expected_hash is not None and model_digest(model) != expected_hash:
            return None
        if single_customer_id is not None and (
                len(model.customers) != 1 or model.customers[0].customer_id != single_customer_id):
            return None
        return _shipping_mark(_largest_volume_context([c.for_rendering() for c in model.customers]))
    except (ValueError, TypeError):
        return None


def published_general_marks(session, batches) -> dict[str, str | None]:
    """Batch-load file/job projections; no storage I/O or per-invoice SQL queries.

    New files identify their frozen task input by ID + hash. Legacy files prove
    the same link by successful task output's slot + immutable file version.
    An awaiting-ledger replacement still exposes its previous published file.
    Single-customer invoices have no General PL: use their CI's PL, or the legacy
    standalone PL when no CI slot exists. Never bypass an unproven preferred slot.
    """
    if not batches:
        return {}
    rows = session.execute(select(Slot, File).outerjoin(File, File.id == Slot.generated_file_id).where(
            tuple_(Slot.invoice_batch_id, Slot.version_number).in_([(b.id, b.published_version) for b in batches]),
            Slot.output_kind.in_(_PACKING_SOURCES))).all()
    grouped = defaultdict(list)
    for slot, file in rows:
        grouped[slot.invoice_batch_id].append((slot, file))
    selected = []
    for candidates in grouped.values():
        for kind in _PACKING_SOURCES:
            preferred = [(slot, file) for slot, file in candidates if slot.output_kind == kind]
            if preferred:
                if len(preferred) == 1:
                    selected.extend(preferred)
                break
    previous_ids = {
        (file.snapshot.get("previous_published_file") or {}).get("generated_file_id")
        for _, file in selected if file and (file.snapshot or {}).get("payment_state") == "awaiting_ledger"
    } - {None}
    previous = {f.id:f for f in session.scalars(select(File).where(File.id.in_(previous_ids)))} if previous_ids else {}
    sources = []
    for slot, file in selected:
        if file is None or (slot.output_kind != "general_pl_xlsx" and not slot.customer_id):
            continue
        if (file.snapshot or {}).get("payment_state") == "awaiting_ledger":
            file = previous.get((file.snapshot.get("previous_published_file") or {}).get("generated_file_id"))
        elif slot.status != InvoiceFileStatus.SUCCEEDED.value:
            continue
        if (file is None or file.object_type != "invoice_batch" or file.object_id != slot.invoice_batch_id
                or file.version_number != slot.version_number or file.output_kind != slot.output_kind):
            continue
        sources.append((slot, file))
    task_ids = {(f.snapshot or {}).get("generation_task_id") for _, f in sources} - {None}
    legacy_ids = {s.invoice_batch_id for s, f in sources if not (f.snapshot or {}).get("generation_task_id") and f.version_id}
    if not task_ids and not legacy_ids:
        return {}
    jobs = session.execute(select(Job.id, Job.object_id,
        Job.payload_snapshot["invoice_execution"]["document_model"].label("model"),
        Job.payload_snapshot["task_summary"]["files"].label("files")).where(
            Job.object_type == "invoice_batch", or_(Job.id.in_(task_ids), Job.object_id.in_(legacy_ids)))).all()
    by_id = {job.id:job for job in jobs}
    legacy_outputs = {}
    for job in jobs:
        for output in job.files or []:
            if (output.get("status") == "succeeded" and output.get("output_kind") in _PACKING_SOURCES
                    and output.get("version_id")):
                key = (job.object_id, output.get("file_id"), output["version_id"], output["output_kind"])
                legacy_outputs.setdefault(key, []).append(job.model)
    marks = {}
    for slot, file in sources:
        snapshot = file.snapshot or {}
        task_id = snapshot.get("generation_task_id")
        customer_id = slot.customer_id if slot.output_kind != "general_pl_xlsx" else None
        if task_id:
            job = by_id.get(task_id)
            if job is not None and job.object_id == slot.invoice_batch_id and snapshot.get("invoice_input_sha256"):
                marks[slot.invoice_batch_id] = _mark(job.model, batch_id=slot.invoice_batch_id,
                    version=slot.version_number, expected_hash=snapshot["invoice_input_sha256"],
                    single_customer_id=customer_id)
        else:
            candidates = legacy_outputs.get((slot.invoice_batch_id, slot.id, file.version_id, slot.output_kind), [])
            values = {_mark(model, batch_id=slot.invoice_batch_id, version=slot.version_number,
                single_customer_id=customer_id) for model in candidates}
            if len(values) == 1:
                marks[slot.invoice_batch_id] = values.pop()
    return marks
