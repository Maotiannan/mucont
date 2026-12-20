from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import and_, case, func, or_, select, update
from sqlalchemy.orm import Session

from mu_contract_api.modules.file_storage.models import (
    StorageFileReplicaRecord,
    StorageObjectLinkRecord,
    StorageReplicaRuntimeRecord,
    StorageSyncJobRecord,
)


RETRY_DELAYS_SECONDS = (0, 1, 3, 10, 30, 120, 300, 900)
ACTIVE_JOB_STATES = ("pending", "retry", "leased")


class JobLeaseLost(RuntimeError):
    pass


@dataclass(frozen=True)
class SyncBacklog:
    pending_jobs: int
    failed_jobs: int
    oldest_pending_at: datetime | None
    worker_active_jobs: int
    pending_nas_active_versions: int


def retry_delay_seconds(attempt_count: int) -> int:
    index = min(max(attempt_count, 0), len(RETRY_DELAYS_SECONDS) - 1)
    return RETRY_DELAYS_SECONDS[index]


def lease_due_jobs(
    session: Session,
    *,
    worker_id: str,
    limit: int,
    now: datetime,
    lease_seconds: int = 60,
) -> list[StorageSyncJobRecord]:
    if limit <= 0:
        return []
    timestamp = _as_utc(now)
    due = or_(
        and_(
            StorageSyncJobRecord.state.in_(("pending", "retry")),
            StorageSyncJobRecord.next_attempt_at <= timestamp,
        ),
        and_(
            StorageSyncJobRecord.state == "leased",
            StorageSyncJobRecord.lease_expires_at <= timestamp,
        ),
    )
    statement = (
        select(StorageSyncJobRecord)
        .where(due)
        .order_by(
            StorageSyncJobRecord.next_attempt_at,
            StorageSyncJobRecord.created_at,
            StorageSyncJobRecord.id,
        )
        .limit(limit)
    )
    if session.get_bind().dialect.name == "postgresql":
        statement = statement.with_for_update(skip_locked=True)
    jobs = list(session.scalars(statement).all())
    lease_expires_at = timestamp + timedelta(seconds=lease_seconds)
    for job in jobs:
        job.state = "leased"
        job.lease_owner = worker_id
        job.lease_expires_at = lease_expires_at
        job.updated_at = timestamp
    session.flush()
    return jobs


def renew_job_lease(
    session: Session,
    job_id: str,
    *,
    worker_id: str,
    now: datetime,
    lease_seconds: int = 60,
) -> StorageSyncJobRecord:
    job = _locked_job(session, job_id)
    timestamp = _as_utc(now)
    _assert_owned(job, worker_id=worker_id, now=timestamp)
    job.lease_expires_at = timestamp + timedelta(seconds=lease_seconds)
    job.updated_at = timestamp
    session.flush()
    return job


def assert_job_lease(
    session: Session,
    job_id: str,
    *,
    worker_id: str,
    now: datetime,
) -> StorageSyncJobRecord:
    job = _locked_job(session, job_id)
    _assert_owned(job, worker_id=worker_id, now=_as_utc(now))
    return job


def complete_job(
    session: Session,
    job_id: str,
    *,
    worker_id: str,
    now: datetime,
) -> StorageSyncJobRecord:
    timestamp = _as_utc(now)
    job = assert_job_lease(
        session,
        job_id,
        worker_id=worker_id,
        now=timestamp,
    )
    job.state = "completed"
    job.completed_at = timestamp
    job.updated_at = timestamp
    job.lease_owner = None
    job.lease_expires_at = None
    job.last_error_code = None
    job.last_error_summary = None
    session.flush()
    return job


def fail_job(
    session: Session,
    job_id: str,
    *,
    worker_id: str,
    code: str,
    summary: str,
    retryable: bool,
    now: datetime,
) -> StorageSyncJobRecord:
    timestamp = _as_utc(now)
    job = assert_job_lease(
        session,
        job_id,
        worker_id=worker_id,
        now=timestamp,
    )
    delay_seconds = retry_delay_seconds(job.attempt_count)
    job.attempt_count += 1
    job.state = "retry" if retryable else "failed"
    job.next_attempt_at = timestamp + timedelta(seconds=delay_seconds)
    job.lease_owner = None
    job.lease_expires_at = None
    job.last_error_code = code[:64]
    job.last_error_summary = summary[:1000]
    job.updated_at = timestamp
    session.flush()
    return job


def record_replica_state(
    session: Session,
    *,
    replica_name: str,
    healthy: bool,
    now: datetime,
    reason_code: str | None = None,
) -> StorageReplicaRuntimeRecord:
    if replica_name not in {"r2", "nas"}:
        raise ValueError("replica name must be r2 or nas")
    timestamp = _as_utc(now)
    record = session.get(StorageReplicaRuntimeRecord, replica_name)
    previous_state = record.state if record is not None else None
    if record is None:
        record = StorageReplicaRuntimeRecord(
            replica_name=replica_name,
            state="healthy" if healthy else "unavailable",
            reason_code=reason_code or ("ok" if healthy else f"{replica_name}_unavailable"),
            checked_at=timestamp,
            last_success_at=timestamp if healthy else None,
            updated_at=timestamp,
        )
        session.add(record)
    else:
        record.state = "healthy" if healthy else "unavailable"
        record.reason_code = reason_code or (
            "ok" if healthy else f"{replica_name}_unavailable"
        )
        record.checked_at = timestamp
        record.last_success_at = timestamp if healthy else record.last_success_at
        record.updated_at = timestamp

    if healthy and previous_state not in {None, "healthy"}:
        session.execute(
            update(StorageSyncJobRecord)
            .where(
                StorageSyncJobRecord.state == "retry",
                or_(
                    StorageSyncJobRecord.source_replica == replica_name,
                    StorageSyncJobRecord.destination_replica == replica_name,
                ),
            )
            .values(next_attempt_at=timestamp, updated_at=timestamp)
        )
    session.flush()
    return record


def load_sync_backlog(session: Session) -> SyncBacklog:
    active = StorageSyncJobRecord.state.in_(ACTIVE_JOB_STATES)
    pending_jobs, failed_jobs, oldest_pending_at, worker_active_jobs = session.execute(
        select(
            func.count(case((active, 1))),
            func.count(case((StorageSyncJobRecord.state == "failed", 1))),
            func.min(case((active, StorageSyncJobRecord.created_at))),
            func.count(case((StorageSyncJobRecord.state == "leased", 1))),
        ).select_from(StorageSyncJobRecord).where(
            StorageSyncJobRecord.state.in_((*ACTIVE_JOB_STATES, "failed"))
        )
    ).one()
    pending_nas_active_versions = int(
        session.scalar(
            select(func.count(func.distinct(StorageObjectLinkRecord.version_id)))
            .select_from(StorageObjectLinkRecord)
            .outerjoin(
                StorageFileReplicaRecord,
                and_(
                    StorageFileReplicaRecord.version_id == StorageObjectLinkRecord.version_id,
                    StorageFileReplicaRecord.replica_name == "nas",
                    StorageFileReplicaRecord.state == "verified",
                ),
            )
            .where(
                StorageObjectLinkRecord.deleted_at.is_(None),
                StorageFileReplicaRecord.id.is_(None),
            )
        )
        or 0
    )
    return SyncBacklog(
        pending_jobs=pending_jobs,
        failed_jobs=failed_jobs,
        oldest_pending_at=oldest_pending_at,
        worker_active_jobs=worker_active_jobs,
        pending_nas_active_versions=pending_nas_active_versions,
    )


def _locked_job(session: Session, job_id: str) -> StorageSyncJobRecord:
    statement = select(StorageSyncJobRecord).where(StorageSyncJobRecord.id == job_id)
    if session.get_bind().dialect.name == "postgresql":
        statement = statement.with_for_update()
    job = session.scalar(statement)
    if job is None:
        raise JobLeaseLost("file synchronization job no longer exists")
    return job


def _assert_owned(job: StorageSyncJobRecord, *, worker_id: str, now: datetime) -> None:
    expires_at = job.lease_expires_at
    if (
        job.state != "leased"
        or job.lease_owner != worker_id
        or expires_at is None
        or _as_utc(expires_at) <= now
    ):
        raise JobLeaseLost("file synchronization job lease was lost")


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)
