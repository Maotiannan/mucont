from __future__ import annotations

import hashlib
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from tempfile import SpooledTemporaryFile
from typing import Any, BinaryIO, Literal
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from mu_contract_api.modules.file_storage.models import (
    StorageFileReplicaRecord,
    StorageFileVersionRecord,
    StorageSyncJobRecord,
)
from mu_contract_api.modules.file_storage.nas_placement import (
    NasPlacement,
    archive_nas_locator,
    resolve_nas_placement,
)
from mu_contract_api.modules.file_storage.schemas import (
    FileMetadata,
    ReplicaIntegrityError,
    ReplicaUnavailableError,
)
from mu_contract_api.modules.file_storage.service import ReplicaAdapter
from mu_contract_api.modules.platform.models import StorageObjectRecord

SourceKind = Literal["local", "nas_current", "nas_archive", "nas", "r2"]


@dataclass(frozen=True)
class _ExactSource:
    kind: SourceKind
    adapter: ReplicaAdapter | None = None
    key: str | None = None
    path: Path | None = None


@dataclass
class _VersionPlan:
    version: StorageFileVersionRecord
    placement: NasPlacement
    item: dict[str, Any]
    source: _ExactSource | None


def reconcile_file_versions(
    session_factory: sessionmaker[Session],
    *,
    storage_object_id: str,
    r2: ReplicaAdapter | None,
    nas: ReplicaAdapter,
    apply: bool,
    local_sources: Mapping[str, Path] | None = None,
    now: datetime | None = None,
    before_write: Callable[[], None] | None = None,
) -> dict[str, Any]:
    if not storage_object_id.strip():
        raise ValueError("storage_object_id must not be empty")
    if apply and before_write is None:
        raise ValueError("apply requires a cutover write guard")

    timestamp = _as_utc(now or datetime.now(UTC))
    explicit_sources = {
        version_id: Path(path)
        for version_id, path in (local_sources or {}).items()
    }
    with session_factory() as session:
        storage_object = _load_storage_object(
            session,
            storage_object_id=storage_object_id,
            lock=apply,
        )
        versions = list(
            session.scalars(
                select(StorageFileVersionRecord)
                .where(
                    StorageFileVersionRecord.storage_object_id == storage_object.id,
                    StorageFileVersionRecord.status == "confirmed",
                )
                .order_by(
                    StorageFileVersionRecord.version_no,
                    StorageFileVersionRecord.id,
                )
            ).all()
        )
        version_ids = {version.id for version in versions}
        if storage_object.active_version_id not in version_ids:
            raise ReplicaIntegrityError("reconciliation_active_version_invalid")
        unknown_local_sources = sorted(set(explicit_sources) - version_ids)
        if unknown_local_sources:
            raise ReplicaIntegrityError("reconciliation_local_source_version_mismatch")

        nas_replicas = {
            replica.version_id: replica
            for replica in session.scalars(
                select(StorageFileReplicaRecord).where(
                    StorageFileReplicaRecord.version_id.in_(version_ids),
                    StorageFileReplicaRecord.replica_name == "nas",
                )
            ).all()
        }
        r2_replicas = {
            replica.version_id: replica
            for replica in session.scalars(
                select(StorageFileReplicaRecord).where(
                    StorageFileReplicaRecord.version_id.in_(version_ids),
                    StorageFileReplicaRecord.replica_name == "r2",
                )
            ).all()
        }
        plans = [
            _plan_version(
                session,
                storage_object=storage_object,
                version=version,
                r2=r2,
                nas=nas,
                nas_replica=nas_replicas.get(version.id),
                r2_replica=r2_replicas.get(version.id),
                local_source=explicit_sources.get(version.id),
            )
            for version in versions
        ]
        current_plans = [plan for plan in plans if plan.placement.kind == "current"]
        top_level_errors: list[str] = []
        if len(current_plans) != 1 or current_plans[0].version.id != storage_object.active_version_id:
            top_level_errors.append("reconciliation_current_placement_invalid")
        if apply and _has_leased_nas_jobs(session, version_ids):
            top_level_errors.append("reconciliation_nas_job_leased")

        blocked = bool(top_level_errors) or any(
            plan.item["status"] == "blocked" for plan in plans
        )
        report = {
            "schema": "mu-contract-file-version-reconciliation-v1",
            "mode": "apply" if apply else "dry-run",
            "storage_object_id": storage_object.id,
            "active_version_id": storage_object.active_version_id,
            "logical_path": storage_object.storage_path,
            "blocked": blocked,
            "applied": False,
            "error_count": len(top_level_errors)
            + sum(plan.item["status"] == "blocked" for plan in plans),
            "errors": top_level_errors,
            "versions": [plan.item for plan in plans],
        }
        if blocked or not apply:
            return report

        for plan in sorted(plans, key=_write_order):
            if plan.placement.kind == "none" or plan.item["action"] == "verify_existing":
                continue
            if plan.source is None or plan.placement.locator is None:
                raise ReplicaIntegrityError("reconciliation_source_plan_missing")
            before_write()
            metadata = _metadata(plan.version)
            with _open_verified_source(plan.source, plan.version) as source:
                receipt = nas.put(
                    key=plan.placement.locator,
                    source=source,
                    size=plan.version.byte_size,
                    metadata=metadata,
                )
            if not _receipt_matches_version(receipt, plan.version):
                raise ReplicaIntegrityError("reconciliation_nas_write_mismatch")

        for plan in plans:
            if plan.placement.kind == "none" or plan.placement.locator is None:
                continue
            receipt = nas.head(key=plan.placement.locator)
            if not _receipt_matches_version(receipt, plan.version):
                raise ReplicaIntegrityError("reconciliation_nas_final_verification_failed")

        before_write()
        _record_reconciled_state(
            session,
            storage_object=storage_object,
            plans=plans,
            now=timestamp,
        )
        session.commit()
        for plan in plans:
            if plan.placement.kind != "none":
                plan.item["status"] = "applied"
                plan.item["destination_state"] = "verified"
                plan.item["actual_byte_size"] = plan.version.byte_size
                plan.item["actual_sha256"] = plan.version.sha256
        report["applied"] = True
        return report


def _load_storage_object(
    session: Session,
    *,
    storage_object_id: str,
    lock: bool,
) -> StorageObjectRecord:
    statement = select(StorageObjectRecord).where(StorageObjectRecord.id == storage_object_id)
    if lock and session.get_bind().dialect.name == "postgresql":
        statement = statement.with_for_update()
    storage_object = session.scalar(statement)
    if storage_object is None:
        raise ReplicaIntegrityError("reconciliation_storage_object_missing")
    return storage_object


def _plan_version(
    session: Session,
    *,
    storage_object: StorageObjectRecord,
    version: StorageFileVersionRecord,
    r2: ReplicaAdapter | None,
    nas: ReplicaAdapter,
    nas_replica: StorageFileReplicaRecord | None,
    r2_replica: StorageFileReplicaRecord | None,
    local_source: Path | None,
) -> _VersionPlan:
    placement = resolve_nas_placement(session, version.id)
    item: dict[str, Any] = {
        "version_id": version.id,
        "version_no": version.version_no,
        "placement": placement.kind,
        "destination": placement.locator,
        "expected_byte_size": version.byte_size,
        "expected_sha256": version.sha256,
        "destination_state": "not_applicable",
        "actual_byte_size": None,
        "actual_sha256": None,
        "source_kind": None,
        "action": "none",
        "status": "not_required",
        "error_code": None,
    }
    if placement.kind == "none" or placement.locator is None:
        return _VersionPlan(version=version, placement=placement, item=item, source=None)

    try:
        destination = nas.head(key=placement.locator)
    except (FileNotFoundError, KeyError, OSError, ReplicaUnavailableError):
        item["destination_state"] = "unavailable"
        item["status"] = "blocked"
        item["error_code"] = "nas_destination_unavailable"
        return _VersionPlan(version=version, placement=placement, item=item, source=None)
    if destination is None:
        item["destination_state"] = "missing"
    else:
        item["actual_byte_size"] = destination.byte_size
        item["actual_sha256"] = destination.sha256
        item["destination_state"] = (
            "verified" if _receipt_matches_version(destination, version) else "mismatch"
        )
    if item["destination_state"] == "verified":
        item["action"] = "verify_existing"
        item["status"] = "ready"
        return _VersionPlan(version=version, placement=placement, item=item, source=None)

    source, source_error = _find_exact_source(
        storage_object=storage_object,
        version=version,
        placement=placement,
        r2=r2,
        nas=nas,
        nas_replica=nas_replica,
        r2_replica=r2_replica,
        local_source=local_source,
    )
    item["action"] = "copy" if destination is None else "replace"
    if source is None:
        item["status"] = "blocked"
        item["error_code"] = source_error or "exact_source_unavailable"
    else:
        item["source_kind"] = source.kind
        item["status"] = "ready"
    return _VersionPlan(version=version, placement=placement, item=item, source=source)


def _find_exact_source(
    *,
    storage_object: StorageObjectRecord,
    version: StorageFileVersionRecord,
    placement: NasPlacement,
    r2: ReplicaAdapter | None,
    nas: ReplicaAdapter,
    nas_replica: StorageFileReplicaRecord | None,
    r2_replica: StorageFileReplicaRecord | None,
    local_source: Path | None,
) -> tuple[_ExactSource | None, str | None]:
    if local_source is not None:
        source = _ExactSource(kind="local", path=local_source)
        if _source_matches(source, version):
            return source, None
        return None, "local_source_integrity_mismatch"

    nas_candidates: list[tuple[SourceKind, str]] = []
    if placement.kind == "archive":
        nas_candidates.append(("nas_current", storage_object.storage_path))
    else:
        nas_candidates.append(
            (
                "nas_archive",
                archive_nas_locator(
                    storage_object.id,
                    version.id,
                    version.file_name,
                ),
            )
        )
    if nas_replica is not None:
        kind: SourceKind = (
            "nas_current" if nas_replica.locator == storage_object.storage_path else "nas"
        )
        nas_candidates.append((kind, nas_replica.locator))
    for kind, key in _unique_candidates(nas_candidates, excluded=placement.locator):
        source = _ExactSource(kind=kind, adapter=nas, key=key)
        if _source_matches(source, version):
            return source, None

    if r2 is not None:
        r2_keys = [version.object_key]
        if r2_replica is not None:
            r2_keys.insert(0, r2_replica.locator)
        for _kind, key in _unique_candidates(
            [("r2", candidate) for candidate in r2_keys],
            excluded=None,
        ):
            source = _ExactSource(kind="r2", adapter=r2, key=key)
            if _source_matches(source, version):
                return source, None
    return None, "exact_source_unavailable"


def _unique_candidates(
    candidates: list[tuple[SourceKind, str]],
    *,
    excluded: str | None,
) -> list[tuple[SourceKind, str]]:
    seen: set[str] = set()
    output: list[tuple[SourceKind, str]] = []
    for kind, key in candidates:
        if not key or key == excluded or key in seen:
            continue
        seen.add(key)
        output.append((kind, key))
    return output


def _source_matches(source: _ExactSource, version: StorageFileVersionRecord) -> bool:
    try:
        with _open_source(source) as handle:
            byte_size, sha256 = _hash_stream(handle)
    except (FileNotFoundError, KeyError, IsADirectoryError, OSError, ReplicaUnavailableError):
        return False
    return byte_size == version.byte_size and sha256 == version.sha256


@contextmanager
def _open_verified_source(
    source: _ExactSource,
    version: StorageFileVersionRecord,
) -> Iterator[BinaryIO]:
    with SpooledTemporaryFile(max_size=16 * 1024 * 1024, mode="w+b") as verified:
        digest = hashlib.sha256()
        byte_size = 0
        with _open_source(source) as handle:
            while chunk := handle.read(1024 * 1024):
                digest.update(chunk)
                byte_size += len(chunk)
                verified.write(chunk)
        if byte_size != version.byte_size or digest.hexdigest() != version.sha256:
            raise ReplicaIntegrityError("reconciliation_source_changed")
        verified.flush()
        verified.seek(0)
        yield verified


@contextmanager
def _open_source(source: _ExactSource) -> Iterator[BinaryIO]:
    if source.path is not None:
        with source.path.open("rb") as handle:
            yield handle
        return
    if source.adapter is None or source.key is None:
        raise ReplicaIntegrityError("reconciliation_source_descriptor_invalid")
    receipt = source.adapter.head(key=source.key)
    if receipt is None:
        raise FileNotFoundError(source.key)
    with source.adapter.open(key=source.key) as handle:
        yield handle


def _hash_stream(source: BinaryIO) -> tuple[int, str]:
    digest = hashlib.sha256()
    byte_size = 0
    while chunk := source.read(1024 * 1024):
        digest.update(chunk)
        byte_size += len(chunk)
    return byte_size, digest.hexdigest()


def _record_reconciled_state(
    session: Session,
    *,
    storage_object: StorageObjectRecord,
    plans: list[_VersionPlan],
    now: datetime,
) -> None:
    desired_by_version = {
        plan.version.id: plan
        for plan in plans
        if plan.placement.kind != "none" and plan.placement.locator is not None
    }
    replicas = {
        replica.version_id: replica
        for replica in session.scalars(
            select(StorageFileReplicaRecord).where(
                StorageFileReplicaRecord.version_id.in_([plan.version.id for plan in plans]),
                StorageFileReplicaRecord.replica_name == "nas",
            )
        ).all()
    }
    for plan in plans:
        replica = replicas.get(plan.version.id)
        if plan.version.id not in desired_by_version:
            if replica is not None and replica.state == "verified":
                replica.state = "stale"
                replica.verified_at = None
                replica.last_checked_at = now
                replica.error_code = "nas_placement_not_required"
                replica.updated_at = now
            continue
        locator = plan.placement.locator
        if locator is None:
            raise ReplicaIntegrityError("reconciliation_destination_missing")
        if replica is None:
            replica = StorageFileReplicaRecord(
                id=str(uuid4()),
                version_id=plan.version.id,
                replica_name="nas",
                state="verified",
                locator=locator,
                expected_byte_size=plan.version.byte_size,
                expected_sha256=plan.version.sha256,
                verified_at=now,
                last_checked_at=now,
                error_code=None,
                updated_at=now,
            )
            session.add(replica)
        else:
            replica.state = "verified"
            replica.locator = locator
            replica.expected_byte_size = plan.version.byte_size
            replica.expected_sha256 = plan.version.sha256
            replica.verified_at = now
            replica.last_checked_at = now
            replica.error_code = None
            replica.updated_at = now

    all_version_ids = [plan.version.id for plan in plans]
    for job in session.scalars(
        select(StorageSyncJobRecord).where(
            StorageSyncJobRecord.version_id.in_(all_version_ids),
            StorageSyncJobRecord.destination_replica == "nas",
            StorageSyncJobRecord.action.in_(("r2_to_nas", "restore_materialization")),
            StorageSyncJobRecord.state.in_(("pending", "retry", "failed")),
        )
    ).all():
        job.state = "completed"
        job.completed_at = now
        job.updated_at = now
        job.lease_owner = None
        job.lease_expires_at = None
        job.last_error_code = None
        job.last_error_summary = None
    storage_object.file_size = desired_by_version[storage_object.active_version_id].version.byte_size
    storage_object.file_hash = desired_by_version[storage_object.active_version_id].version.sha256
    storage_object.updated_at = now.isoformat()
    session.flush()


def _has_leased_nas_jobs(session: Session, version_ids: set[str]) -> bool:
    return (
        session.scalar(
            select(StorageSyncJobRecord.id).where(
                StorageSyncJobRecord.version_id.in_(version_ids),
                StorageSyncJobRecord.destination_replica == "nas",
                StorageSyncJobRecord.state == "leased",
            )
        )
        is not None
    )


def _metadata(version: StorageFileVersionRecord) -> FileMetadata:
    return FileMetadata(
        file_name=version.file_name,
        content_type=version.content_type,
        byte_size=version.byte_size,
        sha256=version.sha256,
        content_md5=version.content_md5,
    )


def _receipt_matches_version(receipt: Any, version: StorageFileVersionRecord) -> bool:
    return bool(
        receipt is not None
        and receipt.byte_size == version.byte_size
        and receipt.sha256 == version.sha256
    )


def _write_order(plan: _VersionPlan) -> tuple[int, int, str]:
    placement_order = 0 if plan.placement.kind == "archive" else 1
    return placement_order, plan.version.version_no, plan.version.id


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)
