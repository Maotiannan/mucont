from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import UTC, datetime
from tempfile import SpooledTemporaryFile
from typing import Any, BinaryIO, Callable
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from mu_contract_api.modules.file_storage.models import (
    StorageFileReplicaRecord,
    StorageFileVersionRecord,
    StorageSyncJobRecord,
)
from mu_contract_api.modules.file_storage.schemas import FileMetadata, ReplicaIntegrityError
from mu_contract_api.modules.file_storage.service import ReplicaAdapter
from mu_contract_api.modules.platform.models import StorageObjectRecord


@dataclass(frozen=True, slots=True)
class R2OnlyReplicaCandidate:
    version_id: str
    logical_path: str
    r2_locator: str
    file_name: str
    byte_size: int
    sha256: str
    replica_expected_byte_size: int
    replica_expected_sha256: str
    content_md5: str | None
    content_type: str | None


def repair_r2_only_replicas(
    session_factory: sessionmaker[Session],
    *,
    r2: ReplicaAdapter,
    nas: ReplicaAdapter,
    apply: bool,
    max_files: int,
    now: datetime | None = None,
    before_write: Callable[[], None] | None = None,
) -> dict[str, Any]:
    if max_files <= 0:
        raise ValueError("max_files must be positive")
    timestamp = _as_utc(now or datetime.now(UTC))
    with session_factory() as session:
        all_candidates = _r2_only_candidates(session)
    candidates = all_candidates[:max_files]
    items: list[dict[str, Any]] = []
    repairable_count = 0
    repaired_count = 0
    repairable_bytes = 0
    for candidate in candidates:
        item = {
            "version_id": candidate.version_id,
            "logical_path": candidate.logical_path,
            "r2_locator": candidate.r2_locator,
            "byte_size": candidate.byte_size,
            "sha256": candidate.sha256,
            "action": None,
            "repairable": False,
            "repaired": False,
            "error": None,
        }
        try:
            _assert_no_active_copy_lease(session_factory, candidate.version_id, timestamp)
            _validate_r2_ledger(candidate)
            metadata = FileMetadata(
                file_name=candidate.file_name,
                content_type=candidate.content_type,
                byte_size=candidate.byte_size,
                sha256=candidate.sha256,
                content_md5=candidate.content_md5,
            )
            with SpooledTemporaryFile(max_size=16 * 1024 * 1024, mode="w+b") as verified_source:
                _copy_verified_source(r2, candidate, verified_source)
                existing = nas.head(key=candidate.logical_path)
                action = "verify_existing" if _receipt_matches(existing, metadata) else "copy"
                item["action"] = action
                item["repairable"] = True
                repairable_count += 1
                repairable_bytes += candidate.byte_size
                if apply:
                    if before_write is not None:
                        before_write()
                    if action == "copy":
                        verified_source.seek(0)
                        receipt = nas.put(
                            key=candidate.logical_path,
                            source=verified_source,
                            size=candidate.byte_size,
                            metadata=metadata,
                        )
                        if not _receipt_matches(receipt, metadata):
                            raise ReplicaIntegrityError("nas_write_verification_failed")
                    final_receipt = nas.head(key=candidate.logical_path)
                    if not _receipt_matches(final_receipt, metadata):
                        raise ReplicaIntegrityError("nas_destination_integrity_mismatch")
                    if before_write is not None:
                        before_write()
                    recorded = _record_nas_replica(
                        session_factory,
                        candidate=candidate,
                        now=timestamp,
                    )
                    item["repaired"] = recorded
                    if recorded:
                        repaired_count += 1
        except Exception as exc:  # A complete report is more useful than stopping at the first legacy file.
            item["error"] = str(exc) or type(exc).__name__
        items.append(item)
    error_count = sum(1 for item in items if item["error"])
    return {
        "schema": "mu-contract-r2-only-replica-repair-v1",
        "mode": "apply" if apply else "dry-run",
        "total_candidate_count": len(all_candidates),
        "candidate_count": len(candidates),
        "truncated": len(all_candidates) > len(candidates),
        "repairable_count": repairable_count,
        "repairable_bytes": repairable_bytes,
        "repaired_count": repaired_count,
        "error_count": error_count,
        "items": items,
    }


def _r2_only_candidates(session: Session) -> list[R2OnlyReplicaCandidate]:
    rows = list(
        session.execute(
            select(StorageFileVersionRecord, StorageObjectRecord)
            .join(StorageObjectRecord, StorageObjectRecord.id == StorageFileVersionRecord.storage_object_id)
            .where(
                StorageFileVersionRecord.status == "confirmed",
                StorageObjectRecord.active_version_id == StorageFileVersionRecord.id,
                StorageObjectRecord.deleted_at.is_(None),
            )
            .order_by(StorageFileVersionRecord.id)
        ).all()
    )
    version_ids = [version.id for version, _storage_object in rows]
    replicas = list(
        session.scalars(
            select(StorageFileReplicaRecord).where(StorageFileReplicaRecord.version_id.in_(version_ids))
        ).all()
        if version_ids
        else []
    )
    replicas_by_identity = {
        (replica.version_id, replica.replica_name): replica
        for replica in replicas
    }
    output: list[R2OnlyReplicaCandidate] = []
    for version, storage_object in rows:
        r2 = replicas_by_identity.get((version.id, "r2"))
        nas = replicas_by_identity.get((version.id, "nas"))
        if r2 is None or r2.state != "verified" or (nas is not None and nas.state == "verified"):
            continue
        output.append(
            R2OnlyReplicaCandidate(
                version_id=version.id,
                logical_path=storage_object.storage_path,
                r2_locator=r2.locator,
                file_name=version.file_name,
                byte_size=version.byte_size,
                sha256=version.sha256,
                replica_expected_byte_size=r2.expected_byte_size,
                replica_expected_sha256=r2.expected_sha256,
                content_md5=version.content_md5,
                content_type=version.content_type,
            )
        )
    return output


def _validate_r2_ledger(candidate: R2OnlyReplicaCandidate) -> None:
    if not candidate.r2_locator:
        raise ReplicaIntegrityError("r2_verified_replica_locator_missing")
    if (
        candidate.replica_expected_byte_size != candidate.byte_size
        or candidate.replica_expected_sha256 != candidate.sha256
    ):
        raise ReplicaIntegrityError("r2_verified_replica_ledger_mismatch")


def _copy_verified_source(
    r2: ReplicaAdapter,
    candidate: R2OnlyReplicaCandidate,
    destination: BinaryIO,
) -> None:
    head = r2.head(key=candidate.r2_locator)
    if head is None or head.byte_size != candidate.byte_size:
        raise ReplicaIntegrityError("r2_source_size_mismatch")
    if head.sha256 and head.sha256 != candidate.sha256:
        raise ReplicaIntegrityError("r2_source_sha256_mismatch")
    digest = hashlib.sha256()
    byte_size = 0
    with r2.open(key=candidate.r2_locator) as source:
        while chunk := source.read(1024 * 1024):
            digest.update(chunk)
            byte_size += len(chunk)
            destination.write(chunk)
    if byte_size != candidate.byte_size or digest.hexdigest() != candidate.sha256:
        raise ReplicaIntegrityError("r2_source_integrity_mismatch")
    destination.flush()
    destination.seek(0)


def _record_nas_replica(
    session_factory: sessionmaker[Session],
    *,
    candidate: R2OnlyReplicaCandidate,
    now: datetime,
) -> bool:
    with session_factory() as session:
        version = session.get(StorageFileVersionRecord, candidate.version_id)
        storage_object = (
            session.get(StorageObjectRecord, version.storage_object_id)
            if version is not None
            else None
        )
        if (
            version is None
            or version.status != "confirmed"
            or storage_object is None
            or storage_object.active_version_id != version.id
            or storage_object.deleted_at is not None
        ):
            raise ReplicaIntegrityError("active_version_changed_during_repair")
        r2 = session.scalar(
            select(StorageFileReplicaRecord).where(
                StorageFileReplicaRecord.version_id == version.id,
                StorageFileReplicaRecord.replica_name == "r2",
                StorageFileReplicaRecord.state == "verified",
            )
        )
        if r2 is None:
            raise ReplicaIntegrityError("r2_verification_changed_during_repair")
        nas = session.scalar(
            select(StorageFileReplicaRecord).where(
                StorageFileReplicaRecord.version_id == version.id,
                StorageFileReplicaRecord.replica_name == "nas",
            )
        )
        if nas is not None and nas.state == "verified":
            return False
        _assert_no_active_copy_lease_in_session(session, version.id, now)
        if nas is None:
            nas = StorageFileReplicaRecord(
                id=str(uuid4()),
                version_id=version.id,
                replica_name="nas",
                state="verified",
                locator=candidate.logical_path,
                expected_byte_size=version.byte_size,
                expected_sha256=version.sha256,
                verified_at=now,
                last_checked_at=now,
                error_code=None,
                updated_at=now,
            )
            session.add(nas)
        else:
            nas.state = "verified"
            nas.locator = candidate.logical_path
            nas.expected_byte_size = version.byte_size
            nas.expected_sha256 = version.sha256
            nas.verified_at = now
            nas.last_checked_at = now
            nas.error_code = None
            nas.updated_at = now
        for job in session.scalars(
            select(StorageSyncJobRecord).where(
                StorageSyncJobRecord.version_id == version.id,
                StorageSyncJobRecord.action == "r2_to_nas",
            )
        ).all():
            job.state = "completed"
            job.completed_at = now
            job.updated_at = now
            job.lease_owner = None
            job.lease_expires_at = None
            job.last_error_code = None
            job.last_error_summary = None
        session.commit()
        return True


def _assert_no_active_copy_lease(
    session_factory: sessionmaker[Session],
    version_id: str,
    now: datetime,
) -> None:
    with session_factory() as session:
        _assert_no_active_copy_lease_in_session(session, version_id, now)


def _assert_no_active_copy_lease_in_session(session: Session, version_id: str, now: datetime) -> None:
    leased = session.scalar(
        select(StorageSyncJobRecord).where(
            StorageSyncJobRecord.version_id == version_id,
            StorageSyncJobRecord.action == "r2_to_nas",
            StorageSyncJobRecord.state == "leased",
        )
    )
    if leased is not None and leased.lease_expires_at is not None and _as_utc(leased.lease_expires_at) > now:
        raise RuntimeError("r2_to_nas sync job is actively leased; retry after the worker finishes")


def _receipt_matches(receipt: Any, metadata: FileMetadata) -> bool:
    return bool(
        receipt is not None
        and receipt.byte_size == metadata.byte_size
        and receipt.sha256 == metadata.sha256
    )


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)
