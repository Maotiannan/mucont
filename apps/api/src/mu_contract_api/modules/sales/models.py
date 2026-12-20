from decimal import Decimal
from typing import Any

from sqlalchemy import Boolean, ForeignKey, Integer, JSON, Numeric, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from mu_contract_api.core.database import Base


class Inquiry(Base):
    __tablename__ = "inquiries"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    customer_id: Mapped[str] = mapped_column(ForeignKey("customers.id"), index=True)
    created_by_account_id: Mapped[str | None] = mapped_column(ForeignKey("accounts.id"), index=True)
    status: Mapped[str] = mapped_column(String(32), index=True)
    remarks: Mapped[str | None] = mapped_column(Text)
    submitted_at: Mapped[str | None] = mapped_column(String(64), index=True)


class InquiryItem(Base):
    __tablename__ = "inquiry_items"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    inquiry_id: Mapped[str] = mapped_column(ForeignKey("inquiries.id"), index=True)
    product_id: Mapped[str | None] = mapped_column(
        ForeignKey("products.id", ondelete="SET NULL"),
        index=True,
        nullable=True,
    )
    item_no: Mapped[str] = mapped_column(String(64), index=True)
    quantity: Mapped[Decimal] = mapped_column(Numeric(14, 4))
    unit: Mapped[str] = mapped_column(String(32))
    remarks: Mapped[str | None] = mapped_column(Text)


class QuoteVersionRecord(Base):
    __tablename__ = "quote_versions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    inquiry_id: Mapped[str] = mapped_column(ForeignKey("inquiries.id"), index=True)
    customer_id: Mapped[str] = mapped_column(ForeignKey("customers.id"), index=True)
    version_number: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(32), index=True)
    sent_at: Mapped[str | None] = mapped_column(String(64), index=True)
    customer_comment: Mapped[str | None] = mapped_column(Text)
    snapshot: Mapped[dict[str, Any]] = mapped_column(JSON)


class QuoteItem(Base):
    __tablename__ = "quote_items"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    quote_version_id: Mapped[str] = mapped_column(ForeignKey("quote_versions.id"), index=True)
    product_id: Mapped[str | None] = mapped_column(
        ForeignKey("products.id", ondelete="SET NULL"),
        index=True,
        nullable=True,
    )
    item_no: Mapped[str] = mapped_column(String(64), index=True)
    quantity: Mapped[Decimal] = mapped_column(Numeric(14, 4))
    unit: Mapped[str] = mapped_column(String(32))
    unit_price: Mapped[Decimal] = mapped_column(Numeric(14, 4))
    currency: Mapped[str] = mapped_column(String(8))
    packing: Mapped[str | None] = mapped_column(Text)
    delivery_note: Mapped[str | None] = mapped_column(Text)
    visible_remark: Mapped[str | None] = mapped_column(Text)


class QuoteComment(Base):
    __tablename__ = "quote_comments"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    quote_version_id: Mapped[str] = mapped_column(ForeignKey("quote_versions.id"), index=True)
    account_id: Mapped[str | None] = mapped_column(ForeignKey("accounts.id"), index=True)
    body: Mapped[str] = mapped_column(Text)
    visible_to_customer: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[str] = mapped_column(String(64), index=True)


class Contract(Base):
    __tablename__ = "contracts"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    customer_id: Mapped[str] = mapped_column(ForeignKey("customers.id"), index=True)
    quote_version_id: Mapped[str] = mapped_column(ForeignKey("quote_versions.id"), index=True)
    status: Mapped[str] = mapped_column(String(32), index=True)
    delivery_date: Mapped[str] = mapped_column(String(32), index=True)
    payment_terms: Mapped[str] = mapped_column(String(255))
    trade_terms: Mapped[str] = mapped_column(String(255))
    port: Mapped[str] = mapped_column(String(255))
    remarks: Mapped[str | None] = mapped_column(Text)
    snapshot: Mapped[dict[str, Any]] = mapped_column(JSON)


class ContractItem(Base):
    __tablename__ = "contract_items"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    contract_id: Mapped[str] = mapped_column(ForeignKey("contracts.id"), index=True)
    product_id: Mapped[str | None] = mapped_column(
        ForeignKey("products.id", ondelete="SET NULL"),
        index=True,
        nullable=True,
    )
    item_no: Mapped[str] = mapped_column(String(64), index=True)
    quantity: Mapped[Decimal] = mapped_column(Numeric(14, 4))
    unit: Mapped[str] = mapped_column(String(32))
    unit_price: Mapped[Decimal] = mapped_column(Numeric(14, 4))
    currency: Mapped[str] = mapped_column(String(8))
    snapshot: Mapped[dict[str, Any]] = mapped_column(JSON)


class ContractFile(Base):
    __tablename__ = "contract_files"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    contract_id: Mapped[str] = mapped_column(ForeignKey("contracts.id"), index=True)
    file_kind: Mapped[str] = mapped_column(String(32), index=True)
    storage_path: Mapped[str] = mapped_column(String(512))
    storage_object_id: Mapped[str | None] = mapped_column(
        ForeignKey("storage_objects.id", ondelete="SET NULL"), index=True
    )
    version_id: Mapped[str | None] = mapped_column(
        ForeignKey("storage_file_versions.id", ondelete="SET NULL"), index=True
    )
    file_hash: Mapped[str] = mapped_column(String(128), index=True)
    version_number: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[str] = mapped_column(String(64), index=True)


class ContractSignature(Base):
    __tablename__ = "contract_signatures"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    contract_id: Mapped[str] = mapped_column(ForeignKey("contracts.id"), index=True)
    method: Mapped[str] = mapped_column(String(32), index=True)
    signer_name: Mapped[str] = mapped_column(String(255))
    account_id: Mapped[str | None] = mapped_column(ForeignKey("accounts.id"), index=True)
    ip_address: Mapped[str] = mapped_column(String(64))
    user_agent: Mapped[str] = mapped_column(Text)
    original_contract_hash: Mapped[str] = mapped_column(String(128), index=True)
    signed_file_hash: Mapped[str] = mapped_column(String(128), index=True)
    signed_at: Mapped[str] = mapped_column(String(64), index=True)
