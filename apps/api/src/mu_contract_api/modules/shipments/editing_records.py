from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel, Field
from sqlalchemy import desc, select
from sqlalchemy.orm import Session, sessionmaker

from mu_contract_api.core.database import session_scope
from mu_contract_api.modules.shipments.models import ShipmentRecord

ShipmentEditingStage = Literal["shipment", "invoice"]


class ShipmentEditingRecordUpsertRequest(BaseModel):
    shipment_no: str = Field(min_length=1)
    payload: dict[str, Any] = Field(default_factory=dict)


class ShipmentEditingRecordOutput(BaseModel):
    shipment_id: str
    shipment_no: str
    stage: ShipmentEditingStage
    status: str
    payload: dict[str, Any]
    updated_at: str


class ShipmentEditingRecordResponse(BaseModel):
    record: ShipmentEditingRecordOutput | None


class ShipmentEditingRecordConflictError(ValueError):
    pass


def save_shipment_editing_record(
    *,
    stage: ShipmentEditingStage,
    shipment_id: str,
    payload: ShipmentEditingRecordUpsertRequest,
    session_factory: sessionmaker[Session],
) -> ShipmentEditingRecordOutput:
    normalized_id = shipment_id.strip()
    normalized_no = payload.shipment_no.strip()
    if not normalized_id:
        raise ValueError("出货记录 ID 不能为空")
    if not normalized_no:
        raise ValueError("出货编号不能为空")

    now = _timestamp()
    with session_scope(session_factory) as session:
        record = session.get(ShipmentRecord, normalized_id)
        if record is None:
            existing_no = session.scalar(select(ShipmentRecord).where(ShipmentRecord.shipment_no == normalized_no))
            if existing_no is not None:
                raise ShipmentEditingRecordConflictError(f"出货编号 {normalized_no} 已属于其他出货记录")
            record = ShipmentRecord(
                id=normalized_id,
                shipment_no=normalized_no,
                invoice_no=None,
                container_no=None,
                total_freight=None,
                freight_currency=None,
                consignee=None,
                status="editing",
                shipped_at=None,
                remarks=None,
                shipment_editing_payload=None,
                shipment_editing_updated_at=None,
                invoice_editing_payload=None,
                invoice_editing_updated_at=None,
            )
            session.add(record)
        elif record.shipment_no != normalized_no:
            raise ShipmentEditingRecordConflictError("出货记录 ID 与出货编号不匹配")

        _write_stage_payload(record, stage=stage, payload=payload.payload, updated_at=now)
        session.flush()
        return _editing_record_output(record, stage=stage)


def get_latest_shipment_editing_record(
    *,
    stage: ShipmentEditingStage,
    session_factory: sessionmaker[Session],
) -> ShipmentEditingRecordOutput | None:
    payload_column, updated_at_column = _stage_columns(stage)
    with session_factory() as session:
        record = session.scalar(
            select(ShipmentRecord)
            .where(payload_column.is_not(None), updated_at_column.is_not(None))
            .order_by(desc(updated_at_column), desc(ShipmentRecord.shipment_no))
            .limit(1)
        )
        if record is None:
            return None
        return _editing_record_output(record, stage=stage)


def _write_stage_payload(
    record: ShipmentRecord,
    *,
    stage: ShipmentEditingStage,
    payload: dict[str, Any],
    updated_at: str,
) -> None:
    if stage == "shipment":
        record.shipment_editing_payload = payload
        record.shipment_editing_updated_at = updated_at
        return
    record.invoice_editing_payload = payload
    record.invoice_editing_updated_at = updated_at


def _editing_record_output(
    record: ShipmentRecord,
    *,
    stage: ShipmentEditingStage,
) -> ShipmentEditingRecordOutput:
    if stage == "shipment":
        payload = record.shipment_editing_payload or {}
        updated_at = record.shipment_editing_updated_at or ""
    else:
        payload = record.invoice_editing_payload or {}
        updated_at = record.invoice_editing_updated_at or ""
    return ShipmentEditingRecordOutput(
        shipment_id=record.id,
        shipment_no=record.shipment_no,
        stage=stage,
        status=record.status,
        payload=payload,
        updated_at=updated_at,
    )


def _stage_columns(stage: ShipmentEditingStage):
    if stage == "shipment":
        return ShipmentRecord.shipment_editing_payload, ShipmentRecord.shipment_editing_updated_at
    return ShipmentRecord.invoice_editing_payload, ShipmentRecord.invoice_editing_updated_at


def _timestamp() -> str:
    return datetime.now(UTC).isoformat()
