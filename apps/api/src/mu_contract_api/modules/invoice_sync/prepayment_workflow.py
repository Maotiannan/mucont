"""Durable generation funding: short source transactions around idempotent Ledger calls."""

from copy import deepcopy
from dataclasses import asdict, replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from sqlalchemy import or_, select

from mu_contract_api.core.ids import new_compact_id
from mu_contract_api.modules.platform.models import DocumentJobRecord
from mu_contract_api.modules.shipments.invoice_payment_display import InvoicePaymentDisplay
from mu_contract_api.modules.shipments.invoice_preferences import prepayment_display_enabled
from mu_contract_api.modules.shipments.models import InvoiceBatchRecord
from mu_contract_api.modules.shipments.workflow_locks import lock_invoice_batch

from .legacy_identity import binding_records, bridge_model
from .models import InvoiceGenerationPublication
from .prepayment_client import PrepaymentClient, PrepaymentError
from .prepayment_contract import PlanResponse, financial_hash, validate_response
from .prepayment_snapshot import build_financial_snapshot, same_receivable, source_bindings
from .snapshot import model_digest


class PrepaymentPending(RuntimeError):
    """Leave the persisted task queued, with a bounded retry deadline."""


def unfinished_funding_jobs(session, batch_id):
    return list(
        session.scalars(
            select(DocumentJobRecord.id).where(
                DocumentJobRecord.object_id == batch_id,
                DocumentJobRecord.job_type == "invoice",
                DocumentJobRecord.status != "succeeded",
                or_(
                    DocumentJobRecord.status != "partial_success",
                    DocumentJobRecord.payload_snapshot["invoice_execution"]["prepayment"]["plan"][
                        "state"
                    ]
                    .as_string()
                    .is_distinct_from("APPLIED"),
                ),
                DocumentJobRecord.payload_snapshot["invoice_execution"]["prepayment"]["state"]
                .as_string()
                .in_(("intent", "ready", "cancel_pending")),
            )
        )
    )


def cancel_before_delete(batch_id, *, session_factory):
    with session_factory() as session:
        ids = unfinished_funding_jobs(session, batch_id)
    if not ids:
        return
    from mu_contract_api.core.config import Settings

    client = PrepaymentClient(Settings())
    for task_id in ids:
        cancel_generation_payments(task_id, session_factory=session_factory, client=client)


def freeze_payment_intent(session, batch, model):
    previous = (batch.header_snapshot or {}).get("prepayment_plan")
    records = binding_records(session, [c.customer_id for c in model.customers])
    resolved, identity_evidence = bridge_model(
        session,
        model,
        {
            c.customer_id: records[c.customer_id].muledger_customer_id
            if c.customer_id in records
            else None
            for c in model.customers
        },
    )
    from mu_contract_api.modules.shipments.invoice_line_removal import pending_group_changes
    from .shared_finance import shared_allocations, with_portions
    allocations = shared_allocations(session, resolved)
    snapshot = build_financial_snapshot(
        resolved, source_bindings(session, resolved, previous_plan=previous, shared=allocations),
        group_changes=pending_group_changes(session, batch, {c.customer_id for c in resolved.customers}),
    )
    v3 = bool((batch.header_snapshot or {}).get("requires_shared_v3") or allocations or (previous or {}).get("schemaVersion") == 3)
    if v3:
        owner = (batch.header_snapshot or {}).get("receivable_owner_user_id")
        snapshot = with_portions(snapshot, resolved, allocations, owner)
    return {
        "schema": 3 if v3 else 2,
        "request_id": new_compact_id("payment-intent"),
        "snapshot": snapshot,
        "identity_evidence": identity_evidence,
        "input_sha256": model_digest(model),
        "previous_plan": deepcopy(previous),
        "display": {
            c.customer_id: prepayment_display_enabled(batch.header_snapshot or {}, c.customer_id)
            for c in model.customers
        },
        "state": "intent",
        "attempts": 0,
    }


def _locked_job(session, task_id):
    identity = session.get(DocumentJobRecord, task_id)
    if identity is None:
        raise PrepaymentError("payment_generation_missing")
    batch = lock_invoice_batch(session, identity.object_id)
    job = session.scalar(
        select(DocumentJobRecord)
        .where(DocumentJobRecord.id == task_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if batch is None or job is None:
        raise PrepaymentError("payment_generation_missing")
    return batch, job


def _funding(job):
    return deepcopy((job.payload_snapshot or {}).get("invoice_execution", {}).get("prepayment"))


def _save(job, value):
    job.payload_snapshot = {
        **job.payload_snapshot,
        "invoice_execution": {**job.payload_snapshot["invoice_execution"], "prepayment": value},
    }


def _valid_generation(batch, job):
    saved = job.payload_snapshot["invoice_execution"]
    version = saved["batch_plan"]["confirmed_version"]
    return (
        job.status in {"queued", "running"}
        and batch.confirmed_version == version
        and batch.working_version == version
        and batch.edit_state != "有修改"
    )


def _defer(factory, task_id, error):
    with factory.begin() as session:
        _, job = _locked_job(session, task_id)
        value = _funding(job)
        value["attempts"] = value.get("attempts", 0) + 1
        value["last_error_code"] = error.code
        value["retry_at"] = (
            datetime.now(UTC) + timedelta(seconds=min(300, 2 ** min(value["attempts"], 8)))
        ).isoformat()
        _save(job, value)
    raise PrepaymentPending(error.code) from None


def _finish_cancelled(session, job, value):
    """End this generation, keeping immutable staged versions inaccessible."""
    value["state"] = "cancelled"
    value.pop("retry_at", None)
    _save(job, value)
    summary = job.payload_snapshot.get("task_summary")
    if summary:
        from .status import delivery_error_message
        from mu_contract_api.modules.platform.document_tasks import DocumentTaskSummary
        from mu_contract_api.modules.platform.repository import persist_document_task_summary

        task = DocumentTaskSummary.from_dict(summary)
        task = replace(
            task,
            status="cancelled",
            current_phase="cancelled",
            files=tuple(
                replace(
                    file,
                    status="cancelled",
                    downloadable=False,
                    retryable=False,
                    error_code=value.get("last_error_code") or "delivery_rejected"
                    if value.get("cancel_reason") == "delivery_rejected" else "superseded",
                    error_summary=(delivery_error_message(value.get("last_error_code"))
                        or "账务接收拒绝了本次生成，请先核对账务资料")
                    if value.get("cancel_reason") == "delivery_rejected"
                    else "本次生成已取消，请使用当前版本重新生成",
                )
                for file in task.files
            ),
        )
        persist_document_task_summary(
            session,
            task,
            now=datetime.now(UTC).isoformat(),
            requested_by_account_id=job.requested_by_account_id,
        )
    else:
        job.status = "cancelled"


def _stop_unpublished(session, task_id):
    """Called under batch/job locks; claim takes the same publication row lock."""
    publication = session.scalar(
        select(InvoiceGenerationPublication)
        .where(InvoiceGenerationPublication.generation_id == task_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if publication is None or publication.delivery_state == "cancelled":
        return
    if publication.delivery_state == "delivered":
        if (publication.receipt or {}).get("result") == "IGNORED_STALE":
            return
        raise PrepaymentError("PREPAYMENT_ALREADY_APPLIED")
    known_rejection = publication.delivery_state == "blocked" and (publication.last_error_code or "").split(":", 1)[0] in {
        "http_400",
        "http_401",
        "http_403",
        "http_409",
        "http_422",
    }
    if (publication.attempts or publication.delivery_state == "sending") and not known_rejection:
        # A timeout may have committed at Ledger. Keep the same publication alive
        # until its receipt resolves; never race release against an unknown send.
        raise PrepaymentError("payment_delivery_in_progress", retryable=True)
    publication.delivery_state = "cancelled"
    publication.next_attempt_at = None
    publication.lease_token = None
    publication.lease_expires_at = None


def _settle_previous_intents(task_id, *, session_factory, client):
    """A changed invoice cannot leave an older uncommitted reservation stranded."""
    with session_factory() as session:
        job = session.get(DocumentJobRecord, task_id)
        current_hash = financial_hash(_funding(job)["snapshot"])
        ids = session.scalars(
            select(DocumentJobRecord.id).where(
                DocumentJobRecord.object_id == job.object_id,
                DocumentJobRecord.job_type == "invoice",
                DocumentJobRecord.id != task_id,
                DocumentJobRecord.created_at <= job.created_at,
                DocumentJobRecord.payload_snapshot["invoice_execution"]["prepayment"]["state"]
                .as_string()
                .in_(("intent", "ready", "cancel_pending")),
                DocumentJobRecord.status != "succeeded",
            )
        ).all()
    for previous_id in ids:
        try:
            with session_factory.begin() as session:
                _, previous_job = _locked_job(session, previous_id)
                funding = _funding(previous_job)
                if (
                    funding.get("state") == "ready"
                    and funding.get("plan")
                    and funding["plan"]["financialHash"] == current_hash
                ):
                    _stop_unpublished(session, previous_id)
                    # Transfer recovery to the newer intent using the same plan.
                    # Keeping the reservation prevents a retry from taking new money.
                    _finish_cancelled(session, previous_job, funding)
                    continue
            cancel_generation_payments(previous_id, session_factory=session_factory, client=client)
        except PrepaymentError as error:
            if error.code != "PREPAYMENT_ALREADY_APPLIED":
                raise


def prepare_generation_payments(task_id, *, session_factory, settings=None, client=None):
    with session_factory() as session:
        job = session.get(DocumentJobRecord, task_id)
        value = _funding(job) if job else None
        batch = session.get(InvoiceBatchRecord, job.object_id) if job else None
        valid = bool(batch and job and _valid_generation(batch, job))
    if value is None:
        return None
    if value.get("state") == "cancel_pending":
        if client is None:
            from mu_contract_api.core.config import Settings

            client = PrepaymentClient(settings or Settings())
        cancel_generation_payments(task_id, session_factory=session_factory, client=client)
        raise PrepaymentError("payment_generation_cancelled")
    if value.get("state") == "cancelled":
        raise PrepaymentError("payment_generation_cancelled")
    if not valid:
        if client is None:
            from mu_contract_api.core.config import Settings

            client = PrepaymentClient(settings or Settings())
        cancel_generation_payments(task_id, session_factory=session_factory, client=client)
        raise PrepaymentError("payment_generation_superseded")
    if value.get("plan"):
        return value
    if value.get("retry_at") and datetime.fromisoformat(value["retry_at"]) > datetime.now(UTC):
        raise PrepaymentPending("payment_retry_wait")
    if client is None:
        from mu_contract_api.core.config import Settings

        client = PrepaymentClient(settings or Settings())
    if value.get("schema") == 3 and isinstance(client, PrepaymentClient):
        client = client.for_version(3)
    try:
        request = value.get("reserve_request")
        if request is None:
            _settle_previous_intents(task_id, session_factory=session_factory, client=client)
            with session_factory() as session:
                batch = session.get(InvoiceBatchRecord, job.object_id)
                previous = deepcopy((batch.header_snapshot or {}).get("prepayment_plan"))
            if (
                previous
                and previous["state"] in {"RESERVED", "APPLIED"}
                and financial_hash(value["snapshot"]) == previous["financialHash"]
            ):
                request = {
                    "schemaVersion": value["schema"],
                    "requestId": value["request_id"],
                    "mode": "REUSE",
                    "snapshot": value["snapshot"],
                    "previousPlan": previous["plan"],
                    "expectedRevision": None,
                }
            else:
                preview = client.preview(value["snapshot"])
                if not same_receivable(value["snapshot"], preview["snapshot"]):
                    raise PrepaymentError("payment_preview_scope_mismatch")
                request = {
                    "schemaVersion": value["schema"],
                    "requestId": value["request_id"],
                    "mode": "RECALCULATE",
                    "snapshot": preview["snapshot"],
                    "previousPlan": preview["previousPlan"],
                    "expectedRevision": preview["revision"],
                }
            with session_factory.begin() as session:
                batch, job = _locked_job(session, task_id)
                current = _funding(job)
                if not _valid_generation(batch, job) or current.get("state") != "intent":
                    raise PrepaymentError("payment_generation_superseded")
                if current.get("reserve_request") and current["reserve_request"] != request:
                    raise PrepaymentError("payment_request_changed")
                current["reserve_request"] = request
                current["previous_plan"] = previous
                _save(job, current)
                value = current
        # The command was committed before any remote reservation. Ambiguous timeouts
        # repeat exactly this request, never a new requestId or a fresh preview.
        try:
            result = client.reserve(request)
        except PrepaymentError as error:
            if not error.retryable and not value.get("attempts"):
                with session_factory.begin() as session:
                    _, failed_job = _locked_job(session, task_id)
                    failed_value = _funding(failed_job)
                    failed_value["reserve_rejected"] = True
                    _save(failed_job, failed_value)
            raise
        result = validate_response(PlanResponse, result)
        scope_matches = (
            financial_hash(request["snapshot"]) == result["financialHash"]
            if request["mode"] == "REUSE"
            else same_receivable(request["snapshot"], result["snapshot"])
        )
        if result["schemaVersion"] != request["schemaVersion"] or not scope_matches or result["state"] not in {"RESERVED", "APPLIED"}:
            raise PrepaymentError("payment_plan_scope_mismatch")
        with session_factory.begin() as session:
            batch, job = _locked_job(session, task_id)
            current = _funding(job)
            if (
                current["request_id"] != value["request_id"]
                or current.get("reserve_request") != request
            ):
                raise PrepaymentError("payment_request_changed")
            current["plan"] = result
            current.pop("retry_at", None)
            current.pop("last_error_code", None)
            if not _valid_generation(batch, job) or current.get("state") == "cancel_pending":
                current["state"] = "cancel_pending"
            else:
                current["state"] = "ready"
                batch.header_snapshot = {**(batch.header_snapshot or {}), "prepayment_plan": result}
            _save(job, current)
        if current["state"] == "cancel_pending":
            cancel_generation_payments(task_id, session_factory=session_factory, client=client)
            raise PrepaymentError("payment_generation_superseded")
        return current
    except PrepaymentError as error:
        if error.retryable:
            _defer(session_factory, task_id, error)
        raise


def cancel_generation_payments(task_id, *, session_factory, client):
    with session_factory.begin() as session:
        _, job = _locked_job(session, task_id)
        value = _funding(job)
        if value is None or value.get("state") == "cancelled":
            return
        _stop_unpublished(session, task_id)
        previous = value.get("previous_plan")
        request = value.get("reserve_request") or {}
        reused_applied = bool(
            previous
            and previous["state"] == "APPLIED"
            and request.get("mode") == "REUSE"
            and (not value.get("plan") or value["plan"]["plan"] == previous["plan"])
        )
        if reused_applied:
            # Cancelling a new presentation does not cancel the older applied money.
            _finish_cancelled(session, job, value)
            return
        if (
            value.get("plan", {}).get("state") == "APPLIED"
            and value.get("cancel_reason") == "ignored_stale"
        ):
            _finish_cancelled(session, job, value)
            return
        if value.get("plan", {}).get("state") == "APPLIED":
            raise PrepaymentError("PREPAYMENT_ALREADY_APPLIED")
        value["state"] = "cancel_pending"  # Local fence precedes the network request.
        _save(job, value)
    try:
        _release_cancelled_intent(
            task_id, session_factory=session_factory, client=client, value=value
        )
    except PrepaymentError as error:
        if error.retryable:
            _defer(session_factory, task_id, error)
        raise


def _release_cancelled_intent(task_id, *, session_factory, client, value):
    if value.get("schema") == 3 and isinstance(client, PrepaymentClient):
        client = client.for_version(3)
    plan = value.get("plan")
    if plan is None and value.get("reserve_request") and not value.get("reserve_rejected"):
        # POST may have succeeded even when no response reached MuCont.
        try:
            plan = client.get_by_request(value["request_id"])
        except PrepaymentError as error:
            if error.code != "PREPAYMENT_PLAN_NOT_FOUND":
                raise
            # A 404 cannot rule out an in-flight POST. Completing the same command
            # makes its existence definite, then releases it under the Ledger lock.
            plan = client.reserve(value["reserve_request"])
    if plan:
        if plan["state"] == "APPLIED":
            _restore_applied_after_cancel(session_factory, task_id, plan)
            raise PrepaymentError("PREPAYMENT_ALREADY_APPLIED")
        if plan["state"] != "RELEASED":
            try:
                plan = client.release(
                    plan["plan"]["planId"],
                    {
                        "schemaVersion": value["schema"],
                        "requestId": value["request_id"] + ":cancel",
                        "expectedVersion": plan["plan"]["version"],
                        "reason": "MuCont generation cancelled before publication",
                    },
                )
            except PrepaymentError as error:
                if error.code == "PREPAYMENT_ALREADY_APPLIED":
                    actual = client.get(plan["plan"]["planId"])
                    if (actual["state"] != "APPLIED" or actual["plan"] != plan["plan"]
                            or actual["snapshot"]["invoiceBatchId"] != plan["snapshot"]["invoiceBatchId"]):
                        raise PrepaymentError("payment_apply_unconfirmed", retryable=True) from None
                    _restore_applied_after_cancel(session_factory, task_id, actual)
                raise
        if plan["state"] != "RELEASED":
            raise PrepaymentError("payment_release_unconfirmed", retryable=True)
    with session_factory.begin() as session:
        batch, job = _locked_job(session, task_id)
        current = _funding(job)
        if plan:
            current["plan"] = plan
            existing = (batch.header_snapshot or {}).get("prepayment_plan")
            if existing and existing["plan"] == plan["plan"]:
                batch.header_snapshot = {**batch.header_snapshot, "prepayment_plan": plan}
        _finish_cancelled(session, job, current)


def _restore_applied_after_cancel(factory, task_id, plan):
    """Ledger won the apply/release race; recover the real receipt, never free money."""
    with factory.begin() as session:
        batch, job = _locked_job(session, task_id)
        value = _funding(job)
        value.update(state="ready", plan=plan)
        _save(job, value)
        from .prepayment_publication import acknowledge_files

        publication = session.get(InvoiceGenerationPublication, task_id)
        if publication and (publication.receipt or {}).get("result") == "IGNORED_STALE":
            _finish_cancelled(session, job, value)
        elif publication and publication.delivery_state == "delivered":
            acknowledge_files(session, publication, batch=batch)
        elif publication and publication.payload:
            # A late accepted delivery won the Ledger lock. Reopen exactly the
            # same immutable generation to obtain its idempotent receipt.
            publication.delivery_state = "retry"
            publication.next_attempt_at = datetime.now(UTC)
            publication.last_error_code = None


def display_payments(funding):
    if not funding:
        return {}
    plan = validate_response(PlanResponse, funding["plan"])
    return {
        g["billingGroupId"]: InvoicePaymentDisplay(
            Decimal(g["totalAmount"]),
            Decimal(g["prepaymentAmount"]),
            Decimal(g["paidBeforeAmount"]),
            Decimal(g["remainingAmount"]),
            funding["display"].get(g["billingGroupId"], True),
        )
        for g in plan["groups"]
    }


def display_fingerprint(payments):
    return {
        key: {
            name: str(value) if isinstance(value, Decimal) else value
            for name, value in asdict(row).items()
        }
        for key, row in payments.items()
    }
