from decimal import Decimal

from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from mu_contract_api.core.database import session_scope
from mu_contract_api.core.ids import new_compact_id
from mu_contract_api.modules.shipments.invoice_numbers import ensure_invoice_number_available
from mu_contract_api.modules.platform.audit import record_audit_event
from mu_contract_api.modules.platform.manual_reviews import ManualReviewEvidenceReference
from mu_contract_api.modules.platform.permissions import (
    ExecutionActor,
    SHIPMENT_ALLOCATE_PERMISSION,
    require_document_execution_permission,
)
from mu_contract_api.modules.platform.repository import persist_audit_event
from mu_contract_api.modules.platform.schemas import AuditEvent, AuditEventInput
from mu_contract_api.modules.shipments.manual_reviews import require_customer_visible_shipment_evidence
from mu_contract_api.modules.shipments.models import (
    DetailRecord,
    PackingSchemeRecord,
    ShipmentAllocationRecord,
    ShipmentRecord,
)
from mu_contract_api.modules.shipments.schemas import (
    DetailRow,
    DetailStatus,
    PackingScheme,
    ShipmentAllocation,
    ShipmentAllocationInput,
)
from mu_contract_api.modules.shipments.service import calculate_shipment_allocation


class ShipmentAllocationNotFoundError(LookupError):
    pass


class ShipmentAllocationConflictError(ValueError):
    pass


class ShipmentAllocationPersistenceError(ValueError):
    pass


class PersistedShipmentAllocationResult(BaseModel):
    shipment_id: str
    allocation_id: str
    allocation: ShipmentAllocation
    audit_record_id: str
    audit_event: AuditEvent


def execute_shipment_allocation(
    *,
    detail_id: str,
    packing_scheme_id: str,
    shipment_id: str,
    shipment_no: str,
    invoice_no: str | None = None,
    container_no: str | None = None,
    total_freight: Decimal | None = None,
    freight_currency: str | None = None,
    consignee: str | None = None,
    shipped_at: str | None = None,
    actual_quantity: Decimal | None = None,
    actual_cartons: Decimal | None = None,
    final_quantity_override: Decimal | None = None,
    final_cartons_override: Decimal | None = None,
    gross_weight_override: Decimal | None = None,
    net_weight_override: Decimal | None = None,
    cbm_override: Decimal | None = None,
    remarks: str | None = None,
    session_factory: sessionmaker[Session],
    actor: ExecutionActor,
    requested_by_account_id: str,
    now: str,
    manual_review_evidence_id: str | None = None,
    allocation_id: str | None = None,
    audit_record_id: str | None = None,
) -> PersistedShipmentAllocationResult:
    with session_scope(session_factory) as session:
        detail_record = session.get(DetailRecord, detail_id)
        if detail_record is None:
            raise ShipmentAllocationNotFoundError(f"Detail {detail_id} was not found")

        require_document_execution_permission(
            actor=actor,
            requested_by_account_id=requested_by_account_id,
            action=SHIPMENT_ALLOCATE_PERMISSION,
            target_customer_id=detail_record.customer_id,
            object_type="detail",
            object_id=detail_record.id,
        )

        packing_scheme_record = session.get(PackingSchemeRecord, packing_scheme_id)
        if packing_scheme_record is None:
            raise ShipmentAllocationNotFoundError(f"Packing scheme {packing_scheme_id} was not found")

        _validate_detail_and_packing_scheme(detail_record, packing_scheme_record)
        manual_review_evidence = require_customer_visible_shipment_evidence(
            session,
            evidence_id=manual_review_evidence_id,
            object_type="shipment",
            object_id=shipment_id,
        )
        shipment = _get_or_create_shipment(
            session,
            shipment_id=shipment_id,
            shipment_no=shipment_no,
            invoice_no=invoice_no,
            container_no=container_no,
            total_freight=total_freight,
            freight_currency=freight_currency,
            consignee=consignee,
            shipped_at=shipped_at,
            remarks=remarks,
        )
        # The allocation row has an immediate FK to shipments; persist newly-created shipments first.
        session.flush()
        existing_allocation = _existing_detail_allocation(
            session,
            shipment_id=shipment.id,
            detail_id=detail_record.id,
        )

        allocation = calculate_shipment_allocation(
            ShipmentAllocationInput(
                detail=_detail_row_from_record(detail_record),
                packing_scheme=_packing_scheme_from_record(packing_scheme_record),
                actual_quantity=actual_quantity,
                actual_cartons=actual_cartons,
                final_quantity_override=final_quantity_override,
                final_cartons_override=final_cartons_override,
                gross_weight_override=gross_weight_override,
                net_weight_override=net_weight_override,
                cbm_override=cbm_override,
                remarks=remarks,
            )
        )
        persisted_allocation_id = existing_allocation.id if existing_allocation is not None else allocation_id or _new_id("shipment-allocation")
        if existing_allocation is None:
            session.add(_allocation_record_from_result(persisted_allocation_id, shipment.id, allocation))
        else:
            _update_allocation_record_from_result(existing_allocation, allocation)

        persisted_audit_record_id = audit_record_id or _new_id("audit")
        audit_event = _allocation_audit_event(
            shipment=shipment,
            allocation_id=persisted_allocation_id,
            allocation=allocation,
            actor_account_id=requested_by_account_id,
            now=now,
            manual_review_evidence=manual_review_evidence,
        )
        persist_audit_event(session, audit_event, record_id=persisted_audit_record_id)

        return PersistedShipmentAllocationResult(
            shipment_id=shipment.id,
            allocation_id=persisted_allocation_id,
            allocation=allocation,
            audit_record_id=persisted_audit_record_id,
            audit_event=audit_event,
        )


def _validate_detail_and_packing_scheme(
    detail: DetailRecord,
    packing_scheme: PackingSchemeRecord,
) -> None:
    if detail.status == DetailStatus.CANCELLED.value:
        raise ShipmentAllocationPersistenceError("Cancelled details cannot be allocated to shipments")
    if not packing_scheme.is_active:
        raise ShipmentAllocationPersistenceError("Packing scheme must be active before shipment allocation")
    if packing_scheme.product_id != detail.product_id:
        raise ShipmentAllocationPersistenceError("Packing scheme product must match the detail product")


def _get_or_create_shipment(
    session: Session,
    *,
    shipment_id: str,
    shipment_no: str,
    invoice_no: str | None,
    container_no: str | None,
    total_freight: Decimal | None,
    freight_currency: str | None,
    consignee: str | None,
    shipped_at: str | None,
    remarks: str | None,
) -> ShipmentRecord:
    shipment = session.get(ShipmentRecord, shipment_id)
    if shipment is None or (invoice_no is not None and invoice_no != shipment.invoice_no):
        ensure_invoice_number_available(session, invoice_no, shipment_id=shipment_id)
    if shipment is not None:
        if shipment.shipment_no != shipment_no:
            raise ShipmentAllocationPersistenceError("Existing shipment number does not match the requested shipment")
        _apply_shipment_execution_metadata(
            shipment,
            invoice_no=invoice_no,
            container_no=container_no,
            total_freight=total_freight,
            freight_currency=freight_currency,
            consignee=consignee,
            shipped_at=shipped_at,
            remarks=remarks,
        )
        return shipment

    existing_no = session.scalar(select(ShipmentRecord).where(ShipmentRecord.shipment_no == shipment_no))
    if existing_no is not None:
        raise ShipmentAllocationConflictError(f"Shipment number {shipment_no} already exists")

    shipment = ShipmentRecord(
        id=shipment_id,
        shipment_no=shipment_no,
        invoice_no=invoice_no,
        container_no=container_no,
        total_freight=total_freight,
        freight_currency=freight_currency,
        consignee=consignee,
        status="allocated",
        shipped_at=shipped_at,
        remarks=remarks,
    )
    session.add(shipment)
    return shipment


def _apply_shipment_execution_metadata(
    shipment: ShipmentRecord,
    *,
    invoice_no: str | None,
    container_no: str | None,
    total_freight: Decimal | None,
    freight_currency: str | None,
    consignee: str | None,
    shipped_at: str | None,
    remarks: str | None,
) -> None:
    shipment.status = "allocated"
    if invoice_no is not None:
        shipment.invoice_no = invoice_no
    if container_no is not None:
        shipment.container_no = container_no
    if total_freight is not None:
        shipment.total_freight = total_freight
    if freight_currency is not None:
        shipment.freight_currency = freight_currency
    if consignee is not None:
        shipment.consignee = consignee
    if shipped_at is not None:
        shipment.shipped_at = shipped_at
    if remarks is not None:
        shipment.remarks = remarks


def _existing_detail_allocation(
    session: Session,
    *,
    shipment_id: str,
    detail_id: str,
) -> ShipmentAllocationRecord | None:
    return session.scalar(
        select(ShipmentAllocationRecord).where(
            ShipmentAllocationRecord.shipment_id == shipment_id,
            ShipmentAllocationRecord.detail_id == detail_id,
        )
    )


def _detail_row_from_record(record: DetailRecord) -> DetailRow:
    return DetailRow(
        id=record.id,
        contract_id=record.contract_id,
        customer_id=record.customer_id,
        product_id=record.product_id,
        item_no=record.item_no,
        planned_quantity=record.planned_quantity,
        unit=record.unit,
        planned_cartons=record.planned_cartons,
        status=record.status,
        snapshot=record.snapshot,
    )


def _packing_scheme_from_record(record: PackingSchemeRecord) -> PackingScheme:
    return PackingScheme(
        id=record.id,
        product_id=record.product_id,
        customer_id=record.customer_id,
        supplier_id=record.supplier_id,
        name=record.name,
        is_product_default=record.is_product_default,
        conversion_value=record.conversion_value,
        carton_unit=record.carton_unit,
        carton_length=record.carton_length,
        carton_width=record.carton_width,
        carton_height=record.carton_height,
        carton_volume=record.carton_volume,
        carton_gross_weight=record.carton_gross_weight,
        carton_net_weight=record.carton_net_weight,
    )


def _allocation_record_from_result(
    allocation_id: str,
    shipment_id: str,
    allocation: ShipmentAllocation,
) -> ShipmentAllocationRecord:
    return ShipmentAllocationRecord(
        id=allocation_id,
        shipment_id=shipment_id,
        detail_id=allocation.detail_id,
        contract_id=allocation.contract_id,
        customer_id=allocation.customer_id,
        product_id=allocation.product_id,
        packing_scheme_id=allocation.packing_scheme_id,
        item_no=allocation.item_no,
        actual_quantity=allocation.actual_quantity,
        actual_cartons=allocation.actual_cartons,
        gross_weight=allocation.gross_weight,
        net_weight=allocation.net_weight,
        cbm=allocation.cbm,
        used_overrides=allocation.used_overrides,
        remarks=allocation.remarks,
    )


def _update_allocation_record_from_result(
    record: ShipmentAllocationRecord,
    allocation: ShipmentAllocation,
) -> None:
    record.contract_id = allocation.contract_id
    record.customer_id = allocation.customer_id
    record.product_id = allocation.product_id
    record.packing_scheme_id = allocation.packing_scheme_id
    record.item_no = allocation.item_no
    record.actual_quantity = allocation.actual_quantity
    record.actual_cartons = allocation.actual_cartons
    record.gross_weight = allocation.gross_weight
    record.net_weight = allocation.net_weight
    record.cbm = allocation.cbm
    record.used_overrides = allocation.used_overrides
    record.remarks = allocation.remarks


def _allocation_audit_event(
    *,
    shipment: ShipmentRecord,
    allocation_id: str,
    allocation: ShipmentAllocation,
    actor_account_id: str,
    now: str,
    manual_review_evidence: ManualReviewEvidenceReference,
) -> AuditEvent:
    return record_audit_event(
        AuditEventInput(
            actor_account_id=actor_account_id,
            action="shipment.allocation_created",
            object_type="shipment",
            object_id=shipment.id,
            before=None,
            after={
                "allocation_id": allocation_id,
                "detail_id": allocation.detail_id,
                "actual_quantity": str(allocation.actual_quantity),
                "actual_cartons": str(allocation.actual_cartons),
            },
            metadata={
                "shipment_id": shipment.id,
                "shipment_no": shipment.shipment_no,
                "detail_id": allocation.detail_id,
                "contract_id": allocation.contract_id,
                "customer_id": allocation.customer_id,
                "product_id": allocation.product_id,
                "item_no": allocation.item_no,
                "packing_scheme_id": allocation.packing_scheme_id,
                "actual_quantity": str(allocation.actual_quantity),
                "actual_cartons": str(allocation.actual_cartons),
                "gross_weight": str(allocation.gross_weight),
                "net_weight": str(allocation.net_weight),
                "cbm": str(allocation.cbm),
                "used_overrides": allocation.used_overrides,
                "manual_review_evidence": manual_review_evidence.model_dump(mode="json"),
            },
        ),
        now=now,
    )


def _new_id(prefix: str) -> str:
    return new_compact_id(prefix)
