from typing import Any

from sqlalchemy import Boolean, ForeignKey, Integer, JSON, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from mu_contract_api.core.database import Base
from mu_contract_api.modules.customers.visibility import ProductVisibilityMode


class Customer(Base):
    __tablename__ = "customers"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    muledger_customer_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    customer_code: Mapped[str | None] = mapped_column(String(64), index=True)
    short_name: Mapped[str | None] = mapped_column(String(128), index=True)
    legal_name: Mapped[str] = mapped_column(String(255))
    default_language: Mapped[str] = mapped_column(String(16), default="zh")
    email: Mapped[str | None] = mapped_column(String(255))
    phone: Mapped[str | None] = mapped_column(String(64))
    billing_address: Mapped[str | None] = mapped_column(Text)
    shipping_address: Mapped[str | None] = mapped_column(Text)
    tax_id: Mapped[str | None] = mapped_column(String(128))
    source_updated_at: Mapped[str | None] = mapped_column(String(64), index=True)
    source_payload: Mapped[dict[str, Any]] = mapped_column(JSON)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, index=True)


class CustomerProfileReadRecord(Base):
    """One immutable successful read, including retries before a draft is saved."""
    __tablename__ = "customer_profile_reads"

    id: Mapped[str] = mapped_column(String(128), primary_key=True)
    purpose: Mapped[str] = mapped_column(String(16))
    target_kind: Mapped[str] = mapped_column(String(32))
    target_id: Mapped[str] = mapped_column(String(64), index=True)
    target_revision: Mapped[dict[str, Any]] = mapped_column(JSON)
    customer_id: Mapped[str] = mapped_column(ForeignKey("customers.id"), index=True)
    muledger_customer_id: Mapped[str] = mapped_column(String(64), index=True)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON)
    created_at: Mapped[str] = mapped_column(String(64))


class CustomerContact(Base):
    __tablename__ = "customer_contacts"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    customer_id: Mapped[str] = mapped_column(ForeignKey("customers.id"), index=True)
    name: Mapped[str] = mapped_column(String(255))
    email: Mapped[str | None] = mapped_column(String(255))
    phone: Mapped[str | None] = mapped_column(String(64))
    role_label: Mapped[str | None] = mapped_column(String(128))
    is_default: Mapped[bool] = mapped_column(Boolean, default=False)


class CustomerAddress(Base):
    __tablename__ = "customer_addresses"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    customer_id: Mapped[str] = mapped_column(ForeignKey("customers.id"), index=True)
    address_type: Mapped[str] = mapped_column(String(32), index=True)
    recipient_name: Mapped[str | None] = mapped_column(String(255))
    address_text: Mapped[str] = mapped_column(Text)
    is_default: Mapped[bool] = mapped_column(Boolean, default=False)


class CustomerMark(Base):
    __tablename__ = "customer_marks"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    customer_id: Mapped[str] = mapped_column(ForeignKey("customers.id"), index=True)
    mark_code: Mapped[str] = mapped_column(String(128), index=True)
    display_name: Mapped[str] = mapped_column(String(255))
    asset_path: Mapped[str | None] = mapped_column(String(512))
    text_payload: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    is_default: Mapped[bool] = mapped_column(Boolean, default=False)


class ProductVisibilityRuleRecord(Base):
    __tablename__ = "product_visibility_rules"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    mode: Mapped[ProductVisibilityMode] = mapped_column(String(32), index=True)
    customer_id: Mapped[str | None] = mapped_column(ForeignKey("customers.id"), index=True)
    customer_group_id: Mapped[str | None] = mapped_column(String(64), index=True)
    category_tag: Mapped[str | None] = mapped_column(String(128), index=True)
    product_id: Mapped[str | None] = mapped_column(ForeignKey("products.id"), index=True)
    priority: Mapped[int] = mapped_column(Integer, default=100)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
