"""Atomic carton edits: row snapshot, totals, optional product write and audit."""
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field

from mu_contract_api.core.database import session_scope
from mu_contract_api.modules.common.cartons import CartonParameters
from mu_contract_api.modules.products.carton_defaults import product_carton_defaults, write_product_carton_defaults
from mu_contract_api.modules.shipments.models import ShipmentRecord, ShipmentWorklistRowRecord
from mu_contract_api.modules.shipments.shipment_orders import (
    apply_shipment_carton_metrics, shipment_carton_context, shipment_line_save_output,
)
from mu_contract_api.modules.shipments.workflow_schemas import ShipmentLineSaveOutput, WorklistRowOutput
from mu_contract_api.modules.shipments.workflow_audit import audit_workflow_change, workflow_snapshot
from mu_contract_api.modules.shipments.workflow_state import ShipmentOrderStatus, calculate_carton_metrics
from mu_contract_api.modules.shipments.worklist_flow import (
    WorklistFlowConflictError, WorklistFlowValidationError, apply_worklist_carton_metrics, worklist_carton_context,
    worklist_carton_row_output,
)


class CartonSettingsDetailRequest(BaseModel):
    target: Literal["worklist", "shipment"]
    row_id: str = Field(min_length=1, max_length=64)


class CartonSettingsRequest(CartonSettingsDetailRequest):
    expected_version: int = Field(ge=1)
    action: Literal["save", "write_product", "read_product"] = "save"
    parameters: CartonParameters
    expected_product_digest: str | None = None
    actor_account_id: str | None = None


class CartonSettingsOutput(CartonSettingsDetailRequest):
    row_version: int
    quantity: Decimal
    parameters: CartonParameters
    product_parameters: CartonParameters | None
    product_digest: str | None
    metrics: dict[str, Decimal]
    editable: bool
    blocked_reason: str | None = None
    worklist_row: WorklistRowOutput | None = None
    shipment_line: ShipmentLineSaveOutput | None = None


def carton_settings(payload, *, session_factory, mode: Literal["detail", "preview", "save"]):
    with session_scope(session_factory) as session:
        writing = mode == "save"
        if staff := session.info.get("staff"):
            from fastapi import HTTPException
            if not staff.allows(payload.target) or (writing and not staff.allows(payload.target,"write")):
                raise HTTPException(403,"无权操作外箱设置")
            if mode != "detail":
                payload = payload.model_copy(update={"actor_account_id":session.info["actor_id"]})
                if payload.action != "save" and (not staff.allows("product") or (
                        payload.action == "write_product" and not staff.allows("product","write"))):
                    raise HTTPException(403,"无权同步产品外箱设置")
        expected = payload.expected_version if writing else None
        if payload.target == "worklist":
            record, remaining, factors, usage = worklist_carton_context(session, payload.row_id, expected)
            quantity = remaining.quantity
            snapshot_field = "snapshot"
            editable = True
            metrics = {key: getattr(remaining, key) for key in ("packages", "gross_weight", "net_weight", "cbm")}
        else:
            record = shipment_carton_context(session, payload.row_id, expected)
            quantity = record.actual_quantity
            snapshot_field = "source_snapshot"
            factors = (record.source_snapshot or {}).get("calculation_factors", {})
            editable = session.get(ShipmentRecord, record.shipment_id).status == ShipmentOrderStatus.SHIPPING.value
            metrics = dict(zip(("packages", "gross_weight", "net_weight", "cbm"),
                (record.actual_cartons, record.gross_weight, record.net_weight, record.cbm)))
        snapshot = getattr(record, snapshot_field) or {}
        parameters = CartonParameters.model_validate({**{key: value for key, value in factors.items() if key in CartonParameters.model_fields},
                                                     **snapshot.get("carton_parameters", {})})
        product, digest, override = product_carton_defaults(session, record.product_id, lock=writing and payload.action != "save")
        if mode != "detail":
            if record.row_version != payload.expected_version:
                raise WorklistFlowConflictError("这行已被其他页面修改，请重新打开外箱设置")
            if not editable:
                raise WorklistFlowConflictError("出货单当前状态不允许修改外箱参数")
            if payload.action != "save":
                if product is None:
                    raise WorklistFlowValidationError("当前行没有有效的关联产品，无法同步产品库")
                if payload.expected_product_digest != digest:
                    raise WorklistFlowConflictError("产品库外箱参数已变更，请重新打开设置后再同步")
            try:
                parameters = (product if payload.action == "read_product" else payload.parameters).normalized()
                calculated = calculate_carton_metrics(quantity=quantity, conversion_value=parameters.outer_capacity,
                    package_override=None, gross_per_package=parameters.outer_gross_weight,
                    net_per_package=parameters.outer_net_weight, cbm_per_package=parameters.outer_volume)
                metrics = {key: getattr(calculated, key) for key in metrics}
                if any(value + (getattr(usage, key) if payload.target == "worklist" else 0)
                       >= (Decimal(100000000) if key == "cbm" else Decimal(10000000000))
                       for key, value in metrics.items()):
                    raise ValueError("重算后的总量超出可保存范围，请检查外箱参数")
            except ValueError as exc:
                raise WorklistFlowValidationError(str(exc)) from exc
            if writing:
                before = workflow_snapshot(record)
                previous = parameters.model_validate(snapshot.get("carton_parameters", factors)).model_dump(mode="json")
                values = parameters.model_dump(mode="json")
                setattr(record, snapshot_field, {**snapshot, "carton_parameters": values,
                    "calculation_factors": {**factors, **values}})
                if payload.target == "worklist":
                    apply_worklist_carton_metrics(session, record, calculated)
                else:
                    apply_shipment_carton_metrics(session, record, calculated)
                if payload.action == "write_product":
                    write_product_carton_defaults(session, record.product_id, parameters, override)
                audit_workflow_change(session, action="shipment.carton_settings.updated", record=record,
                    object_type="shipment_worklist_row" if payload.target == "worklist" else "shipment_line",
                    before=before, actor_account_id=payload.actor_account_id, source="carton_settings",
                    metadata={"action": payload.action, "parameters_before": previous, "parameters_after": values,
                              "product_id": record.product_id, "product_before": product.model_dump(mode="json") if product else None,
                              "product_written": payload.action == "write_product"})
                session.flush()
                product, digest, _ = product_carton_defaults(session, record.product_id)
        worklist_row = shipment_line = None
        if writing:
            if payload.target == "worklist":
                worklist_row = worklist_carton_row_output(session, record)
            else:
                row = session.get(ShipmentWorklistRowRecord, record.worklist_row_id)
                shipment_line = shipment_line_save_output(session, record, session.get(ShipmentRecord, record.shipment_id), row=row)
        return CartonSettingsOutput(target=payload.target, row_id=record.id, row_version=record.row_version,
            quantity=quantity, parameters=parameters, product_parameters=product, product_digest=digest,
            metrics=metrics, editable=editable, blocked_reason=None if editable else "出货单已进入等待发票状态",
            worklist_row=worklist_row, shipment_line=shipment_line)
