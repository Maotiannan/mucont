from decimal import Decimal
from typing import Any

from sqlalchemy import Boolean, ForeignKey, Integer, JSON, Numeric, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from mu_contract_api.core.database import Base
from mu_contract_api.modules.customers import models as customer_models  # noqa: F401
from mu_contract_api.modules.factories import models as factory_models  # noqa: F401
from mu_contract_api.modules.products import models as product_models  # noqa: F401


class PurchaseOrderRecord(Base):
    __tablename__ = "purchase_orders"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    purchase_order_no: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    source_pi_id: Mapped[str] = mapped_column(String(128), index=True)
    source_pi_file_id: Mapped[str | None] = mapped_column(String(128), index=True)
    customer_id: Mapped[str] = mapped_column(ForeignKey("customers.id"), index=True)
    customer_name: Mapped[str | None] = mapped_column(String(255))
    status: Mapped[str] = mapped_column(String(32), index=True)
    currency: Mapped[str] = mapped_column(String(8))
    trade_terms: Mapped[str] = mapped_column(String(255))
    payment_terms: Mapped[str] = mapped_column(String(255))
    delivery_date: Mapped[str | None] = mapped_column(String(32), index=True)
    total_amount: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    confirmed_by_account_id: Mapped[str | None] = mapped_column(String(36), index=True)
    confirmed_at: Mapped[str] = mapped_column(String(64), index=True)
    remarks: Mapped[str | None] = mapped_column(Text)
    snapshot: Mapped[dict[str, Any]] = mapped_column(JSON)


class PurchaseOrderLineRecord(Base):
    __tablename__ = "purchase_order_lines"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    purchase_order_id: Mapped[str] = mapped_column(ForeignKey("purchase_orders.id"), index=True)
    factory_profile_id: Mapped[str | None] = mapped_column(
        ForeignKey("factory_profiles.id", ondelete="SET NULL"), index=True, nullable=True,
    )
    source_pi_line_id: Mapped[str | None] = mapped_column(String(128), index=True)
    product_id: Mapped[str | None] = mapped_column(
        ForeignKey("products.id", ondelete="SET NULL"),
        index=True,
        nullable=True,
    )
    item_no: Mapped[str] = mapped_column(String(64), index=True)
    product_name: Mapped[str | None] = mapped_column(String(255))
    quantity: Mapped[Decimal] = mapped_column(Numeric(14, 4))
    unit: Mapped[str] = mapped_column(String(32))
    unit_price: Mapped[Decimal] = mapped_column(Numeric(14, 4))
    currency: Mapped[str] = mapped_column(String(8))
    amount: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    packing: Mapped[str | None] = mapped_column(Text)
    snapshot: Mapped[dict[str, Any]] = mapped_column(JSON)
    row_version: Mapped[int] = mapped_column(Integer, default=1)


class ContractAttachmentBatchRecord(Base):
    __tablename__ = "contract_attachment_batches"
    __table_args__ = (UniqueConstraint("batch_name", name="uq_contract_attachment_batches_batch_name"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    batch_name: Mapped[str] = mapped_column(String(255), index=True)
    purchase_order_id: Mapped[str] = mapped_column(ForeignKey("purchase_orders.id"), index=True)
    purchase_order_no: Mapped[str] = mapped_column(String(64), index=True)
    supplier_name: Mapped[str] = mapped_column(String(255), index=True)
    status: Mapped[str] = mapped_column(String(32), index=True)
    is_collapsed: Mapped[bool] = mapped_column(Boolean, default=False)
    file_count: Mapped[int] = mapped_column(Integer, default=0)
    created_by_account_id: Mapped[str | None] = mapped_column(String(36), index=True)
    created_at: Mapped[str] = mapped_column(String(64), index=True)
    updated_at: Mapped[str] = mapped_column(String(64), index=True)
    archive_storage_object_id: Mapped[str | None] = mapped_column(
        ForeignKey("storage_objects.id", ondelete="SET NULL"), index=True
    )
    archive_version_id: Mapped[str | None] = mapped_column(
        ForeignKey("storage_file_versions.id", ondelete="SET NULL"), index=True
    )
    snapshot: Mapped[dict[str, Any]] = mapped_column(JSON)


class ContractAttachmentFileRecord(Base):
    __tablename__ = "contract_attachment_files"
    __table_args__ = (
        UniqueConstraint("batch_id", "document_number", name="uq_contract_attachment_files_batch_document"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    batch_id: Mapped[str] = mapped_column(ForeignKey("contract_attachment_batches.id"), index=True)
    purchase_order_id: Mapped[str] = mapped_column(ForeignKey("purchase_orders.id"), index=True)
    document_number: Mapped[str] = mapped_column(String(128), index=True)
    file_name: Mapped[str] = mapped_column(String(255))
    storage_path: Mapped[str] = mapped_column(String(512), unique=True, index=True)
    storage_object_id: Mapped[str | None] = mapped_column(
        ForeignKey("storage_objects.id", ondelete="SET NULL"), index=True
    )
    version_id: Mapped[str | None] = mapped_column(
        ForeignKey("storage_file_versions.id", ondelete="SET NULL"), index=True
    )
    docx_storage_object_id: Mapped[str | None] = mapped_column(
        ForeignKey("storage_objects.id", ondelete="SET NULL"), index=True
    )
    docx_version_id: Mapped[str | None] = mapped_column(
        ForeignKey("storage_file_versions.id", ondelete="SET NULL"), index=True
    )
    mime_type: Mapped[str] = mapped_column(String(128))
    file_size: Mapped[int] = mapped_column(Integer)
    file_hash: Mapped[str] = mapped_column(String(128), index=True)
    created_at: Mapped[str] = mapped_column(String(64), index=True)
    snapshot: Mapped[dict[str, Any]] = mapped_column(JSON)


class ContractAttachmentFileLineRecord(Base):
    __tablename__ = "contract_attachment_file_lines"
    __table_args__ = (
        UniqueConstraint(
            "file_id",
            "purchase_order_line_id",
            name="uq_attachment_file_purchase_line",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    file_id: Mapped[str] = mapped_column(ForeignKey("contract_attachment_files.id"), index=True)
    purchase_order_line_id: Mapped[str] = mapped_column(ForeignKey("purchase_order_lines.id"), index=True)
    source_pi_id: Mapped[str] = mapped_column(String(128), index=True)
    source_pi_line_id: Mapped[str] = mapped_column(String(128), index=True)


class ContractAttachmentDraftRecord(Base):
    __tablename__ = "contract_attachment_drafts"
    __table_args__ = (UniqueConstraint("draft_key", name="uq_contract_attachment_drafts_draft_key"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    draft_key: Mapped[str] = mapped_column(String(255), index=True)
    purchase_order_id: Mapped[str] = mapped_column(ForeignKey("purchase_orders.id"), index=True)
    purchase_order_no: Mapped[str] = mapped_column(String(255), index=True)
    document_number: Mapped[str] = mapped_column(String(128), index=True)
    batch_name: Mapped[str | None] = mapped_column(String(255), index=True)
    supplier_name: Mapped[str] = mapped_column(String(255), index=True)
    status: Mapped[str] = mapped_column(String(32), index=True)
    selected_directory_key: Mapped[str | None] = mapped_column(String(512))
    line_ids: Mapped[list[str]] = mapped_column(JSON)
    draft_payload: Mapped[dict[str, Any]] = mapped_column(JSON)
    generated_batch_id: Mapped[str | None] = mapped_column(ForeignKey("contract_attachment_batches.id"), index=True)
    generated_file_id: Mapped[str | None] = mapped_column(ForeignKey("contract_attachment_files.id"), index=True)
    updated_by_account_id: Mapped[str | None] = mapped_column(String(36), index=True)
    created_at: Mapped[str] = mapped_column(String(64), index=True)
    updated_at: Mapped[str] = mapped_column(String(64), index=True)


class ContractAttachmentCategoryDefaultRecord(Base):
    __tablename__ = "contract_attachment_category_defaults"
    __table_args__ = (UniqueConstraint("owner_account_id", "category", name="uq_standard_owner_category"),)
    owner_account_id: Mapped[str] = mapped_column(String(36), default="", nullable=False)
    audience: Mapped[dict] = mapped_column(JSON, default=dict)
    image_bindings: Mapped[dict] = mapped_column(JSON, default=dict)

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    category: Mapped[str] = mapped_column(String(255), index=True)
    delivery_place: Mapped[str | None] = mapped_column(Text)
    color_quantity_note: Mapped[str | None] = mapped_column(Text)
    show_color_quantity_note: Mapped[bool] = mapped_column(Boolean, default=True)
    packing_text: Mapped[str | None] = mapped_column(Text)
    packing_image_paths: Mapped[list[str]] = mapped_column(JSON, default=list)
    quality_text: Mapped[str | None] = mapped_column(Text)
    other_requirements: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    side_mark_text: Mapped[str | None] = mapped_column(Text)
    side_mark_image_path: Mapped[str | None] = mapped_column(Text)
    show_purchase_contract_no_in_header: Mapped[bool] = mapped_column(Boolean, default=False)
    updated_by_account_id: Mapped[str | None] = mapped_column(String(36), index=True)
    created_at: Mapped[str] = mapped_column(String(64), index=True)
    updated_at: Mapped[str] = mapped_column(String(64), index=True)
