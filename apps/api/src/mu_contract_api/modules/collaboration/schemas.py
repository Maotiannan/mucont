from typing import Annotated, Generic, TypeVar
from datetime import date
import re

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from pydantic.alias_generators import to_camel


class ContractModel(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, extra="forbid")


T = TypeVar("T")


class Page(ContractModel, Generic[T]):
    items: list[T]
    next_cursor: str | None
    has_more: bool


class FactoryView(ContractModel):
    factory_id: str
    short_name: str
    full_name: str | None
    status: str
    source_updated_at: str


class PurchaseLineView(ContractModel):
    purchase_order_line_id: str
    purchase_order_id: str
    factory_id: str
    factory_short_name: str = ""
    product_category: str | None = None
    latest_attachment_generated_at: str | None = None
    product_id: str | None
    order_no: str
    purchase_contract_no: str | None
    item_no: str
    product_name: str | None
    chinese_product_name: str | None = None
    mark: str | None
    quantity: str
    unit: str
    purchase_unit_price: str
    purchase_amount: str
    currency: str
    delivery_date: str | None
    product_requirement: str | None
    source_version: str
    row_version: int


class FactoryBindingRequest(ContractModel):
    factory_id: str | None = Field(max_length=36)
    expected_version: int = Field(strict=True, ge=1)


class FactoryBindingView(ContractModel):
    purchase_order_line_id: str
    previous_factory_id: str | None
    factory_id: str | None
    factory_name: str
    source_version: int
    changed: bool


class FactoryBindingContext(ContractModel):
    purchase_order_line_id: str
    factory_id: str | None
    factory_name: str
    source_version: int
    legacy_snapshot: bool
    snapshot: dict
    candidates: list[FactoryView]


class ExternalActor(ContractModel):
    subject: str = Field(min_length=1, max_length=128)
    display_name: str = Field(min_length=1, max_length=255)


class InvoiceFields(ContractModel):
    container_no: str | None = Field(default=None, max_length=128)
    bill_of_lading_no: str | None = Field(default=None, max_length=128)
    consignee: str | None = Field(default=None, max_length=10000)
    departure_date: str | None = None
    estimated_arrival_date: str | None = None
    release_date: str | None = None

    @field_validator("departure_date", "estimated_arrival_date", "release_date")
    @classmethod
    def canonical_date(cls, value):
        if value is not None:
            if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
                raise ValueError("日期必须为 YYYY-MM-DD 或 null")
            date.fromisoformat(value)
        return value

    @field_validator("container_no", "bill_of_lading_no", "consignee")
    @classmethod
    def normalize_text(cls, value):
        return value.strip() or None if value is not None else None


class InvoiceWriteRequest(ContractModel):
    request_id: str = Field(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9_-]+$")
    expected_version: Annotated[int, Field(strict=True, ge=1)]
    actor: ExternalActor


class InvoiceChange(InvoiceWriteRequest):
    fields: InvoiceFields

    @model_validator(mode="after")
    def not_empty(self):
        if not self.fields.model_fields_set:
            raise ValueError("fields 必须明确提供至少一个可写字段")
        return self


class CreditInsuranceView(ContractModel):
    credit_record_id: str | None
    company_name: str
    order_name: str | None = None
    source_version: str | None


class BillOfLadingFile(ContractModel):
    version_id: str
    content_hash: str
    file_name: str
    content_type: str
    byte_size: int
    created_at: str


class BillOfLadingUpload(InvoiceWriteRequest):
    file_name: str = Field(min_length=1, max_length=255)
    content_type: str = Field(pattern=r"^(application/pdf|image/png|image/jpeg)$")
    byte_size: int = Field(strict=True, ge=1, le=20 * 1024 * 1024)
    content_hash: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")

    @field_validator("file_name")
    @classmethod
    def safe_file_name(cls, value):
        if any(char in value for char in ("/", "\\", "\r", "\n", "\x00")) or not value.strip():
            raise ValueError("文件名不能包含路径或控制字符")
        return value


class InvoiceView(InvoiceFields):
    general_mark: str | None = None
    bill_of_lading_copy: BillOfLadingFile | None = None
    invoice_batch_id: str
    invoice_number: str | None
    carrier: str | None
    credit_insurance: CreditInsuranceView | None
    generated_version: int
    version: int
    working_version: int
    confirmed_version: int | None
    edit_state: str
    source_updated_at: str


class ErrorDetail(ContractModel):
    code: str
    message: str


class ErrorResponse(ContractModel):
    detail: ErrorDetail


class ChangeResult(ContractModel):
    request_id: str
    audit_id: str
    changed: bool
    invoice: InvoiceView


class BillOfLadingDeleteResult(ChangeResult):
    deleted_version_id: str


class ChangePreview(ContractModel):
    invoice: InvoiceView
    changes: dict[str, str | None]


class RequestResult(ContractModel):
    request_id: str
    http_status: int | None
    result: BillOfLadingDeleteResult | ChangeResult | ErrorResponse | None
    completed_at: str | None


class ChangeHistory(ContractModel):
    id: str
    request_id: str
    actor: ExternalActor
    before: InvoiceView | None
    after: InvoiceView | None
    http_status: int
    created_at: str
