"""Recover provable historical generations from frozen jobs and immutable file versions."""
import re
from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy import select

from mu_contract_api.modules.file_storage.models import StorageFileVersionRecord
from mu_contract_api.modules.invoice_sync.legacy_identity import (
    LegacyIdentityError,
    binding_records,
    bridge_model,
)
from mu_contract_api.modules.invoice_sync.models import InvoiceGenerationPublication as Publication
from mu_contract_api.modules.invoice_sync.snapshot import build_snapshot, digest, model_digest
from mu_contract_api.modules.platform.models import (
    AuditLogRecord,
    DocumentJobRecord,
    StorageObjectRecord,
)
from mu_contract_api.modules.shipments.invoice_document_model import InvoiceBatchDocumentModel
from mu_contract_api.modules.shipments.workflow_locks import lock_invoice_batch
from mu_contract_api.modules.shipments.workflow_state import required_invoice_output_kinds


def candidate(session, batch, *, diagnostics=None, legacy_bindings=None):
    jobs = session.scalars(select(DocumentJobRecord).where(
        DocumentJobRecord.job_type == "invoice", DocumentJobRecord.object_id == batch.id,
        DocumentJobRecord.object_type == "invoice_batch",
    ).order_by(DocumentJobRecord.updated_at, DocumentJobRecord.id)).all()
    accumulated, latest = {}, None
    reason = "no_frozen_successful_generation"
    for job in jobs:
        saved = job.payload_snapshot or {}
        execution = saved.get("invoice_execution") or {}
        # Historical presentation corrections can prove the final published labels.
        # This read-only reconstruction never makes a live correction trigger delivery.
        try:
            if not execution.get("document_model"):
                if diagnostics is not None:
                    diagnostics.append({"generationId": job.id, "reason": "missing_frozen_input"})
                continue
            model = InvoiceBatchDocumentModel.model_validate(execution["document_model"])
            if model.invoice_batch_id != batch.id or model.confirmed_version != execution["batch_plan"]["confirmed_version"]:
                continue
            key = model_digest(model)
            output = required_invoice_output_kinds(customer_count=len(model.customers))
            required = {(c.customer_id, kind) for c in model.customers for kind in output.customer_blocking}
            required.update(("general", kind) for kind in output.general_blocking)
            plans = {slot["id"]:slot for slot in execution["slot_plans"] if slot["output_kind"] != "pd_xlsx"}
            summaries = {file["file_id"]:file for file in saved["task_summary"]["files"] if file["output_kind"] != "pd_xlsx"}
            if not plans or set(plans) != set(summaries):
                continue
            proven = accumulated.setdefault(key, {})
            for slot_id, file in summaries.items():
                slot = plans[slot_id]
                if file["status"] != "succeeded" or slot["version_number"] != model.confirmed_version:
                    continue
                version = session.get(StorageFileVersionRecord, file.get("version_id"))
                obj = session.get(StorageObjectRecord, version.storage_object_id) if version else None
                if (version is None or version.status != "confirmed" or version.byte_size <= 0
                    or version.storage_object_id != file.get("storage_object_id") or obj is None
                    or obj.linked_object_type != "invoice_batch" or obj.linked_object_id != batch.id):
                    continue
                proven[(slot["scope_key"], slot["output_kind"])] = {
                    "versionId":version.id, "storageObjectId":version.storage_object_id,
                    "sha256":version.sha256, "outputKind":slot["output_kind"], "scopeKey":slot["scope_key"],
                    "generationId":job.id}
            if any(file["status"] != "succeeded" for file in summaries.values()) or not required <= proven.keys():
                reason = "incomplete_successful_file_evidence"
                continue
            identity_evidence = None
            financial_model = model
            if legacy_bindings is not None:
                financial_model, identity_evidence = bridge_model(session, model, legacy_bindings)
            missing = [c.customer_id for c in financial_model.customers if not c.muledger_customer_id]
            if missing:
                reason = "missing_frozen_customer_binding"
                if diagnostics is not None:
                    diagnostics.append({"generationId": job.id, "reason": reason, "billingGroupIds": missing})
                continue
            payload = build_snapshot(financial_model, generation_id=job.id, publication_sequence=1,
                generated_at=datetime.fromisoformat(job.updated_at))
            item = {"invoiceBatchId":batch.id, "generationId":job.id, "documentVersion":model.confirmed_version,
                "payload":payload, "inputSha256":key,
                "evidence":{"source":"frozen_jobs_and_file_versions", "files":[proven[k] for k in sorted(required)]}}
            if identity_evidence is not None:
                item['evidence']['identityBridge'] = identity_evidence
            item["proofSha256"] = digest(item)
            if latest is None or model.confirmed_version >= latest["documentVersion"]:
                latest = item
        except LegacyIdentityError as exc:
            reason = str(exc)
            if diagnostics is not None:
                diagnostics.append({'generationId': job.id, 'reason': reason})
        except (ValueError, KeyError, TypeError) as exc:
            reason = "invalid_or_unbound_frozen_generation"
            if diagnostics is not None:
                diagnostics.append({"generationId": job.id, "reason": reason, "errorType": type(exc).__name__})
    if latest is not None:
        if batch.published_version and latest["documentVersion"] < batch.published_version:
            return None, "latest_published_version_not_proven"
        frozen = (batch.header_snapshot or {}).get("generation_input")
        if isinstance(frozen, dict) and frozen.get("confirmed_version") == batch.published_version:
            try:
                if model_digest(InvoiceBatchDocumentModel.model_validate(frozen)) != latest["inputSha256"]:
                    return None, "latest_published_input_not_proven"
            except ValueError:
                return None, "invalid_published_input"
    return latest, reason


def preview_batch(session, batch, *, legacy_bindings=None):
    existing = session.scalar(select(Publication).where(Publication.invoice_batch_id == batch.id,
        Publication.cursor_position.is_not(None)).order_by(Publication.publication_sequence.desc()).limit(1))
    if existing:
        return {"invoiceBatchId":batch.id,"invoiceNo":batch.invoice_number,"status":"already_published",
                "generationId":existing.generation_id}
    diagnostics = []
    value, reason = candidate(session, batch, diagnostics=diagnostics, legacy_bindings=legacy_bindings)
    if value is None:
        return {"invoiceBatchId":batch.id,"invoiceNo":batch.invoice_number,
                "status":"not_generated" if not batch.published_version and reason == "no_frozen_successful_generation" else "blocked",
                "reason":reason, "diagnostics":diagnostics}
    if session.get(Publication, value["generationId"]) is not None:
        return {"invoiceBatchId":batch.id,"invoiceNo":batch.invoice_number,"status":"blocked","reason":"existing_blocked_publication"}
    return {**value,"status":"ready"}


def historical_order_lengths(session, batch):
    """Independent sizing evidence, never authorization to import a financial snapshot."""
    jobs = session.scalars(select(DocumentJobRecord).where(
        DocumentJobRecord.job_type == "invoice", DocumentJobRecord.object_id == batch.id,
        DocumentJobRecord.object_type == "invoice_batch",
    ).order_by(DocumentJobRecord.updated_at.desc(), DocumentJobRecord.id.desc()))
    for job in jobs:
        saved = job.payload_snapshot or {}
        raw = (saved.get("invoice_execution") or {}).get("document_model")
        files = (saved.get("task_summary") or {}).get("files") or []
        if not raw or not any(f.get("status") == "succeeded" and f.get("output_kind") != "pd_xlsx" for f in files):
            continue
        try:
            model = InvoiceBatchDocumentModel.model_validate(raw)
        except ValueError:
            continue
        if model.invoice_batch_id != batch.id or model.confirmed_version != batch.published_version:
            continue
        return [{"invoiceBatchId":batch.id, "invoiceNo":batch.invoice_number,
                 "billingGroupId":customer.customer_id, "generationId":job.id,
                 "documentVersion":model.confirmed_version, "source":"frozen_generation_input",
                 "length":len("/".join(customer.order_display_numbers.get(order.upper(), order)
                    for order in dict.fromkeys(customer.order_numbers)))} for customer in model.customers]
    return []


def apply_candidate(session, expected, *, legacy_bindings=None, actor_account_id=None,
                    reason=None, plan_sha256=None):
    from mu_contract_api.modules.invoice_sync.publications import allocate_cursor_position
    if legacy_bindings is not None and (
            not actor_account_id or not str(reason or '').strip()
            or not re.fullmatch(r'[a-f0-9]{64}', str(plan_sha256 or ''))):
        raise ValueError('Legacy bridge requires actor, reason and reviewed plan SHA256')
    batch = lock_invoice_batch(session, expected["invoiceBatchId"])
    if batch is None:
        return "source_unavailable"
    if legacy_bindings is not None:
        binding_records(session, legacy_bindings, lock=True)
    current = preview_batch(session, batch, legacy_bindings=legacy_bindings)
    if current["status"] == "already_published":
        return "already_published"
    if current.get("proofSha256") != expected.get("proofSha256") or current["status"] != "ready":
        return "preview_changed"
    payload = current["payload"]
    now = datetime.now(UTC)
    session.add(Publication(generation_id=payload["generationId"], invoice_batch_id=batch.id,
        document_version=payload["documentVersion"], publication_sequence=1,
        cursor_position=allocate_cursor_position(session), input_sha256=current["inputSha256"],
        payload=payload, payload_sha256=digest(payload), evidence=current["evidence"], created_at=now,
        delivery_state="pending", attempts=0, next_attempt_at=now))
    if legacy_bindings is not None:
        session.add(AuditLogRecord(id=str(uuid4()), actor_account_id=actor_account_id,
            action='invoice.ledger.history_identity_bridge', object_type='invoice_generation',
            object_id=payload['generationId'], before=None,
            after={'invoiceBatchId': batch.id, 'deliveryState': 'pending'},
            event_metadata={'reason': reason, 'reviewedPlanSha256': plan_sha256,
                'proofSha256': current['proofSha256'], 'inputSha256': current['inputSha256'],
                'payloadSha256': digest(payload), 'identityBridge': current['evidence']['identityBridge']},
            correlation_id=payload['generationId'], created_at=now.isoformat()))
    session.flush()
    return "published"
