from __future__ import annotations

from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import BinaryIO, Callable, Generic, Iterator, Literal, Protocol, TypeVar
from uuid import UUID, uuid4, uuid5

from sqlalchemy import select
from sqlalchemy.orm import Session

from mu_contract_api.modules.file_storage.models import (
    StorageFileInspectionRecord,
    StorageFileReplicaRecord,
    StorageFileVersionRecord,
    StorageObjectLinkRecord,
    StorageSyncJobRecord,
)
from mu_contract_api.modules.file_storage.nas_placement import (
    archive_nas_locator,
    resolve_nas_placement,
)
from mu_contract_api.modules.file_storage.repository import (
    DeletedFileLink,
    confirm_version,
    link_version,
    list_deleted_file_links,
    prepare_version,
    restore_deleted_link,
    restore_version,
    soft_delete_link,
)
from mu_contract_api.modules.file_storage.schemas import (
    ByteRange,
    FileMetadata,
    FileOwner,
    PublishRequest,
    ReplicaIntegrityError,
    ReplicaReceipt,
    ReplicaUnavailableError,
    ReplicaWriteUnknownError,
)
from mu_contract_api.modules.file_storage.workspace import MaterializedWorkspace, PreparedContent
from mu_contract_api.modules.platform.models import StorageObjectRecord

ReplicaName = Literal["r2", "nas"]
FileStorageMode = Literal["legacy_nas", "shadow", "dual"]
BusinessResultT = TypeVar("BusinessResultT")
HISTORICAL_MIGRATION_NAMESPACE = UUID("08e263d0-028b-4a43-a507-fc1d90a87113")


class ReplicaAdapter(Protocol):
    def put(
        self,
        *,
        key: str,
        source: BinaryIO,
        size: int,
        metadata: FileMetadata,
    ) -> ReplicaReceipt: ...

    def head(self, *, key: str) -> ReplicaReceipt | None: ...

    def open(
        self,
        *,
        key: str,
        byte_range: ByteRange | None = None,
    ) -> AbstractContextManager[BinaryIO]: ...

    def delete(self, *, key: str) -> None: ...

    def authorize_get(
        self,
        *,
        key: str,
        file_name: str,
        content_type: str | None,
        disposition: str,
        expires_seconds: int,
    ) -> str: ...


@dataclass(frozen=True)
class PublishResult:
    logical_path: str
    object: StorageObjectRecord
    version: StorageFileVersionRecord
    link: StorageObjectLinkRecord
    replica: StorageFileReplicaRecord
    job: StorageSyncJobRecord
    first_replica: ReplicaName


@dataclass(frozen=True)
class PendingPublication:
    request: PublishRequest
    version_id: str
    storage_object_id: str
    object_key: str
    metadata: FileMetadata


@dataclass(frozen=True)
class PublishedReplicaReceipt:
    first_replica: ReplicaName
    receipt: ReplicaReceipt


@dataclass(frozen=True)
class FinalizedGeneratedVersion(Generic[BusinessResultT]):
    publication: PublishResult
    business_result: BusinessResultT


@dataclass(frozen=True)
class HistoricalFileRegistration:
    object: StorageObjectRecord
    version: StorageFileVersionRecord
    nas_replica: StorageFileReplicaRecord
    job: StorageSyncJobRecord


def register_historical_nas_file(
    session: Session,
    *,
    logical_path: str,
    metadata: FileMetadata,
    owners: tuple[FileOwner, ...],
    manifest_sha256: str,
    now: datetime | None = None,
) -> HistoricalFileRegistration:
    if not owners:
        raise ValueError("historical file must have at least one owner")
    timestamp = now or datetime.now(UTC)
    namespace = uuid5(HISTORICAL_MIGRATION_NAMESPACE, manifest_sha256)
    existing_object = session.scalar(
        select(StorageObjectRecord).where(StorageObjectRecord.storage_path == logical_path)
    )
    active_version = (
        session.get(StorageFileVersionRecord, existing_object.active_version_id)
        if existing_object is not None and existing_object.active_version_id
        else None
    )
    if active_version is not None and (
        active_version.byte_size != metadata.byte_size
        or active_version.sha256 != metadata.sha256
    ):
        raise ReplicaIntegrityError("historical_source_conflicts_with_active_version")

    if active_version is None:
        object_id = (
            existing_object.id
            if existing_object is not None
            else str(uuid5(namespace, f"object:{logical_path}"))
        )
        version = prepare_version(
            session,
            logical_path=logical_path,
            storage_object_id=object_id,
            version_id=str(uuid5(namespace, f"version:{logical_path}:{metadata.sha256}")),
            file_name=metadata.file_name,
            byte_size=metadata.byte_size,
            sha256=metadata.sha256,
            content_md5=metadata.content_md5,
            content_type=metadata.content_type,
            operation_scope=f"historical-migration:{manifest_sha256}",
            idempotency_key=logical_path,
            actor_account_id=None,
            now=timestamp,
        )
    else:
        version = active_version

    confirmed = confirm_version(
        session,
        version.id,
        first_replica="nas",
        owner=owners[0],
        now=timestamp,
    )
    for owner in owners[1:]:
        link_version(session, version_id=version.id, owner=owner, now=timestamp)

    inspection = session.scalar(
        select(StorageFileInspectionRecord).where(
            StorageFileInspectionRecord.version_id == version.id,
            StorageFileInspectionRecord.inspection_kind == "historical_migration",
        )
    )
    details = {
        "inventory_sha256": manifest_sha256,
        "logical_path": logical_path,
    }
    if inspection is None:
        inspection = StorageFileInspectionRecord(
            id=str(uuid5(namespace, f"inspection:{version.id}")),
            version_id=version.id,
            inspection_kind="historical_migration",
            status="nas_verified",
            actual_byte_size=metadata.byte_size,
            actual_sha256=metadata.sha256,
            safe_error_code=None,
            details=details,
            inspected_at=timestamp,
        )
        session.add(inspection)
    else:
        inspection.status = "nas_verified"
        inspection.actual_byte_size = metadata.byte_size
        inspection.actual_sha256 = metadata.sha256
        inspection.safe_error_code = None
        inspection.details = details
        inspection.inspected_at = timestamp
    session.flush()
    return HistoricalFileRegistration(
        object=confirmed.object,
        version=confirmed.version,
        nas_replica=confirmed.replica,
        job=confirmed.job,
    )


def record_historical_r2_verification(
    session: Session,
    *,
    registration: HistoricalFileRegistration,
    receipt: ReplicaReceipt,
    now: datetime | None = None,
) -> None:
    timestamp = now or datetime.now(UTC)
    version = registration.version
    if receipt.byte_size != version.byte_size or receipt.sha256 != version.sha256:
        raise ReplicaIntegrityError("historical_r2_verification_failed")
    replica = session.scalar(
        select(StorageFileReplicaRecord).where(
            StorageFileReplicaRecord.version_id == version.id,
            StorageFileReplicaRecord.replica_name == "r2",
        )
    )
    if replica is None:
        replica = StorageFileReplicaRecord(
            id=str(uuid4()),
            version_id=version.id,
            replica_name="r2",
            state="verified",
            locator=version.object_key,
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
        replica.locator = version.object_key
        replica.expected_byte_size = version.byte_size
        replica.expected_sha256 = version.sha256
        replica.verified_at = timestamp
        replica.last_checked_at = timestamp
        replica.error_code = None
        replica.updated_at = timestamp
    job = registration.job
    job.state = "completed"
    job.completed_at = timestamp
    job.updated_at = timestamp
    job.lease_owner = None
    job.lease_expires_at = None
    job.last_error_code = None
    job.last_error_summary = None
    session.flush()


@dataclass(frozen=True)
class VersionServePlan:
    storage_object_id: str
    version_id: str
    file_name: str
    content_type: str
    byte_size: int
    sha256: str
    etag: str
    disposition: Literal["inline", "attachment"]
    byte_range: ByteRange | None
    redirect_url: str | None = None
    stream: AbstractContextManager[BinaryIO] | None = None

    @property
    def response_size(self) -> int:
        if self.byte_range is None:
            return self.byte_size
        return self.byte_range.end - self.byte_range.start + 1


class FileVersionAccessDenied(PermissionError):
    pass


class InvalidByteRange(ValueError):
    def __init__(self, byte_size: int) -> None:
        super().__init__("invalid byte range")
        self.byte_size = byte_size


class DurableFileService:
    def __init__(
        self,
        *,
        mode: FileStorageMode,
        nas: ReplicaAdapter,
        r2: ReplicaAdapter | None,
    ) -> None:
        if mode != "legacy_nas" and r2 is None:
            raise ValueError("R2 adapter is required outside legacy NAS mode")
        self.mode = mode
        self.adapters: dict[ReplicaName, ReplicaAdapter | None] = {
            "r2": r2,
            "nas": nas,
        }

    def prepare_stream(
        self,
        request: PublishRequest,
        source: BinaryIO,
    ) -> PreparedContent:
        return PreparedContent.from_stream(
            source,
            file_name=request.file_name,
            content_type=request.content_type,
        )

    def publish_stream(
        self,
        session: Session,
        *,
        request: PublishRequest,
        source: BinaryIO,
    ) -> PublishResult:
        with self.prepare_stream(request, source) as prepared:
            return self.publish_prepared(session, request=request, prepared=prepared)

    def publish_bytes(
        self,
        session: Session,
        *,
        request: PublishRequest,
        content: bytes,
    ) -> PublishResult:
        from io import BytesIO

        return self.publish_stream(session, request=request, source=BytesIO(content))

    def publish_prepared(
        self,
        session: Session,
        *,
        request: PublishRequest,
        prepared: PreparedContent,
    ) -> PublishResult:
        metadata = prepared.metadata
        version = prepare_version(
            session,
            logical_path=request.logical_path,
            storage_object_id=request.storage_object_id,
            file_name=request.file_name,
            byte_size=metadata.byte_size,
            sha256=metadata.sha256,
            content_md5=metadata.content_md5,
            content_type=request.content_type,
            operation_scope=request.operation_scope,
            idempotency_key=request.idempotency_key,
            actor_account_id=request.actor_account_id,
        )
        session.commit()
        if version.status == "confirmed":
            return self._existing_result(session, version=version, request=request)

        selected: tuple[ReplicaName, ReplicaReceipt] | None = None
        for replica_name in self._publication_order():
            adapter = self.adapters[replica_name]
            if adapter is None:
                continue
            physical_key = version.object_key if replica_name == "r2" else request.logical_path
            try:
                if replica_name == "nas":
                    self._archive_nas_version_if_required(
                        session,
                        new_version=version,
                        request=request,
                        adapter=adapter,
                    )
                with prepared.open() as source:
                    receipt = adapter.put(
                        key=physical_key,
                        source=source,
                        size=metadata.byte_size,
                        metadata=metadata,
                    )
            except ReplicaWriteUnknownError:
                try:
                    receipt = adapter.head(key=physical_key)
                except ReplicaUnavailableError:
                    continue
                if receipt is None or not _receipt_matches(receipt, metadata):
                    continue
            except ReplicaUnavailableError:
                continue
            if not _receipt_matches(receipt, metadata):
                raise ReplicaIntegrityError(f"{replica_name}_write_verification_failed")
            selected = (replica_name, receipt)
            break
        if selected is None:
            raise ReplicaUnavailableError("file_replicas_unavailable")

        first_replica, _receipt = selected
        confirmed = confirm_version(
            session,
            version.id,
            first_replica=first_replica,
            owner=request.owner,
        )
        session.commit()
        return PublishResult(
            logical_path=request.logical_path,
            object=confirmed.object,
            version=confirmed.version,
            link=confirmed.link,
            replica=confirmed.replica,
            job=confirmed.job,
            first_replica=first_replica,
        )

    def prepare_pending_version(
        self,
        session: Session,
        *,
        request: PublishRequest,
        prepared: PreparedContent,
    ) -> PendingPublication:
        metadata = prepared.metadata
        version = prepare_version(
            session,
            logical_path=request.logical_path,
            storage_object_id=request.storage_object_id,
            file_name=request.file_name,
            byte_size=metadata.byte_size,
            sha256=metadata.sha256,
            content_md5=metadata.content_md5,
            content_type=request.content_type,
            operation_scope=request.operation_scope,
            idempotency_key=request.idempotency_key,
            actor_account_id=request.actor_account_id,
        )
        session.flush()
        return PendingPublication(
            request=request,
            version_id=version.id,
            storage_object_id=version.storage_object_id,
            object_key=version.object_key,
            metadata=metadata,
        )

    def publish_pending(
        self,
        pending: PendingPublication,
        *,
        prepared: PreparedContent,
        prefer_local: bool = False,
        nas_only: bool = False,
    ) -> PublishedReplicaReceipt:
        if prepared.metadata != pending.metadata:
            raise ReplicaIntegrityError("prepared_content_changed")
        selected: tuple[ReplicaName, ReplicaReceipt] | None = None
        publication_order = ("nas",) if nas_only else self._publication_order()
        if prefer_local and "nas" in publication_order:
            # Server-generated bytes already exist locally. Confirm their immutable
            # NAS copy first; finalization durably schedules remote synchronization.
            publication_order = ("nas", *(name for name in publication_order if name != "nas"))
        for replica_name in publication_order:
            adapter = self.adapters[replica_name]
            if adapter is None:
                continue
            physical_key = self._pending_physical_key(pending, replica_name)
            try:
                with prepared.open() as source:
                    receipt = adapter.put(
                        key=physical_key,
                        source=source,
                        size=pending.metadata.byte_size,
                        metadata=pending.metadata,
                    )
            except ReplicaWriteUnknownError:
                try:
                    receipt = adapter.head(key=physical_key)
                except ReplicaUnavailableError:
                    continue
                if receipt is None or not _receipt_matches(receipt, pending.metadata):
                    continue
            except ReplicaUnavailableError:
                continue
            if not _receipt_matches(receipt, pending.metadata):
                raise ReplicaIntegrityError(f"{replica_name}_write_verification_failed")
            selected = (replica_name, receipt)
            break
        if selected is None:
            raise ReplicaUnavailableError("file_replicas_unavailable")
        return PublishedReplicaReceipt(first_replica=selected[0], receipt=selected[1])

    def finalize_generated_version(
        self,
        session: Session,
        *,
        pending: PendingPublication,
        receipt: PublishedReplicaReceipt,
        business_writer: Callable[[object], BusinessResultT],
    ) -> FinalizedGeneratedVersion[BusinessResultT]:
        physical_key = (
            pending.object_key
            if receipt.first_replica == "r2"
            else self._pending_physical_key(pending, "nas")
        )
        if (
            receipt.receipt.key != physical_key
            or not _receipt_matches(receipt.receipt, pending.metadata)
        ):
            raise ReplicaIntegrityError("published_receipt_mismatch")
        confirmed = confirm_version(
            session,
            pending.version_id,
            first_replica=receipt.first_replica,
            owner=pending.request.owner,
            first_replica_locator=receipt.receipt.key,
        )
        business_result = business_writer(confirmed)
        session.flush()
        publication = PublishResult(
            logical_path=pending.request.logical_path,
            object=confirmed.object,
            version=confirmed.version,
            link=confirmed.link,
            replica=confirmed.replica,
            job=confirmed.job,
            first_replica=receipt.first_replica,
        )
        return FinalizedGeneratedVersion(
            publication=publication,
            business_result=business_result,
        )

    def confirm(
        self,
        session: Session,
        *,
        version_id: str,
        first_replica: ReplicaName,
        request: PublishRequest,
    ) -> PublishResult:
        confirmed = confirm_version(
            session,
            version_id,
            first_replica=first_replica,
            owner=request.owner,
        )
        session.commit()
        return PublishResult(
            logical_path=request.logical_path,
            object=confirmed.object,
            version=confirmed.version,
            link=confirmed.link,
            replica=confirmed.replica,
            job=confirmed.job,
            first_replica=first_replica,
        )

    @contextmanager
    def open_verified(
        self,
        session: Session,
        version_id: str,
        *,
        byte_range: ByteRange | None = None,
    ) -> Iterator[BinaryIO]:
        version = session.get(StorageFileVersionRecord, version_id)
        if version is None:
            raise FileNotFoundError(version_id)
        replicas = list(
            session.scalars(
                select(StorageFileReplicaRecord).where(
                    StorageFileReplicaRecord.version_id == version_id,
                    StorageFileReplicaRecord.state == "verified",
                )
            ).all()
        )
        replicas.sort(key=lambda item: 0 if item.replica_name == "nas" else 1)
        for replica in replicas:
            replica_name = replica.replica_name
            if replica_name not in {"r2", "nas"}:
                continue
            adapter = self.adapters[replica_name]
            if adapter is None:
                continue
            try:
                with adapter.open(key=replica.locator, byte_range=byte_range) as handle:
                    yield handle
                    return
            except (FileNotFoundError, ReplicaUnavailableError, OSError):
                continue
        raise ReplicaUnavailableError("verified_file_replica_unavailable")

    def serve_version(
        self,
        session: Session,
        version_id: str,
        *,
        storage_object_id: str,
        disposition: Literal["inline", "attachment"] = "inline",
        range_header: str | None = None,
        expires_seconds: int = 600,
        download_name: str | None = None,
    ) -> VersionServePlan:
        version = session.get(StorageFileVersionRecord, version_id)
        if version is None or version.status != "confirmed":
            raise FileNotFoundError(version_id)
        if version.storage_object_id != storage_object_id:
            raise FileVersionAccessDenied("file version does not belong to the requested object")
        storage_object = session.get(StorageObjectRecord, storage_object_id)
        if storage_object is None:
            raise FileNotFoundError(storage_object_id)
        live_link = session.scalar(
            select(StorageObjectLinkRecord.id).where(
                StorageObjectLinkRecord.storage_object_id == storage_object_id,
                StorageObjectLinkRecord.version_id == version_id,
                StorageObjectLinkRecord.deleted_at.is_(None),
            )
        )
        if live_link is None:
            raise FileVersionAccessDenied("file version has no active business owner")

        byte_range = _parse_range_header(range_header, version.byte_size)
        metadata = FileMetadata(
            file_name=version.file_name,
            content_type=version.content_type,
            byte_size=version.byte_size,
            sha256=version.sha256,
            content_md5=version.content_md5,
        )
        replicas = list(
            session.scalars(
                select(StorageFileReplicaRecord).where(
                    StorageFileReplicaRecord.version_id == version_id,
                    StorageFileReplicaRecord.state == "verified",
                )
            ).all()
        )
        # Prefer the already synchronized local file. R2's version key is immutable
        # and was verified when published/synchronized; signing its fallback URL
        # is local work and must not introduce a remote HEAD on every download.
        replicas.sort(key=lambda item: 0 if item.replica_name == "nas" else 1)
        for replica in replicas:
            if replica.replica_name not in {"r2", "nas"}:
                continue
            replica_name = replica.replica_name
            adapter = self.adapters[replica_name]
            if adapter is None:
                continue
            if replica_name == "r2":
                try:
                    redirect_url = adapter.authorize_get(
                        key=replica.locator,
                        file_name=download_name or version.file_name,
                        content_type=version.content_type,
                        disposition=disposition,
                        expires_seconds=expires_seconds,
                    )
                except (AttributeError, ReplicaUnavailableError, OSError):
                    continue
                return _serve_plan(
                    version=version,
                    disposition=disposition,
                    byte_range=byte_range,
                    redirect_url=redirect_url,
                    download_name=download_name,
                )
            try:
                receipt = adapter.head(key=replica.locator)
            except (ReplicaUnavailableError, OSError):
                continue
            if receipt is None or not _receipt_matches(receipt, metadata):
                continue
            return _serve_plan(
                version=version,
                disposition=disposition,
                byte_range=byte_range,
                stream=adapter.open(key=replica.locator, byte_range=byte_range),
                download_name=download_name,
            )
        raise ReplicaUnavailableError("verified_file_replica_unavailable")

    @contextmanager
    def materialize_version(
        self,
        session: Session,
        version_id: str,
        *,
        root: Path | str | None = None,
    ) -> Iterator[Path]:
        with MaterializedWorkspace(root=root) as workspace:
            yield self.materialize_into_workspace(session, version_id, workspace)

    def materialize_into_workspace(
        self,
        session: Session,
        version_id: str,
        workspace: MaterializedWorkspace,
        *,
        logical_path: str | None = None,
    ) -> Path:
        version = session.get(StorageFileVersionRecord, version_id)
        if version is None:
            raise FileNotFoundError(version_id)
        metadata = FileMetadata(
            file_name=version.file_name,
            content_type=version.content_type,
            byte_size=version.byte_size,
            sha256=version.sha256,
            content_md5=version.content_md5,
        )
        return workspace.materialize(
            version_id=version.id,
            file_name=version.file_name,
            metadata=metadata,
            source_factory=lambda: self.open_verified(session, version.id),
            logical_path=logical_path,
        )

    def replace(
        self,
        session: Session,
        *,
        request: PublishRequest,
        source: BinaryIO,
    ) -> PublishResult:
        return self.publish_stream(session, request=request, source=source)

    def soft_delete(
        self,
        session: Session,
        link_id: str,
        *,
        recovery_days: int = 30,
        now: datetime | None = None,
    ) -> StorageObjectLinkRecord:
        link = soft_delete_link(
            session,
            link_id,
            recovery_days=recovery_days,
            now=now,
        )
        session.commit()
        return link

    def deleted_files(
        self,
        session: Session,
        *,
        recovery_days: int,
        now: datetime | None = None,
        limit: int = 100,
    ) -> list[DeletedFileLink]:
        return list_deleted_file_links(
            session,
            recovery_days=recovery_days,
            now=now,
            limit=limit,
        )

    def restore_deleted(
        self,
        session: Session,
        *,
        storage_object_id: str,
        link_id: str,
        version_id: str,
        recovery_days: int,
        now: datetime | None = None,
    ) -> StorageObjectLinkRecord:
        restored = restore_deleted_link(
            session,
            storage_object_id=storage_object_id,
            link_id=link_id,
            version_id=version_id,
            recovery_days=recovery_days,
            now=now,
        )
        session.commit()
        return restored.link

    def restore(
        self,
        session: Session,
        version_id: str,
        *,
        request: PublishRequest,
    ) -> StorageObjectLinkRecord:
        restored = restore_version(session, version_id, owner=request.owner)
        session.commit()
        return restored.link

    def preserve_displaced_nas_versions(
        self,
        session: Session,
        *,
        current_version_id: str,
        adapter: ReplicaAdapter,
    ) -> None:
        current_version = session.get(StorageFileVersionRecord, current_version_id)
        if current_version is None:
            raise ReplicaIntegrityError("active_file_version_missing")
        storage_object = session.get(StorageObjectRecord, current_version.storage_object_id)
        if storage_object is None:
            raise ReplicaIntegrityError("active_file_object_missing")
        current_placement = resolve_nas_placement(session, current_version.id)
        if current_placement.kind != "current":
            raise ReplicaIntegrityError("nas_current_placement_changed")

        displaced = session.execute(
            select(StorageFileReplicaRecord, StorageFileVersionRecord)
            .join(
                StorageFileVersionRecord,
                StorageFileVersionRecord.id == StorageFileReplicaRecord.version_id,
            )
            .where(
                StorageFileVersionRecord.storage_object_id == storage_object.id,
                StorageFileVersionRecord.id != current_version.id,
                StorageFileReplicaRecord.replica_name == "nas",
                StorageFileReplicaRecord.state == "verified",
                StorageFileReplicaRecord.locator == storage_object.storage_path,
            )
        ).all()
        for replica, version in displaced:
            placement = resolve_nas_placement(session, version.id)
            if placement.kind != "archive" or placement.locator is None:
                continue
            self._archive_verified_nas_replica(
                adapter=adapter,
                replica=replica,
                version=version,
                archive_key=placement.locator,
            )

    def _publication_order(self) -> tuple[ReplicaName, ...]:
        if self.mode == "dual":
            return ("r2", "nas")
        if self.mode == "shadow":
            return ("nas", "r2")
        return ("nas",)

    def _pending_physical_key(
        self,
        pending: PendingPublication,
        replica_name: ReplicaName,
    ) -> str:
        if replica_name == "r2":
            return pending.object_key
        if self.mode == "legacy_nas":
            return pending.request.logical_path
        return archive_nas_locator(
            pending.storage_object_id,
            pending.version_id,
            pending.metadata.file_name,
        )

    def _existing_result(
        self,
        session: Session,
        *,
        version: StorageFileVersionRecord,
        request: PublishRequest,
    ) -> PublishResult:
        storage_object = session.get(StorageObjectRecord, version.storage_object_id)
        link = session.scalar(
            select(StorageObjectLinkRecord).where(
                StorageObjectLinkRecord.version_id == version.id,
                StorageObjectLinkRecord.owner_type == request.owner.object_type,
                StorageObjectLinkRecord.owner_id == request.owner.object_id,
                StorageObjectLinkRecord.role == request.owner.role,
                StorageObjectLinkRecord.deleted_at.is_(None),
            )
        )
        replica = session.scalar(
            select(StorageFileReplicaRecord).where(
                StorageFileReplicaRecord.version_id == version.id,
                StorageFileReplicaRecord.state == "verified",
            )
        )
        job = session.scalar(
            select(StorageSyncJobRecord).where(StorageSyncJobRecord.version_id == version.id)
        )
        if storage_object is None or link is None or replica is None or job is None:
            raise ReplicaIntegrityError("confirmed_file_ledger_incomplete")
        return PublishResult(
            logical_path=request.logical_path,
            object=storage_object,
            version=version,
            link=link,
            replica=replica,
            job=job,
            first_replica=replica.replica_name,
        )

    def _archive_nas_version_if_required(
        self,
        session: Session,
        *,
        new_version: StorageFileVersionRecord,
        request: PublishRequest,
        adapter: ReplicaAdapter,
    ) -> None:
        storage_object = session.get(StorageObjectRecord, new_version.storage_object_id)
        if (
            storage_object is None
            or storage_object.active_version_id is None
            or storage_object.active_version_id == new_version.id
        ):
            return
        old_version = session.get(StorageFileVersionRecord, storage_object.active_version_id)
        if old_version is None:
            raise ReplicaIntegrityError("active_file_version_missing")
        live_links = list(
            session.scalars(
                select(StorageObjectLinkRecord).where(
                    StorageObjectLinkRecord.version_id == old_version.id,
                    StorageObjectLinkRecord.deleted_at.is_(None),
                )
            ).all()
        )
        retained_links = [
            link
            for link in live_links
            if not (
                link.link_kind == "current"
                and link.owner_type == request.owner.object_type
                and link.owner_id == request.owner.object_id
                and link.role == request.owner.role
                and link.link_key == request.owner.link_key
            )
        ]
        if not retained_links:
            return
        old_replica = session.scalar(
            select(StorageFileReplicaRecord).where(
                StorageFileReplicaRecord.version_id == old_version.id,
                StorageFileReplicaRecord.replica_name == "nas",
                StorageFileReplicaRecord.state == "verified",
            )
        )
        if old_replica is None or old_replica.locator.startswith(".versions/"):
            return
        archive_key = archive_nas_locator(
            storage_object.id,
            old_version.id,
            old_version.file_name,
        )
        self._archive_verified_nas_replica(
            adapter=adapter,
            replica=old_replica,
            version=old_version,
            archive_key=archive_key,
        )
        session.commit()

    @staticmethod
    def _archive_verified_nas_replica(
        *,
        adapter: ReplicaAdapter,
        replica: StorageFileReplicaRecord,
        version: StorageFileVersionRecord,
        archive_key: str,
    ) -> None:
        metadata = FileMetadata(
            file_name=version.file_name,
            content_type=version.content_type,
            byte_size=version.byte_size,
            sha256=version.sha256,
            content_md5=version.content_md5,
        )
        existing = adapter.head(key=archive_key)
        if existing is None or not _receipt_matches(existing, metadata):
            source_receipt = adapter.head(key=replica.locator)
            if source_receipt is None or not _receipt_matches(source_receipt, metadata):
                raise ReplicaIntegrityError("nas_archive_source_mismatch")
            try:
                with adapter.open(key=replica.locator) as source:
                    receipt = adapter.put(
                        key=archive_key,
                        source=source,
                        size=version.byte_size,
                        metadata=metadata,
                    )
            except (FileNotFoundError, OSError) as exc:
                raise ReplicaUnavailableError("nas_archive_source_unavailable") from exc
            if not _receipt_matches(receipt, metadata):
                raise ReplicaIntegrityError("nas_archive_verification_failed")
        replica.locator = archive_key


def _receipt_matches(receipt: ReplicaReceipt, metadata: FileMetadata) -> bool:
    return receipt.byte_size == metadata.byte_size and receipt.sha256 == metadata.sha256


def _serve_plan(
    *,
    version: StorageFileVersionRecord,
    disposition: Literal["inline", "attachment"],
    byte_range: ByteRange | None,
    redirect_url: str | None = None,
    stream: AbstractContextManager[BinaryIO] | None = None,
    download_name: str | None = None,
) -> VersionServePlan:
    return VersionServePlan(
        storage_object_id=version.storage_object_id,
        version_id=version.id,
        file_name=download_name or version.file_name,
        content_type=version.content_type or "application/octet-stream",
        byte_size=version.byte_size,
        sha256=version.sha256,
        etag=f'"{version.sha256}"',
        disposition=disposition,
        byte_range=byte_range,
        redirect_url=redirect_url,
        stream=stream,
    )


def _parse_range_header(value: str | None, byte_size: int) -> ByteRange | None:
    if value is None or not value.strip():
        return None
    normalized = value.strip()
    if not normalized.startswith("bytes=") or "," in normalized or byte_size <= 0:
        raise InvalidByteRange(byte_size)
    start_text, separator, end_text = normalized[6:].partition("-")
    if not separator:
        raise InvalidByteRange(byte_size)
    try:
        if not start_text:
            suffix_size = int(end_text)
            if suffix_size <= 0:
                raise ValueError
            start = max(0, byte_size - suffix_size)
            end = byte_size - 1
        else:
            start = int(start_text)
            end = byte_size - 1 if not end_text else min(int(end_text), byte_size - 1)
            if start >= byte_size:
                raise ValueError
        return ByteRange(start=start, end=end)
    except (TypeError, ValueError) as exc:
        raise InvalidByteRange(byte_size) from exc
