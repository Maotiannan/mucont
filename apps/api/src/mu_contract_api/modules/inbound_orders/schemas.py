from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field, field_validator
from mu_contract_api.modules.file_storage.schemas import DurableFileReference
from mu_contract_api.modules.orders.attachment_grouping import AttachmentGroupSignature


InboundOrderTriggerKind = Literal["worklist_parent", "worklist_child", "import", "manual"]


@dataclass(frozen=True)
class WorklistInboundOrderSourceRequest:
    trigger_kind: Literal["worklist_parent", "worklist_child"]
    trigger_id: str


@dataclass(frozen=True)
class ResolvedInboundOrderSource:
    trigger_kind: Literal["worklist_parent", "worklist_child"]
    trigger_id: str
    rows: tuple[InboundOrderSourceRow, ...]


@dataclass(frozen=True)
class InboundOrderSourceRow:
    source_row_id: str
    factory: str
    category: str
    order_no: str
    cartons: Decimal
    purchase_contract_no: str
    source_row_version: int | None = None
    force_completed: bool = False
    mark: str = ""
    attachment_signature: AttachmentGroupSignature = AttachmentGroupSignature()
    plate_number: str = ""
    driver_phone: str = ""
    sender_factory: str = ""
    mark_customer_id: str = ""


@dataclass(frozen=True)
class InboundOrderSettingsSnapshot:
    salesperson: str
    contact_phone: str


@dataclass(frozen=True)
class InboundOrderPlanIssue:
    code: str
    message: str
    order_no: str = ""
    source_row_ids: tuple[str, ...] = ()


@dataclass(frozen=True)
class InboundOrderDocumentPlan:
    fingerprint: str
    source_row_ids: tuple[str, ...]
    factory: str
    category: str
    order_no: str
    inbound_number: str
    cartons: Decimal
    mark: str
    attachment_signature: AttachmentGroupSignature
    salesperson: str
    contact_phone: str
    plate_number: str
    driver_phone: str
    sender_factory: str
    file_name: str


@dataclass(frozen=True)
class InboundOrderPlan:
    fingerprint: str
    trigger_kind: InboundOrderTriggerKind
    trigger_id: str
    template_version: str
    source_row_count: int
    documents: tuple[InboundOrderDocumentPlan, ...]
    issues: tuple[InboundOrderPlanIssue, ...]


class WorklistInboundOrderTargetInput(BaseModel):
    trigger_kind: Literal["parent", "child"]
    trigger_id: str = Field(min_length=1, max_length=128)


class WorklistInboundOrderExecuteInput(WorklistInboundOrderTargetInput):
    expected_fingerprint: str = Field(min_length=1, max_length=64)
    request_id: str | None = Field(default=None, min_length=1, max_length=128)
    actor_account_id: str | None = Field(default=None, max_length=36)


class WorklistInboundOrderStatesInput(BaseModel):
    targets: list[WorklistInboundOrderTargetInput] = Field(max_length=200)


class InboundOrderHistoryPageInput(BaseModel):
    cursor: str | None = None
    page_size: int = Field(default=50, ge=1, le=200)
    query: str | None = Field(default=None, max_length=255)
    statuses: list[Literal["pending", "success", "failure"]] = Field(default_factory=list)
    source_kinds: list[Literal["worklist_parent", "worklist_child", "import", "manual"]] = Field(
        default_factory=list
    )


class NormalizedInboundOrderRowInput(BaseModel):
    row_id: str = Field(min_length=1, max_length=128)
    factory: str = Field(default="", max_length=255)
    category: str = Field(default="", max_length=255)
    order_no: str = Field(default="", max_length=64)
    inbound_number: str = Field(default="", max_length=128)
    cartons: Decimal = Field(default=Decimal("0"), ge=0, max_digits=18, decimal_places=4)
    mark: str = ""
    plate_number: str = Field(default="", max_length=64)
    driver_phone: str = Field(default="", max_length=64)
    sender_factory: str = Field(default="", max_length=255)

    @field_validator("cartons", mode="before")
    @classmethod
    def normalize_blank_cartons(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            return Decimal("0")
        return value


class SuppliedInboundOrderPreviewInput(BaseModel):
    rows: list[NormalizedInboundOrderRowInput] = Field(min_length=1)
    trigger_id: str | None = Field(default=None, max_length=128)


class SuppliedInboundOrderExecuteInput(SuppliedInboundOrderPreviewInput):
    expected_fingerprint: str = Field(min_length=1, max_length=64)
    request_id: str | None = Field(default=None, min_length=1, max_length=128)
    actor_account_id: str | None = Field(default=None, max_length=36)
    source_file_ref: DurableFileReference | None = None
