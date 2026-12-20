"""Source publications survive source deletion and retain retry identity across restarts."""
from datetime import datetime
from typing import Any

from sqlalchemy import BigInteger, DateTime, Index, Integer, JSON, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from mu_contract_api.core.database import Base


class InvoiceGenerationPublication(Base):
    __tablename__ = "invoice_generation_publications"
    __table_args__ = (
        UniqueConstraint("invoice_batch_id", "publication_sequence", name="uq_invoice_publication_sequence"),
        Index("ix_invoice_publication_due", "delivery_state", "next_attempt_at"),
        Index("ix_invoice_publication_latest", "invoice_batch_id", "created_at", "generation_id"),
    )

    generation_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    invoice_batch_id: Mapped[str] = mapped_column(String(128), index=True)
    document_version: Mapped[int] = mapped_column(Integer)
    publication_sequence: Mapped[int | None] = mapped_column(Integer)
    cursor_position: Mapped[int | None] = mapped_column(BigInteger, unique=True)
    input_sha256: Mapped[str] = mapped_column(String(64))
    payload: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    payload_sha256: Mapped[str | None] = mapped_column(String(64))
    evidence: Mapped[dict[str, Any]] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    delivery_state: Mapped[str] = mapped_column(String(32), default="pending")
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    lease_token: Mapped[str | None] = mapped_column(String(64))
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error_code: Mapped[str | None] = mapped_column(String(128))
    receipt: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
