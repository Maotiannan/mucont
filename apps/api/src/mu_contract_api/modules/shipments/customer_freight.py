from decimal import Decimal, ROUND_HALF_UP

from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from mu_contract_api.core.database import session_scope
from mu_contract_api.core.ids import new_compact_id
from mu_contract_api.modules.platform.audit import record_audit_event
from mu_contract_api.modules.platform.manual_reviews import ManualReviewEvidenceReference
from mu_contract_api.modules.platform.permissions import (
    CUSTOMER_FREIGHT_ALLOCATE_PERMISSION,
    ExecutionActor,
    SHIPMENT_OFFICIAL_EXPORT_READ_PERMISSION,
    require_document_execution_permission,
)
from mu_contract_api.modules.platform.repository import persist_audit_event
from mu_contract_api.modules.platform.schemas import AuditEvent, AuditEventInput
from mu_contract_api.modules.shipments.manual_reviews import require_customer_visible_shipment_evidence
from mu_contract_api.modules.shipments.models import (
    CustomerFreightAllocationRecord,
    ShipmentAllocationRecord,
    ShipmentRecord,
)
from mu_contract_api.modules.shipments.schemas import (
    CbmFreightAllocationPreviewRequest,
    CbmFreightAllocationPreviewResult,
    CbmFreightAllocationPreviewRow,
    CustomerAllocationInput,
    CustomerFreightAllocation,
    PersistedOfficialGateResult,
)
from mu_contract_api.modules.shipments.service import can_generate_official_multi_customer_exports


class CustomerFreightAllocationNotFoundError(LookupError):
    pass


class CustomerFreightAllocationPersistenceError(ValueError):
    pass


class PersistedOfficialGateNotFoundError(LookupError):
    pass


class PersistedCustomerFreightAllocationResult(BaseModel):
    shipment_id: str
    allocation_count: int
    confirmed_count: int
    can_generate_official_exports: bool
    allocations: list[CustomerFreightAllocation]
    audit_record_id: str
    audit_event: AuditEvent


def preview_cbm_freight_allocation(payload: CbmFreightAllocationPreviewRequest) -> CbmFreightAllocationPreviewResult:
    total_cbm = sum((row.cbm for row in payload.rows), Decimal("0"))
    blockers: list[str] = []
    if payload.total_freight <= 0:
        blockers.append("Total freight must be greater than zero")
    if total_cbm <= 0:
        blockers.append("Total CBM must be greater than zero")
    if not payload.rows:
        blockers.append("At least one customer freight row is required")
    if any(row.package_count <= 0 for row in payload.rows):
        blockers.append("Every package count must be greater than zero")
    if any(row.cbm <= 0 for row in payload.rows):
        blockers.append("Every CBM must be greater than zero")
    if any(not row.confirmed for row in payload.rows):
        blockers.append("Every customer freight row must be confirmed")

    rounded_total_cbm = _cbm(total_cbm)
    if blockers:
        return CbmFreightAllocationPreviewResult(
            shipment_id=payload.shipment_id,
            total_freight=_money(payload.total_freight),
            currency=payload.currency,
            total_cbm=rounded_total_cbm,
            rows=[
                CbmFreightAllocationPreviewRow(
                    **row.model_dump(),
                    cbm_share=Decimal("0.000000"),
                    freight_allocation=Decimal("0.00"),
                )
                for row in payload.rows
            ],
            can_execute=False,
            blockers=blockers,
        )

    allocated_total = Decimal("0.00")
    preview_rows: list[CbmFreightAllocationPreviewRow] = []
    for index, row in enumerate(payload.rows):
        if index == len(payload.rows) - 1:
            freight = _money(payload.total_freight - allocated_total)
        else:
            freight = _money(payload.total_freight * row.cbm / total_cbm)
            allocated_total += freight
        preview_rows.append(
            CbmFreightAllocationPreviewRow(
                **row.model_dump(),
                cbm_share=_share(row.cbm / total_cbm),
                freight_allocation=freight,
            )
        )

    return CbmFreightAllocationPreviewResult(
        shipment_id=payload.shipment_id,
        total_freight=_money(payload.total_freight),
        currency=payload.currency,
        total_cbm=rounded_total_cbm,
        rows=preview_rows,
        can_execute=True,
        blockers=[],
    )


def execute_customer_freight_allocations(
    *,
    shipment_id: str,
    rows: list[CustomerAllocationInput],
    session_factory: sessionmaker[Session],
    actor: ExecutionActor,
    requested_by_account_id: str,
    now: str,
    manual_review_evidence_id: str | None = None,
    allocation_ids_by_customer_id: dict[str, str] | None = None,
    audit_record_id: str | None = None,
) -> PersistedCustomerFreightAllocationResult:
    allocation_ids_by_customer_id = allocation_ids_by_customer_id or {}

    with session_scope(session_factory) as session:
        shipment = session.get(ShipmentRecord, shipment_id)
        if shipment is None:
            raise CustomerFreightAllocationNotFoundError(f"Shipment {shipment_id} was not found")

        require_document_execution_permission(
            actor=actor,
            requested_by_account_id=requested_by_account_id,
            action=CUSTOMER_FREIGHT_ALLOCATE_PERMISSION,
            target_customer_id=None,
            object_type="shipment",
            object_id=shipment.id,
        )

        _validate_rows(rows)
        shipment_groups = _shipment_contract_groups_by_customer(session, shipment_id=shipment.id)
        _validate_rows_match_shipment_allocations(rows, shipment_groups)
        manual_review_evidence = require_customer_visible_shipment_evidence(
            session,
            evidence_id=manual_review_evidence_id,
            object_type="shipment",
            object_id=shipment.id,
        )

        existing_records = _freight_records_by_customer(session, shipment_id=shipment.id)
        before = [_record_snapshot(record) for record in existing_records.values()]
        requested_customer_ids = {row.customer_id for row in rows}

        for customer_id, record in existing_records.items():
            if customer_id not in requested_customer_ids:
                session.delete(record)

        allocations: list[CustomerFreightAllocation] = []
        for row in sorted(rows, key=lambda item: item.customer_id):
            existing = existing_records.get(row.customer_id)
            record = existing or CustomerFreightAllocationRecord(
                id=allocation_ids_by_customer_id.get(row.customer_id) or _new_id("customer-freight-allocation"),
                shipment_id=shipment.id,
                customer_id=row.customer_id,
                contract_ids=[],
                package_count=Decimal("0"),
                cbm=Decimal("0"),
                space=Decimal("0"),
                freight_allocation=Decimal("0"),
                confirmed=False,
                remarks=None,
            )
            _update_record_from_row(record, shipment_id=shipment.id, row=row)
            session.add(record)
            allocations.append(_allocation_from_record(record))

        confirmed_count = sum(1 for row in rows if row.confirmed)
        can_generate = can_generate_official_multi_customer_exports(rows)
        persisted_audit_record_id = audit_record_id or _new_id("audit")
        audit_event = _replacement_audit_event(
            shipment=shipment,
            before=before,
            allocations=allocations,
            actor_account_id=requested_by_account_id,
            now=now,
            confirmed_count=confirmed_count,
            can_generate_official_exports=can_generate,
            manual_review_evidence=manual_review_evidence,
        )
        persist_audit_event(session, audit_event, record_id=persisted_audit_record_id)

        return PersistedCustomerFreightAllocationResult(
            shipment_id=shipment.id,
            allocation_count=len(allocations),
            confirmed_count=confirmed_count,
            can_generate_official_exports=can_generate,
            allocations=allocations,
            audit_record_id=persisted_audit_record_id,
            audit_event=audit_event,
        )


def preview_persisted_multi_customer_official_gate(
    *,
    shipment_id: str,
    session_factory: sessionmaker[Session],
    actor: ExecutionActor,
    requested_by_account_id: str,
) -> PersistedOfficialGateResult:
    with session_factory() as session:
        shipment = session.get(ShipmentRecord, shipment_id)
        if shipment is None:
            raise PersistedOfficialGateNotFoundError(f"Shipment {shipment_id} was not found")

        require_document_execution_permission(
            actor=actor,
            requested_by_account_id=requested_by_account_id,
            action=SHIPMENT_OFFICIAL_EXPORT_READ_PERMISSION,
            target_customer_id=None,
            object_type="shipment",
            object_id=shipment.id,
        )

        shipment_groups = _shipment_contract_groups_by_customer(
            session,
            shipment_id=shipment.id,
            require_allocations=False,
        )
        freight_records = _freight_records_by_customer(session, shipment_id=shipment.id)
        allocations = [_allocation_from_record(record) for record in freight_records.values()]
        rows = [_allocation_to_input(allocation) for allocation in allocations]
        blockers = _persisted_official_gate_blockers(rows, shipment_groups)
        can_generate = not blockers and can_generate_official_multi_customer_exports(rows)

        return PersistedOfficialGateResult(
            shipment_id=shipment.id,
            shipment_no=shipment.shipment_no,
            can_generate_official_exports=can_generate,
            expected_customer_count=len(shipment_groups),
            allocation_count=len(allocations),
            confirmed_count=sum(1 for allocation in allocations if allocation.confirmed),
            allocations=allocations,
            blockers=blockers,
        )


def _validate_rows(rows: list[CustomerAllocationInput]) -> None:
    if not rows:
        raise CustomerFreightAllocationPersistenceError("At least one customer freight allocation row is required")

    customer_ids: set[str] = set()
    for row in rows:
        if row.customer_id in customer_ids:
            raise CustomerFreightAllocationPersistenceError(
                f"Duplicate customer freight allocation row for customer {row.customer_id}"
            )
        customer_ids.add(row.customer_id)

        if not row.contract_ids:
            raise CustomerFreightAllocationPersistenceError(
                f"contract_ids is required for customer {row.customer_id}"
            )
        if len(set(row.contract_ids)) != len(row.contract_ids):
            raise CustomerFreightAllocationPersistenceError(
                f"contract_ids must be unique for customer {row.customer_id}"
            )

        _require_positive(row.package_count, "package_count", customer_id=row.customer_id)
        _require_positive(row.cbm, "cbm", customer_id=row.customer_id)
        _require_positive(row.space, "space", customer_id=row.customer_id)
        _require_non_negative(
            row.freight_allocation,
            "freight_allocation",
            customer_id=row.customer_id,
        )


def _money(value: Decimal) -> Decimal:
    return value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _cbm(value: Decimal) -> Decimal:
    return value.quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP)


def _share(value: Decimal) -> Decimal:
    return value.quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP)


def _require_positive(value: Decimal | None, label: str, *, customer_id: str) -> None:
    if value is None:
        raise CustomerFreightAllocationPersistenceError(f"{label} is required for customer {customer_id}")
    if value <= 0:
        raise CustomerFreightAllocationPersistenceError(f"{label} must be greater than zero for customer {customer_id}")


def _require_non_negative(value: Decimal | None, label: str, *, customer_id: str) -> None:
    if value is None:
        raise CustomerFreightAllocationPersistenceError(f"{label} is required for customer {customer_id}")
    if value < 0:
        raise CustomerFreightAllocationPersistenceError(f"{label} cannot be negative for customer {customer_id}")


def _shipment_contract_groups_by_customer(
    session: Session,
    *,
    shipment_id: str,
    require_allocations: bool = True,
) -> dict[str, set[str]]:
    records = session.scalars(
        select(ShipmentAllocationRecord).where(ShipmentAllocationRecord.shipment_id == shipment_id)
    )
    groups: dict[str, set[str]] = {}
    for record in records:
        groups.setdefault(record.customer_id, set()).add(record.contract_id)

    if require_allocations and not groups:
        raise CustomerFreightAllocationPersistenceError(
            "Shipment must have shipment allocations before customer freight allocation"
        )
    return groups


def _validate_rows_match_shipment_allocations(
    rows: list[CustomerAllocationInput],
    shipment_groups: dict[str, set[str]],
) -> None:
    row_groups = {row.customer_id: set(row.contract_ids) for row in rows}
    if row_groups != shipment_groups:
        raise CustomerFreightAllocationPersistenceError(
            "Customer freight allocation rows must match shipment allocations"
        )


def _freight_records_by_customer(
    session: Session,
    *,
    shipment_id: str,
) -> dict[str, CustomerFreightAllocationRecord]:
    records = list(
        session.scalars(
            select(CustomerFreightAllocationRecord)
            .where(CustomerFreightAllocationRecord.shipment_id == shipment_id)
            .order_by(CustomerFreightAllocationRecord.customer_id)
        )
    )
    by_customer: dict[str, CustomerFreightAllocationRecord] = {}
    for record in records:
        if record.customer_id in by_customer:
            raise CustomerFreightAllocationPersistenceError(
                f"Multiple customer freight allocation rows exist for customer {record.customer_id}"
            )
        by_customer[record.customer_id] = record
    return by_customer


def _update_record_from_row(
    record: CustomerFreightAllocationRecord,
    *,
    shipment_id: str,
    row: CustomerAllocationInput,
) -> None:
    if (
        row.package_count is None
        or row.cbm is None
        or row.space is None
        or row.freight_allocation is None
    ):
        raise CustomerFreightAllocationPersistenceError(
            "Confirmed customer freight allocation rows require packages, CBM, space, and freight"
        )

    record.shipment_id = shipment_id
    record.customer_id = row.customer_id
    record.contract_ids = sorted(row.contract_ids)
    record.package_count = row.package_count
    record.cbm = row.cbm
    record.space = row.space
    record.freight_allocation = row.freight_allocation
    record.confirmed = row.confirmed
    record.remarks = row.remarks


def _allocation_from_record(record: CustomerFreightAllocationRecord) -> CustomerFreightAllocation:
    return CustomerFreightAllocation(
        id=record.id,
        shipment_id=record.shipment_id,
        customer_id=record.customer_id,
        contract_ids=list(record.contract_ids),
        package_count=record.package_count,
        cbm=record.cbm,
        space=record.space,
        freight_allocation=record.freight_allocation,
        confirmed=record.confirmed,
        remarks=record.remarks,
    )


def _allocation_to_input(allocation: CustomerFreightAllocation) -> CustomerAllocationInput:
    return CustomerAllocationInput(
        customer_id=allocation.customer_id,
        contract_ids=allocation.contract_ids,
        package_count=allocation.package_count,
        cbm=allocation.cbm,
        space=allocation.space,
        freight_allocation=allocation.freight_allocation,
        confirmed=allocation.confirmed,
        remarks=allocation.remarks,
    )


def _persisted_official_gate_blockers(
    rows: list[CustomerAllocationInput],
    shipment_groups: dict[str, set[str]],
) -> list[str]:
    if not shipment_groups:
        return ["Shipment allocations are required"]
    if not rows:
        return ["Customer freight allocations are required"]

    blockers: list[str] = []
    row_groups = {row.customer_id: set(row.contract_ids) for row in rows}
    if row_groups != shipment_groups:
        blockers.append("Customer freight allocation rows must match shipment allocations")

    unconfirmed_customers = sorted(row.customer_id for row in rows if not row.confirmed)
    if unconfirmed_customers:
        blockers.append(
            f"Customer freight allocations must be confirmed for customers: {unconfirmed_customers}"
        )

    invalid_customers = sorted(
        row.customer_id
        for row in rows
        if row.package_count is None
        or row.package_count <= 0
        or row.cbm is None
        or row.cbm <= 0
        or row.space is None
        or row.space <= 0
        or row.freight_allocation is None
        or row.freight_allocation < 0
    )
    if invalid_customers:
        blockers.append(
            "Customer freight allocations must have valid package count, CBM, space, "
            f"and freight allocation for customers: {invalid_customers}"
        )

    return blockers


def _record_snapshot(record: CustomerFreightAllocationRecord) -> dict[str, object]:
    return {
        "id": record.id,
        "shipment_id": record.shipment_id,
        "customer_id": record.customer_id,
        "contract_ids": list(record.contract_ids),
        "package_count": str(record.package_count),
        "cbm": str(record.cbm),
        "space": str(record.space),
        "freight_allocation": str(record.freight_allocation),
        "confirmed": record.confirmed,
        "remarks": record.remarks,
    }


def _allocation_snapshot(allocation: CustomerFreightAllocation) -> dict[str, object]:
    return {
        "id": allocation.id,
        "shipment_id": allocation.shipment_id,
        "customer_id": allocation.customer_id,
        "contract_ids": list(allocation.contract_ids),
        "package_count": str(allocation.package_count),
        "cbm": str(allocation.cbm),
        "space": str(allocation.space),
        "freight_allocation": str(allocation.freight_allocation),
        "confirmed": allocation.confirmed,
        "remarks": allocation.remarks,
    }


def _replacement_audit_event(
    *,
    shipment: ShipmentRecord,
    before: list[dict[str, object]],
    allocations: list[CustomerFreightAllocation],
    actor_account_id: str,
    now: str,
    confirmed_count: int,
    can_generate_official_exports: bool,
    manual_review_evidence: ManualReviewEvidenceReference,
) -> AuditEvent:
    customer_ids = [allocation.customer_id for allocation in allocations]
    after = [_allocation_snapshot(allocation) for allocation in allocations]
    return record_audit_event(
        AuditEventInput(
            actor_account_id=actor_account_id,
            action="shipment.customer_freight_allocations_replaced",
            object_type="shipment",
            object_id=shipment.id,
            before={"allocations": before},
            after={"allocations": after},
            metadata={
                "shipment_id": shipment.id,
                "shipment_no": shipment.shipment_no,
                "customer_ids": customer_ids,
                "allocation_count": len(allocations),
                "confirmed_count": confirmed_count,
                "can_generate_official_exports": can_generate_official_exports,
                "manual_review_evidence": manual_review_evidence.model_dump(mode="json"),
            },
        ),
        now=now,
    )


def _new_id(prefix: str, *, max_length: int = 36) -> str:
    return new_compact_id(prefix, max_length=max_length)
