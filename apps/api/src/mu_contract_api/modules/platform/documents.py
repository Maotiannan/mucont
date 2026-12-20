from copy import deepcopy
from mu_contract_api.core.ids import new_compact_id

from mu_contract_api.modules.platform.schemas import DocumentJob, DocumentJobInput


def default_document_idempotency_key(
    *,
    job_type: str,
    object_type: str,
    object_id: str,
    input_version: str | None,
) -> str:
    """Return the stable key identifying one generation input."""

    version = input_version or "legacy"
    return f"{job_type}:{object_type}:{object_id}:{version}"


def create_document_job(
    payload: DocumentJobInput,
    *,
    now: str,
    job_id: str | None = None,
) -> DocumentJob:
    return DocumentJob(
        id=job_id or new_compact_id("docjob"),
        job_type=payload.job_type,
        object_type=payload.object_type,
        object_id=payload.object_id,
        status="queued",
        payload_snapshot=deepcopy(payload.payload_snapshot),
        requested_by_account_id=payload.requested_by_account_id,
        attempts=0,
        max_attempts=payload.max_attempts,
        created_at=now,
        updated_at=now,
        idempotency_key=payload.idempotency_key
        or default_document_idempotency_key(
            job_type=payload.job_type,
            object_type=payload.object_type,
            object_id=payload.object_id,
            input_version=payload.input_version,
        ),
        input_version=payload.input_version,
        execution_mode=payload.execution_mode,
    )


def mark_job_running(job: DocumentJob, *, now: str) -> DocumentJob:
    if job.status != "queued":
        raise ValueError("Only queued document jobs can start running")
    return job.model_copy(
        deep=True,
        update={
            "status": "running",
            "attempts": job.attempts + 1,
            "error_message": None,
            "can_retry": False,
            "updated_at": now,
        },
    )


def mark_job_succeeded(job: DocumentJob, *, result_file_path: str, now: str) -> DocumentJob:
    if job.status != "running":
        raise ValueError("Only running document jobs can succeed")
    return job.model_copy(
        deep=True,
        update={
            "status": "succeeded",
            "result_file_path": result_file_path,
            "error_message": None,
            "can_retry": False,
            "updated_at": now,
        },
    )


def mark_job_failed(job: DocumentJob, *, error_message: str, now: str) -> DocumentJob:
    if job.status != "running":
        raise ValueError("Only running document jobs can fail")
    return job.model_copy(
        deep=True,
        update={
            "status": "failed",
            "error_message": error_message,
            "can_retry": job.attempts < job.max_attempts,
            "updated_at": now,
        },
    )


def retry_document_job(job: DocumentJob, *, now: str) -> DocumentJob:
    if job.status != "failed" or not job.can_retry:
        raise ValueError("Document job cannot be retried")
    return job.model_copy(
        deep=True,
        update={
            "status": "queued",
            "error_message": None,
            "can_retry": False,
            "updated_at": now,
        },
    )
