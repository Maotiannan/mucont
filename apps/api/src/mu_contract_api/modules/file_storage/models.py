from __future__ import annotations

from datetime import datetime

from sqlalchemy import BigInteger, Boolean, DateTime, ForeignKey, Integer, JSON, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from mu_contract_api.core.database import Base


class StorageFileVersionRecord(Base):
    __tablename__ = "storage_file_versions"
    __table_args__ = (
        UniqueConstraint(
            "storage_object_id",
            "version_no",
            name="uq_storage_file_versions_object_version",
        ),
        UniqueConstraint(
            "operation_scope",
            "idempotency_key",
            name="uq_storage_file_versions_operation_idempotency",
        ),
        UniqueConstraint("object_key", name="uq_storage_file_versions_object_key"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    storage_object_id: Mapped[str] = mapped_column(
        ForeignKey("storage_objects.id", ondelete="CASCADE"),
        index=True,
    )
    version_no: Mapped[int] = mapped_column(Integer)
    object_key: Mapped[str] = mapped_column(String(768), index=True)
    file_name: Mapped[str] = mapped_column(String(255))
    byte_size: Mapped[int] = mapped_column(BigInteger)
    sha256: Mapped[str] = mapped_column(String(64), index=True)
    content_md5: Mapped[str | None] = mapped_column(String(32))
    content_type: Mapped[str | None] = mapped_column(String(128))
    status: Mapped[str] = mapped_column(String(32), index=True)
    operation_scope: Mapped[str] = mapped_column(String(191), index=True)
    idempotency_key: Mapped[str] = mapped_column(String(191))
    created_by_account_id: Mapped[str | None] = mapped_column(
        ForeignKey("accounts.id"),
        index=True,
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)


class StorageObjectLinkRecord(Base):
    __tablename__ = "storage_object_links"
    __table_args__ = (
        UniqueConstraint(
            "owner_type",
            "owner_id",
            "role",
            "link_key",
            "link_kind",
            "version_id",
            name="uq_storage_object_links_identity_version",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    storage_object_id: Mapped[str] = mapped_column(
        ForeignKey("storage_objects.id", ondelete="CASCADE"),
        index=True,
    )
    version_id: Mapped[str] = mapped_column(
        ForeignKey("storage_file_versions.id", ondelete="RESTRICT"),
        index=True,
    )
    owner_type: Mapped[str] = mapped_column(String(64), index=True)
    owner_id: Mapped[str] = mapped_column(String(128), index=True)
    role: Mapped[str] = mapped_column(String(64), index=True)
    link_key: Mapped[str] = mapped_column(String(128), default="current")
    link_kind: Mapped[str] = mapped_column(String(32), default="current", index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)


class StorageFileReplicaRecord(Base):
    __tablename__ = "storage_file_replicas"
    __table_args__ = (
        UniqueConstraint(
            "version_id",
            "replica_name",
            name="uq_storage_file_replicas_version_name",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    version_id: Mapped[str] = mapped_column(
        ForeignKey("storage_file_versions.id", ondelete="CASCADE"),
        index=True,
    )
    replica_name: Mapped[str] = mapped_column(String(16), index=True)
    state: Mapped[str] = mapped_column(String(32), index=True)
    locator: Mapped[str] = mapped_column(String(1024))
    expected_byte_size: Mapped[int] = mapped_column(BigInteger)
    expected_sha256: Mapped[str] = mapped_column(String(64))
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error_code: Mapped[str | None] = mapped_column(String(64), index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)


class StorageFileInspectionRecord(Base):
    __tablename__ = "storage_file_inspections"
    __table_args__ = (
        UniqueConstraint(
            "version_id",
            "inspection_kind",
            name="uq_storage_file_inspections_version_kind",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    version_id: Mapped[str] = mapped_column(
        ForeignKey("storage_file_versions.id", ondelete="CASCADE"),
        index=True,
    )
    inspection_kind: Mapped[str] = mapped_column(String(64), index=True)
    status: Mapped[str] = mapped_column(String(32), index=True)
    actual_byte_size: Mapped[int | None] = mapped_column(BigInteger)
    actual_sha256: Mapped[str | None] = mapped_column(String(64))
    safe_error_code: Mapped[str | None] = mapped_column(String(64))
    details: Mapped[dict[str, object]] = mapped_column(JSON, default=dict)
    inspected_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)


class StorageUploadSessionRecord(Base):
    __tablename__ = "storage_upload_sessions"
    __table_args__ = (
        UniqueConstraint("version_id", name="uq_storage_upload_sessions_version_id"),
        UniqueConstraint(
            "actor_account_id",
            "client_upload_id",
            name="uq_storage_upload_sessions_actor_client",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    version_id: Mapped[str] = mapped_column(
        ForeignKey("storage_file_versions.id", ondelete="CASCADE"),
        index=True,
    )
    actor_account_id: Mapped[str | None] = mapped_column(ForeignKey("accounts.id"), index=True)
    upload_kind: Mapped[str] = mapped_column(String(32), index=True)
    owner_type: Mapped[str] = mapped_column(String(64), index=True)
    owner_id: Mapped[str] = mapped_column(String(128), index=True)
    owner_role: Mapped[str] = mapped_column(String(64))
    owner_link_key: Mapped[str] = mapped_column(String(128), default="current")
    owner_link_kind: Mapped[str] = mapped_column(String(32), default="current")
    client_upload_id: Mapped[str] = mapped_column(String(191), index=True)
    max_bytes: Mapped[int] = mapped_column(BigInteger)
    target_replica: Mapped[str] = mapped_column(String(16), index=True)
    transfer_kind: Mapped[str] = mapped_column(String(32), index=True)
    provider_upload_id: Mapped[str | None] = mapped_column(String(512))
    state: Mapped[str] = mapped_column(String(32), index=True)
    expected_byte_size: Mapped[int] = mapped_column(BigInteger)
    expected_sha256: Mapped[str] = mapped_column(String(64))
    content_md5: Mapped[str | None] = mapped_column(String(32))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)


class StorageUploadPartRecord(Base):
    __tablename__ = "storage_upload_parts"
    __table_args__ = (
        UniqueConstraint(
            "upload_session_id",
            "part_number",
            name="uq_storage_upload_parts_session_number",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    upload_session_id: Mapped[str] = mapped_column(
        ForeignKey("storage_upload_sessions.id", ondelete="CASCADE"),
        index=True,
    )
    part_number: Mapped[int] = mapped_column(Integer)
    byte_size: Mapped[int] = mapped_column(BigInteger)
    checksum: Mapped[str] = mapped_column(String(128))
    etag: Mapped[str | None] = mapped_column(String(256))
    state: Mapped[str] = mapped_column(String(32), index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)


class StorageSyncJobRecord(Base):
    __tablename__ = "storage_sync_jobs"
    __table_args__ = (
        UniqueConstraint("dedupe_key", name="uq_storage_sync_jobs_dedupe_key"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    version_id: Mapped[str] = mapped_column(
        ForeignKey("storage_file_versions.id", ondelete="CASCADE"),
        index=True,
    )
    action: Mapped[str] = mapped_column(String(32), index=True)
    source_replica: Mapped[str | None] = mapped_column(String(16))
    destination_replica: Mapped[str | None] = mapped_column(String(16))
    state: Mapped[str] = mapped_column(String(32), index=True)
    dedupe_key: Mapped[str] = mapped_column(String(255), index=True)
    attempt_count: Mapped[int] = mapped_column(Integer, default=0)
    next_attempt_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    lease_owner: Mapped[str | None] = mapped_column(String(128), index=True)
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    last_error_code: Mapped[str | None] = mapped_column(String(64), index=True)
    last_error_summary: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)


class StorageReplicaRuntimeRecord(Base):
    __tablename__ = "storage_replica_runtime"

    replica_name: Mapped[str] = mapped_column(String(16), primary_key=True)
    state: Mapped[str] = mapped_column(String(32), index=True)
    reason_code: Mapped[str] = mapped_column(String(64))
    checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)


class StorageWorkerHeartbeatRecord(Base):
    __tablename__ = "storage_worker_heartbeats"

    worker_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    active_job_count: Mapped[int] = mapped_column(Integer, default=0)
    maintenance_paused: Mapped[bool] = mapped_column(Boolean, default=False)
    nas_state: Mapped[str] = mapped_column(String(32))
    r2_state: Mapped[str] = mapped_column(String(32))
    oldest_pending_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    safe_error_code: Mapped[str | None] = mapped_column(String(64))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    heartbeat_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
