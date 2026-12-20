from enum import StrEnum

from sqlalchemy import Boolean, Enum, ForeignKey, Integer, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from mu_contract_api.core.database import Base


class AccountKind(StrEnum):
    INTERNAL = "internal"
    CUSTOMER = "customer"
    SERVICE = "service"


class InternalRole(StrEnum):
    ROOT_ADMIN = "root_admin"
    BRANCH_ADMIN = "branch_admin"
    SALES = "sales"
    INTERNAL_USER = "internal_user"


class CustomerRole(StrEnum):
    CUSTOMER_OWNER = "customer_owner"
    CUSTOMER_MEMBER = "customer_member"


class Account(Base):
    __tablename__ = "accounts"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    name: Mapped[str | None] = mapped_column(String(255))
    account_kind: Mapped[AccountKind] = mapped_column(Enum(AccountKind), index=True)
    internal_role: Mapped[InternalRole | None] = mapped_column(Enum(InternalRole))
    customer_role: Mapped[CustomerRole | None] = mapped_column(Enum(CustomerRole))
    hierarchy_level: Mapped[int | None] = mapped_column(Integer, index=True)
    parent_id: Mapped[str | None] = mapped_column(ForeignKey("accounts.id"), index=True)
    muledger_user_id: Mapped[str | None] = mapped_column(String(64), unique=True, index=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)

    parent: Mapped["Account | None"] = relationship(remote_side=[id])


class StaffSession(Base):
    __tablename__ = "staff_sessions"
    digest: Mapped[str] = mapped_column(String(64), primary_key=True)
    purpose: Mapped[str] = mapped_column(String(16))
    secret: Mapped[str] = mapped_column(String(1024))
    user_id: Mapped[str | None] = mapped_column(String(64))
    session_version: Mapped[int | None] = mapped_column(Integer)
    expires_at: Mapped[int] = mapped_column(Integer, index=True)


class BusinessOwnership(Base):
    __tablename__ = "business_ownership"
    kind: Mapped[str] = mapped_column(String(64), primary_key=True)
    object_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    owner_id: Mapped[str] = mapped_column(ForeignKey("accounts.id"), index=True)
    revision: Mapped[int] = mapped_column(Integer, default=1)


class StaffGrant(Base):
    __tablename__ = "staff_grants"
    kind: Mapped[str] = mapped_column(String(64), primary_key=True)
    object_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    recipient: Mapped[str] = mapped_column(String(64), primary_key=True)
    granted_by: Mapped[str] = mapped_column(ForeignKey("accounts.id"))
