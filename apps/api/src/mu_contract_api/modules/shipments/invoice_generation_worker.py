"""Persistent invoice and PI plans consumed by the existing file-worker process.

Postgres session advisory locks survive individual transaction commits and are
released by the database when a worker connection dies. No elapsed-time lease
can expire underneath a long LibreOffice conversion.
"""
import logging
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from tempfile import gettempdir

from sqlalchemy import or_, select, text, tuple_
from sqlalchemy.exc import DBAPIError

from mu_contract_api.modules.platform.models import DocumentJobRecord
from mu_contract_api.modules.shipments.invoice_documents import (
    InvoiceGenerationLeaseLost,
    fail_invoice_generation,
    resume_invoice_generation,
)

LOGGER = logging.getLogger(__name__)


@contextmanager
def invoice_task_lock(engine, task_id: str):
    key = int.from_bytes(sha256(f"invoice:{task_id}".encode()).digest()[:8], "big", signed=True)
    if engine.dialect.name == "postgresql":
        with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
            acquired = connection.scalar(text("SELECT pg_try_advisory_lock(:key)"), {"key": key})
            try:
                yield bool(acquired)
            finally:
                if acquired:
                    try:
                        connection.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": key})
                    except DBAPIError:
                        # A dead lease connection already released its advisory lock.
                        # Preserve the attempt-fencing error from the work itself.
                        connection.invalidate()
                        LOGGER.warning("generation_lease_connection_lost task_id=%s", task_id)
    else:
        # SQLite is used only for isolated tests/dev; use an OS process lock.
        import fcntl
        database = sha256(str(engine.url).encode()).hexdigest()[:16]
        with (Path(gettempdir()) / f"mucont-invoice-{database}-{key}.lock").open("a") as handle:
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                yield False
            else:
                try:
                    yield True
                finally:
                    fcntl.flock(handle, fcntl.LOCK_UN)


@dataclass
class _LaneCursor:
    # Ephemeral ordering hint only. A restart always starts with the oldest durable job.
    after: tuple[str, str, str] | None = None


def run_pending_invoice_generation(*, session_factory, storage, file_service, runtime=None, limit=20, max_files=None,
                                   job_types=("invoice", "pi", "contract_attachment", "invoice_general"),
                                   cursor: _LaneCursor | None = None):
    order = (DocumentJobRecord.updated_at, DocumentJobRecord.created_at, DocumentJobRecord.id)
    if cursor and cursor.after:
        # Try later jobs first, wrapping around even if the deferred job is the only one.
        order = (tuple_(*order) <= cursor.after, *order)
        cursor.after = None
    with session_factory() as session:
        ids = session.scalars(select(DocumentJobRecord.id).where(
            or_(DocumentJobRecord.status.in_(("queued", "running")),
                DocumentJobRecord.payload_snapshot["invoice_execution"]["prepayment"]["state"].as_string() == "cancel_pending"),
            or_(DocumentJobRecord.payload_snapshot['task_summary']['current_phase'].as_string().is_(None),
                DocumentJobRecord.payload_snapshot['task_summary']['current_phase'].as_string() != 'awaiting_ledger',
                DocumentJobRecord.payload_snapshot['invoice_execution']['prepayment']['state'].as_string() == 'cancel_pending'),
            DocumentJobRecord.job_type.in_(job_types),
            or_(
                (DocumentJobRecord.job_type == "invoice_general") &
                (DocumentJobRecord.payload_snapshot["general_execution"]["schema"].as_integer() == 1),
                (DocumentJobRecord.job_type == "invoice") &
                (DocumentJobRecord.payload_snapshot["invoice_execution"]["schema"].as_integer() == 1),
                (DocumentJobRecord.job_type == "pi") &
                (DocumentJobRecord.payload_snapshot["pi_execution"]["schema"].as_integer() == 1),
                (DocumentJobRecord.job_type == "contract_attachment") &
                (DocumentJobRecord.payload_snapshot["attachment_execution"]["schema"].as_integer() == 1),
            ),
        ).order_by(*order).limit(limit)).all()
    for task_id in ids:
        with invoice_task_lock(session_factory.kw["bind"], task_id) as acquired:
            if not acquired:
                continue
            kind, expected_attempt, expected_plans = None, None, {}
            try:
                with session_factory() as session:
                    job = session.get(DocumentJobRecord, task_id)
                    funding = (job.payload_snapshot or {}).get('invoice_execution', {}).get('prepayment') if job else None
                    cancelling = funding and funding.get('state') == 'cancel_pending'
                    if job is None or (job.status not in {"queued", "running"} and not cancelling):
                        continue
                    if not cancelling and (job.payload_snapshot or {}).get('task_summary', {}).get('current_phase') == 'awaiting_ledger':
                        continue
                    position = (job.updated_at, job.created_at, job.id)
                    kind = job.job_type
                    expected_attempt = job.attempts
                    expected_plans = {slot["id"]: slot["attempt_count"] for slot in
                        (job.payload_snapshot or {}).get("invoice_execution", {}).get("slot_plans", [])}
                if cancelling:
                    from datetime import UTC, datetime
                    from mu_contract_api.core.config import Settings
                    from mu_contract_api.modules.invoice_sync.prepayment_client import PrepaymentClient
                    from mu_contract_api.modules.invoice_sync.prepayment_workflow import cancel_generation_payments
                    if funding.get('retry_at') and datetime.fromisoformat(funding['retry_at']) > datetime.now(UTC):
                        continue
                    cancel_generation_payments(task_id, session_factory=session_factory, client=PrepaymentClient(Settings()))
                    return True
                def execute(kind=kind, task_id=task_id, expected_attempt=expected_attempt):
                    if kind == "invoice_general":
                        from mu_contract_api.modules.shipments.general_document_tasks import resume_general_documents
                        from ..accounts.attachment_access import recovery_factory
                        authorized = recovery_factory(session_factory,task_id)
                        return resume_general_documents(task_id, session_factory=authorized,
                            storage=storage, file_service=file_service)
                    if kind == "contract_attachment":
                        from mu_contract_api.modules.orders.attachment_tasks import (
                            resume_attachment_generation,
                        )
                        from ..accounts.attachment_access import recovery_factory
                        from fastapi import HTTPException
                        from ..platform.repository import fail_document_task as reject_task
                        try:
                            authorized = recovery_factory(session_factory, task_id)
                        except HTTPException as exc:
                            if exc.status_code == 503:
                                raise
                            changed = exc.status_code == 409
                            reject_task(session_factory, task_id, expected_attempt=expected_attempt,
                                        error_code="superseded" if changed else "authorization_changed",
                                        error_summary="客户唛头已变更，请重新生成" if changed else "签发授权已变更，请重新登录并签发")
                            return
                        return resume_attachment_generation(task_id, session_factory=authorized,
                            storage=storage, file_service=file_service)
                    if kind == "pi":
                        from fastapi import HTTPException

                        from ..accounts.attachment_access import recovery_factory
                        from ..platform.repository import fail_document_task as reject_pi
                        from ..real_flow.errors import BusinessPiConflictError
                        from ..real_flow.pi_generation_queue import resume_pi_generation

                        try:
                            authorized = recovery_factory(session_factory, task_id)
                        except (HTTPException, BusinessPiConflictError) as exc:
                            if isinstance(exc, HTTPException) and exc.status_code not in (401, 403, 409):
                                raise
                            changed = isinstance(exc, BusinessPiConflictError) or exc.status_code == 409
                            reject_pi(
                                session_factory, task_id, expected_attempt=expected_attempt,
                                error_code="superseded" if changed else "authorization_changed",
                                error_summary=(
                                    "客户或唛头在排队期间已变更，请核对后重新生成"
                                    if changed else "签发授权已变更，请核对账号和客户权限后重新生成"
                                ),
                            )
                            return
                        return resume_pi_generation(task_id, session_factory=authorized,
                            storage=storage, file_service=file_service)
                    from ..accounts.attachment_access import recovery_factory
                    authorized = recovery_factory(session_factory, task_id)
                    return resume_invoice_generation(task_id, session_factory=authorized,
                        storage=storage, file_service=file_service, max_files=max_files)
                if runtime is None:
                    execute()
                else:
                    with runtime.track_mutation("file_write"):
                        execute()
            except Exception as exc:
                from fastapi import HTTPException
                if kind in {"contract_attachment", "invoice", "invoice_general", "pi"} and isinstance(exc, HTTPException) and exc.status_code == 503:
                    # Keep the job and the idle delay without blocking unrelated employees.
                    if cursor is not None:
                        cursor.after = position
                    return False
                from mu_contract_api.modules.invoice_sync.prepayment_workflow import PrepaymentPending
                if isinstance(exc, PrepaymentPending):
                    return False
                from mu_contract_api.modules.orders.attachment_tasks import AttachmentAttemptLost
                from mu_contract_api.modules.real_flow.service import PiGenerationLeaseLost
                if isinstance(exc, (InvoiceGenerationLeaseLost, PiGenerationLeaseLost, AttachmentAttemptLost)):
                    return False
                # Access/maintenance failures preserve the queued plan for recovery.
                from mu_contract_api.modules.platform.storage_runtime import StorageUnavailableError
                if isinstance(exc, StorageUnavailableError):
                    return False
                if kind is None:
                    return False
                # Source location is enough to trace a cold-process failure. Never log the
                # exception value, SQL parameters, staff token or document contents.
                trace = exc.__traceback__
                while trace.tb_next:
                    trace = trace.tb_next
                LOGGER.error(
                    "document_generation_failed kind=%s task_id=%s error_type=%s at=%s:%s",
                    kind, task_id, type(exc).__name__,
                    Path(trace.tb_frame.f_code.co_filename).name, trace.tb_lineno,
                )
                if kind == "invoice_general":
                    from mu_contract_api.modules.shipments.general_document_tasks import fail_general_documents
                    fail_general_documents(task_id, session_factory=session_factory,
                        expected_attempt=expected_attempt, error=exc)
                elif kind == "contract_attachment":
                    from datetime import UTC, datetime

                    from mu_contract_api.core.database import session_scope
                    from mu_contract_api.modules.platform.repository import fail_document_task
                    with session_scope(session_factory) as session:
                        job = session.scalar(select(DocumentJobRecord).where(DocumentJobRecord.id == task_id)
                                             .with_for_update().execution_options(populate_existing=True))
                        if job is None or job.attempts != expected_attempt + 1 or job.status not in {"queued", "running"}:
                            return False
                        attempt, maximum = job.attempts, job.max_attempts
                        job.updated_at = datetime.now(UTC).isoformat()
                    if attempt >= maximum:
                        fail_document_task(session_factory, task_id, expected_attempt=attempt)
                elif kind == "pi":
                    from mu_contract_api.modules.platform.repository import fail_document_task
                    from mu_contract_api.modules.real_flow.errors import BusinessPiConflictError
                    if isinstance(exc, BusinessPiConflictError):
                        fail_document_task(session_factory, task_id, error_code="superseded",
                            error_summary="PI 在排队期间已修改或删除，请重新生成", expected_attempt=expected_attempt)
                    else:
                        fail_document_task(session_factory, task_id, expected_attempt=expected_attempt)
                else:
                    fail_invoice_generation(task_id, session_factory=session_factory, expected_plans=expected_plans, error=exc)
            return True
    return False


def _generation_lane(*, stop_event, session_factory, storage, file_service, runtime, job_types):
    cursor = _LaneCursor()
    while not stop_event.is_set():
        try:
            worked = run_pending_invoice_generation(session_factory=session_factory, storage=storage,
                file_service=file_service, runtime=runtime, max_files=1, job_types=job_types, cursor=cursor)
        except Exception as exc:
            LOGGER.error("invoice_queue_check_failed error_type=%s", type(exc).__name__)
            worked = False
        stop_event.wait(0 if worked else 2)


def run_invoice_generation_loop(*, stop_event, session_factory, storage, file_service, runtime):
    # Two bounded lanes in the existing worker: a long attachment conversion
    # cannot monopolise the PI/invoice consumer. No extra service or queue.
    with ThreadPoolExecutor(max_workers=2, thread_name_prefix="document-generation") as pool:
        futures = [pool.submit(_generation_lane, stop_event=stop_event,
            session_factory=session_factory, storage=storage, file_service=file_service,
            runtime=runtime, job_types=kinds)
            for kinds in (("pi", "invoice", "invoice_general"), ("contract_attachment",))]
        for future in futures:
            future.result()
