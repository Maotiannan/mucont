"""Evidence for a historical NAS-to-R2 copy whose business path was reassigned."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from mu_contract_api.modules.platform.models import StorageObjectRecord

from .models import StorageFileReplicaRecord, StorageFileVersionRecord, StorageSyncJobRecord
from .nas import NasReplicaAdapter
from .nas_placement import archive_nas_locator
from .schemas import ReplicaReceipt, ReplicaUnavailableError
from .service import DurableFileService

HISTORICAL_SOURCE_MISSING = "historical_source_missing"


@dataclass(frozen=True)
class DisplacedVersion:
    archive: str
    path: str
    r2_key: str
    size: int
    sha256: str
    replacement_id: str
    replacement_size: int
    replacement_sha256: str
    replacement_verified: bool


def displaced_version(session: Session, version_id: str, *, lock: bool = False) -> DisplacedVersion | None:
    version = session.get(StorageFileVersionRecord, version_id)
    if version is None:
        return None
    obj = session.get(StorageObjectRecord, version.storage_object_id, with_for_update=lock)
    if (
        obj is None
        or obj.lifecycle_state != "active"
        or not obj.active_version_id
        or obj.active_version_id == version_id
    ):
        return None
    replacement = session.get(StorageFileVersionRecord, obj.active_version_id)
    if (
        replacement is None
        or replacement.storage_object_id != obj.id
        or replacement.version_no <= version.version_no
    ):
        return None
    statement = (
        select(StorageFileReplicaRecord)
        .where(
            StorageFileReplicaRecord.version_id.in_([version_id, replacement.id]),
            StorageFileReplicaRecord.replica_name == "nas",
            StorageFileReplicaRecord.locator == obj.storage_path,
        )
        .order_by(StorageFileReplicaRecord.id)
    )
    if lock:
        statement = statement.with_for_update()
    by_version = {replica.version_id: replica for replica in session.scalars(statement)}
    old, active = by_version.get(version_id), by_version.get(replacement.id)
    if old is None or old.state != "stale" or old.error_code != "nas_locator_reassigned":
        return None
    return DisplacedVersion(
        archive_nas_locator(obj.id, version.id, version.file_name),
        obj.storage_path,
        version.object_key,
        version.byte_size,
        version.sha256,
        replacement.id,
        replacement.byte_size,
        replacement.sha256,
        active is not None and active.state == "verified",
    )


def matches(receipt: ReplicaReceipt | None, size: int, digest: str) -> bool:
    return receipt is not None and (receipt.byte_size, receipt.sha256) == (size, digest)


def locate_historical_copy(service: DurableFileService, version: DisplacedVersion) -> tuple[str, str] | None:
    """None means both immutable keys are absent and newer NAS bytes were positively identified."""
    nas, r2 = service.adapters["nas"], service.adapters["r2"]
    if nas is None or r2 is None:
        raise ReplicaUnavailableError("historical_replica_unavailable")
    destination = r2.head(key=version.r2_key)
    if matches(destination, version.size, version.sha256):
        return "r2", version.r2_key
    archive = nas.head(key=version.archive)
    if matches(archive, version.size, version.sha256):
        return "nas", version.archive
    current = nas.head(key=version.path)
    if matches(current, version.size, version.sha256):
        return "nas", version.path
    if destination is not None or archive is not None:
        raise ReplicaUnavailableError("historical_replica_unconfirmed")
    if not version.replacement_verified or not matches(
        current, version.replacement_size, version.replacement_sha256
    ):
        raise ReplicaUnavailableError("nas_replacement_unconfirmed")
    if (
        isinstance(nas, NasReplicaAdapter)
        and nas.storage.runtime is not None
        and nas.storage.runtime.check_now(fresh=True).mode != "healthy"
    ):
        raise ReplicaUnavailableError("nas_health_unconfirmed")
    return None


def retry_restored_job(
    factory: sessionmaker[Session],
    service: DurableFileService,
    job_id: str,
    *,
    apply: bool = False,
) -> str:
    """Reopen exactly one stopped job when its original bytes can be verified again."""
    with factory.begin() as session:
        job = session.get(StorageSyncJobRecord, job_id, with_for_update=apply)
        if (
            job is None
            or job.action != "nas_to_r2"
            or job.state != "failed"
            or job.last_error_code != HISTORICAL_SOURCE_MISSING
        ):
            return "not_eligible"
        version = session.get(StorageFileVersionRecord, job.version_id)
        if version is None:
            return "not_eligible"
        verified = session.scalar(
            select(StorageFileReplicaRecord).where(
                StorageFileReplicaRecord.version_id == version.id,
                StorageFileReplicaRecord.replica_name == "nas",
                StorageFileReplicaRecord.state == "verified",
            )
        )
        if verified is not None:
            nas = service.adapters["nas"]
            if nas is None or not matches(nas.head(key=verified.locator), version.byte_size, version.sha256):
                return "source_unconfirmed"
        else:
            history = displaced_version(session, version.id)
            if history is None or locate_historical_copy(service, history) is None:
                return "source_unconfirmed"
        if not apply:
            return "ready"
        job.state = "retry"
        job.updated_at = job.next_attempt_at = datetime.now(UTC)
        return "queued"
