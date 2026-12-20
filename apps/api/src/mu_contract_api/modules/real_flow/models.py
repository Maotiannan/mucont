from datetime import datetime
from typing import Any

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, JSON, String, Text, and_, func
from sqlalchemy.orm import Mapped, mapped_column

from mu_contract_api.core.database import Base


class BusinessWorkflowRun(Base):
    __tablename__ = "business_workflow_runs"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    workflow_kind: Mapped[str] = mapped_column(String(64), index=True)
    business_key: Mapped[str] = mapped_column(String(255), index=True)
    status: Mapped[str] = mapped_column(String(32), index=True)
    snapshot: Mapped[dict[str, Any]] = mapped_column(JSON)
    generated_files: Mapped[list[dict[str, Any]]] = mapped_column(JSON)
    created_by_account_id: Mapped[str | None] = mapped_column(String(64), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, index=True)


class BusinessPiRecord(Base):
    __tablename__ = "business_pi_records"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    order_no: Mapped[str] = mapped_column(String(128), index=True)
    customer_name: Mapped[str | None] = mapped_column(String(255), index=True)
    status: Mapped[str] = mapped_column(String(64), index=True)
    total_amount: Mapped[str] = mapped_column(String(64))
    purchase_contract_no: Mapped[str | None] = mapped_column(String(255), nullable=True)
    remark: Mapped[str | None] = mapped_column(Text, nullable=True)
    price_changed_since_generation: Mapped[bool] = mapped_column(
        Boolean, default=False, nullable=False
    )
    pi_payload: Mapped[dict[str, Any]] = mapped_column(JSON)
    snapshot: Mapped[dict[str, Any]] = mapped_column(JSON)
    generated_files: Mapped[list[dict[str, Any]]] = mapped_column(JSON)
    current_pdf_storage_object_id: Mapped[str | None] = mapped_column(
        ForeignKey("storage_objects.id", ondelete="SET NULL"), index=True
    )
    current_pdf_version_id: Mapped[str | None] = mapped_column(
        ForeignKey("storage_file_versions.id", ondelete="SET NULL"), index=True
    )
    current_xlsx_storage_object_id: Mapped[str | None] = mapped_column(
        ForeignKey("storage_objects.id", ondelete="SET NULL"), index=True
    )
    current_xlsx_version_id: Mapped[str | None] = mapped_column(
        ForeignKey("storage_file_versions.id", ondelete="SET NULL"), index=True
    )
    created_by_account_id: Mapped[str | None] = mapped_column(String(64), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, index=True)


PI_ORDER_NO_UNIQUE_INDEX = "uq_business_pi_records_normalized_order_no"
PI_BLANK_ORDER_NO_PLACEHOLDER = "未填写 ORDER NO"

_pi_order_no_is_named = and_(
    func.trim(BusinessPiRecord.order_no) != "",
    func.trim(BusinessPiRecord.order_no) != PI_BLANK_ORDER_NO_PLACEHOLDER,
)
Index(
    PI_ORDER_NO_UNIQUE_INDEX,
    func.upper(func.trim(BusinessPiRecord.order_no)),
    unique=True,
    postgresql_where=_pi_order_no_is_named,
    sqlite_where=_pi_order_no_is_named,
)


class BusinessPiGenerationVersion(Base):
    __tablename__ = "business_pi_generation_versions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    pi_id: Mapped[str] = mapped_column(String(64), index=True)
    order_no: Mapped[str] = mapped_column(String(128), index=True)
    source_content_hash: Mapped[str] = mapped_column(String(64), index=True)
    pi_payload: Mapped[dict[str, Any]] = mapped_column(JSON)
    snapshot: Mapped[dict[str, Any]] = mapped_column(JSON)
    generated_files: Mapped[list[dict[str, Any]]] = mapped_column(JSON)
    created_by_account_id: Mapped[str | None] = mapped_column(String(64), index=True)
    generated_at: Mapped[datetime] = mapped_column(DateTime, index=True)
