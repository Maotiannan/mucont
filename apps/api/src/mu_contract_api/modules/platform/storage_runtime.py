from __future__ import annotations

import hashlib
import json
import os
import shutil
from collections.abc import Callable, Iterator
from concurrent.futures import Future, ThreadPoolExecutor, TimeoutError as FutureTimeoutError
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime
from pathlib import Path
from threading import RLock
from time import monotonic
from typing import Literal
from uuid import uuid4

from pydantic import BaseModel, Field, ValidationError


StorageAccess = Literal["database_read", "database_write", "file_read", "file_write"]
StorageMode = Literal["healthy", "read_only", "recovering"]
StorageLockKind = Literal["backup", "cutover"]

STORAGE_UNAVAILABLE_MESSAGE = (
    "NAS 文件存储已断开，系统已进入只读模式。"
    "可查看业务资料；新增、修改、上传、生成和下载暂不可用。"
)


class StorageUnavailableError(RuntimeError):
    def __init__(self, reason_code: str, detail: str = STORAGE_UNAVAILABLE_MESSAGE) -> None:
        super().__init__(detail)
        self.reason_code = reason_code
        self.detail = detail

    @classmethod
    def public(
        cls,
        reason_code: str = "storage_io_failed",
        detail: str = STORAGE_UNAVAILABLE_MESSAGE,
    ) -> StorageUnavailableError:
        return cls(reason_code=reason_code, detail=detail)


class StorageProbeError(RuntimeError):
    def __init__(self, reason_code: str, internal_detail: str = "") -> None:
        super().__init__(internal_detail or reason_code)
        self.reason_code = reason_code


class StorageRootMarker(BaseModel):
    project: str
    layout_version: int = Field(ge=1)
    installation_id: str = Field(min_length=8)


class StorageWriteLock(BaseModel):
    token: str = Field(min_length=8)
    kind: StorageLockKind
    reason: str = ""
    created_at: datetime
    expires_at: datetime


class StorageStatusSnapshot(BaseModel):
    mode: StorageMode
    reason_code: str
    summary: str
    checked_at: str | None
    last_success_at: str | None
    consecutive_successes: int
    required_successes: int
    active_write_count: int
    backup_running: bool
    backup_lock_expires_at: str | None
    maintenance_lock_id: str | None = None
    maintenance_started_at: str | None = None
    database_reads_available: bool
    database_writes_available: bool
    writes_available: bool
    files_available: bool
    latest_backup: dict[str, object] | None
    backup_stale_hours: int


class _ProbeResult(BaseModel):
    lock: StorageWriteLock | None = None
    latest_backup: dict[str, object] | None = None


class StorageRuntime:
    def __init__(
        self,
        *,
        enabled: bool,
        storage_root: Path | str,
        marker_path: Path | str,
        operations_root: Path | str,
        expected_project: str,
        expected_installation_id: str,
        recovery_successes: int = 2,
        scheduled_failure_threshold: int = 2,
        min_free_bytes: int = 0,
        probe_timeout_seconds: float = 5.0,
        backup_stale_hours: int = 36,
        now: Callable[[], datetime] | None = None,
        probe: Callable[[], None] | None = None,
    ) -> None:
        self.enabled = enabled
        self.storage_root = Path(storage_root).resolve()
        self.marker_path = Path(marker_path).resolve()
        self.operations_root = Path(operations_root).resolve()
        self.expected_project = expected_project
        self.expected_installation_id = expected_installation_id
        self.recovery_successes = max(2, recovery_successes)
        self.scheduled_failure_threshold = max(2, scheduled_failure_threshold)
        self.min_free_bytes = max(0, min_free_bytes)
        self.probe_timeout_seconds = max(0.01, probe_timeout_seconds)
        self.backup_stale_hours = max(1, backup_stale_hours)
        self._now = now or (lambda: datetime.now(UTC))
        self._custom_probe = probe
        self._write_scope_depth: ContextVar[int] = ContextVar(
            f"storage-write-depth-{id(self)}",
            default=0,
        )
        self._lock = RLock()
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="storage-probe")
        self._probe_future: tuple[int, Future[_ProbeResult]] | None = None
        self._probe_generation = 0
        self._last_applied_probe_generation = 0
        self._active_write_count = 0
        self._recovery_required = False
        self._consecutive_successes = 0
        self._consecutive_scheduled_failures = 0
        self._latest_backup: dict[str, object] | None = None
        if enabled:
            self._status = self._snapshot(
                mode="read_only",
                reason_code="not_checked",
                checked_at=None,
                last_success_at=None,
                writes_available=False,
                files_available=False,
            )
        else:
            checked_at = self._timestamp(self._now())
            self._status = self._snapshot(
                mode="healthy",
                reason_code="guard_disabled",
                checked_at=checked_at,
                last_success_at=checked_at,
                writes_available=True,
                files_available=True,
            )

    def status(self) -> StorageStatusSnapshot:
        with self._lock:
            return self._status.model_copy(
                update={
                    "active_write_count": self._active_write_count,
                    "latest_backup": self._latest_backup,
                },
                deep=True,
            )

    def check_now(
        self,
        *,
        force: bool = False,
        scheduled: bool = False,
        fresh: bool = False,
    ) -> StorageStatusSnapshot:
        del force  # The caller controls cadence; every call requests the latest probe result.
        if not self.enabled:
            return self.status()

        deadline = monotonic() + self.probe_timeout_seconds
        with self._lock:
            previous_generation = self._probe_generation if fresh else -1
        generation, future = self._current_or_new_probe()
        try:
            result = future.result(timeout=max(0, deadline - monotonic()))
            if generation <= previous_generation:
                # The in-flight probe may have read the lock before this request.
                # Wait for it without applying it as this request's confirmation.
                self._retire_probe(generation, future)
                generation, future = self._current_or_new_probe()
                result = future.result(timeout=max(0, deadline - monotonic()))
        except FutureTimeoutError:
            self._retire_probe(generation, future, cancel=True)
            return self._record_probe_failure(generation, "probe_timeout", scheduled=scheduled)
        except StorageProbeError as exc:
            self._retire_probe(generation, future)
            return self._record_probe_failure(generation, exc.reason_code, scheduled=scheduled)
        except (OSError, ValueError, ValidationError, json.JSONDecodeError):
            self._retire_probe(generation, future)
            return self._record_probe_failure(
                generation,
                "storage_probe_failed",
                scheduled=scheduled,
            )

        self._retire_probe(generation, future)
        return self._record_probe_success(generation, result)

    def assert_access(self, access: StorageAccess) -> None:
        if self.in_write_scope() and access in {"database_write", "file_read", "file_write"}:
            return
        status = self.status()
        if access == "database_read":
            return
        if access == "database_write" and status.database_writes_available:
            return
        if access == "file_read" and status.files_available:
            return
        if access == "file_write" and status.writes_available:
            return
        raise StorageUnavailableError.public(
            reason_code=status.reason_code,
            detail=status.summary,
        )

    @contextmanager
    def track_write(
        self,
        access: Literal["database_write", "file_write"] = "file_write",
    ) -> Iterator[None]:
        depth = self._write_scope_depth.get()
        if depth > 0:
            token = self._write_scope_depth.set(depth + 1)
            try:
                yield
            finally:
                self._write_scope_depth.reset(token)
            return

        with self._lock:
            status = self._status
            available = (
                status.database_writes_available
                if access == "database_write"
                else status.writes_available
            )
            if not available:
                raise StorageUnavailableError.public(
                    reason_code=status.reason_code,
                    detail=status.summary,
                )
            self._active_write_count += 1
            self._refresh_active_count()
        token = self._write_scope_depth.set(1)
        try:
            yield
        finally:
            self._write_scope_depth.reset(token)
            with self._lock:
                self._active_write_count = max(0, self._active_write_count - 1)
                self._refresh_active_count()

    def in_write_scope(self) -> bool:
        return self._write_scope_depth.get() > 0

    @property
    def active_write_count(self) -> int:
        with self._lock:
            return self._active_write_count

    def mark_io_failure(self, error: BaseException) -> None:
        del error  # Internal error text must not be exposed in the public status.
        self._record_failure("storage_io_failed")

    def record_scheduled_probe_failure(self, reason_code: str) -> StorageStatusSnapshot:
        with self._lock:
            if self._status.mode != "healthy":
                return self._record_failure(reason_code)
            self._consecutive_scheduled_failures += 1
            if self._consecutive_scheduled_failures < self.scheduled_failure_threshold:
                return self.status()
            return self._record_failure(reason_code)

    def close(self) -> None:
        self._executor.shutdown(wait=False, cancel_futures=True)

    def _current_or_new_probe(self) -> tuple[int, Future[_ProbeResult]]:
        with self._lock:
            if self._probe_future is None:
                self._probe_generation += 1
                self._probe_future = (
                    self._probe_generation,
                    self._executor.submit(self._perform_probe),
                )
            return self._probe_future

    def _retire_probe(
        self,
        generation: int,
        future: Future[_ProbeResult],
        *,
        cancel: bool = False,
    ) -> None:
        with self._lock:
            if self._probe_future == (generation, future):
                self._probe_future = None
        if cancel:
            future.cancel()

    def _record_probe_success(
        self,
        generation: int,
        result: _ProbeResult,
    ) -> StorageStatusSnapshot:
        with self._lock:
            if generation <= self._last_applied_probe_generation:
                return self.status()
            self._last_applied_probe_generation = generation
            return self._record_success(result)

    def _record_probe_failure(
        self,
        generation: int,
        reason_code: str,
        *,
        scheduled: bool,
    ) -> StorageStatusSnapshot:
        with self._lock:
            if generation <= self._last_applied_probe_generation:
                return self.status()
            self._last_applied_probe_generation = generation
            if scheduled:
                return self.record_scheduled_probe_failure(reason_code)
            return self._record_failure(reason_code)

    def _perform_probe(self) -> _ProbeResult:
        marker = self._load_marker()
        if marker.project != self.expected_project or (
            marker.installation_id != self.expected_installation_id
        ):
            raise StorageProbeError("marker_identity_mismatch")
        if not self.storage_root.is_dir():
            raise StorageProbeError("storage_root_missing")
        if not self.operations_root.is_dir():
            raise StorageProbeError("operations_root_missing")

        latest_backup = self._read_latest_backup()
        active_lock = self._read_active_lock()
        if active_lock is not None:
            return _ProbeResult(lock=active_lock, latest_backup=latest_backup)

        if self._custom_probe is not None:
            self._custom_probe()
        else:
            self._probe_filesystem()
        return _ProbeResult(latest_backup=latest_backup)

    def _load_marker(self) -> StorageRootMarker:
        if not self.marker_path.is_file():
            raise StorageProbeError("marker_missing")
        try:
            payload = json.loads(self.marker_path.read_text(encoding="utf-8"))
            return StorageRootMarker.model_validate(payload)
        except (OSError, json.JSONDecodeError, ValidationError, TypeError) as exc:
            raise StorageProbeError("marker_invalid") from exc

    def _read_active_lock(self) -> StorageWriteLock | None:
        lock_path = self.operations_root / "backup-status" / "write-lock.json"
        if not lock_path.exists():
            return None
        try:
            lock = StorageWriteLock.model_validate_json(lock_path.read_text(encoding="utf-8"))
        except (OSError, ValidationError) as exc:
            raise StorageProbeError("storage_lock_invalid") from exc
        now = self._aware(self._now())
        return lock if self._aware(lock.expires_at) > now else None

    def _read_latest_backup(self) -> dict[str, object] | None:
        status_path = self.operations_root / "backup-status" / "latest.json"
        if not status_path.exists():
            return self._latest_backup
        try:
            payload = json.loads(status_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return self._latest_backup
        return payload if isinstance(payload, dict) else self._latest_backup

    def _probe_filesystem(self) -> None:
        try:
            free_bytes = shutil.disk_usage(self.storage_root).free
        except OSError as exc:
            raise StorageProbeError("probe_read_failed") from exc
        if free_bytes < self.min_free_bytes:
            raise StorageProbeError("insufficient_free_space")

        incoming_root = self.storage_root / ".incoming"
        token = uuid4().hex
        source = incoming_root / f".probe-{token}.partial"
        target = incoming_root / f".probe-{token}.ready"
        content = f"mu-contract-storage-probe:{token}".encode("ascii")
        try:
            incoming_root.mkdir(parents=True, exist_ok=True)
            try:
                with source.open("xb") as handle:
                    handle.write(content)
                    handle.flush()
                    os.fsync(handle.fileno())
            except OSError as exc:
                raise StorageProbeError("probe_write_failed") from exc
            try:
                if source.read_bytes() != content:
                    raise StorageProbeError("probe_read_failed")
            except OSError as exc:
                raise StorageProbeError("probe_read_failed") from exc
            try:
                os.replace(source, target)
            except OSError as exc:
                raise StorageProbeError("probe_rename_failed") from exc
            try:
                if target.read_bytes() != content:
                    raise StorageProbeError("probe_read_failed")
            except OSError as exc:
                raise StorageProbeError("probe_read_failed") from exc
            try:
                target.unlink()
            except OSError as exc:
                raise StorageProbeError("probe_delete_failed") from exc
        finally:
            source.unlink(missing_ok=True)
            target.unlink(missing_ok=True)

    def _record_success(self, result: _ProbeResult) -> StorageStatusSnapshot:
        checked_at = self._timestamp(self._now())
        with self._lock:
            self._consecutive_scheduled_failures = 0
            self._latest_backup = result.latest_backup or self._latest_backup
            previous_last_success = self._status.last_success_at
            if result.lock is not None:
                if result.lock.kind == "cutover":
                    self._recovery_required = True
                    self._consecutive_successes = 0
                self._status = self._snapshot(
                    mode="read_only",
                    reason_code=(
                        "backup_running" if result.lock.kind == "backup" else "cutover_running"
                    ),
                    checked_at=checked_at,
                    last_success_at=previous_last_success or checked_at,
                    writes_available=False,
                    files_available=result.lock.kind == "backup",
                    backup_running=result.lock.kind == "backup",
                    backup_lock_expires_at=self._timestamp(result.lock.expires_at),
                    maintenance_lock_id=hashlib.sha256(result.lock.token.encode()).hexdigest(),
                    maintenance_started_at=self._timestamp(result.lock.created_at),
                )
                return self.status()

            if self._recovery_required:
                self._consecutive_successes += 1
                if self._consecutive_successes < self.recovery_successes:
                    self._status = self._snapshot(
                        mode="recovering",
                        reason_code="recovery_probe_pending",
                        checked_at=checked_at,
                        last_success_at=checked_at,
                        writes_available=False,
                        files_available=False,
                    )
                    return self.status()
                self._recovery_required = False
            self._consecutive_successes = self.recovery_successes
            self._status = self._snapshot(
                mode="healthy",
                reason_code="ok",
                checked_at=checked_at,
                last_success_at=checked_at,
                writes_available=True,
                files_available=True,
            )
            return self.status()

    def _record_failure(self, reason_code: str) -> StorageStatusSnapshot:
        checked_at = self._timestamp(self._now())
        with self._lock:
            self._consecutive_scheduled_failures = 0
            self._recovery_required = True
            self._consecutive_successes = 0
            self._status = self._snapshot(
                mode="read_only",
                reason_code=reason_code,
                checked_at=checked_at,
                last_success_at=self._status.last_success_at,
                writes_available=False,
                files_available=False,
            )
            return self.status()

    def _snapshot(
        self,
        *,
        mode: StorageMode,
        reason_code: str,
        checked_at: str | None,
        last_success_at: str | None,
        writes_available: bool,
        files_available: bool,
        backup_running: bool = False,
        backup_lock_expires_at: str | None = None,
        maintenance_lock_id: str | None = None,
        maintenance_started_at: str | None = None,
    ) -> StorageStatusSnapshot:
        return StorageStatusSnapshot(
            mode=mode,
            reason_code=reason_code,
            summary=self._summary(reason_code),
            checked_at=checked_at,
            last_success_at=last_success_at,
            consecutive_successes=self._consecutive_successes,
            required_successes=self.recovery_successes,
            active_write_count=self._active_write_count,
            backup_running=backup_running,
            backup_lock_expires_at=backup_lock_expires_at,
            maintenance_lock_id=maintenance_lock_id,
            maintenance_started_at=maintenance_started_at,
            database_reads_available=True,
            database_writes_available=reason_code not in {"backup_running", "cutover_running"},
            writes_available=writes_available,
            files_available=files_available,
            latest_backup=self._latest_backup,
            backup_stale_hours=self.backup_stale_hours,
        )

    def _refresh_active_count(self) -> None:
        self._status = self._status.model_copy(
            update={"active_write_count": self._active_write_count}
        )

    @staticmethod
    def _summary(reason_code: str) -> str:
        messages = {
            "ok": "NAS 文件存储运行正常。",
            "guard_disabled": "文件存储保护未启用。",
            "not_checked": "正在检查 NAS 文件存储。",
            "recovery_probe_pending": "NAS 已重新连接，正在完成恢复检查。",
            "backup_running": "系统正在执行数据备份，保存类操作暂时停用。",
            "cutover_running": "系统正在切换文件存储，保存、生成和下载暂时停用。",
            "marker_missing": "NAS 存储身份文件缺失，系统已进入只读模式。",
            "marker_invalid": "NAS 存储身份文件无效，系统已进入只读模式。",
            "marker_identity_mismatch": "当前文件存储不是本系统指定的 NAS 目录，系统已进入只读模式。",
            "operations_root_missing": "NAS 运维目录不可用，系统已进入只读模式。",
            "storage_lock_invalid": "NAS 存储锁文件无效，系统已进入只读模式。",
            "insufficient_free_space": "NAS 可用空间低于安全阈值，系统已进入只读模式。",
        }
        return messages.get(reason_code, STORAGE_UNAVAILABLE_MESSAGE)

    @staticmethod
    def _timestamp(value: datetime) -> str:
        return StorageRuntime._aware(value).isoformat()

    @staticmethod
    def _aware(value: datetime) -> datetime:
        return value if value.tzinfo is not None else value.replace(tzinfo=UTC)
