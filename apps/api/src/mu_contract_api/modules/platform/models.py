from typing import Any

from decimal import Decimal

from sqlalchemy import BigInteger, Boolean, ForeignKey, Index, Integer, JSON, Numeric, String, Text, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column

from mu_contract_api.core.database import Base


class PlatformSettingDefinitionRecord(Base):
    __tablename__ = "platform_setting_definitions"

    key: Mapped[str] = mapped_column(String(128), primary_key=True)
    value_type: Mapped[str] = mapped_column(String(32), index=True)
    default_value: Mapped[dict[str, Any] | list[Any] | str | int | float | bool | None] = mapped_column(JSON)
    group: Mapped[str] = mapped_column(String(64), index=True)
    description: Mapped[str | None] = mapped_column(Text)
    is_secret: Mapped[bool] = mapped_column(Boolean, default=False, index=True)


class PlatformSettingValueRecord(Base):
    __tablename__ = "platform_setting_values"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    key: Mapped[str] = mapped_column(ForeignKey("platform_setting_definitions.key"), index=True)
    scope_type: Mapped[str] = mapped_column(String(32), default="global", index=True)
    scope_id: Mapped[str | None] = mapped_column(String(64), index=True)
    value: Mapped[dict[str, Any] | list[Any] | str | int | float | bool | None] = mapped_column(JSON)
    updated_by_account_id: Mapped[str | None] = mapped_column(ForeignKey("accounts.id"), index=True)
    updated_at: Mapped[str] = mapped_column(String(64), index=True)


class AuditLogRecord(Base):
    __tablename__ = "audit_logs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    actor_account_id: Mapped[str | None] = mapped_column(ForeignKey("accounts.id"), index=True)
    action: Mapped[str] = mapped_column(String(128), index=True)
    object_type: Mapped[str] = mapped_column(String(64), index=True)
    object_id: Mapped[str] = mapped_column(String(64), index=True)
    before: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    after: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    event_metadata: Mapped[dict[str, Any]] = mapped_column("metadata", JSON)
    correlation_id: Mapped[str] = mapped_column(String(128), index=True)
    created_at: Mapped[str] = mapped_column(String(64), index=True)


class ManualReviewEvidenceRecord(Base):
    __tablename__ = "manual_review_evidence"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    gate_id: Mapped[str] = mapped_column(String(128), index=True)
    status: Mapped[str] = mapped_column(String(32), index=True)
    object_type: Mapped[str] = mapped_column(String(64), index=True)
    object_id: Mapped[str] = mapped_column(String(128), index=True)
    template_profile_id: Mapped[str | None] = mapped_column(String(128), index=True)
    template_source: Mapped[str | None] = mapped_column(String(256))
    preview_reference: Mapped[dict[str, Any]] = mapped_column(JSON)
    review_context: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    adjustment_notes: Mapped[str | None] = mapped_column(Text)
    confirmed_by_account_id: Mapped[str | None] = mapped_column(ForeignKey("accounts.id"), index=True)
    confirmed_at: Mapped[str] = mapped_column(String(64), index=True)
    created_at: Mapped[str] = mapped_column(String(64), index=True)
    updated_at: Mapped[str] = mapped_column(String(64), index=True)


class StorageObjectRecord(Base):
    __tablename__ = "storage_objects"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    storage_path: Mapped[str] = mapped_column(String(512), unique=True, index=True)
    file_name: Mapped[str] = mapped_column(String(255))
    file_size: Mapped[int] = mapped_column(BigInteger)
    file_hash: Mapped[str] = mapped_column(String(128), index=True)
    content_type: Mapped[str | None] = mapped_column(String(128))
    linked_object_type: Mapped[str | None] = mapped_column(String(64), index=True)
    linked_object_id: Mapped[str | None] = mapped_column(String(64), index=True)
    created_by_account_id: Mapped[str | None] = mapped_column(ForeignKey("accounts.id"), index=True)
    created_at: Mapped[str] = mapped_column(String(64), index=True)
    deleted_at: Mapped[str | None] = mapped_column(String(64), index=True)
    active_version_id: Mapped[str | None] = mapped_column(String(36), index=True)
    lifecycle_state: Mapped[str] = mapped_column(String(32), default="legacy", index=True)
    recovery_deadline_at: Mapped[str | None] = mapped_column(String(64), index=True)
    updated_at: Mapped[str | None] = mapped_column(String(64), index=True)


class DocumentJobRecord(Base):
    __tablename__ = "document_jobs"
    __table_args__ = (
        Index(
            "ux_document_jobs_active_idempotency_key",
            "idempotency_key",
            unique=True,
            sqlite_where=text("status IN ('queued', 'running')"),
            postgresql_where=text("status IN ('queued', 'running')"),
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    job_type: Mapped[str] = mapped_column(String(64), index=True)
    object_type: Mapped[str] = mapped_column(String(64), index=True)
    object_id: Mapped[str] = mapped_column(String(64), index=True)
    status: Mapped[str] = mapped_column(String(32), index=True)
    idempotency_key: Mapped[str | None] = mapped_column(String(255), index=True)
    payload_snapshot: Mapped[dict[str, Any]] = mapped_column(JSON)
    requested_by_account_id: Mapped[str | None] = mapped_column(ForeignKey("accounts.id"), index=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, default=3)
    result_file_path: Mapped[str | None] = mapped_column(String(512))
    result_storage_object_id: Mapped[str | None] = mapped_column(
        ForeignKey("storage_objects.id", ondelete="SET NULL"), index=True
    )
    result_version_id: Mapped[str | None] = mapped_column(
        ForeignKey("storage_file_versions.id", ondelete="SET NULL"), index=True
    )
    error_message: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[str] = mapped_column(String(64), index=True)
    updated_at: Mapped[str] = mapped_column(String(64), index=True)


class ExchangeRateRecord(Base):
    __tablename__ = "exchange_rate_records"
    __table_args__ = (
        UniqueConstraint("pair", "beijing_date", name="uq_exchange_rate_records_pair_date"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    pair: Mapped[str] = mapped_column(String(16), index=True)
    beijing_date: Mapped[str] = mapped_column(String(10), index=True)
    rate: Mapped[Decimal] = mapped_column(Numeric(18, 6))
    source: Mapped[str] = mapped_column(String(128))
    manual: Mapped[bool] = mapped_column(Boolean, default=False)
    fetched_at: Mapped[str] = mapped_column(String(64))
    updated_by_account_id: Mapped[str | None] = mapped_column(ForeignKey("accounts.id"), index=True)


class ExternalApiCredentialRecord(Base):
    __tablename__ = "external_api_credentials"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    name: Mapped[str] = mapped_column(String(255), index=True)
    token_hash: Mapped[str] = mapped_column(String(128), unique=True, index=True)
    token_prefix: Mapped[str] = mapped_column(String(32), index=True)
    scopes: Mapped[list[str]] = mapped_column(JSON, default=list)
    status: Mapped[str] = mapped_column(String(32), default="active", index=True)
    last_used_at: Mapped[str | None] = mapped_column(String(64), index=True)
    created_at: Mapped[str] = mapped_column(String(64), index=True)
    disabled_at: Mapped[str | None] = mapped_column(String(64), index=True)


class NotificationTemplateRecord(Base):
    __tablename__ = "notification_templates"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    key: Mapped[str] = mapped_column(String(128), index=True)
    channel: Mapped[str] = mapped_column(String(32), index=True)
    language: Mapped[str] = mapped_column(String(32), index=True)
    subject_template: Mapped[str | None] = mapped_column(Text)
    body_template: Mapped[str] = mapped_column(Text)
    required_variables: Mapped[list[str]] = mapped_column(JSON)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, index=True)


class NotificationEventRecord(Base):
    __tablename__ = "notification_events"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    template_key: Mapped[str] = mapped_column(String(128), index=True)
    channel: Mapped[str] = mapped_column(String(32), index=True)
    language: Mapped[str] = mapped_column(String(32), index=True)
    subject: Mapped[str | None] = mapped_column(Text)
    body: Mapped[str] = mapped_column(Text)
    recipient_account_id: Mapped[str | None] = mapped_column(ForeignKey("accounts.id"), index=True)
    object_type: Mapped[str | None] = mapped_column(String(64), index=True)
    object_id: Mapped[str | None] = mapped_column(String(64), index=True)
    status: Mapped[str] = mapped_column(String(32), index=True)
    skip_reason: Mapped[str | None] = mapped_column(Text)
    payload_snapshot: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    error_message: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[str] = mapped_column(String(64), index=True)
    sent_at: Mapped[str | None] = mapped_column(String(64), index=True)
