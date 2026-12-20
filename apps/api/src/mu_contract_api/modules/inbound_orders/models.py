from __future__ import annotations

from typing import Any

from sqlalchemy import ForeignKey, Index, Integer, JSON, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from mu_contract_api.core.database import Base


class InboundOrderGenerationBatchRecord(Base):
    __tablename__ = "inbound_order_generation_batches"
    __table_args__ = (
        Index("ix_inbound_order_batch_trigger", "trigger_kind", "trigger_id"),
        Index("ix_inbound_order_batch_trigger_fingerprint", "trigger_kind", "trigger_id", "input_fingerprint"),
        Index("ix_inbound_order_batch_status_created", "status", "created_at"),
        Index("ix_inbound_order_batch_source_created", "source_kind", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    trigger_kind: Mapped[str] = mapped_column(String(32), index=True)
    trigger_id: Mapped[str] = mapped_column(String(128), index=True)
    source_kind: Mapped[str] = mapped_column(String(32), index=True)
    expected_fingerprint: Mapped[str | None] = mapped_column(String(64))
    request_id: Mapped[str | None] = mapped_column(String(128), index=True)
    input_fingerprint: Mapped[str | None] = mapped_column(String(64), index=True)
    settings_snapshot: Mapped[dict[str, Any]] = mapped_column(JSON)
    template_version: Mapped[str | None] = mapped_column(String(64), index=True)
    generation_kind: Mapped[str] = mapped_column(String(32), index=True)
    actor_account_id: Mapped[str | None] = mapped_column(String(36), index=True)
    status: Mapped[str] = mapped_column(String(32), index=True)
    source_row_count: Mapped[int] = mapped_column(Integer)
    planned_document_count: Mapped[int] = mapped_column(Integer)
    document_count: Mapped[int] = mapped_column(Integer)
    result_summary: Mapped[str | None] = mapped_column(Text)
    failure_stage: Mapped[str | None] = mapped_column(String(64))
    issues_snapshot: Mapped[list[dict[str, Any]]] = mapped_column(JSON)
    plan_snapshot: Mapped[dict[str, Any]] = mapped_column(JSON)
    created_at: Mapped[str] = mapped_column(String(64), index=True)
    completed_at: Mapped[str | None] = mapped_column(String(64), index=True)
    archive_storage_object_id: Mapped[str | None] = mapped_column(
        ForeignKey("storage_objects.id", ondelete="SET NULL"), index=True
    )
    archive_version_id: Mapped[str | None] = mapped_column(
        ForeignKey("storage_file_versions.id", ondelete="SET NULL"), index=True
    )

    documents: Mapped[list[InboundOrderDocumentResultRecord]] = relationship(
        back_populates="batch",
        cascade="all, delete-orphan",
        order_by="InboundOrderDocumentResultRecord.created_at",
    )

    @property
    def document_ids(self) -> list[str]:
        return [document.id for document in self.documents]


class InboundOrderDocumentResultRecord(Base):
    __tablename__ = "inbound_order_document_results"
    __table_args__ = (
        Index("ix_inbound_order_document_order_created", "order_no", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    batch_id: Mapped[str] = mapped_column(
        ForeignKey("inbound_order_generation_batches.id", ondelete="CASCADE"),
        index=True,
    )
    supersedes_id: Mapped[str | None] = mapped_column(
        ForeignKey("inbound_order_document_results.id"),
        index=True,
    )
    document_fingerprint: Mapped[str] = mapped_column(String(64), index=True)
    source_row_ids: Mapped[list[str]] = mapped_column(JSON)
    source_snapshot: Mapped[dict[str, Any]] = mapped_column(JSON)
    order_no: Mapped[str] = mapped_column(String(64), index=True)
    inbound_number: Mapped[str] = mapped_column(String(128), index=True)
    factory: Mapped[str] = mapped_column(String(255), index=True)
    category: Mapped[str] = mapped_column(String(255), index=True)
    mark: Mapped[str | None] = mapped_column(Text)
    cartons: Mapped[str] = mapped_column(String(64))
    file_name: Mapped[str] = mapped_column(String(255))
    storage_object_id: Mapped[str | None] = mapped_column(
        ForeignKey("storage_objects.id", ondelete="SET NULL"), index=True
    )
    version_id: Mapped[str | None] = mapped_column(
        ForeignKey("storage_file_versions.id", ondelete="SET NULL"), index=True
    )
    pdf_sha256: Mapped[str] = mapped_column(String(64), index=True)
    page_count: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[str] = mapped_column(String(64), index=True)

    batch: Mapped[InboundOrderGenerationBatchRecord] = relationship(back_populates="documents")
