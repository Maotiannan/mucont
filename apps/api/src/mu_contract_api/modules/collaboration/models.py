from sqlalchemy import Boolean, ForeignKey, Integer, JSON, String, UniqueConstraint, Index
from sqlalchemy.orm import Mapped, mapped_column

from mu_contract_api.core.database import Base


class CollaborationCredentialRecord(Base):
    __tablename__ = "collaboration_credentials"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    service_id: Mapped[str] = mapped_column(String(128), index=True)
    token_sha256: Mapped[str] = mapped_column(String(64), unique=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    scopes: Mapped[list[str]] = mapped_column(JSON, default=list)
    factory_ids: Mapped[list[str]] = mapped_column(JSON, default=list)
    row_version: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    created_at: Mapped[str] = mapped_column(String(64))


class CollaborationRequestRecord(Base):
    __tablename__ = "collaboration_requests"
    __table_args__ = (
        UniqueConstraint("credential_id", "request_id", name="uq_collaboration_request_identity"),
        Index("ix_collaboration_request_resource", "credential_id", "resource_id", "id"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    credential_id: Mapped[str] = mapped_column(
        ForeignKey("collaboration_credentials.id"), index=True
    )
    request_id: Mapped[str] = mapped_column(String(128))
    resource_id: Mapped[str] = mapped_column(String(36))
    operation: Mapped[str] = mapped_column(String(64))
    payload_sha256: Mapped[str] = mapped_column(String(64))
    actor: Mapped[dict] = mapped_column(JSON)
    http_status: Mapped[int | None] = mapped_column(Integer)
    result: Mapped[dict | None] = mapped_column(JSON)
    before: Mapped[dict | None] = mapped_column(JSON)
    after: Mapped[dict | None] = mapped_column(JSON)
    created_at: Mapped[str] = mapped_column(String(64))
    completed_at: Mapped[str | None] = mapped_column(String(64))


class CollaborationPackingRequestRecord(Base):
    __tablename__ = "collaboration_packing_requests"
    __table_args__ = (
        UniqueConstraint("actor_id", "request_id", name="uq_collaboration_packing_request"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    actor_id: Mapped[str] = mapped_column(String(64))
    request_id: Mapped[str] = mapped_column(String(128))
    invoice_batch_id: Mapped[str] = mapped_column(String(36), index=True)
    payload_sha256: Mapped[str] = mapped_column(String(64))
    http_status: Mapped[int | None] = mapped_column(Integer)
    result: Mapped[dict | None] = mapped_column(JSON)
    created_at: Mapped[str] = mapped_column(String(64))


class CollaborationPackingClaimRecord(Base):
    """A physical packing list is never silently counted in a second invoice."""

    __tablename__ = "collaboration_packing_claims"

    packing_list_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    invoice_batch_id: Mapped[str] = mapped_column(String(36), index=True)
    factory_id: Mapped[str] = mapped_column(String(36))
    created_at: Mapped[str] = mapped_column(String(64))


class CollaborationCreditRequestRecord(Base):
    """Source writeback receipt survives a subsequent local invoice conflict."""

    __tablename__ = "collaboration_credit_requests"
    __table_args__ = (
        UniqueConstraint("actor_id", "request_id", name="uq_collaboration_credit_request"),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    actor_id: Mapped[str] = mapped_column(String(64))
    request_id: Mapped[str] = mapped_column(String(128))
    invoice_batch_id: Mapped[str] = mapped_column(String(36), index=True)
    payload_sha256: Mapped[str] = mapped_column(String(64))
    source_result: Mapped[dict | None] = mapped_column(JSON)
    result: Mapped[dict | None] = mapped_column(JSON)
    created_at: Mapped[str] = mapped_column(String(64))
