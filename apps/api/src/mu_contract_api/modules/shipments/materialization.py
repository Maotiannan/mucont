from decimal import Decimal
from typing import Any

from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from mu_contract_api.core.database import session_scope
from mu_contract_api.core.ids import new_compact_id
from mu_contract_api.modules.platform.audit import record_audit_event
from mu_contract_api.modules.platform.permissions import (
    DETAILS_MATERIALIZE_PERMISSION,
    ExecutionActor,
    require_document_execution_permission,
)
from mu_contract_api.modules.platform.manual_reviews import ManualReviewEvidenceReference
from mu_contract_api.modules.platform.repository import persist_audit_event
from mu_contract_api.modules.platform.schemas import AuditEvent, AuditEventInput
from mu_contract_api.modules.sales.models import Contract, ContractItem
from mu_contract_api.modules.sales.schemas import ContractStatus, CustomerContract
from mu_contract_api.modules.shipments.manual_reviews import require_customer_visible_shipment_evidence
from mu_contract_api.modules.shipments.models import DetailRecord
from mu_contract_api.modules.shipments.schemas import DetailRow, DetailStatus

_DETAIL_READY_CONTRACT_STATUSES = {
    ContractStatus.CUSTOMER_SIGNED,
    ContractStatus.ADMIN_ACCEPTED,
    ContractStatus.COMPLETED,
}


class DetailMaterializationNotFoundError(LookupError):
    pass


class ShipmentDetailMaterializationError(ValueError):
    pass


class ContractItemForDetailInput(BaseModel):
    id: str
    contract_id: str
    product_id: str | None
    item_no: str
    quantity: Decimal
    unit: str
    unit_price: Decimal
    currency: str
    snapshot: dict[str, Any] = Field(default_factory=dict)


class DetailMaterializationResult(BaseModel):
    contract_id: str
    created_count: int
    existing_count: int
    details: list[DetailRow]
    audit_record_id: str | None = None
    audit_event: AuditEvent | None = None


def preview_details_from_contract_items(
    *,
    contract: CustomerContract,
    items: list[ContractItemForDetailInput],
    detail_ids_by_contract_item_id: dict[str, str] | None = None,
) -> list[DetailRow]:
    _ensure_contract_can_materialize(contract.status)
    if not items:
        raise ShipmentDetailMaterializationError("Contract requires contract items before planned details can be created")

    detail_ids = detail_ids_by_contract_item_id or {}
    rows: list[DetailRow] = []
    for item in items:
        if item.contract_id != contract.id:
            raise ShipmentDetailMaterializationError("Contract item must belong to the requested contract")
        rows.append(_detail_row_from_item(contract, item, detail_id=detail_ids.get(item.id) or _new_id("detail")))
    return rows


def execute_details_materialization_for_contract(
    *,
    contract_id: str,
    session_factory: sessionmaker[Session],
    actor: ExecutionActor,
    requested_by_account_id: str,
    now: str,
    manual_review_evidence_id: str | None = None,
    detail_ids_by_contract_item_id: dict[str, str] | None = None,
    audit_record_id: str | None = None,
) -> DetailMaterializationResult:
    with session_scope(session_factory) as session:
        contract_record = session.get(Contract, contract_id)
        if contract_record is None:
            raise DetailMaterializationNotFoundError(f"Contract {contract_id} was not found")

        require_document_execution_permission(
            actor=actor,
            requested_by_account_id=requested_by_account_id,
            action=DETAILS_MATERIALIZE_PERMISSION,
            target_customer_id=contract_record.customer_id,
            object_type="contract",
            object_id=contract_record.id,
        )

        contract = _contract_from_record(contract_record)
        _ensure_contract_can_materialize(contract.status)

        items = _contract_items(session, contract_id)
        if not items:
            raise ShipmentDetailMaterializationError("Contract requires contract items before planned details can be created")

        manual_review_evidence = require_customer_visible_shipment_evidence(
            session,
            evidence_id=manual_review_evidence_id,
            object_type="contract",
            object_id=contract.id,
        )

        existing_by_item_id = _existing_details_by_contract_item_id(session, contract_id)
        detail_ids = detail_ids_by_contract_item_id or {}
        result_details: list[DetailRow] = []
        created_details: list[DetailRow] = []
        existing_count = 0

        for item in items:
            item_input = _item_input_from_record(item)
            existing = existing_by_item_id.get(item.id)
            if existing is not None:
                existing_count += 1
                result_details.append(_detail_row_from_record(existing))
                continue

            detail = _detail_row_from_item(
                contract,
                item_input,
                detail_id=detail_ids.get(item.id) or _new_id("detail"),
            )
            session.add(_detail_record_from_row(detail))
            created_details.append(detail)
            result_details.append(detail)

        audit_event: AuditEvent | None = None
        persisted_audit_record_id: str | None = None
        if created_details:
            persisted_audit_record_id = audit_record_id or _new_id("audit")
            audit_event = _details_audit_event(
                contract=contract,
                details=created_details,
                actor_account_id=requested_by_account_id,
                now=now,
                existing_count=existing_count,
                manual_review_evidence=manual_review_evidence,
            )
            persist_audit_event(session, audit_event, record_id=persisted_audit_record_id)

        return DetailMaterializationResult(
            contract_id=contract_id,
            created_count=len(created_details),
            existing_count=existing_count,
            details=result_details,
            audit_record_id=persisted_audit_record_id,
            audit_event=audit_event,
        )


def _ensure_contract_can_materialize(status: ContractStatus) -> None:
    if status not in _DETAIL_READY_CONTRACT_STATUSES:
        raise ShipmentDetailMaterializationError(
            "Contract must be customer signed before planned details can be materialized"
        )


def _contract_items(session: Session, contract_id: str) -> list[ContractItem]:
    return list(
        session.scalars(
            select(ContractItem).where(ContractItem.contract_id == contract_id).order_by(ContractItem.id)
        )
    )


def _existing_details_by_contract_item_id(session: Session, contract_id: str) -> dict[str, DetailRecord]:
    records = session.scalars(select(DetailRecord).where(DetailRecord.contract_id == contract_id)).all()
    return {
        contract_item_id: record
        for record in records
        if isinstance(record.snapshot, dict)
        and isinstance(contract_item_id := record.snapshot.get("contract_item_id"), str)
    }


def _contract_from_record(record: Contract) -> CustomerContract:
    return CustomerContract(
        id=record.id,
        customer_id=record.customer_id,
        quote_version_id=record.quote_version_id,
        status=ContractStatus(record.status),
        delivery_date=record.delivery_date,
        payment_terms=record.payment_terms,
        trade_terms=record.trade_terms,
        port=record.port,
        remarks=record.remarks,
        snapshot=record.snapshot,
    )


def _item_input_from_record(record: ContractItem) -> ContractItemForDetailInput:
    return ContractItemForDetailInput(
        id=record.id,
        contract_id=record.contract_id,
        product_id=record.product_id,
        item_no=record.item_no,
        quantity=record.quantity,
        unit=record.unit,
        unit_price=record.unit_price,
        currency=record.currency,
        snapshot=record.snapshot,
    )


def _detail_row_from_item(
    contract: CustomerContract,
    item: ContractItemForDetailInput,
    *,
    detail_id: str,
) -> DetailRow:
    return DetailRow(
        id=detail_id,
        contract_id=contract.id,
        customer_id=contract.customer_id,
        product_id=item.product_id,
        item_no=item.item_no,
        planned_quantity=item.quantity,
        unit=item.unit,
        planned_cartons=_planned_cartons(item.snapshot),
        status=DetailStatus.PLANNED.value,
        snapshot={
            "contract_item_id": item.id,
            "contract_no": contract.snapshot.get("contract_no"),
            "contract_item_snapshot": _json_ready(item.snapshot),
            "pricing_snapshot": {
                "unit_price": str(item.unit_price),
                "currency": item.currency,
            },
        },
    )


def _planned_cartons(snapshot: dict[str, Any]) -> Decimal | None:
    value = snapshot.get("planned_cartons")
    if value is None:
        return None
    return Decimal(str(value))


def _detail_record_from_row(row: DetailRow) -> DetailRecord:
    return DetailRecord(
        id=row.id,
        contract_id=row.contract_id,
        customer_id=row.customer_id,
        product_id=row.product_id,
        item_no=row.item_no,
        planned_quantity=row.planned_quantity,
        unit=row.unit,
        planned_cartons=row.planned_cartons,
        status=row.status,
        snapshot=row.snapshot,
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


def _details_audit_event(
    *,
    contract: CustomerContract,
    details: list[DetailRow],
    actor_account_id: str,
    now: str,
    existing_count: int,
    manual_review_evidence: ManualReviewEvidenceReference,
) -> AuditEvent:
    return record_audit_event(
        AuditEventInput(
            actor_account_id=actor_account_id,
            action="shipment.details_materialized",
            object_type="contract",
            object_id=contract.id,
            before={"existing_detail_count": existing_count},
            after={
                "created_detail_ids": [detail.id for detail in details],
                "created_count": len(details),
            },
            metadata={
                "contract_status": contract.status.value,
                "created_count": len(details),
                "item_nos": [detail.item_no for detail in details],
                "manual_review_evidence": manual_review_evidence.model_dump(mode="json"),
            },
        ),
        now=now,
    )


def _json_ready(value: Any) -> Any:
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, list):
        return [_json_ready(item) for item in value]
    if isinstance(value, dict):
        return {key: _json_ready(item) for key, item in value.items()}
    return value


def _new_id(prefix: str) -> str:
    return new_compact_id(prefix)
