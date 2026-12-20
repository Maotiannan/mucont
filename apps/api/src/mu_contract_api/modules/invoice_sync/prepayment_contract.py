"""MuCont reader for the Ledger-owned V2 contract (r3); V1 stays byte-stable."""

from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_serializer, model_validator

from .snapshot import digest

Money = Annotated[str, Field(strict=True, pattern=r"^(0|[1-9]\d{0,15})\.\d{2}$")]
SignedMoney = Annotated[str, Field(strict=True, pattern=r"^-?(0|[1-9]\d{0,15})\.\d{2}$")]
Identity = Annotated[
    str, Field(strict=True, min_length=1, max_length=128, pattern=r"^\S(?:.*\S)?$")
]
OrderNo = Annotated[str, Field(strict=True, min_length=1, max_length=191, pattern=r"^\S(?:.*\S)?$")]
Hash = Annotated[str, Field(strict=True, pattern=r"^[a-f0-9]{64}$")]
Version = Annotated[int, Field(strict=True, gt=0, le=9007199254740991)]


class ContractObject(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Binding(ContractObject):
    type: Literal["MUCONT_PI", "LEDGER_TRACKER", "LEDGER_ORDER", "LEDGER_SOURCE"]
    id: Identity


class OrderRef(ContractObject):
    binding: Binding | None
    sourceOrderNo: OrderNo
    displayOrderNo: OrderNo


class FinancialCustomer(ContractObject):
    billingGroupId: Identity
    muledgerCustomerId: Identity
    orderRefs: list[OrderRef] = Field(min_length=1, max_length=200)
    goodsAmount: Money
    adjustmentAmount: SignedMoney
    freightAmount: Money
    totalAmount: Money

    @model_validator(mode="after")
    def amounts_match(self):
        if sum(
            (Decimal(self.goodsAmount), Decimal(self.adjustmentAmount), Decimal(self.freightAmount))
        ) != Decimal(self.totalAmount):
            raise ValueError("inconsistent_customer_amounts")
        refs = [
            (r.binding.type, r.binding.id) if r.binding else ("ORDER", r.sourceOrderNo)
            for r in self.orderRefs
        ]
        if len(set(refs)) != len(refs):
            raise ValueError("duplicate_source_order")
        return self


class GroupChanges(ContractObject):
    version: Literal[1]
    expectedPublicationSequence: int = Field(strict=True, ge=0, le=9007199254740991)
    removedBillingGroupIds: list[Identity] = Field(min_length=1, max_length=200)
    cancelInvoice: bool

    @model_validator(mode="after")
    def unique_groups(self):
        if len(set(self.removedBillingGroupIds)) != len(self.removedBillingGroupIds):
            raise ValueError("duplicate_removed_group")
        return self


class FinancialSnapshot(ContractObject):
    invoiceBatchId: Identity
    invoiceNo: Identity
    currency: Literal["USD"]
    invoiceTotal: Money
    customers: list[FinancialCustomer] = Field(max_length=200)
    groupChanges: GroupChanges | None = None

    @model_serializer(mode="wrap")
    def omit_absent_changes(self, handler):
        value = handler(self)
        if self.groupChanges is None:
            value.pop("groupChanges", None)
        return value

    @model_validator(mode="after")
    def groups_match(self):
        cancelled = bool(self.groupChanges and self.groupChanges.cancelInvoice)
        if (not self.customers) != cancelled:
            raise ValueError("invalid_invoice_cancellation")
        if self.groupChanges and set(self.groupChanges.removedBillingGroupIds) & {c.billingGroupId for c in self.customers}:
            raise ValueError("removed_group_still_present")
        if sum(Decimal(c.totalAmount) for c in self.customers) != Decimal(self.invoiceTotal):
            raise ValueError("inconsistent_invoice_amounts")
        if len({c.billingGroupId for c in self.customers}) != len(self.customers) or len(
            {c.muledgerCustomerId for c in self.customers}
        ) != len(self.customers):
            raise ValueError("duplicate_billing_group")
        return self


class SharedSource(ContractObject):
    worklistRowId: Identity
    sourceOwnerUserId: Identity
    prepaymentPolicy: Literal["EXCLUDE_SOURCE"]


class PortionBinding(Binding):
    type: Literal["MUCONT_PI", "LEDGER_TRACKER", "LEDGER_ORDER", "LEDGER_SOURCE", "MUCONT_SHARED_ALLOCATION"]


class Portion(OrderRef):
    binding: PortionBinding | None
    portionId: Identity
    goodsAmount: Money
    sharedSource: SharedSource | None = None

    @model_serializer(mode="wrap")
    def strip_absent(self, handler):
        data = handler(self)
        if self.sharedSource is None:
            data.pop("sharedSource", None)
        return data

    @model_validator(mode="after")
    def require_source(self):
        if bool(self.binding and self.binding.type == "MUCONT_SHARED_ALLOCATION") != bool(self.sharedSource):
            raise ValueError("invalid_shared_binding")
        return self


class OwnedGroup(FinancialCustomer):
    receivableOwnerUserId: Identity
    orderRefs: list[Portion] = Field(min_length=1, max_length=200)

    @model_validator(mode="after")
    def portions_match(self):
        if sum(Decimal(ref.goodsAmount) for ref in self.orderRefs) != Decimal(self.goodsAmount):
            raise ValueError("invalid_portion_sum")
        return self


class OwnedSnapshot(FinancialSnapshot):
    customers: list[OwnedGroup] = Field(max_length=200)

    @model_validator(mode="after")
    def unique_portions(self):
        portions = [ref.portionId for group in self.customers for ref in group.orderRefs]
        shared = [ref.binding.id for group in self.customers for ref in group.orderRefs if ref.sharedSource]
        if len(set(portions)) != len(portions) or len(set(shared)) != len(shared):
            raise ValueError("repeated_shared_portion")
        return self


def schema_for(snapshot):
    return 3 if any("receivableOwnerUserId" in group for group in snapshot["customers"]) else 2


class PlanRef(ContractObject):
    planId: Identity
    version: Version
    hash: Hash


class PreviewRequest(ContractObject):
    schemaVersion: Literal[2, 3]
    snapshot: FinancialSnapshot | OwnedSnapshot

    @model_validator(mode="after")
    def check_version(self):
        if self.snapshot.customers and (self.schemaVersion == 3) != isinstance(self.snapshot, OwnedSnapshot):
            raise ValueError("financial_protocol_mismatch")
        return self


class ReserveRequest(PreviewRequest):
    requestId: Identity
    mode: Literal["REUSE", "RECALCULATE"]
    expectedRevision: Hash | None
    previousPlan: PlanRef | None

    @model_validator(mode="after")
    def mode_matches(self):
        if self.mode == "REUSE" and (
            self.previousPlan is None or self.expectedRevision is not None
        ):
            raise ValueError("invalid_reuse_request")
        if self.mode == "RECALCULATE" and self.expectedRevision is None:
            raise ValueError("missing_funds_revision")
        return self


class ReleaseRequest(ContractObject):
    schemaVersion: Literal[2, 3]
    requestId: Identity
    expectedVersion: Version
    reason: str = Field(min_length=1, max_length=500)


class PreviewSource(ContractObject):
    creditId: Identity
    receiptId: Identity
    receiptNo: str | None
    sourceOrderNo: str
    originCustomerId: Identity
    availableAmount: Money
    usedAmount: Money
    reservedAmount: Money


class PreviewGroup(ContractObject):
    billingGroupId: Identity
    muledgerCustomerId: Identity
    totalAmount: Money
    paidAmount: Money
    availableAmount: Money
    additionalAmount: Money
    remainingAmount: Money
    sources: list[PreviewSource]


class PreviewResponse(PreviewRequest):
    financialHash: Hash
    revision: Hash
    calculatedAt: str
    previousPlan: PlanRef | None
    groups: list[PreviewGroup]


class Allocation(ContractObject):
    creditId: Identity
    receiptId: Identity
    amount: Money


class PlanGroup(ContractObject):
    billingGroupId: Identity
    muledgerCustomerId: Identity
    totalAmount: Money
    paidBeforeAmount: Money
    prepaymentAmount: Money
    paidAmount: Money
    remainingAmount: Money
    unusedAmount: Money
    allocations: list[Allocation]

    @model_validator(mode="after")
    def funds_match(self):
        if (
            Decimal(self.paidBeforeAmount) + Decimal(self.prepaymentAmount)
            != Decimal(self.paidAmount)
            or Decimal(self.paidAmount) + Decimal(self.remainingAmount) != Decimal(self.totalAmount)
            or sum(Decimal(a.amount) for a in self.allocations) != Decimal(self.prepaymentAmount)
            or len({a.creditId for a in self.allocations}) != len(self.allocations)
        ):
            raise ValueError("inconsistent_plan_allocation")
        return self


class PlanResponse(PreviewRequest):
    requestId: Identity
    plan: PlanRef
    state: Literal["RESERVED", "APPLIED", "RELEASED", "SUPERSEDED"]
    financialHash: Hash
    paymentSnapshotAt: str
    groups: list[PlanGroup]
    ledgerInvoiceId: Identity | None


class CustomerText(ContractObject):
    mark: str
    name: str
    phone: str | None
    city: str | None


class CustomerSnapshot(ContractObject):
    billingGroupId: Identity
    customerSnapshot: CustomerText


class GenerationRequest(PreviewRequest):
    source: Literal["MUCONT"]
    generationId: Identity
    publicationSequence: int = Field(strict=True, ge=1, le=2147483647)
    generatedAt: str
    documentVersion: Version
    plan: PlanRef
    customerSnapshots: list[CustomerSnapshot]


class GenerationResponse(ContractObject):
    schemaVersion: Literal[2, 3]
    generationId: Identity
    invoiceBatchId: Identity
    publicationSequence: Version
    result: Literal["APPLIED", "DUPLICATE", "IGNORED_STALE"]
    ledgerInvoiceId: Identity | None
    plan: PlanRef


def financial_hash(snapshot):
    value = {key: snapshot[key] for key in ("invoiceBatchId", "currency", "invoiceTotal")}
    value["customers"] = []
    for group in snapshot["customers"]:
        projected = {
            key: group[key]
            for key in (
                "billingGroupId",
                "muledgerCustomerId",
                "goodsAmount",
                "adjustmentAmount",
                "freightAmount",
                "totalAmount",
            )
        }
        if "receivableOwnerUserId" in group:
            projected["receivableOwnerUserId"] = group["receivableOwnerUserId"]
            projected["sources"] = sorted([
                (ref["binding"] or {"type": "UNBOUND", "id": ref["sourceOrderNo"]})
                | {k: ref[k] for k in ("goodsAmount", "portionId", "sharedSource") if k in ref}
                for ref in group["orderRefs"]
            ], key=lambda item: ":".join(item[k] for k in ("type", "id", "portionId")).encode())
            value["customers"].append(projected)
            continue
        projected["sources"] = sorted(
            [
                ref["binding"] or {"type": "UNBOUND", "id": ref["sourceOrderNo"]}
                for ref in group["orderRefs"]
            ],
            key=lambda item: (item["type"] + ":" + item["id"]).encode("utf-8"),
        )
        value["customers"].append(projected)
    value["customers"].sort(key=lambda group: group["billingGroupId"].encode("utf-8"))
    if snapshot.get("groupChanges") is not None:
        change = GroupChanges.model_validate(snapshot["groupChanges"]).model_dump(mode="json")
        value["groupChanges"] = {**change, "removedBillingGroupIds": sorted(change["removedBillingGroupIds"], key=lambda key: key.encode("utf-8"))}
    return digest(value)


def plan_hash(plan):
    return digest(
        {
            key: plan[key]
            for key in ("schemaVersion", "financialHash", "paymentSnapshotAt", "snapshot", "groups")
        }
        | {"planId": plan["plan"]["planId"], "version": plan["plan"]["version"]}
    )


def validate_response(model, value):
    parsed = model.model_validate(value).model_dump(mode="json")
    snapshot = parsed.get("snapshot")
    if snapshot:
        if parsed["financialHash"] != financial_hash(snapshot):
            raise ValueError("invalid_financial_hash")
        expected = {
            (g["billingGroupId"], g["muledgerCustomerId"], g["totalAmount"])
            for g in snapshot["customers"]
        }
        actual = [
            (g["billingGroupId"], g["muledgerCustomerId"], g["totalAmount"])
            for g in parsed["groups"]
        ]
        if len(actual) != len(expected) or set(actual) != expected:
            raise ValueError("invalid_response_groups")
    if model is PlanResponse and parsed["plan"]["hash"] != plan_hash(parsed):
        raise ValueError("invalid_plan_hash")
    return parsed
