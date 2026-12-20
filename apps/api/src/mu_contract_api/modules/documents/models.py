from typing import Any

from sqlalchemy import Boolean, ForeignKey, Integer, JSON, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from mu_contract_api.core.database import Base


class GeneratedFileRecord(Base):
    __tablename__ = "generated_files"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    output_kind: Mapped[str] = mapped_column(String(64), index=True)
    object_type: Mapped[str] = mapped_column(String(64), index=True)
    object_id: Mapped[str] = mapped_column(String(64), index=True)
    version_number: Mapped[int] = mapped_column(Integer, default=1)
    file_name: Mapped[str] = mapped_column(String(255))
    storage_path: Mapped[str] = mapped_column(String(512), unique=True, index=True)
    storage_object_id: Mapped[str | None] = mapped_column(
        ForeignKey("storage_objects.id", ondelete="SET NULL"), index=True
    )
    version_id: Mapped[str | None] = mapped_column(
        ForeignKey("storage_file_versions.id", ondelete="SET NULL"), index=True
    )
    mime_type: Mapped[str] = mapped_column(String(128), index=True)
    file_size: Mapped[int] = mapped_column(Integer)
    file_hash: Mapped[str] = mapped_column(String(128), index=True)
    document_job_id: Mapped[str | None] = mapped_column(ForeignKey("document_jobs.id"), index=True)
    snapshot: Mapped[dict[str, Any]] = mapped_column(JSON)
    created_by_account_id: Mapped[str | None] = mapped_column(ForeignKey("accounts.id"), index=True)
    created_at: Mapped[str] = mapped_column(String(64), index=True)


class AttachmentTemplateCategoryRecord(Base):
    __tablename__ = "attachment_template_categories"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    category: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    display_name: Mapped[str] = mapped_column(String(128))
    description: Mapped[str | None] = mapped_column(Text)
    required_fields: Mapped[list[str]] = mapped_column(JSON)
    active: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
