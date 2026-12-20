from datetime import UTC, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


def utc_now_iso() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


class InquiryStatus(StrEnum):
    DRAFT = "draft"
    SUBMITTED = "submitted"
    QUOTED = "quoted"
    REVISION_REQUESTED = "revision_requested"
    CONFIRMED = "confirmed"
    CONVERTED_TO_CONTRACT = "converted_to_contract"
    CANCELLED = "cancelled"


class QuoteStatus(StrEnum):
    DRAFT = "draft"
    SENT = "sent"
    REVISION_REQUESTED = "revision_requested"
    CONFIRMED = "confirmed"
    SUPERSEDED = "superseded"


class ContractStatus(StrEnum):
    ADMIN_REVIEW = "admin_review"
    SENT_TO_CUSTOMER = "sent_to_customer"
    CUSTOMER_SIGNED = "customer_signed"
    ADMIN_ACCEPTED = "admin_accepted"
    COMPLETED = "completed"
    VOIDED = "voided"


class SignatureMethod(StrEnum):
    UPLOAD = "upload"
    ONLINE = "online"


class InquiryItemInput(BaseModel):
    product_id: str
    item_no: str
    quantity: Decimal
    unit: str
    remarks: str | None = None


class InquiryDraft(BaseModel):
    id: str
    customer_id: str
    items: list[InquiryItemInput]
    remarks: str | None = None
    status: InquiryStatus = InquiryStatus.DRAFT
    submitted_at: str | None = None


class QuoteItemInput(BaseModel):
    product_id: str
    item_no: str
    quantity: Decimal
    unit: str
    unit_price: Decimal
    currency: str
    packing: str | None = None
    delivery_note: str | None = None
    visible_remark: str | None = None

    @property
    def amount(self) -> Decimal:
        return self.quantity * self.unit_price


class QuoteVersion(BaseModel):
    id: str
    inquiry_id: str
    customer_id: str
    version_number: int
    status: QuoteStatus
    items: list[QuoteItemInput]
    sent_at: str | None = None
    customer_comment: str | None = None
    snapshot: dict[str, Any] = Field(default_factory=dict)


class ConfirmedQuote(BaseModel):
    quote_version_id: str
    inquiry_id: str
    customer_id: str
    status: QuoteStatus
    confirmed_by_account_id: str
    confirmed_at: str
    snapshot: dict[str, Any]


class SignatureEvidence(BaseModel):
    method: SignatureMethod
    signer_name: str
    account_id: str
    ip_address: str
    user_agent: str
    original_contract_hash: str
    signed_file_hash: str
    signed_file_version_id: str | None = None
    signed_at: str = Field(default_factory=utc_now_iso)

class CustomerContract(BaseModel):
    model_config = ConfigDict(arbitrary_types_allowed=True)

    id: str
    customer_id: str
    quote_version_id: str
    status: ContractStatus
    delivery_date: str
    payment_terms: str
    trade_terms: str
    port: str
    remarks: str | None = None
    contract_file_hash: str | None = None
    signature_evidence: SignatureEvidence | None = None
    snapshot: dict[str, Any]
