"""One bounded consumer in the existing worker. HTTP never holds a database transaction."""
import logging
import re
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import httpx
from sqlalchemy import and_, or_, select

from mu_contract_api.modules.invoice_sync.models import InvoiceGenerationPublication as Publication

from .prepayment_client import integration_base, invoice_client, invoice_headers

LOGGER = logging.getLogger(__name__)


def response_error_code(response):
    """Retain a bounded business identifier, never remote bodies or credentials."""
    code = f"http_{response.status_code}"
    try:
        remote = response.json().get("error", {}).get("code")
        if isinstance(remote, str) and re.fullmatch(r"[A-Z][A-Z0-9_]{1,100}", remote):
            return f"{code}:{remote}"
    except (ValueError, AttributeError, TypeError):
        pass
    return code


def claim(factory, *, now):
    with factory.begin() as session:
        record = session.scalar(select(Publication).where(or_(
            and_(Publication.delivery_state.in_(("pending", "retry")), Publication.next_attempt_at <= now),
            and_(Publication.delivery_state == "sending", Publication.lease_expires_at <= now),
        )).order_by(Publication.cursor_position).limit(1).with_for_update(skip_locked=True))
        if record is None:
            return None
        if (record.payload or {}).get("schemaVersion") in (2, 3):
            from .prepayment_publication import frozen_generation_matches
            if not frozen_generation_matches(record, record.payload):
                record.delivery_state = "blocked"
                record.last_error_code = "generation_integrity_conflict"
                record.next_attempt_at = record.lease_token = record.lease_expires_at = None
                return None
        record.delivery_state = "sending"
        record.lease_token = uuid4().hex
        record.lease_expires_at = now + timedelta(seconds=90)
        record.attempts += 1
        return record.generation_id, record.lease_token, record.payload


def finish(factory, claim_value, *, now, receipt=None, verified_plan=None, error=None, blocked=False):
    generation_id, lease, _ = claim_value
    with factory.begin() as session:
        identity = session.get(Publication, generation_id)
        batch = None
        if identity is not None and (identity.payload or {}).get('schemaVersion') in (2, 3):
            from mu_contract_api.modules.shipments.workflow_locks import lock_invoice_batch
            batch = lock_invoice_batch(session, identity.invoice_batch_id)
        record = session.scalar(select(Publication).where(Publication.generation_id == generation_id).with_for_update()
            .execution_options(populate_existing=True))
        if record is None or record.lease_token != lease or record.delivery_state != "sending":
            return False
        record.lease_token = None
        record.lease_expires_at = None
        if receipt is not None and batch is not None:
            from .prepayment_publication import applied_plan_matches, frozen_generation_matches, receipt_matches
            from .snapshot import digest
            if (record.payload != claim_value[2] or not frozen_generation_matches(record, record.payload)
                    or not receipt_matches(record.payload, receipt)):
                receipt, error = None, "invalid_receipt"
            elif receipt["result"] == "DUPLICATE":
                if verified_plan and applied_plan_matches(receipt, verified_plan):
                    record.evidence = {**record.evidence,
                        "verified_duplicate": digest([record.payload_sha256, receipt])}
                else:
                    receipt, error = None, "duplicate_plan_unconfirmed"
        record.last_error_code = error
        if receipt is not None:
            record.delivery_state = "delivered"
            record.receipt = receipt
            record.delivered_at = now
            record.next_attempt_at = None
            if batch is not None:
                from .prepayment_publication import acknowledge_files
                acknowledge_files(session, record, batch=batch)
        else:
            record.delivery_state = "blocked" if blocked else "retry"
            record.next_attempt_at = None if blocked else now + timedelta(seconds=min(3600, 5 * 2 ** min(record.attempts, 10)))
            if blocked and batch is not None:
                from mu_contract_api.modules.platform.models import DocumentJobRecord
                job = session.get(DocumentJobRecord, generation_id)
                execution = (job.payload_snapshot or {}).get('invoice_execution', {}) if job else {}
                funding = execution.get('prepayment')
                if funding and funding.get('state') == 'ready':
                    job.payload_snapshot = {**job.payload_snapshot, 'invoice_execution': {
                        **execution, 'prepayment': {**funding, 'state': 'cancel_pending',
                            'cancel_reason': 'delivery_rejected', 'last_error_code': error}}}
        return True


def deliver_one(*, session_factory, settings, client=None, now=None):
    if not settings.muledger_invoice_delivery_enabled:
        return False
    now = now or (lambda: datetime.now(UTC))
    if not settings.muledger_invoice_delivery_url or not settings.muledger_invoice_delivery_token:
        LOGGER.error("invoice_delivery_configuration_missing")
        return False
    claimed = claim(session_factory, now=now())
    if claimed is None:
        return False
    generation_id, _, payload = claimed
    receipt, error, blocked = None, None, False
    verified_plan = None
    try:
        headers = invoice_headers(settings)
        delivery_url = settings.muledger_invoice_delivery_url
        if payload.get("schemaVersion") in (2, 3):
            delivery_url = integration_base(settings, payload["schemaVersion"]) + "/invoice-generations"
        if client is None:
            with invoice_client(settings, httpx.Timeout(20, connect=5)) as sender:
                response = sender.post(delivery_url, json=payload,
                    headers=headers, follow_redirects=False)
        else:
            response = client.post(delivery_url, json=payload,
                headers=headers, follow_redirects=False)
        if response.status_code == 200:
            value = response.json()
            if payload.get('schemaVersion') in (2, 3):
                from .prepayment_contract import GenerationResponse
                validated = GenerationResponse.model_validate(value).model_dump(mode='json')
                from .prepayment_publication import receipt_matches
                if not receipt_matches(payload, validated):
                    error = "invalid_receipt"
                else:
                    if validated["result"] == "DUPLICATE":
                        from .prepayment_client import PrepaymentClient
                        verified_plan = PrepaymentClient(settings, client=client).for_version(payload["schemaVersion"]).get(payload["plan"]["planId"])
                    receipt = validated
            elif (value.get("schemaVersion") == 1 and value.get("generationId") == generation_id
                    and value.get("invoiceBatchId") == payload["invoiceBatchId"]
                    and value.get("publicationSequence") == payload["publicationSequence"]
                    and value.get("result") in {"APPLIED", "DUPLICATE", "IGNORED_STALE"}
                    and isinstance(value.get("ledgerInvoiceId"), str) and value["ledgerInvoiceId"]):
                receipt = {key: value[key] for key in ("schemaVersion", "generationId", "invoiceBatchId",
                                                      "publicationSequence", "result", "ledgerInvoiceId")}
            else:
                error = "invalid_receipt"
        else:
            error = response_error_code(response)
            blocked = response.status_code not in {408, 425, 429} and response.status_code < 500
    except (httpx.HTTPError, OSError, ValueError, TypeError, AttributeError):
        error = "delivery_unavailable"
    finish(session_factory, claimed, now=now(), receipt=receipt, verified_plan=verified_plan, error=error, blocked=blocked)
    return True


def run_delivery_loop(*, stop_event, session_factory, settings, maintenance_paused):
    while not stop_event.is_set():
        worked = False
        try:
            if not maintenance_paused():
                worked = deliver_one(session_factory=session_factory, settings=settings)
        except Exception as exc:
            LOGGER.error("invoice_delivery_check_failed error_type=%s", type(exc).__name__)
        stop_event.wait(0 if worked else 2)
