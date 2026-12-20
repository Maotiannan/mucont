from typing import Any

from sqlalchemy import ForeignKey, JSON, String, Text, false
from sqlalchemy.orm import Mapped, mapped_column

from mu_contract_api.core.database import Base


class FactoryProfileRecord(Base):
    __tablename__ = "factory_profiles"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    created_by_account_id: Mapped[str | None] = mapped_column(ForeignKey("accounts.id"))
    creator_backfilled: Mapped[bool] = mapped_column(default=False, server_default=false())
    share_scope: Mapped[str] = mapped_column(String(16), default="OWNER_UP", server_default="OWNER_UP")
    short_name: Mapped[str] = mapped_column(String(255), index=True)
    full_name: Mapped[str | None] = mapped_column(Text)
    production_address: Mapped[str | None] = mapped_column(Text)
    unified_social_credit_code: Mapped[str | None] = mapped_column(String(64), index=True)
    payment_name: Mapped[str | None] = mapped_column(Text)
    bank_account: Mapped[str | None] = mapped_column(String(128), index=True)
    bank_name: Mapped[str | None] = mapped_column(Text)
    invoice_product_name: Mapped[str | None] = mapped_column(Text)
    invoice_address: Mapped[str | None] = mapped_column(Text)
    invoice_unit: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(32), default="active", index=True)
    created_at: Mapped[str] = mapped_column(String(64), index=True)
    updated_at: Mapped[str] = mapped_column(String(64), index=True)


class FactoryProfileAttachmentRecord(Base):
    __tablename__ = "factory_profile_attachments"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    factory_profile_id: Mapped[str] = mapped_column(ForeignKey("factory_profiles.id"), index=True)
    storage_object_id: Mapped[str] = mapped_column(ForeignKey("storage_objects.id"), index=True)
    file_name: Mapped[str] = mapped_column(String(255))
    storage_path: Mapped[str] = mapped_column(String(512), index=True)
    content_type: Mapped[str | None] = mapped_column(String(128))
    file_size: Mapped[int] = mapped_column(default=0)
    recognition_status: Mapped[str] = mapped_column(String(32), default="not_recognized", index=True)
    last_recognized_at: Mapped[str | None] = mapped_column(String(64), index=True)
    last_recognition_run_id: Mapped[str | None] = mapped_column(String(36), index=True)
    created_at: Mapped[str] = mapped_column(String(64), index=True)
    deleted_at: Mapped[str | None] = mapped_column(String(64), index=True)


class FactoryProfileRecognitionRunRecord(Base):
    __tablename__ = "factory_profile_recognition_runs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    factory_profile_id: Mapped[str] = mapped_column(ForeignKey("factory_profiles.id"), index=True)
    attachment_id: Mapped[str] = mapped_column(ForeignKey("factory_profile_attachments.id"), index=True)
    provider: Mapped[str] = mapped_column(String(128), index=True)
    model: Mapped[str] = mapped_column(String(128), index=True)
    prompt_snapshot: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(32), index=True)
    raw_result: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    extracted_fields: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    auto_applied_fields: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    conflict_fields: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    warnings: Mapped[list[str]] = mapped_column(JSON, default=list)
    error_message: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[str] = mapped_column(String(64), index=True)
    completed_at: Mapped[str | None] = mapped_column(String(64), index=True)


FactoryProfileSnapshot = dict[str, Any]
