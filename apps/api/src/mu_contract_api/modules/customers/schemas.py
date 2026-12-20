from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, Field


SYNCED_CUSTOMER_FIELD_NAMES = {
    "muledger_customer_id",
    "customer_code",
    "short_name",
    "legal_name",
    "email",
    "phone",
    "default_language",
    "billing_address",
    "shipping_address",
    "tax_id",
    "is_active",
}


@dataclass(frozen=True)
class MappedMULEDGERCustomer:
    muledger_customer_id: str
    customer_code: str | None
    short_name: str | None
    legal_name: str
    email: str | None
    phone: str | None
    default_language: str
    billing_address: str | None
    shipping_address: str | None
    tax_id: str | None
    is_active: bool
    source_updated_at: str | None
    source_payload: dict[str, Any]
    synced_field_names: set[str]


@dataclass(frozen=True)
class ExistingCustomerSnapshot:
    muledger_customer_id: str
    source_updated_at: str | None
    is_active: bool


@dataclass(frozen=True)
class CustomerSyncSummary:
    added_count: int
    updated_count: int
    unchanged_count: int
    disabled_count: int
    changed_customer_ids: list[str]
    next_cursor: str | None


class OrderCustomerMatchRequest(BaseModel):
    order_no: str
    source_payload: dict[str, Any] | None = None


class OrderCustomerMatchResult(BaseModel):
    found: bool
    source: str
    message: str
    customer_id: str | None = None
    muledger_customer_id: str | None = None
    customer_name: str | None = None
    profile: dict[str, Any] | None = None
    editable_fields: list[str] = Field(default_factory=list)
