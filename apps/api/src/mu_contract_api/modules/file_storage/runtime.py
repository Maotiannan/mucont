from __future__ import annotations

from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from threading import Lock, RLock
from time import monotonic
from typing import Iterator, Literal

from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from mu_contract_api.modules.file_storage.jobs import load_sync_backlog
from mu_contract_api.modules.file_storage.models import StorageReplicaRuntimeRecord, StorageWorkerHeartbeatRecord
from mu_contract_api.modules.platform.storage_runtime import (
    StorageAccess,
    StorageRuntime,
    StorageStatusSnapshot,
    StorageUnavailableError,
)


ReplicaState = Literal["checking", "healthy", "unavailable", "disabled"]


class ReplicaStatus(BaseModel):
    state: ReplicaState
    reason_code: str
    checked_at: str | None
    last_success_at: str | None


class FileServiceCapabilityStatus(BaseModel):
    reads_available: bool
    mutations_available: bool
    database_mutations_available: bool
    maintenance: bool
    reason_code: str
    summary: str
    active_mutation_count: int
    maintenance_lock_id: str | None = None


class FileSyncStatus(BaseModel):
    state: Literal["fresh", "stale", "unavailable"] = "unavailable"
    checked_at: str | None = None
    reason_code: str = "not_checked"
    pending_jobs: int | None = None
    failed_jobs: int | None = None
    oldest_pending_at: str | None = None
    worker_active_jobs: int | None = None
    pending_nas_active_versions: int | None = None


class FileBackupStatus(BaseModel):
    latest: dict[str, object] | None
    stale_hours: int


class FileServiceCapabilitiesSnapshot(BaseModel):
    nas: ReplicaStatus
    r2: ReplicaStatus
    file_service: FileServiceCapabilityStatus
    backup: FileBackupStatus


class WorkerMaintenanceStatus(BaseModel):
    observed_workers: int
    unpaused_workers: int
    active_mutations: int


class FileServiceStatusSnapshot(FileServiceCapabilitiesSnapshot):
    sync: FileSyncStatus
    worker_maintenance: WorkerMaintenanceStatus | None = None


class FileStorageRuntime:
    def __init__(
        self,
        *,
        nas_runtime: StorageRuntime,
        r2_enabled: bool,
        session_factory: sessionmaker[Session] | None = None,
        cache_seconds: float = 30,
        retry_seconds: float = 1,
        lock_timeout_seconds: float = 0.25,
        worker_observation_seconds: int = 60,
    ) -> None:
        self.nas_runtime = nas_runtime
        self.r2_enabled = r2_enabled
        self.session_factory = session_factory
        self.cache_seconds = cache_seconds
        self.retry_seconds = retry_seconds
        self.lock_timeout_seconds = lock_timeout_seconds
        self.worker_observation_seconds = worker_observation_seconds
        self._lock = RLock()
        self._r2 = ReplicaStatus(
            state="checking" if r2_enabled else "disabled",
            reason_code="not_checked" if r2_enabled else "not_configured",
            checked_at=None,
            last_success_at=None,
        )
        self._sync = FileSyncStatus()
        self._last_r2_refresh_at = float("-inf")
        self._last_sync_success_at = float("-inf")
        self._last_sync_attempt_at = float("-inf")
        self._last_sync_failure_at = float("-inf")
        self._sync_refresh_lock = Lock()

    def capabilities(self) -> FileServiceCapabilitiesSnapshot:
        self._refresh_r2_status()
        with self._lock:
            r2 = self._r2.model_copy(deep=True)
        return self._snapshot(nas=self.nas_runtime.status(), r2=r2)

    def recheck_capabilities(self, *, fresh: bool = False) -> FileServiceCapabilitiesSnapshot:
        self.nas_runtime.check_now(force=True, scheduled=True, fresh=fresh)
        return self.capabilities()

    def status(self, *, exact: bool = False) -> FileServiceStatusSnapshot:
        capabilities = self.capabilities()
        # Maintenance consumers use this endpoint to drain writes before capture.
        self._refresh_sync_status(exact=exact or capabilities.file_service.maintenance)
        with self._lock:
            sync = self._sync.model_copy(deep=True)
        # A transition during SQL requires a new exact read under the new lock.
        current = self.capabilities()
        if current.file_service.maintenance_lock_id != capabilities.file_service.maintenance_lock_id:
            self._statistics_failure("maintenance_changed", exact=True)
        workers = self._worker_maintenance_status() if current.file_service.maintenance else None
        if self.nas_runtime.status().maintenance_lock_id != current.file_service.maintenance_lock_id:
            self._statistics_failure("maintenance_changed", exact=True)
        return FileServiceStatusSnapshot(**current.model_dump(), sync=sync, worker_maintenance=workers)

    def recheck(self) -> FileServiceStatusSnapshot:
        self.recheck_capabilities(fresh=True)
        return self.status(exact=True)

    def record_r2_result(
        self,
        *,
        healthy: bool,
        reason_code: str,
        checked_at: datetime,
    ) -> None:
        timestamp = checked_at.isoformat()
        with self._lock:
            previous_success = self._r2.last_success_at
            self._r2 = ReplicaStatus(
                state="healthy" if healthy else "unavailable",
                reason_code=reason_code,
                checked_at=timestamp,
                last_success_at=timestamp if healthy else previous_success,
            )

    def assert_access(self, access: StorageAccess) -> None:
        status = self.capabilities().file_service
        if access == "database_read":
            return
        if access == "database_write" and status.database_mutations_available:
            return
        if access == "file_read" and status.reads_available:
            return
        if access == "file_write" and status.mutations_available:
            return
        raise StorageUnavailableError.public(
            reason_code=status.reason_code,
            detail=status.summary,
        )

    @contextmanager
    def track_mutation(self, access: Literal["database_write", "file_write"]) -> Iterator[None]:
        self.assert_access(access)
        nas = self.nas_runtime.status()
        tracking_access: Literal["database_write", "file_write"] = access
        if access == "file_write" and not nas.writes_available:
            tracking_access = "database_write"
        with self.nas_runtime.track_write(tracking_access):
            yield

    def _snapshot(
        self,
        *,
        nas: StorageStatusSnapshot,
        r2: ReplicaStatus,
    ) -> FileServiceCapabilitiesSnapshot:
        maintenance = nas.reason_code in {"backup_running", "cutover_running"}
        nas_status = _nas_replica_status(nas)
        nas_readable = nas.files_available
        nas_writable = nas.writes_available
        r2_usable = r2.state == "healthy"
        reads_available = nas.reason_code != "cutover_running" and (nas_readable or r2_usable)
        mutations_available = not maintenance and (nas_writable or r2_usable)
        database_mutations_available = not maintenance
        reason_code, summary = _file_service_reason(
            maintenance_reason=nas.reason_code if maintenance else None,
            nas_state=nas_status.state,
            r2_state=r2.state,
            r2_enabled=self.r2_enabled,
        )
        if maintenance:
            summary = nas.summary
        return FileServiceCapabilitiesSnapshot(
            nas=nas_status,
            r2=r2,
            file_service=FileServiceCapabilityStatus(
                reads_available=reads_available,
                mutations_available=mutations_available,
                database_mutations_available=database_mutations_available,
                maintenance=maintenance,
                reason_code=reason_code,
                summary=summary,
                active_mutation_count=nas.active_write_count,
                maintenance_lock_id=nas.maintenance_lock_id,
            ),
            backup=FileBackupStatus(
                latest=nas.latest_backup,
                stale_hours=nas.backup_stale_hours,
            ),
        )

    def _worker_maintenance_status(self) -> WorkerMaintenanceStatus:
        nas = self.nas_runtime.status()
        if not nas.maintenance_started_at or self.session_factory is None:
            self._statistics_failure("worker_observation_unavailable", exact=True)
        started = datetime.fromisoformat(nas.maintenance_started_at)
        try:
            with self.session_factory() as session:
                # Pin the eligibility window to lock creation, not the current
                # clock: an unresponsive worker must not silently age out of drain.
                records = session.scalars(select(StorageWorkerHeartbeatRecord).where(
                    StorageWorkerHeartbeatRecord.heartbeat_at >= started - timedelta(seconds=self.worker_observation_seconds)
                )).all()
                observed = sum(1 for record in records
                    if record.maintenance_paused and record.heartbeat_at is not None
                    and datetime.fromisoformat(_isoformat_utc(record.heartbeat_at)) >= started)
                return WorkerMaintenanceStatus(
                    observed_workers=observed, unpaused_workers=len(records) - observed,
                    active_mutations=sum(record.active_job_count for record in records),
                )
        except SQLAlchemyError:
            self._statistics_failure("worker_observation_failed", exact=True)
            raise AssertionError("unreachable")

    def _refresh_r2_status(self) -> None:
        if self.session_factory is None or not self.r2_enabled:
            return
        with self._lock:
            if monotonic() - self._last_r2_refresh_at < 1:
                return
            self._last_r2_refresh_at = monotonic()
        try:
            with self.session_factory() as session:
                record = session.get(StorageReplicaRuntimeRecord, "r2")
                if record is None or record.state not in {"checking", "healthy", "unavailable"}:
                    return
                status = ReplicaStatus(
                    state=record.state, reason_code=record.reason_code,
                    checked_at=_isoformat_utc(record.checked_at),
                    last_success_at=_isoformat_utc(record.last_success_at),
                )
        except SQLAlchemyError:
            return
        with self._lock:
            # A worker result recorded during this read is newer than this query.
            if not self._r2.checked_at or (status.checked_at and status.checked_at >= self._r2.checked_at):
                self._r2 = status

    def _statistics_failure(self, reason_code: str, *, exact: bool) -> None:
        with self._lock:
            self._last_sync_failure_at = monotonic()
            self._sync = self._sync.model_copy(update={
                "state": "stale" if self._sync.checked_at else "unavailable",
                "reason_code": reason_code,
            })
        if exact:
            raise StorageUnavailableError.public(
                reason_code="sync_statistics_unavailable",
                detail="无法取得本次文件同步统计，备份或排空检查不能继续。",
            )

    def _sync_cached(self) -> bool:
        with self._lock:
            if self._sync.state == "fresh" and monotonic() - self._last_sync_success_at < self.cache_seconds:
                return True
            return self._sync.state != "fresh" and monotonic() - self._last_sync_failure_at < self.retry_seconds

    def _refresh_sync_status(self, *, exact: bool) -> None:
        if self.session_factory is None:
            self._statistics_failure("not_configured", exact=exact)
            return
        if not exact and self._sync_cached():
            return
        # An ordinary caller can reuse a dated value while another refresh runs.
        # Exact callers wait a bounded time and then query for themselves.
        with self._lock:
            has_previous = self._sync.checked_at is not None
        wait = self.lock_timeout_seconds if exact or not has_previous else 0
        if not self._sync_refresh_lock.acquire(timeout=wait):
            self._statistics_failure("statistics_busy", exact=exact)
            return
        try:
            if not exact and self._sync_cached():
                return
            started = monotonic()
            with self._lock:
                self._last_sync_attempt_at = started
            try:
                with self.session_factory() as session:
                    backlog = load_sync_backlog(session)
            except SQLAlchemyError:
                self._statistics_failure("statistics_query_failed", exact=exact)
                return
            # A late response is never installed as fresh. The dedicated status
            # pool bounds PG acquisition/connect/each SQL; this checks total work.
            if monotonic() - started > 4:
                self._statistics_failure("statistics_deadline_exceeded", exact=exact)
                return
            sync = FileSyncStatus(
                state="fresh", checked_at=datetime.now(UTC).isoformat(), reason_code="ok",
                pending_jobs=backlog.pending_jobs, failed_jobs=backlog.failed_jobs,
                oldest_pending_at=_isoformat_utc(backlog.oldest_pending_at),
                worker_active_jobs=backlog.worker_active_jobs,
                pending_nas_active_versions=backlog.pending_nas_active_versions,
            )
            with self._lock:
                self._sync = sync
                self._last_sync_success_at = monotonic()
                self._last_sync_failure_at = float("-inf")
        finally:
            self._sync_refresh_lock.release()


def _nas_replica_status(status: StorageStatusSnapshot) -> ReplicaStatus:
    if status.mode == "healthy" or status.reason_code in {"backup_running", "cutover_running"}:
        state: ReplicaState = "healthy"
    elif status.mode == "recovering" or status.reason_code == "not_checked":
        state = "checking"
    else:
        state = "unavailable"
    return ReplicaStatus(
        state=state,
        reason_code=status.reason_code,
        checked_at=status.checked_at,
        last_success_at=status.last_success_at,
    )


def _file_service_reason(
    *,
    maintenance_reason: str | None,
    nas_state: ReplicaState,
    r2_state: ReplicaState,
    r2_enabled: bool,
) -> tuple[str, str]:
    if maintenance_reason == "backup_running":
        return maintenance_reason, "系统正在执行数据备份，保存类操作暂时停用。"
    if maintenance_reason == "cutover_running":
        return maintenance_reason, "系统正在切换文件存储，保存、生成和下载暂时停用。"
    if nas_state == "healthy" and (not r2_enabled or r2_state == "healthy"):
        return "ok", "文件服务运行正常。"
    if nas_state == "checking" or (r2_enabled and r2_state == "checking"):
        return "replica_checking", "正在检查文件副本状态。"
    if nas_state != "healthy" and r2_state == "healthy":
        return "nas_unavailable", "NAS 同步已暂停，文件业务继续由云端副本提供。"
    if nas_state == "healthy" and r2_enabled and r2_state != "healthy":
        return "r2_unavailable", "云端同步已暂停，文件业务继续由 NAS 副本提供。"
    return "file_replicas_unavailable", "R2 和 NAS 文件副本当前均不可用，文件操作暂时停用。"


def _isoformat_utc(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC).isoformat()
