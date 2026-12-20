from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from mu_contract_api.modules.file_storage.models import (
    StorageFileReplicaRecord,
    StorageFileVersionRecord,
    StorageObjectLinkRecord,
    StorageSyncJobRecord,
    StorageUploadSessionRecord,
)
from mu_contract_api.modules.file_storage.schemas import (
    DurableFileReference,
    FileOwner,
    normalize_logical_path,
)
from mu_contract_api.modules.platform.models import StorageObjectRecord


class FileLedgerError(RuntimeError):
    pass


class FileLedgerConflict(FileLedgerError):
    pass


class FileLedgerNotFound(FileLedgerError):
    pass


class FileUploadOwnershipError(FileLedgerError):
    pass


class FileUploadStateConflict(FileLedgerError):
    pass


@dataclass(frozen=True)
class ConfirmedVersion:
    object: StorageObjectRecord
    version: StorageFileVersionRecord
    replica: StorageFileReplicaRecord
    link: StorageObjectLinkRecord
    job: StorageSyncJobRecord


@dataclass(frozen=True)
class RestoredVersion:
    object: StorageObjectRecord
    version: StorageFileVersionRecord
    link: StorageObjectLinkRecord


@dataclass(frozen=True)
class ClaimedUploadVersion:
    object: StorageObjectRecord
    version: StorageFileVersionRecord
    upload: StorageUploadSessionRecord
    link: StorageObjectLinkRecord


@dataclass(frozen=True)
class ActiveFileVersion:
    object: StorageObjectRecord
    version: StorageFileVersionRecord


@dataclass(frozen=True)
class DeletedFileLink:
    storage_object_id: str
    link_id: str
    version_id: str
    file_name: str
    owner_type: str
    owner_id: str
    deleted_at: datetime
    recovery_until: datetime
    nas_available: bool
    r2_available: bool


def get_active_version_by_storage_path(
    session: Session,
    storage_path: str,
) -> ActiveFileVersion | None:
    normalized_path = normalize_logical_path(storage_path)
    storage_object = session.scalar(
        select(StorageObjectRecord).where(
            StorageObjectRecord.storage_path == normalized_path,
            StorageObjectRecord.deleted_at.is_(None),
        )
    )
    if storage_object is None or not storage_object.active_version_id:
        return None
    version = session.get(StorageFileVersionRecord, storage_object.active_version_id)
    if version is None or version.status != "confirmed":
        return None
    return ActiveFileVersion(object=storage_object, version=version)


def prepare_version(
    session: Session,
    *,
    logical_path: str,
    storage_object_id: str | None = None,
    version_id: str | None = None,
    file_name: str,
    byte_size: int,
    sha256: str,
    content_md5: str | None,
    content_type: str | None,
    operation_scope: str,
    idempotency_key: str,
    actor_account_id: str | None,
    now: datetime | None = None,
) -> StorageFileVersionRecord:
    normalized_path = normalize_logical_path(logical_path)
    timestamp = now or datetime.now(UTC)
    scope = operation_scope.strip()
    key = idempotency_key.strip()
    if not scope or not key:
        raise ValueError("operation scope and idempotency key are required")
    if byte_size < 0 or len(sha256) != 64:
        raise ValueError("file size and SHA-256 are required")

    existing = session.scalar(
        select(StorageFileVersionRecord).where(
            StorageFileVersionRecord.operation_scope == scope,
            StorageFileVersionRecord.idempotency_key == key,
        )
    )
    if existing is not None:
        existing_object = session.get(StorageObjectRecord, existing.storage_object_id)
        if (
            existing_object is None
            or existing_object.storage_path != normalized_path
            or existing.byte_size != byte_size
            or existing.sha256 != sha256
            or existing.content_md5 != content_md5
        ):
            raise FileLedgerConflict("idempotency key already belongs to different file content")
        return existing

    storage_object = session.scalar(
        select(StorageObjectRecord)
        .where(StorageObjectRecord.storage_path == normalized_path)
        .with_for_update()
    )
    if storage_object is None:
        storage_object = StorageObjectRecord(
            id=storage_object_id or str(uuid4()),
            storage_path=normalized_path,
            file_name=file_name,
            file_size=byte_size,
            file_hash=sha256,
            content_type=content_type,
            linked_object_type=None,
            linked_object_id=None,
            created_by_account_id=actor_account_id,
            created_at=timestamp.isoformat(),
            deleted_at=None,
            active_version_id=None,
            lifecycle_state="pending",
            recovery_deadline_at=None,
            updated_at=timestamp.isoformat(),
        )
        session.add(storage_object)
        session.flush()
    elif storage_object_id is not None and storage_object.id != storage_object_id:
        raise FileLedgerConflict("logical file path already belongs to another storage object")

    version_no = int(
        session.scalar(
            select(func.max(StorageFileVersionRecord.version_no)).where(
                StorageFileVersionRecord.storage_object_id == storage_object.id
            )
        )
        or 0
    ) + 1
    persisted_version_id = version_id or str(uuid4())
    version = StorageFileVersionRecord(
        id=persisted_version_id,
        storage_object_id=storage_object.id,
        version_no=version_no,
        object_key=f"objects/{persisted_version_id[:2]}/{persisted_version_id}",
        file_name=file_name,
        byte_size=byte_size,
        sha256=sha256,
        content_md5=content_md5,
        content_type=content_type,
        status="pending",
        operation_scope=scope,
        idempotency_key=key,
        created_by_account_id=actor_account_id,
        created_at=timestamp,
        confirmed_at=None,
    )
    session.add(version)
    session.flush()
    return version


def confirm_version(
    session: Session,
    version_id: str,
    *,
    first_replica: str,
    owner: FileOwner,
    first_replica_locator: str | None = None,
    now: datetime | None = None,
) -> ConfirmedVersion:
    if first_replica not in {"r2", "nas"}:
        raise ValueError("first replica must be r2 or nas")
    timestamp = now or datetime.now(UTC)
    version = _version(session, version_id)
    storage_object = _object(session, version.storage_object_id)

    version.status = "confirmed"
    version.confirmed_at = version.confirmed_at or timestamp
    storage_object.active_version_id = version.id
    storage_object.file_name = version.file_name
    storage_object.file_size = version.byte_size
    storage_object.file_hash = version.sha256
    storage_object.content_type = version.content_type
    storage_object.lifecycle_state = "active"
    storage_object.recovery_deadline_at = None
    storage_object.deleted_at = None
    storage_object.updated_at = timestamp.isoformat()
    replica_locator = first_replica_locator or (
        version.object_key if first_replica == "r2" else storage_object.storage_path
    )

    replica = session.scalar(
        select(StorageFileReplicaRecord).where(
            StorageFileReplicaRecord.version_id == version.id,
            StorageFileReplicaRecord.replica_name == first_replica,
        )
    )
    if replica is None:
        replica = StorageFileReplicaRecord(
            id=str(uuid4()),
            version_id=version.id,
            replica_name=first_replica,
            state="verified",
            locator=replica_locator,
            expected_byte_size=version.byte_size,
            expected_sha256=version.sha256,
            verified_at=timestamp,
            last_checked_at=timestamp,
            error_code=None,
            updated_at=timestamp,
        )
        session.add(replica)
    else:
        replica.state = "verified"
        replica.locator = replica_locator
        replica.expected_byte_size = version.byte_size
        replica.expected_sha256 = version.sha256
        replica.verified_at = timestamp
        replica.last_checked_at = timestamp
        replica.error_code = None
        replica.updated_at = timestamp

    link = link_version(session, version_id=version.id, owner=owner, now=timestamp)
    action = "r2_to_nas" if first_replica == "r2" else "nas_to_r2"
    job = enqueue_unique_job(
        session,
        version_id=version.id,
        action=action,
        source_replica=first_replica,
        destination_replica="nas" if first_replica == "r2" else "r2",
        dedupe_key=f"sync:{version.id}:{action}",
        now=timestamp,
    )
    if first_replica == "nas" and replica_locator != storage_object.storage_path:
        enqueue_unique_job(
            session,
            version_id=version.id,
            action="restore_materialization",
            source_replica="nas",
            destination_replica="nas",
            dedupe_key=f"materialize:{version.id}:nas-current",
            now=timestamp,
        )
    session.flush()
    return ConfirmedVersion(
        object=storage_object,
        version=version,
        replica=replica,
        link=link,
        job=job,
    )


def link_version(
    session: Session,
    *,
    version_id: str,
    owner: FileOwner,
    now: datetime | None = None,
) -> StorageObjectLinkRecord:
    timestamp = now or datetime.now(UTC)
    version = _version(session, version_id)
    identity = (
        StorageObjectLinkRecord.owner_type == owner.object_type,
        StorageObjectLinkRecord.owner_id == owner.object_id,
        StorageObjectLinkRecord.role == owner.role,
        StorageObjectLinkRecord.link_key == owner.link_key,
        StorageObjectLinkRecord.link_kind == owner.link_kind,
    )
    if owner.link_kind == "current":
        link = session.scalar(select(StorageObjectLinkRecord).where(*identity))
    else:
        link = session.scalar(
            select(StorageObjectLinkRecord).where(
                *identity,
                StorageObjectLinkRecord.version_id == version.id,
            )
        )
    if link is None:
        link = StorageObjectLinkRecord(
            id=str(uuid4()),
            storage_object_id=version.storage_object_id,
            version_id=version.id,
            owner_type=owner.object_type,
            owner_id=owner.object_id,
            role=owner.role,
            link_key=owner.link_key,
            link_kind=owner.link_kind,
            created_at=timestamp,
            updated_at=timestamp,
            deleted_at=None,
        )
        session.add(link)
    else:
        link.storage_object_id = version.storage_object_id
        link.version_id = version.id
        link.updated_at = timestamp
        link.deleted_at = None
    _cancel_unexecuted_delete_jobs(session, version.id, now=timestamp)
    return link


def claim_confirmed_upload_version(
    session: Session,
    *,
    version_id: str,
    actor_account_id: str,
    upload_kind: str,
    owner: FileOwner,
    now: datetime | None = None,
) -> ClaimedUploadVersion:
    version = session.get(StorageFileVersionRecord, version_id)
    if version is None:
        raise FileLedgerNotFound("uploaded file version was not found")
    upload = session.scalar(
        select(StorageUploadSessionRecord)
        .where(StorageUploadSessionRecord.version_id == version_id)
        .with_for_update()
    )
    if upload is None:
        raise FileLedgerNotFound("uploaded file session was not found")
    if upload.state != "confirmed" or version.status != "confirmed":
        raise FileUploadStateConflict("uploaded file version is not confirmed")
    if upload.actor_account_id != actor_account_id:
        raise FileUploadOwnershipError("uploaded file belongs to another actor")
    if (
        upload.upload_kind != upload_kind
        or upload.owner_type != owner.object_type
        or upload.owner_id != owner.object_id
        or upload.owner_role != owner.role
        or upload.owner_link_key != owner.link_key
    ):
        raise FileUploadOwnershipError("uploaded file belongs to another business owner")
    storage_object = session.get(StorageObjectRecord, version.storage_object_id)
    if storage_object is None:
        raise FileLedgerNotFound("uploaded file object was not found")
    current_owner = owner.model_copy(update={"link_kind": "current"})
    link = link_version(session, version_id=version.id, owner=current_owner, now=now)
    session.flush()
    return ClaimedUploadVersion(
        object=storage_object,
        version=version,
        upload=upload,
        link=link,
    )


def validate_confirmed_upload_reference(
    session: Session,
    *,
    reference: DurableFileReference,
    actor_account_id: str | None = None,
    expected_owner_type: str | None = None,
    expected_owner_ids: set[str] | None = None,
    allowed_upload_kinds: set[str] | None = None,
    allowed_owner_roles: set[str] | None = None,
    now: datetime | None = None,
) -> ActiveFileVersion:
    version = session.get(StorageFileVersionRecord, reference.version_id)
    if version is None:
        raise FileLedgerNotFound("uploaded file version was not found")
    storage_object = session.get(StorageObjectRecord, version.storage_object_id)
    if storage_object is None:
        raise FileLedgerNotFound("uploaded file object was not found")
    if (
        storage_object.id != reference.storage_object_id
        or storage_object.storage_path != reference.logical_path
    ):
        raise FileUploadStateConflict("uploaded file reference does not match the confirmed version")
    upload = session.scalar(
        select(StorageUploadSessionRecord).where(
            StorageUploadSessionRecord.version_id == reference.version_id
        )
    )
    if upload is None:
        raise FileLedgerNotFound("uploaded file session was not found")
    if expected_owner_type is not None and upload.owner_type != expected_owner_type:
        raise FileUploadOwnershipError("uploaded file belongs to another business owner")
    if expected_owner_ids is not None and upload.owner_id not in expected_owner_ids:
        raise FileUploadOwnershipError("uploaded file belongs to another business owner")
    if allowed_upload_kinds is not None and upload.upload_kind not in allowed_upload_kinds:
        raise FileUploadOwnershipError("uploaded file kind is not valid for this business owner")
    if allowed_owner_roles is not None and upload.owner_role not in allowed_owner_roles:
        raise FileUploadOwnershipError("uploaded file role is not valid for this business owner")
    if upload.state != "confirmed" or version.status != "confirmed":
        raise FileUploadStateConflict("uploaded file version is not confirmed")
    if actor_account_id is not None and upload.actor_account_id != actor_account_id:
        raise FileUploadOwnershipError("uploaded file belongs to another actor")
    return ActiveFileVersion(object=storage_object, version=version)


def claim_confirmed_upload_reference(
    session: Session,
    *,
    reference: DurableFileReference,
    actor_account_id: str | None = None,
    expected_owner_type: str | None = None,
    expected_owner_ids: set[str] | None = None,
    allowed_upload_kinds: set[str] | None = None,
    allowed_owner_roles: set[str] | None = None,
    now: datetime | None = None,
) -> ClaimedUploadVersion:
    validate_confirmed_upload_reference(
        session, reference=reference, actor_account_id=actor_account_id,
        expected_owner_type=expected_owner_type, expected_owner_ids=expected_owner_ids,
        allowed_upload_kinds=allowed_upload_kinds, allowed_owner_roles=allowed_owner_roles,
    )
    upload = session.scalar(select(StorageUploadSessionRecord).where(
        StorageUploadSessionRecord.version_id == reference.version_id))
    assert upload is not None  # Validated above in this transaction.
    if session.info.get("staff") and upload.upload_kind == "packing_detail":
        from ..accounts.attachment_access import check_upload_target

        check_upload_target(session, upload.upload_kind, upload.owner_type, upload.owner_id, upload.owner_role)
        session.info["packing_replacement"] = (
            upload.owner_id.partition(":")[0], upload.owner_id, reference.version_id
        )
    owner = FileOwner(
        object_type=upload.owner_type,
        object_id=upload.owner_id,
        role=upload.owner_role,
        link_key=upload.owner_link_key,
    )
    claimed = claim_confirmed_upload_version(
        session,
        version_id=reference.version_id,
        actor_account_id=actor_account_id or upload.actor_account_id or "",
        upload_kind=upload.upload_kind,
        owner=owner,
        now=now,
    )
    return claimed


def replace_current_link(
    session: Session,
    link_id: str,
    version_id: str,
    *,
    now: datetime | None = None,
) -> StorageObjectLinkRecord:
    link = session.get(StorageObjectLinkRecord, link_id)
    if link is None or link.link_kind != "current":
        raise FileLedgerNotFound("current file link not found")
    version = _version(session, version_id)
    if version.storage_object_id != link.storage_object_id:
        raise FileLedgerConflict("replacement version belongs to a different logical file")
    link.version_id = version.id
    link.updated_at = now or datetime.now(UTC)
    link.deleted_at = None
    return link


def enqueue_unique_job(
    session: Session,
    *,
    version_id: str,
    action: str,
    source_replica: str | None,
    destination_replica: str | None,
    dedupe_key: str,
    now: datetime | None = None,
    next_attempt_at: datetime | None = None,
) -> StorageSyncJobRecord:
    existing = session.scalar(
        select(StorageSyncJobRecord).where(StorageSyncJobRecord.dedupe_key == dedupe_key)
    )
    if existing is not None:
        return existing
    timestamp = now or datetime.now(UTC)
    job = StorageSyncJobRecord(
        id=str(uuid4()),
        version_id=version_id,
        action=action,
        source_replica=source_replica,
        destination_replica=destination_replica,
        state="pending",
        dedupe_key=dedupe_key,
        attempt_count=0,
        next_attempt_at=next_attempt_at or timestamp,
        lease_owner=None,
        lease_expires_at=None,
        last_error_code=None,
        last_error_summary=None,
        created_at=timestamp,
        updated_at=timestamp,
        completed_at=None,
    )
    session.add(job)
    return job


def soft_delete_link(
    session: Session,
    link_id: str,
    *,
    now: datetime | None = None,
    recovery_days: int = 30,
) -> StorageObjectLinkRecord:
    timestamp = now or datetime.now(UTC)
    link = session.get(StorageObjectLinkRecord, link_id)
    if link is None:
        raise FileLedgerNotFound("file link not found")
    link.deleted_at = link.deleted_at or timestamp
    link.updated_at = timestamp
    session.flush()
    active_link_count = int(
        session.scalar(
            select(func.count()).select_from(StorageObjectLinkRecord).where(
                StorageObjectLinkRecord.storage_object_id == link.storage_object_id,
                StorageObjectLinkRecord.deleted_at.is_(None),
            )
        )
        or 0
    )
    if active_link_count == 0:
        storage_object = _object(session, link.storage_object_id)
        if storage_object.lifecycle_state != "deleted" or not storage_object.recovery_deadline_at:
            storage_object.lifecycle_state = "deleted"
            storage_object.deleted_at = timestamp.isoformat()
            storage_object.recovery_deadline_at = (
                timestamp + timedelta(days=max(1, recovery_days))
            ).isoformat()
        storage_object.updated_at = timestamp.isoformat()
        versions = session.scalars(
            select(StorageFileVersionRecord).where(
                StorageFileVersionRecord.storage_object_id == storage_object.id,
                StorageFileVersionRecord.status == "confirmed",
            )
        ).all()
        for version in versions:
            schedule_deleted_version_jobs(session, version.id, now=timestamp)
    return link


def soft_delete_matching_links(
    session: Session,
    *,
    version_ids: set[str] | None = None,
    owner_type: str | None = None,
    owner_id: str | None = None,
    roles: set[str] | None = None,
    now: datetime | None = None,
    recovery_days: int = 30,
) -> list[StorageObjectLinkRecord]:
    filters = [StorageObjectLinkRecord.deleted_at.is_(None)]
    if version_ids is not None:
        if not version_ids:
            return []
        filters.append(StorageObjectLinkRecord.version_id.in_(version_ids))
    if owner_type is not None:
        filters.append(StorageObjectLinkRecord.owner_type == owner_type)
    if owner_id is not None:
        filters.append(StorageObjectLinkRecord.owner_id == owner_id)
    if roles is not None:
        if not roles:
            return []
        filters.append(StorageObjectLinkRecord.role.in_(roles))
    links = list(
        session.scalars(
            select(StorageObjectLinkRecord)
            .where(*filters)
            .order_by(StorageObjectLinkRecord.id)
        ).all()
    )
    for link in links:
        soft_delete_link(
            session,
            link.id,
            now=now,
            recovery_days=recovery_days,
        )
    return links


def restore_version(
    session: Session,
    version_id: str,
    *,
    owner: FileOwner,
    now: datetime | None = None,
) -> RestoredVersion:
    timestamp = now or datetime.now(UTC)
    version = _version(session, version_id)
    storage_object = _object(session, version.storage_object_id)
    replicas = {
        replica.replica_name: replica
        for replica in session.scalars(
            select(StorageFileReplicaRecord).where(
                StorageFileReplicaRecord.version_id == version.id,
                StorageFileReplicaRecord.state == "verified",
            )
        ).all()
    }
    if "nas" not in replicas and "r2" not in replicas:
        raise FileLedgerConflict("file version has no verified replica to restore")
    storage_object.active_version_id = version.id
    storage_object.file_name = version.file_name
    storage_object.file_size = version.byte_size
    storage_object.file_hash = version.sha256
    storage_object.content_type = version.content_type
    storage_object.lifecycle_state = "active"
    storage_object.recovery_deadline_at = None
    storage_object.deleted_at = None
    storage_object.updated_at = timestamp.isoformat()
    link = link_version(session, version_id=version.id, owner=owner, now=timestamp)
    nas_replica = replicas.get("nas")
    if nas_replica is None or nas_replica.locator != storage_object.storage_path:
        source_replica = "r2" if "r2" in replicas else "nas"
        enqueue_unique_job(
            session,
            version_id=version.id,
            action="restore_materialization",
            source_replica=source_replica,
            destination_replica="nas",
            dedupe_key=f"restore:{version.id}:nas:{timestamp.isoformat()}",
            now=timestamp,
        )
    return RestoredVersion(object=storage_object, version=version, link=link)


def restore_deleted_link(
    session: Session,
    *,
    storage_object_id: str,
    link_id: str,
    version_id: str,
    recovery_days: int,
    now: datetime | None = None,
) -> RestoredVersion:
    timestamp = now or datetime.now(UTC)
    link = session.get(StorageObjectLinkRecord, link_id)
    if (
        link is None
        or link.storage_object_id != storage_object_id
        or link.version_id != version_id
    ):
        raise FileLedgerNotFound("deleted file link not found")
    if staff := session.info.get("staff"):
        from ..accounts.files import recoverable_types
        if link.owner_type not in recoverable_types(staff):
            raise FileLedgerNotFound("deleted file link not found")
        session.info["restore_object"] = storage_object_id
    if link.deleted_at is None:
        raise FileLedgerConflict("file link is not deleted")
    storage_object = _object(session, storage_object_id)
    recovery_until = _link_recovery_until(
        link,
        storage_object=storage_object,
        recovery_days=recovery_days,
    )
    if recovery_until <= _as_utc(timestamp):
        raise FileLedgerConflict("file recovery period has expired")
    return restore_version(
        session,
        version_id,
        owner=FileOwner(
            object_type=link.owner_type,
            object_id=link.owner_id,
            role=link.role,
            link_key=link.link_key,
            link_kind=link.link_kind,
        ),
        now=timestamp,
    )


def list_deleted_file_links(
    session: Session,
    *,
    recovery_days: int,
    now: datetime | None = None,
    limit: int = 100,
) -> list[DeletedFileLink]:
    timestamp = _as_utc(now or datetime.now(UTC))
    bounded_limit = max(1, min(limit, 500))
    filters = []
    if staff := session.info.get("staff"):
        from ..accounts.files import recoverable_types
        filters.append(StorageObjectLinkRecord.owner_type.in_(recoverable_types(staff)))
    rows = session.execute(
        select(StorageObjectLinkRecord, StorageObjectRecord, StorageFileVersionRecord)
        .where(*filters)
        .join(
            StorageObjectRecord,
            StorageObjectRecord.id == StorageObjectLinkRecord.storage_object_id,
        )
        .join(
            StorageFileVersionRecord,
            StorageFileVersionRecord.id == StorageObjectLinkRecord.version_id,
        )
        .where(
            StorageObjectLinkRecord.deleted_at.is_not(None),
            StorageFileVersionRecord.status == "confirmed",
        )
        .order_by(StorageObjectLinkRecord.deleted_at.desc(), StorageObjectLinkRecord.id)
    ).all()
    candidates: list[tuple[StorageObjectLinkRecord, StorageFileVersionRecord, datetime]] = []
    for link, storage_object, version in rows:
        recovery_until = _link_recovery_until(
            link,
            storage_object=storage_object,
            recovery_days=recovery_days,
        )
        if recovery_until > timestamp:
            candidates.append((link, version, recovery_until))
        if len(candidates) >= bounded_limit:
            break
    if not candidates:
        return []
    version_ids = {version.id for _, version, _ in candidates}
    replica_names: dict[str, set[str]] = {version_id: set() for version_id in version_ids}
    for replica in session.scalars(
        select(StorageFileReplicaRecord).where(
            StorageFileReplicaRecord.version_id.in_(version_ids),
            StorageFileReplicaRecord.state == "verified",
        )
    ).all():
        replica_names[replica.version_id].add(replica.replica_name)
    return [
        DeletedFileLink(
            storage_object_id=link.storage_object_id,
            link_id=link.id,
            version_id=version.id,
            file_name=version.file_name,
            owner_type=link.owner_type,
            owner_id=link.owner_id,
            deleted_at=_as_utc(link.deleted_at),
            recovery_until=recovery_until,
            nas_available="nas" in replica_names[version.id],
            r2_available="r2" in replica_names[version.id],
        )
        for link, version, recovery_until in candidates
    ]


def schedule_deleted_version_jobs(
    session: Session,
    version_id: str,
    *,
    now: datetime | None = None,
) -> list[StorageSyncJobRecord]:
    timestamp = now or datetime.now(UTC)
    version = _version(session, version_id)
    storage_object = _object(session, version.storage_object_id)
    if storage_object.lifecycle_state != "deleted" or not storage_object.recovery_deadline_at:
        return []
    live_links = int(
        session.scalar(
            select(func.count()).select_from(StorageObjectLinkRecord).where(
                StorageObjectLinkRecord.version_id == version.id,
                StorageObjectLinkRecord.deleted_at.is_(None),
            )
        )
        or 0
    )
    if live_links:
        return []
    deadline = _parse_datetime(storage_object.recovery_deadline_at)
    if deadline is None:
        return []
    replicas = {
        replica.replica_name: replica
        for replica in session.scalars(
            select(StorageFileReplicaRecord).where(
                StorageFileReplicaRecord.version_id == version.id,
                StorageFileReplicaRecord.state == "verified",
            )
        ).all()
    }
    if "r2" not in replicas:
        return []

    cycle_key = deadline.isoformat()
    jobs: list[StorageSyncJobRecord] = []
    if "nas" in replicas:
        jobs.append(
            enqueue_unique_job(
                session,
                version_id=version.id,
                action="delete_replica",
                source_replica=None,
                destination_replica="nas",
                dedupe_key=f"delete:{version.id}:nas:{cycle_key}",
                now=timestamp,
            )
        )
    jobs.append(
        enqueue_unique_job(
            session,
            version_id=version.id,
            action="delete_r2_final",
            source_replica=None,
            destination_replica="r2",
            dedupe_key=f"delete:{version.id}:r2-final:{cycle_key}",
            now=timestamp,
            next_attempt_at=deadline,
        )
    )
    return jobs


def _cancel_unexecuted_delete_jobs(
    session: Session,
    version_id: str,
    *,
    now: datetime,
) -> None:
    jobs = session.scalars(
        select(StorageSyncJobRecord).where(
            StorageSyncJobRecord.version_id == version_id,
            StorageSyncJobRecord.action.in_(("delete_replica", "delete_r2_final")),
            StorageSyncJobRecord.state.in_(("pending", "retry", "leased")),
        )
    ).all()
    for job in jobs:
        job.state = "cancelled"
        job.lease_owner = None
        job.lease_expires_at = None
        job.updated_at = now
        job.completed_at = now


def _parse_datetime(value: str | None) -> datetime | None:
    if not value:
        return None
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _link_recovery_until(
    link: StorageObjectLinkRecord,
    *,
    storage_object: StorageObjectRecord,
    recovery_days: int,
) -> datetime:
    object_deadline = _parse_datetime(storage_object.recovery_deadline_at)
    if storage_object.lifecycle_state == "deleted" and object_deadline is not None:
        return object_deadline
    if link.deleted_at is None:
        raise FileLedgerConflict("file link is not deleted")
    return _as_utc(link.deleted_at) + timedelta(days=max(1, recovery_days))


def _version(session: Session, version_id: str) -> StorageFileVersionRecord:
    version = session.get(StorageFileVersionRecord, version_id)
    if version is None:
        raise FileLedgerNotFound("file version not found")
    return version


def _object(session: Session, object_id: str) -> StorageObjectRecord:
    storage_object = session.get(StorageObjectRecord, object_id)
    if storage_object is None:
        raise FileLedgerNotFound("storage object not found")
    return storage_object
