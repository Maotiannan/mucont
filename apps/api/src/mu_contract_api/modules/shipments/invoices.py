from decimal import Decimal

from pydantic import BaseModel
from sqlalchemy import delete, select
from sqlalchemy.orm import Session, sessionmaker

from mu_contract_api.core.database import session_scope
from mu_contract_api.core.ids import new_compact_id
from mu_contract_api.modules.platform.audit import record_audit_event
from mu_contract_api.modules.platform.manual_reviews import ManualReviewEvidenceReference
from mu_contract_api.modules.platform.permissions import (
    ExecutionActor,
    INVOICE_SET_CREATE_PERMISSION,
    require_document_execution_permission,
)
from mu_contract_api.modules.platform.repository import persist_audit_event
from mu_contract_api.modules.platform.schemas import AuditEvent, AuditEventInput
from mu_contract_api.modules.sales.models import ContractItem
from mu_contract_api.modules.shipments.manual_reviews import require_customer_visible_shipment_evidence
from mu_contract_api.modules.shipments.models import (
    DetailRecord,
    InvoiceLineRecord,
    InvoiceSet,
    PackingListLineRecord,
    PackingSchemeRecord,
    ShipmentAllocationRecord,
    ShipmentRecord,
)
from mu_contract_api.modules.shipments.schemas import (
    InvoiceHeader,
    InvoiceSetSnapshot,
    PackingScheme,
    ShipmentAllocation,
)
from mu_contract_api.modules.shipments.service import create_invoice_set_snapshot


class InvoiceSetNotFoundError(LookupError):
    pass


class InvoiceSetConflictError(ValueError):
    pass


class InvoiceSetPersistenceError(ValueError):
    pass


class PersistedInvoiceSetResult(BaseModel):
    invoice_set_id: str
    invoice_number: str
    invoice_line_count: int
    packing_list_line_count: int
    snapshot: InvoiceSetSnapshot
    audit_record_id: str
    audit_event: AuditEvent


def execute_invoice_set_creation(
    *,
    invoice_set_id: str,
    invoice_number: str,
    shipment_id: str,
    contract_id: str,
    customer_id: str,
    header: InvoiceHeader,
    session_factory: sessionmaker[Session],
    actor: ExecutionActor,
    requested_by_account_id: str,
    now: str,
    manual_review_evidence_id: str | None = None,
    contract_ids: list[str] | None = None,
    order_numbers: list[str] | None = None,
    document_invoice_number: str | None = None,
    invoice_line_ids_by_item_no: dict[str, str] | None = None,
    packing_list_line_ids_by_item_no: dict[str, str] | None = None,
    audit_record_id: str | None = None,
) -> PersistedInvoiceSetResult:
    with session_scope(session_factory) as session:
        shipment = session.get(ShipmentRecord, shipment_id)
        if shipment is None:
            raise InvoiceSetNotFoundError(f"Shipment {shipment_id} was not found")

        require_document_execution_permission(
            actor=actor,
            requested_by_account_id=requested_by_account_id,
            action=INVOICE_SET_CREATE_PERMISSION,
            target_customer_id=customer_id,
            object_type="invoice_set",
            object_id=invoice_set_id,
        )

        normalized_contract_ids = _normalized_contract_ids(contract_id, contract_ids)
        existing_invoice_set = _existing_invoice_set_for_overwrite(
            session,
            invoice_set_id=invoice_set_id,
            invoice_number=invoice_number,
            shipment_id=shipment_id,
            contract_id=contract_id,
            contract_ids=normalized_contract_ids,
            customer_id=customer_id,
        )

        allocations = _matching_allocations(
            session,
            shipment_id=shipment_id,
            contract_ids=normalized_contract_ids,
            customer_id=customer_id,
        )
        detail_by_id = _details_by_id(session, {allocation.detail_id for allocation in allocations})
        packing_scheme_by_id = _packing_schemes_by_id(
            session,
            {allocation.packing_scheme_id for allocation in allocations},
        )
        shipment_allocations = [
            _allocation_from_record(
                record,
                detail_by_id=detail_by_id,
                packing_scheme_by_id=packing_scheme_by_id,
            )
            for record in allocations
        ]
        unit_prices_by_item_no = _unit_prices_by_item_no(
            session,
            contract_ids=normalized_contract_ids,
            item_nos={allocation.item_no for allocation in allocations},
            expected_currency=header.currency,
        )
        snapshot = create_invoice_set_snapshot(
            invoice_number=invoice_number,
            contract_id=contract_id,
            customer_id=customer_id,
            header=header,
            allocations=shipment_allocations,
            unit_prices_by_item_no=unit_prices_by_item_no,
            contract_ids=normalized_contract_ids,
            order_numbers=order_numbers,
            document_invoice_number=document_invoice_number,
        )
        manual_review_evidence = require_customer_visible_shipment_evidence(
            session,
            evidence_id=manual_review_evidence_id,
            object_type="invoice_set",
            object_id=invoice_set_id,
        )

        if existing_invoice_set is None:
            invoice_set = InvoiceSet(
                id=invoice_set_id,
                invoice_number=invoice_number,
                shipment_id=shipment_id,
                contract_id=contract_id,
                customer_id=customer_id,
                status="draft",
                snapshot=snapshot.model_dump(mode="json"),
            )
            session.add(invoice_set)
        else:
            invoice_set = existing_invoice_set
            invoice_set.invoice_number = invoice_number
            invoice_set.shipment_id = shipment_id
            invoice_set.contract_id = contract_id
            invoice_set.customer_id = customer_id
            invoice_set.status = "draft"
            invoice_set.snapshot = snapshot.model_dump(mode="json")
            session.execute(delete(InvoiceLineRecord).where(InvoiceLineRecord.invoice_set_id == invoice_set.id))
            session.execute(delete(PackingListLineRecord).where(PackingListLineRecord.invoice_set_id == invoice_set.id))
        session.flush()
        _persist_invoice_lines(
            session,
            invoice_set_id=invoice_set.id,
            snapshot=snapshot,
            line_ids_by_item_no=invoice_line_ids_by_item_no or {},
        )
        _persist_packing_list_lines(
            session,
            invoice_set_id=invoice_set.id,
            snapshot=snapshot,
            line_ids_by_item_no=packing_list_line_ids_by_item_no or {},
        )

        persisted_audit_record_id = audit_record_id or _new_id("audit")
        audit_event = _invoice_set_audit_event(
            invoice_set_id=invoice_set.id,
            shipment=shipment,
            snapshot=snapshot,
            actor_account_id=requested_by_account_id,
            now=now,
            manual_review_evidence=manual_review_evidence,
        )
        persist_audit_event(session, audit_event, record_id=persisted_audit_record_id)

        return PersistedInvoiceSetResult(
            invoice_set_id=invoice_set.id,
            invoice_number=invoice_number,
            invoice_line_count=len(snapshot.invoice_lines),
            packing_list_line_count=len(snapshot.packing_list_lines),
            snapshot=snapshot,
            audit_record_id=persisted_audit_record_id,
            audit_event=audit_event,
        )


def _existing_invoice_set_for_overwrite(
    session: Session,
    *,
    invoice_set_id: str,
    invoice_number: str,
    shipment_id: str,
    contract_id: str,
    contract_ids: list[str],
    customer_id: str,
) -> InvoiceSet | None:
    by_id = session.get(InvoiceSet, invoice_set_id)
    existing_number = session.scalar(select(InvoiceSet).where(InvoiceSet.invoice_number == invoice_number))
    if existing_number is not None and existing_number.shipment_id != shipment_id:
        raise InvoiceSetConflictError(
            f"发票号 {invoice_number} 已被其他出货批次使用，不能覆盖；请换一个发票号。"
        )

    requested_contracts = set(contract_ids or [contract_id])
    existing_sets = session.scalars(
        select(InvoiceSet).where(
            InvoiceSet.shipment_id == shipment_id,
            InvoiceSet.customer_id == customer_id,
        )
    ).all()
    for existing_set in existing_sets:
        existing_contracts = set(_invoice_set_contract_ids(existing_set))
        if existing_contracts & requested_contracts:
            return existing_set

    if by_id is not None:
        if by_id.shipment_id != shipment_id:
            raise InvoiceSetConflictError(
                f"发票记录 {invoice_set_id} 属于其他出货批次，不能覆盖。"
            )
        return by_id
    if existing_number is not None:
        return existing_number
    return None


def _matching_allocations(
    session: Session,
    *,
    shipment_id: str,
    contract_ids: list[str],
    customer_id: str,
) -> list[ShipmentAllocationRecord]:
    all_allocations = list(
        session.scalars(
            select(ShipmentAllocationRecord)
            .where(ShipmentAllocationRecord.shipment_id == shipment_id)
            .order_by(ShipmentAllocationRecord.item_no, ShipmentAllocationRecord.id)
        )
    )
    if not all_allocations:
        raise InvoiceSetNotFoundError(f"No shipment allocations were found for shipment {shipment_id}")

    matching = [
        allocation
        for allocation in all_allocations
        if allocation.contract_id in contract_ids and allocation.customer_id == customer_id
    ]
    if matching:
        return matching

    if any(allocation.contract_id not in contract_ids for allocation in all_allocations):
        raise InvoiceSetPersistenceError("Shipment allocations must belong to the requested contract")
    raise InvoiceSetPersistenceError("Shipment allocations must belong to the requested customer")


def _details_by_id(session: Session, detail_ids: set[str]) -> dict[str, DetailRecord]:
    records = {
        record.id: record
        for record in session.scalars(select(DetailRecord).where(DetailRecord.id.in_(detail_ids))).all()
    }
    missing = detail_ids - set(records)
    if missing:
        raise InvoiceSetPersistenceError(f"Missing details for shipment allocations: {sorted(missing)}")
    return records


def _packing_schemes_by_id(session: Session, scheme_ids: set[str]) -> dict[str, PackingScheme]:
    records = {
        record.id: _packing_scheme_from_record(record)
        for record in session.scalars(select(PackingSchemeRecord).where(PackingSchemeRecord.id.in_(scheme_ids))).all()
    }
    missing = scheme_ids - set(records)
    if missing:
        raise InvoiceSetPersistenceError(f"Missing packing schemes for shipment allocations: {sorted(missing)}")
    return records


def _allocation_from_record(
    record: ShipmentAllocationRecord,
    *,
    detail_by_id: dict[str, DetailRecord],
    packing_scheme_by_id: dict[str, PackingScheme],
) -> ShipmentAllocation:
    detail = detail_by_id[record.detail_id]
    packing_scheme = packing_scheme_by_id[record.packing_scheme_id]
    return ShipmentAllocation(
        detail_id=record.detail_id,
        contract_id=record.contract_id,
        customer_id=record.customer_id,
        product_id=record.product_id,
        item_no=record.item_no,
        packing_scheme_id=record.packing_scheme_id,
        actual_quantity=record.actual_quantity,
        actual_cartons=record.actual_cartons,
        unit=detail.unit,
        carton_unit=packing_scheme.carton_unit,
        gross_weight=record.gross_weight,
        net_weight=record.net_weight,
        cbm=record.cbm,
        remarks=record.remarks,
        used_overrides=record.used_overrides,
    )


def _unit_prices_by_item_no(
    session: Session,
    *,
    contract_ids: list[str],
    item_nos: set[str],
    expected_currency: str,
) -> dict[str, Decimal]:
    items = list(
        session.scalars(
            select(ContractItem)
            .where(ContractItem.contract_id.in_(contract_ids), ContractItem.item_no.in_(item_nos))
            .order_by(ContractItem.item_no, ContractItem.contract_id, ContractItem.id)
        )
    )
    by_item_no: dict[str, ContractItem] = {}
    for item in items:
        by_item_no.setdefault(item.item_no, item)
    missing = item_nos - set(by_item_no)
    if missing:
        raise InvoiceSetPersistenceError(f"Missing contract item prices for: {sorted(missing)}")

    currency_mismatches = sorted(
        item.item_no for item in by_item_no.values() if item.currency != expected_currency
    )
    if currency_mismatches:
        raise InvoiceSetPersistenceError(
            f"Contract item currency must match invoice currency for: {currency_mismatches}"
        )

    return {item_no: item.unit_price for item_no, item in by_item_no.items()}


def _normalized_contract_ids(contract_id: str, contract_ids: list[str] | None) -> list[str]:
    values = [contract_id, *(contract_ids or [])]
    normalized: list[str] = []
    for value in values:
        text = str(value).strip()
        if text and text not in normalized:
            normalized.append(text)
    return normalized


def _invoice_set_contract_ids(record: InvoiceSet) -> list[str]:
    snapshot = record.snapshot or {}
    explicit = snapshot.get("contract_ids")
    if isinstance(explicit, list):
        values = [str(value).strip() for value in explicit if str(value).strip()]
        if values:
            return values
    return [record.contract_id]


def _persist_invoice_lines(
    session: Session,
    *,
    invoice_set_id: str,
    snapshot: InvoiceSetSnapshot,
    line_ids_by_item_no: dict[str, str],
) -> None:
    for line in snapshot.invoice_lines:
        session.add(
            InvoiceLineRecord(
                id=line_ids_by_item_no.get(line.item_no) or _new_id("invoice-line"),
                invoice_set_id=invoice_set_id,
                item_no=line.item_no,
                quantity=line.quantity,
                unit=line.unit,
                unit_price=line.unit_price,
                currency=line.currency,
                amount=line.amount,
            )
        )


def _persist_packing_list_lines(
    session: Session,
    *,
    invoice_set_id: str,
    snapshot: InvoiceSetSnapshot,
    line_ids_by_item_no: dict[str, str],
) -> None:
    for line in snapshot.packing_list_lines:
        session.add(
            PackingListLineRecord(
                id=line_ids_by_item_no.get(line.item_no) or _new_id("packing-list-line"),
                invoice_set_id=invoice_set_id,
                item_no=line.item_no,
                quantity=line.quantity,
                packages=line.packages,
                gross_weight=line.gross_weight,
                net_weight=line.net_weight,
                cbm=line.cbm,
            )
        )


def _invoice_set_audit_event(
    *,
    invoice_set_id: str,
    shipment: ShipmentRecord,
    snapshot: InvoiceSetSnapshot,
    actor_account_id: str,
    now: str,
    manual_review_evidence: ManualReviewEvidenceReference,
) -> AuditEvent:
    return record_audit_event(
        AuditEventInput(
            actor_account_id=actor_account_id,
            action="invoice.set_created",
            object_type="invoice_set",
            object_id=invoice_set_id,
            before=None,
            after={
                "invoice_number": snapshot.invoice_number,
                "invoice_total": str(snapshot.invoice_total),
                "invoice_line_count": len(snapshot.invoice_lines),
                "packing_list_line_count": len(snapshot.packing_list_lines),
            },
            metadata={
                "invoice_set_id": invoice_set_id,
                "invoice_number": snapshot.invoice_number,
                "shipment_id": shipment.id,
                "shipment_no": shipment.shipment_no,
                "contract_id": snapshot.contract_id,
                "contract_ids": snapshot.contract_ids,
                "customer_id": snapshot.customer_id,
                "invoice_total": str(snapshot.invoice_total),
                "item_nos": [line.item_no for line in snapshot.invoice_lines],
                "manual_review_evidence": manual_review_evidence.model_dump(mode="json"),
            },
        ),
        now=now,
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


def _new_id(prefix: str) -> str:
    return new_compact_id(prefix)
