from __future__ import annotations

import hashlib
import logging
import signal
import socket
import threading
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import BinaryIO, Callable
from uuid import uuid4

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session, sessionmaker

from mu_contract_api.core.config import Settings, get_settings
from mu_contract_api.core.database import create_session_factory
from mu_contract_api.core.dependencies import _cached_r2_adapter
from mu_contract_api.modules.accounts import models as account_models  # noqa: F401
from mu_contract_api.modules.file_storage.historical_sync import (
    HISTORICAL_SOURCE_MISSING,
    displaced_version,
    locate_historical_copy,
)
from mu_contract_api.modules.file_storage.jobs import (
    ACTIVE_JOB_STATES,
    JobLeaseLost,
    assert_job_lease,
    complete_job,
    fail_job,
    lease_due_jobs,
    record_replica_state,
    renew_job_lease,
)
from mu_contract_api.modules.file_storage.models import (
    StorageFileInspectionRecord,
    StorageFileReplicaRecord,
    StorageFileVersionRecord,
    StorageObjectLinkRecord,
    StorageSyncJobRecord,
    StorageUploadPartRecord,
    StorageUploadSessionRecord,
    StorageWorkerHeartbeatRecord,
)
from mu_contract_api.modules.file_storage.nas import NasReplicaAdapter
from mu_contract_api.modules.file_storage.nas_placement import (
    archive_nas_locator,
    resolve_nas_placement,
)
from mu_contract_api.modules.file_storage.repository import schedule_deleted_version_jobs
from mu_contract_api.modules.file_storage.runtime import FileStorageRuntime
from mu_contract_api.modules.file_storage.schemas import (
    FileMetadata,
    ReplicaIntegrityError,
    ReplicaReceipt,
    ReplicaUnavailableError,
)
from mu_contract_api.modules.file_storage.service import DurableFileService, ReplicaName
from mu_contract_api.modules.platform.models import StorageObjectRecord
from mu_contract_api.modules.platform.storage_runtime import StorageRuntime

LOGGER = logging.getLogger(__name__)
COPY_ACTIONS = frozenset({"r2_to_nas", "nas_to_r2", "restore_materialization"})
DELETE_ACTIONS = frozenset({"delete_replica", "delete_r2_final"})
PROBE_KEY = ".mucontract/worker-connectivity-probe"


@dataclass(frozen=True)
class WorkerHeartbeat:
    worker_id: str
    active_job_count: int
    maintenance_paused: bool
    nas_state: str
    r2_state: str
    oldest_pending_at: datetime | None
    safe_error_code: str | None
    heartbeat_at: datetime


@dataclass(frozen=True)
class _JobContext:
    id: str
    version_id: str
    action: str
    source_replica: str | None
    destination_replica: str | None
    object_key: str
    logical_path: str
    file_name: str
    byte_size: int
    sha256: str
    content_md5: str | None
    content_type: str | None


class _LeaseRenewingHashReader:
    def __init__(
        self,
        source: BinaryIO,
        *,
        now: Callable[[], datetime],
        renew_seconds: int,
        renew: Callable[[], None],
    ) -> None:
        self.source = source
        self.now = now
        self.renew_seconds = renew_seconds
        self.renew = renew
        self.last_renewed_at = _as_utc(now())
        self.digest = hashlib.sha256()
        self.byte_size = 0

    def read(self, size: int = -1) -> bytes:
        chunk = self.source.read(size)
        if chunk:
            self.digest.update(chunk)
            self.byte_size += len(chunk)
        checked_at = _as_utc(self.now())
        if (checked_at - self.last_renewed_at).total_seconds() >= self.renew_seconds:
            self.renew()
            self.last_renewed_at = checked_at
        return chunk

    def seek(self, offset: int, whence: int = 0) -> int:
        position = self.source.seek(offset, whence)
        if position == 0:
            self.digest = hashlib.sha256()
            self.byte_size = 0
        return position

    def __getattr__(self, name: str):
        return getattr(self.source, name)


class FileSyncWorker:
    def __init__(
        self,
        *,
        session_factory: sessionmaker[Session],
        service: DurableFileService,
        worker_id: str,
        concurrency: int,
        lease_seconds: int,
        renew_seconds: int,
        now: Callable[[], datetime] | None = None,
        storage_runtime: FileStorageRuntime | object | None = None,
        probe_interval_seconds: float = 15,
    ) -> None:
        self.session_factory = session_factory
        self.service = service
        self.worker_id = worker_id
        self.concurrency = max(1, concurrency)
        self.lease_seconds = lease_seconds
        self.renew_seconds = renew_seconds
        self.now = now or (lambda: datetime.now(UTC))
        self.storage_runtime = storage_runtime
        self.probe_interval_seconds = max(0.01, probe_interval_seconds)
        self.started_at = _as_utc(self.now())
        self._active_job_count = 0
        self._active_lock = threading.Lock()
        self._last_probe_at: datetime | None = None
        self._last_upload_cleanup_at: datetime | None = None
        self._last_safe_error_code: str | None = None

    def lease_due(self, *, limit: int | None = None) -> list[str]:
        self._probe_replicas_if_due()
        if self._maintenance_paused():
            return []
        self._cleanup_expired_uploads_if_due()
        with self.session_factory() as session:
            jobs = lease_due_jobs(
                session,
                worker_id=self.worker_id,
                limit=self.concurrency if limit is None else min(self.concurrency, max(0, limit)),
                now=self.now(),
                lease_seconds=self.lease_seconds,
            )
            job_ids = [job.id for job in jobs]
            session.commit()
            return job_ids

    def cleanup_expired_uploads(self, *, limit: int = 100) -> int:
        timestamp = _as_utc(self.now())
        cleaned = 0
        with self.session_factory() as session:
            uploads = list(
                session.scalars(
                    select(StorageUploadSessionRecord)
                    .where(
                        StorageUploadSessionRecord.expires_at <= timestamp,
                        StorageUploadSessionRecord.state.in_(("uploading", "confirmed", "cancelled")),
                    )
                    .order_by(StorageUploadSessionRecord.expires_at, StorageUploadSessionRecord.id)
                    .limit(max(1, limit))
                ).all()
            )
            for upload in uploads:
                current_link = session.scalar(
                    select(StorageObjectLinkRecord.id).where(
                        StorageObjectLinkRecord.version_id == upload.version_id,
                        StorageObjectLinkRecord.link_kind == "current",
                        StorageObjectLinkRecord.deleted_at.is_(None),
                    )
                )
                if current_link is not None:
                    upload.state = "linked"
                    upload.updated_at = timestamp
                    continue
                version = session.get(StorageFileVersionRecord, upload.version_id)
                if version is None:
                    session.delete(upload)
                    cleaned += 1
                    continue
                storage_object = session.get(StorageObjectRecord, version.storage_object_id)
                if storage_object is None:
                    session.delete(upload)
                    cleaned += 1
                    continue
                try:
                    self._remove_abandoned_upload_bytes(
                        session,
                        upload=upload,
                        version=version,
                        storage_object=storage_object,
                    )
                except (ReplicaUnavailableError, OSError) as exc:
                    self._last_safe_error_code = getattr(
                        exc,
                        "reason_code",
                        "upload_cleanup_replica_unavailable",
                    )
                    continue

                session.execute(
                    delete(StorageSyncJobRecord).where(
                        StorageSyncJobRecord.version_id == version.id
                    )
                )
                session.execute(
                    delete(StorageUploadPartRecord).where(
                        StorageUploadPartRecord.upload_session_id == upload.id
                    )
                )
                session.execute(
                    delete(StorageFileInspectionRecord).where(
                        StorageFileInspectionRecord.version_id == version.id
                    )
                )
                session.execute(
                    delete(StorageObjectLinkRecord).where(
                        StorageObjectLinkRecord.version_id == version.id
                    )
                )
                session.execute(
                    delete(StorageFileReplicaRecord).where(
                        StorageFileReplicaRecord.version_id == version.id
                    )
                )
                session.delete(upload)
                session.flush()
                if storage_object.active_version_id == version.id:
                    storage_object.active_version_id = None
                session.delete(version)
                session.flush()
                remaining_versions = int(
                    session.scalar(
                        select(func.count())
                        .select_from(StorageFileVersionRecord)
                        .where(StorageFileVersionRecord.storage_object_id == storage_object.id)
                    )
                    or 0
                )
                if remaining_versions == 0:
                    session.delete(storage_object)
                cleaned += 1
            session.commit()
        return cleaned

    def _cleanup_expired_uploads_if_due(self) -> None:
        timestamp = _as_utc(self.now())
        if self._last_upload_cleanup_at is not None and (
            timestamp - self._last_upload_cleanup_at
        ).total_seconds() < 60:
            return
        self.cleanup_expired_uploads()
        self._last_upload_cleanup_at = timestamp

    def _remove_abandoned_upload_bytes(
        self,
        session: Session,
        *,
        upload: StorageUploadSessionRecord,
        version: StorageFileVersionRecord,
        storage_object: StorageObjectRecord,
    ) -> None:
        r2 = self.service.adapters["r2"]
        if upload.provider_upload_id and r2 is not None:
            abort = getattr(r2, "abort_multipart_upload", None)
            if callable(abort):
                abort(key=version.object_key, upload_id=upload.provider_upload_id)

        locations = {
            (replica.replica_name, replica.locator)
            for replica in session.scalars(
                select(StorageFileReplicaRecord).where(
                    StorageFileReplicaRecord.version_id == version.id,
                    StorageFileReplicaRecord.state != "deleted",
                )
            ).all()
        }
        if upload.target_replica == "r2":
            locations.add(("r2", version.object_key))
        elif upload.target_replica == "nas":
            locations.add(("nas", storage_object.storage_path))
        for replica_name, locator in sorted(locations):
            if replica_name not in {"r2", "nas"}:
                continue
            adapter = self.service.adapters[replica_name]
            if adapter is not None:
                adapter.delete(key=locator)

    def run_one_job(self, job_id: str) -> None:
        self._change_active_jobs(1)
        try:
            context = self._load_context(job_id)
            if context.action in COPY_ACTIONS:
                self._copy(context)
            elif context.action in DELETE_ACTIONS:
                self._delete(context)
            else:
                raise ReplicaIntegrityError("unsupported_sync_action")
        except JobLeaseLost:
            raise
        except Exception as exc:
            code, summary, retryable = _safe_failure(exc)
            self._last_safe_error_code = code
            with self.session_factory() as session:
                fail_job(
                    session,
                    job_id,
                    worker_id=self.worker_id,
                    code=code,
                    summary=summary,
                    retryable=retryable,
                    now=self.now(),
                )
                session.commit()
        finally:
            self._change_active_jobs(-1)
            self.heartbeat()

    def heartbeat(self) -> WorkerHeartbeat:
        timestamp = _as_utc(self.now())
        maintenance_paused, nas_state, r2_state = self._runtime_state()
        with self._active_lock:
            active_job_count = self._active_job_count
        if isinstance(self.storage_runtime, FileStorageRuntime):
            # Invoice/PI/attachment generation shares this runtime but is not a
            # storage_sync_jobs lease; include it in the existing worker heartbeat.
            active_job_count += self.storage_runtime.nas_runtime.active_write_count
        with self.session_factory() as session:
            oldest_pending_at = session.scalar(
                select(func.min(StorageSyncJobRecord.created_at)).where(
                    StorageSyncJobRecord.state.in_(ACTIVE_JOB_STATES)
                )
            )
            record = session.get(StorageWorkerHeartbeatRecord, self.worker_id)
            if record is None:
                record = StorageWorkerHeartbeatRecord(
                    worker_id=self.worker_id,
                    active_job_count=active_job_count,
                    maintenance_paused=maintenance_paused,
                    nas_state=nas_state,
                    r2_state=r2_state,
                    oldest_pending_at=oldest_pending_at,
                    safe_error_code=self._last_safe_error_code,
                    started_at=self.started_at,
                    heartbeat_at=timestamp,
                )
                session.add(record)
            else:
                record.active_job_count = active_job_count
                record.maintenance_paused = maintenance_paused
                record.nas_state = nas_state
                record.r2_state = r2_state
                record.oldest_pending_at = oldest_pending_at
                record.safe_error_code = self._last_safe_error_code
                record.heartbeat_at = timestamp
            session.commit()
        return WorkerHeartbeat(
            worker_id=self.worker_id,
            active_job_count=active_job_count,
            maintenance_paused=maintenance_paused,
            nas_state=nas_state,
            r2_state=r2_state,
            oldest_pending_at=oldest_pending_at,
            safe_error_code=self._last_safe_error_code,
            heartbeat_at=timestamp,
        )

    def run_forever(self, *, stop_event: threading.Event | None = None) -> None:
        stop = stop_event or threading.Event()
        futures: dict[Future[None], str] = {}
        last_heartbeat_at: datetime | None = None
        with ThreadPoolExecutor(
            max_workers=self.concurrency,
            thread_name_prefix="file-sync",
        ) as executor:
            while not stop.is_set():
                # Recovery must progress even while every copy slot is occupied.
                self._probe_replicas_if_due()
                for future, job_id in list(futures.items()):
                    if not future.done():
                        continue
                    futures.pop(future)
                    try:
                        future.result()
                    except JobLeaseLost:
                        LOGGER.warning("file_sync_lease_lost job_id=%s", job_id)
                    except Exception:
                        LOGGER.exception("file_sync_worker_unexpected job_id=%s", job_id)

                available = self.concurrency - len(futures)
                if available > 0:
                    for job_id in self.lease_due(limit=available):
                        futures[executor.submit(self.run_one_job, job_id)] = job_id

                timestamp = _as_utc(self.now())
                if (
                    last_heartbeat_at is None
                    or (timestamp - last_heartbeat_at).total_seconds() >= 5
                ):
                    self.heartbeat()
                    last_heartbeat_at = timestamp
                stop.wait(0.5)

            for future in futures:
                future.result()

    def _load_context(self, job_id: str) -> _JobContext:
        with self.session_factory() as session:
            job = assert_job_lease(
                session,
                job_id,
                worker_id=self.worker_id,
                now=self.now(),
            )
            version = session.get(StorageFileVersionRecord, job.version_id)
            if version is None:
                raise ReplicaIntegrityError("sync_version_missing")
            storage_object = session.get(StorageObjectRecord, version.storage_object_id)
            if storage_object is None:
                raise ReplicaIntegrityError("sync_object_missing")
            return _JobContext(
                id=job.id,
                version_id=version.id,
                action=job.action,
                source_replica=job.source_replica,
                destination_replica=job.destination_replica,
                object_key=version.object_key,
                logical_path=storage_object.storage_path,
                file_name=version.file_name,
                byte_size=version.byte_size,
                sha256=version.sha256,
                content_md5=version.content_md5,
                content_type=version.content_type,
            )

    def _copy(self, context: _JobContext) -> None:
        source_name = _replica_name(context.source_replica)
        destination_name = _replica_name(context.destination_replica)
        if source_name == destination_name and not (
            context.action == "restore_materialization" and source_name == "nas"
        ):
            raise ReplicaIntegrityError("sync_source_destination_equal")
        source = self.service.adapters[source_name]
        destination = self.service.adapters[destination_name]
        if source is None or destination is None:
            raise ReplicaUnavailableError(f"{destination_name}_not_configured")
        try:
            source_key = self._replica_locator(context, source_name)
        except ReplicaUnavailableError:
            if (context.action, source_name, destination_name) != ("nas_to_r2", "nas", "r2"):
                raise
            source_key = self._displaced_source_or_finish(context)
            if source_key is None:
                return
        materialized_archive_key: str | None = None
        if destination_name == "nas":
            with self.session_factory() as session:
                assert_job_lease(
                    session,
                    context.id,
                    worker_id=self.worker_id,
                    now=self.now(),
                )
                placement = resolve_nas_placement(session, context.version_id)
                if placement.kind == "none":
                    self._complete_obsolete_nas_copy(session, context)
                    session.commit()
                    return
                if placement.locator is None:
                    raise ReplicaIntegrityError("nas_destination_missing")
                if placement.kind == "current":
                    current_version = session.get(StorageFileVersionRecord, context.version_id)
                    if current_version is None:
                        raise ReplicaIntegrityError("sync_version_missing")
                    nas_replica = session.scalar(
                        select(StorageFileReplicaRecord).where(
                            StorageFileReplicaRecord.version_id == context.version_id,
                            StorageFileReplicaRecord.replica_name == "nas",
                            StorageFileReplicaRecord.state == "verified",
                        )
                    )
                    expected_archive = archive_nas_locator(
                        current_version.storage_object_id,
                        current_version.id,
                        current_version.file_name,
                    )
                    if nas_replica is not None and nas_replica.locator == expected_archive:
                        materialized_archive_key = expected_archive
                    self.service.preserve_displaced_nas_versions(
                        session,
                        current_version_id=context.version_id,
                        adapter=destination,
                    )
                destination_key = placement.locator
                session.commit()
        else:
            destination_key = self._physical_key(context, destination_name)
        metadata = FileMetadata(
            file_name=context.file_name,
            content_type=context.content_type,
            byte_size=context.byte_size,
            sha256=context.sha256,
            content_md5=context.content_md5,
        )

        source_receipt = source.head(key=source_key)
        if source_receipt is None:
            raise ReplicaUnavailableError(f"{source_name}_source_missing")
        if not _receipt_matches(source_receipt, metadata):
            raise ReplicaIntegrityError("source_integrity_mismatch")
        existing = destination.head(key=destination_key)
        if existing is not None and _receipt_matches(existing, metadata):
            if materialized_archive_key is not None:
                destination.delete(key=materialized_archive_key)
            self._mark_verified_and_complete(context, destination_name, destination_key)
            return

        reader: _LeaseRenewingHashReader | None = None
        try:
            with source.open(key=source_key) as source_stream:
                reader = _LeaseRenewingHashReader(
                    source_stream,
                    now=self.now,
                    renew_seconds=self.renew_seconds,
                    renew=lambda: self._renew(context.id),
                )
                destination.put(
                    key=destination_key,
                    source=reader,
                    size=context.byte_size,
                    metadata=metadata,
                )
        except ValueError as exc:
            raise ReplicaIntegrityError("source_integrity_mismatch") from exc

        self._renew_if_due(context.id)
        if (
            reader is None
            or reader.byte_size != context.byte_size
            or reader.digest.hexdigest() != context.sha256
        ):
            try:
                destination.delete(key=destination_key)
            except ReplicaUnavailableError:
                pass
            raise ReplicaIntegrityError("source_integrity_mismatch")
        receipt = destination.head(key=destination_key)
        if receipt is None or not _receipt_matches(receipt, metadata):
            raise ReplicaIntegrityError("destination_integrity_mismatch")
        if materialized_archive_key is not None:
            destination.delete(key=materialized_archive_key)
        self._mark_verified_and_complete(context, destination_name, destination_key)

    def _displaced_source_or_finish(self, context: _JobContext) -> str | None:
        with self.session_factory() as session:
            history = displaced_version(session, context.version_id)
        if history is None:
            raise ReplicaUnavailableError("nas_source_missing")
        copy = locate_historical_copy(self.service, history)
        if copy is not None:
            replica, key = copy
            if replica == "nas":
                return key
            self._mark_verified_and_complete(context, "r2", key)
            return None

        # A restore or promotion during the I/O invalidates the negative evidence.
        with self.session_factory.begin() as session:
            assert_job_lease(session, context.id, worker_id=self.worker_id, now=self.now())
            if displaced_version(session, context.version_id, lock=True) != history:
                raise ReplicaUnavailableError("nas_source_changed")
            fail_job(session, context.id, worker_id=self.worker_id, now=self.now(),
                     code=HISTORICAL_SOURCE_MISSING, retryable=False,
                     summary="Newer NAS bytes verified. Historical NAS archive and R2 object absent. Restore matching bytes to retry.")
        self._last_safe_error_code = HISTORICAL_SOURCE_MISSING
        return None

    def _delete(self, context: _JobContext) -> None:
        destination_name = _replica_name(context.destination_replica)
        if context.action == "delete_r2_final" and destination_name != "r2":
            raise ReplicaIntegrityError("final_delete_requires_r2")
        with self.session_factory() as session:
            assert_job_lease(
                session,
                context.id,
                worker_id=self.worker_id,
                now=self.now(),
            )
            if context.action == "delete_r2_final":
                self._assert_final_delete_due(session, context)

        adapter = self.service.adapters[destination_name]
        if adapter is None:
            raise ReplicaUnavailableError(f"{destination_name}_not_configured")
        destination_key = self._delete_locator(context, destination_name)
        adapter.delete(key=destination_key)
        self._renew_if_due(context.id)
        with self.session_factory() as session:
            job = assert_job_lease(
                session,
                context.id,
                worker_id=self.worker_id,
                now=self.now(),
            )
            replica = session.scalar(
                select(StorageFileReplicaRecord).where(
                    StorageFileReplicaRecord.version_id == context.version_id,
                    StorageFileReplicaRecord.replica_name == destination_name,
                )
            )
            timestamp = _as_utc(self.now())
            if replica is not None:
                replica.state = "deleted"
                replica.verified_at = None
                replica.last_checked_at = timestamp
                replica.error_code = None
                replica.updated_at = timestamp
            complete_job(
                session,
                job.id,
                worker_id=self.worker_id,
                now=timestamp,
            )
            session.commit()

    def _mark_verified_and_complete(
        self,
        context: _JobContext,
        replica_name: ReplicaName,
        locator: str,
    ) -> None:
        with self.session_factory() as session:
            job = assert_job_lease(
                session,
                context.id,
                worker_id=self.worker_id,
                now=self.now(),
            )
            timestamp = _as_utc(self.now())
            if replica_name == "nas" and locator == context.logical_path:
                current_version = session.get(StorageFileVersionRecord, context.version_id)
                if current_version is None:
                    raise ReplicaIntegrityError("sync_version_missing")
                displaced = session.scalars(
                    select(StorageFileReplicaRecord)
                    .join(
                        StorageFileVersionRecord,
                        StorageFileVersionRecord.id == StorageFileReplicaRecord.version_id,
                    )
                    .where(
                        StorageFileVersionRecord.storage_object_id
                        == current_version.storage_object_id,
                        StorageFileVersionRecord.id != current_version.id,
                        StorageFileReplicaRecord.replica_name == "nas",
                        StorageFileReplicaRecord.state == "verified",
                        StorageFileReplicaRecord.locator == context.logical_path,
                    )
                ).all()
                for displaced_replica in displaced:
                    displaced_replica.state = "stale"
                    displaced_replica.verified_at = None
                    displaced_replica.last_checked_at = timestamp
                    displaced_replica.error_code = "nas_locator_reassigned"
                    displaced_replica.updated_at = timestamp
            replica = session.scalar(
                select(StorageFileReplicaRecord).where(
                    StorageFileReplicaRecord.version_id == context.version_id,
                    StorageFileReplicaRecord.replica_name == replica_name,
                )
            )
            if replica is None:
                replica = StorageFileReplicaRecord(
                    id=str(uuid4()),
                    version_id=context.version_id,
                    replica_name=replica_name,
                    state="verified",
                    locator=locator,
                    expected_byte_size=context.byte_size,
                    expected_sha256=context.sha256,
                    verified_at=timestamp,
                    last_checked_at=timestamp,
                    error_code=None,
                    updated_at=timestamp,
                )
                session.add(replica)
            else:
                replica.state = "verified"
                replica.locator = locator
                replica.expected_byte_size = context.byte_size
                replica.expected_sha256 = context.sha256
                replica.verified_at = timestamp
                replica.last_checked_at = timestamp
                replica.error_code = None
                replica.updated_at = timestamp
            schedule_deleted_version_jobs(session, context.version_id, now=timestamp)
            complete_job(
                session,
                job.id,
                worker_id=self.worker_id,
                now=timestamp,
            )
            session.commit()

    def _complete_obsolete_nas_copy(
        self,
        session: Session,
        context: _JobContext,
    ) -> None:
        job = assert_job_lease(
            session,
            context.id,
            worker_id=self.worker_id,
            now=self.now(),
        )
        timestamp = _as_utc(self.now())
        replica = session.scalar(
            select(StorageFileReplicaRecord).where(
                StorageFileReplicaRecord.version_id == context.version_id,
                StorageFileReplicaRecord.replica_name == "nas",
            )
        )
        if replica is not None and replica.state == "verified":
            replica.state = "stale"
            replica.verified_at = None
            replica.last_checked_at = timestamp
            replica.error_code = "nas_version_not_materialized"
            replica.updated_at = timestamp
        complete_job(
            session,
            job.id,
            worker_id=self.worker_id,
            now=timestamp,
        )

    def _assert_final_delete_due(self, session: Session, context: _JobContext) -> None:
        version = session.get(StorageFileVersionRecord, context.version_id)
        if version is None:
            raise ReplicaIntegrityError("sync_version_missing")
        storage_object = session.get(StorageObjectRecord, version.storage_object_id)
        if storage_object is None:
            raise ReplicaIntegrityError("final_delete_not_collectible")
        live_links = int(
            session.scalar(
                select(func.count())
                .select_from(StorageObjectLinkRecord)
                .where(
                    StorageObjectLinkRecord.version_id == context.version_id,
                    StorageObjectLinkRecord.deleted_at.is_(None),
                )
            )
            or 0
        )
        job = session.get(StorageSyncJobRecord, context.id)
        if (
            live_links
            or job is None
            or _as_utc(job.next_attempt_at) > _as_utc(self.now())
            or (
                storage_object.lifecycle_state != "deleted"
                and storage_object.active_version_id == version.id
            )
        ):
            raise ReplicaIntegrityError("final_delete_not_collectible")

    def _replica_locator(self, context: _JobContext, replica_name: ReplicaName) -> str:
        with self.session_factory() as session:
            replica = session.scalar(
                select(StorageFileReplicaRecord).where(
                    StorageFileReplicaRecord.version_id == context.version_id,
                    StorageFileReplicaRecord.replica_name == replica_name,
                    StorageFileReplicaRecord.state == "verified",
                )
            )
            if replica is None:
                raise ReplicaUnavailableError(f"{replica_name}_source_missing")
            return replica.locator

    def _physical_key(self, context: _JobContext, replica_name: ReplicaName) -> str:
        return context.object_key if replica_name == "r2" else context.logical_path

    def _delete_locator(self, context: _JobContext, replica_name: ReplicaName) -> str:
        with self.session_factory() as session:
            replica = session.scalar(
                select(StorageFileReplicaRecord).where(
                    StorageFileReplicaRecord.version_id == context.version_id,
                    StorageFileReplicaRecord.replica_name == replica_name,
                )
            )
            if replica is not None and replica.locator:
                return replica.locator
        return self._physical_key(context, replica_name)

    def _renew(self, job_id: str) -> None:
        with self.session_factory() as session:
            renew_job_lease(
                session,
                job_id,
                worker_id=self.worker_id,
                now=self.now(),
                lease_seconds=self.lease_seconds,
            )
            session.commit()

    def _renew_if_due(self, job_id: str) -> None:
        with self.session_factory() as session:
            job = assert_job_lease(
                session,
                job_id,
                worker_id=self.worker_id,
                now=self.now(),
            )
            expires_at = _as_utc(job.lease_expires_at) if job.lease_expires_at else None
            if expires_at is not None and (
                expires_at - _as_utc(self.now())
            ).total_seconds() <= self.lease_seconds - self.renew_seconds:
                renew_job_lease(
                    session,
                    job_id,
                    worker_id=self.worker_id,
                    now=self.now(),
                    lease_seconds=self.lease_seconds,
                )
            session.commit()

    def _probe_replicas_if_due(self) -> None:
        timestamp = _as_utc(self.now())
        if self._last_probe_at is not None and (
            timestamp - self._last_probe_at
        ).total_seconds() < self.probe_interval_seconds:
            return
        self._last_probe_at = timestamp
        # HEAD uses the cached NAS access policy, so it cannot repair that policy.
        # Refresh before checking maintenance, including while a lock is active.
        if isinstance(self.storage_runtime, FileStorageRuntime):
            self.storage_runtime.recheck_capabilities()
        elif self.storage_runtime is not None and hasattr(self.storage_runtime, "recheck"):
            self.storage_runtime.recheck()
        if self._maintenance_paused():
            return
        with self.session_factory() as session:
            for replica_name in ("nas", "r2"):
                adapter = self.service.adapters[replica_name]
                if adapter is None:
                    continue
                healthy = True
                reason_code = "ok"
                try:
                    adapter.head(key=PROBE_KEY)
                except (ReplicaUnavailableError, OSError) as exc:
                    healthy = False
                    reason_code = getattr(exc, "reason_code", f"{replica_name}_unavailable")
                record_replica_state(
                    session,
                    replica_name=replica_name,
                    healthy=healthy,
                    reason_code=reason_code,
                    now=timestamp,
                )
                if replica_name == "r2" and hasattr(self.storage_runtime, "record_r2_result"):
                    self.storage_runtime.record_r2_result(
                        healthy=healthy,
                        reason_code=reason_code,
                        checked_at=timestamp,
                    )
            session.commit()

    def _runtime_state(self) -> tuple[bool, str, str]:
        if self.storage_runtime is None:
            return (
                False,
                "healthy" if self.service.adapters["nas"] is not None else "disabled",
                "healthy" if self.service.adapters["r2"] is not None else "disabled",
            )
        status = (self.storage_runtime.capabilities()
                  if isinstance(self.storage_runtime, FileStorageRuntime)
                  else self.storage_runtime.status())
        return (
            bool(status.file_service.maintenance),
            str(status.nas.state),
            str(status.r2.state),
        )

    def _maintenance_paused(self) -> bool:
        return self._runtime_state()[0]

    def _change_active_jobs(self, amount: int) -> None:
        with self._active_lock:
            self._active_job_count += amount


def _replica_name(value: str | None) -> ReplicaName:
    if value not in {"r2", "nas"}:
        raise ReplicaIntegrityError("sync_replica_invalid")
    return value


def _receipt_matches(receipt: ReplicaReceipt, metadata: FileMetadata) -> bool:
    return receipt.byte_size == metadata.byte_size and receipt.sha256 == metadata.sha256


def _safe_failure(exc: Exception) -> tuple[str, str, bool]:
    if isinstance(exc, ReplicaIntegrityError):
        return exc.reason_code, "File synchronization validation failed.", False
    if isinstance(exc, ReplicaUnavailableError):
        return exc.reason_code, "A file replica is temporarily unavailable.", True
    if isinstance(exc, FileNotFoundError):
        return "source_replica_missing", "The source replica is temporarily unavailable.", True
    if isinstance(exc, OSError):
        return "file_replica_io_failed", "A file replica is temporarily unavailable.", True
    return "file_sync_failed", "File synchronization could not be completed.", True


def _parse_datetime(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return _as_utc(datetime.fromisoformat(value))
    except ValueError:
        return None


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _storage_runtime(settings: Settings) -> StorageRuntime:
    return StorageRuntime(
        enabled=settings.storage_guard_enabled,
        storage_root=settings.storage_root,
        marker_path=settings.storage_marker_path,
        operations_root=settings.storage_operations_root,
        expected_project=settings.storage_expected_project,
        expected_installation_id=settings.storage_expected_installation_id,
        recovery_successes=settings.storage_recovery_successes,
        scheduled_failure_threshold=settings.storage_scheduled_failure_threshold,
        min_free_bytes=settings.storage_min_free_bytes,
        probe_timeout_seconds=settings.storage_probe_timeout_seconds,
        backup_stale_hours=settings.storage_backup_stale_hours,
    )


def create_worker(settings: Settings | None = None) -> tuple[FileSyncWorker, StorageRuntime]:
    app_settings = settings or get_settings()
    if app_settings.staff_enabled:
        from ..accounts.customer_workflow import prepare_worker_scope

        prepare_worker_scope()
    session_factory = create_session_factory(app_settings.database_url)
    nas_runtime = _storage_runtime(app_settings)
    if nas_runtime.enabled:
        nas_runtime.check_now(force=True)
    from mu_contract_api.core.database import create_status_session_factory
    file_runtime = FileStorageRuntime(
        nas_runtime=nas_runtime,
        r2_enabled=app_settings.r2_enabled,
        session_factory=create_status_session_factory(app_settings),
        cache_seconds=app_settings.file_status_cache_seconds,
        retry_seconds=app_settings.file_status_retry_seconds,
        lock_timeout_seconds=app_settings.file_status_lock_timeout_seconds,
        worker_observation_seconds=app_settings.file_worker_observation_seconds,
    )
    nas = NasReplicaAdapter(
        storage_root=app_settings.storage_root,
        project_root=app_settings.project_root,
        runtime=nas_runtime,
    )
    r2 = None
    if app_settings.r2_enabled:
        r2 = _cached_r2_adapter(
            app_settings.r2_endpoint_url,
            app_settings.r2_bucket,
            app_settings.r2_access_key_id,
            app_settings.r2_secret_access_key,
            app_settings.r2_connect_timeout_seconds,
            app_settings.r2_read_timeout_seconds,
        )
    service = DurableFileService(mode=app_settings.file_storage_mode, nas=nas, r2=r2)
    worker_id = f"{socket.gethostname()}:{uuid4().hex[:8]}"
    return (
        FileSyncWorker(
            session_factory=session_factory,
            service=service,
            worker_id=worker_id,
            concurrency=app_settings.file_worker_concurrency,
            lease_seconds=app_settings.file_job_lease_seconds,
            renew_seconds=app_settings.file_job_renew_seconds,
            storage_runtime=file_runtime,
            probe_interval_seconds=app_settings.storage_probe_interval_seconds,
        ),
        nas_runtime,
    )


def main() -> None:
    from contextlib import nullcontext

    from mu_contract_api.modules.accounts.staff_transport import staff_pool

    logging.basicConfig(level=logging.INFO)
    settings = get_settings()
    with staff_pool(settings) if settings.staff_enabled else nullcontext():
        run_worker(settings)


def run_worker(settings: Settings) -> None:
    worker, nas_runtime = create_worker(settings)
    stop = threading.Event()

    def request_stop(_signum, _frame) -> None:
        stop.set()

    signal.signal(signal.SIGTERM, request_stop)
    signal.signal(signal.SIGINT, request_stop)
    from mu_contract_api.modules.platform.storage import LocalStorageService
    from mu_contract_api.modules.shipments.invoice_generation_worker import run_invoice_generation_loop
    invoice_thread = threading.Thread(target=run_invoice_generation_loop, name="invoice-generation",
        kwargs={"stop_event": stop, "session_factory": worker.session_factory,
                "storage": LocalStorageService(root=settings.storage_root, runtime=nas_runtime),
                "file_service": worker.service, "runtime": worker.storage_runtime})
    invoice_thread.start()
    from mu_contract_api.modules.invoice_sync.delivery import run_delivery_loop
    delivery_thread = threading.Thread(target=run_delivery_loop, name="invoice-ledger-delivery",
        kwargs={"stop_event": stop, "session_factory": worker.session_factory, "settings": settings,
                "maintenance_paused": worker._maintenance_paused})
    if settings.muledger_invoice_delivery_enabled:
        delivery_thread.start()
    try:
        worker.run_forever(stop_event=stop)
    finally:
        stop.set()
        invoice_thread.join()
        if settings.muledger_invoice_delivery_enabled:
            delivery_thread.join()
        nas_runtime.close()


if __name__ == "__main__":
    main()
