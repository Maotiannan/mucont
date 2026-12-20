import re
from collections import Counter
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from mu_contract_api.core.database import session_scope
from mu_contract_api.core.ids import new_compact_id
from mu_contract_api.modules.customers.snapshots import inherited_customer_fields
from mu_contract_api.modules.orders.models import (
    ContractAttachmentBatchRecord,
    ContractAttachmentFileRecord,
    PurchaseOrderLineRecord,
    PurchaseOrderRecord,
)
from mu_contract_api.modules.orders.schemas import ContractAttachmentFromPurchaseOrderOutput
from mu_contract_api.modules.products.deletion_policy import DOWNSTREAM_DELETED_PRODUCT_MESSAGE
from mu_contract_api.modules.products.models import Product, ProductOverride
from mu_contract_api.modules.shipments.models import ShipmentWorklistRowRecord
from mu_contract_api.modules.shipments.worklist_identity import source_pi_sequence_for_purchase_line
from mu_contract_api.modules.shipments.worklist_product_facts import (
    WorklistProductFacts,
    resolve_worklist_product_facts,
)
from mu_contract_api.modules.shipments.schemas import (
    ShipmentWorklistListRequest,
    ShipmentWorklistListResult,
    ShipmentWorklistRow,
    ShipmentWorklistRowDuplicateRequest,
    ShipmentWorklistRowUpdateRequest,
    ShipmentWorklistStatus,
)


class ShipmentWorklistNotFoundError(LookupError):
    pass


class ShipmentWorklistValidationError(ValueError):
    pass


def create_worklist_rows_from_contract_attachment(
    *,
    draft: ContractAttachmentFromPurchaseOrderOutput,
    batch: ContractAttachmentBatchRecord,
    file_record: ContractAttachmentFileRecord | None,
    session: Session,
    now: str,
) -> list[ShipmentWorklistRow]:
    from mu_contract_api.modules.orders.service import _purchase_order_business_order_no

    rows: list[ShipmentWorklistRow] = []
    source_lines, source_orders = attachment_worklist_sources(session, draft)
    existing_source_line_ids = set(
        session.scalars(
            select(ShipmentWorklistRowRecord.source_purchase_order_line_id).where(
                ShipmentWorklistRowRecord.source_purchase_order_line_id.in_(source_lines)
            )
        )
    ) if source_lines else set()
    product_ids = {line.product_id for line in source_lines.values() if line.product_id}
    products = {
        product.id: product
        for product in (
            session.scalars(select(Product).where(Product.id.in_(product_ids))).all()
            if product_ids
            else []
        )
    }
    product_overrides = {
        override.product_id: override
        for override in (
            session.scalars(select(ProductOverride).where(ProductOverride.product_id.in_(product_ids))).all()
            if product_ids
            else []
        )
    }
    for group in draft.groups:
        for line in group.lines:
            source_line_id = str(getattr(line, "line_id", "") or "").strip()
            if source_line_id and source_line_id in existing_source_line_ids:
                continue
            source_line = source_lines.get(source_line_id)
            source_order = source_orders.get(source_line.purchase_order_id) if source_line else None
            if source_order is not None:
                order_snapshot = source_order.snapshot or {}
                purchase_order_no = source_order.purchase_order_no
                source_item_snapshot = source_line.snapshot or {}
            else:
                order_snapshot = _snapshot_lookup(draft.snapshot, "purchase_order") or draft.snapshot
                purchase_order_no = draft.purchase_order_no
                source_item_snapshot = _source_item_snapshot(line, draft.snapshot)
            ledger_defaults = _ledger_defaults_from_snapshot(order_snapshot)
            line_order_no = (
                _purchase_order_business_order_no(source_order)
                or line.order_no.strip() or ledger_defaults.get("order_no") or purchase_order_no
            )
            product_facts = resolve_worklist_product_facts(
                row_snapshot=source_item_snapshot,
                source_line=source_line,
                product=products.get(source_line.product_id or "") if source_line else None,
                product_override=product_overrides.get(source_line.product_id or "") if source_line else None,
            )
            row = _worklist_record_from_attachment_line(
                draft=draft,
                batch=batch,
                file_record=file_record,
                group=group,
                line=line,
                product_facts=product_facts,
                display_order_no=line_order_no,
                ledger_defaults=ledger_defaults,
                order_snapshot=order_snapshot,
                purchase_order_no=purchase_order_no,
                source_item_snapshot=source_item_snapshot,
                now=now,
            )
            _apply_workflow_identity(row, source_line=source_line, source_order=source_order)
            session.add(row)
            session.flush()
            if source_line_id:
                existing_source_line_ids.add(source_line_id)
            rows.append(_worklist_row_output(row, batch_name=batch.batch_name))
    return rows


def attachment_worklist_sources(session, draft):
    lines = [line for group in draft.groups for line in group.lines]
    ids = {line.line_id for line in lines if line.line_id}
    source_lines = {
        row.id: row for row in session.scalars(
            select(PurchaseOrderLineRecord).where(PurchaseOrderLineRecord.id.in_(ids))
        )
    } if ids else {}
    expected_owners = {item.line_id: item.purchase_order_id for item in draft.items if item.purchase_order_id}
    order_ids = {
        draft.purchase_order_id, *(draft.snapshot.get("purchase_order_ids") or ()),
        *expected_owners.values(), *(line.purchase_order_id for line in lines),
    } - {""}
    combined = len(order_ids) > 1 or len({line.order_no for line in lines if line.order_no}) > 1
    item_counts = Counter(line.item_no for line in lines)
    actual_owners = {source.purchase_order_id for source in source_lines.values()}
    source_orders = {
        order.id: order for order in session.scalars(
            select(PurchaseOrderRecord).where(PurchaseOrderRecord.id.in_(actual_owners))
        )
    } if actual_owners else {}
    for line in lines:
        expected = {line.purchase_order_id, expected_owners.get(line.line_id)} - {"", None}
        source = source_lines.get(line.line_id)
        if source is None:
            # Old single-order drafts may lack a persisted line relationship.
            invalid = combined or expected or item_counts[line.item_no] > 1
        else:
            invalid = (
                source.purchase_order_id not in source_orders
                or (expected and expected != {source.purchase_order_id})
                or source.purchase_order_id not in order_ids
            )
        if invalid:
            raise ShipmentWorklistValidationError(
                f"采购来源缺失或不一致，请重新从采购清单选取明细：{line.line_id} / {line.item_no}"
            )
    return source_lines, source_orders


def list_shipment_worklist_rows(
    payload: ShipmentWorklistListRequest,
    *,
    session_factory: sessionmaker[Session],
) -> ShipmentWorklistListResult:
    with session_scope(session_factory) as session:
        statement = select(ShipmentWorklistRowRecord).order_by(
            ShipmentWorklistRowRecord.created_at.desc(),
            ShipmentWorklistRowRecord.order_no,
            ShipmentWorklistRowRecord.factory,
        )
        if payload.purchase_order_id:
            statement = statement.where(ShipmentWorklistRowRecord.purchase_order_id == payload.purchase_order_id)
        if payload.source_attachment_batch_id:
            statement = statement.where(
                ShipmentWorklistRowRecord.source_attachment_batch_id == payload.source_attachment_batch_id
            )
        if payload.status:
            statement = statement.where(ShipmentWorklistRowRecord.status == payload.status.value)
        rows = session.scalars(statement).all()
        batch_names = _batch_names(session, [row.source_attachment_batch_id for row in rows])
        return ShipmentWorklistListResult(
            rows=[_worklist_row_output(row, batch_name=batch_names.get(row.source_attachment_batch_id)) for row in rows]
        )


def update_shipment_worklist_row(
    payload: ShipmentWorklistRowUpdateRequest,
    *,
    session_factory: sessionmaker[Session],
) -> ShipmentWorklistRow:
    with session_scope(session_factory) as session:
        row = session.get(ShipmentWorklistRowRecord, payload.row_id)
        if row is None:
            raise ShipmentWorklistNotFoundError(f"出货清单行 {payload.row_id} 不存在")
        if payload.order_no is not None:
            row.order_no = _required_text(payload.order_no, "ORDER NO")
        if payload.factory is not None:
            row.factory = _required_text(payload.factory, "工厂")
        if payload.product_category is not None:
            row.product_category = _required_text(payload.product_category, "产品类别")
        if payload.product_name is not None:
            row.product_name = payload.product_name.strip() or None
        if payload.estimated_packages is not None:
            _require_non_negative(payload.estimated_packages, "预估件数")
            row.estimated_packages = _quantity4(payload.estimated_packages)
        if payload.estimated_volume is not None:
            _require_non_negative(payload.estimated_volume, "预估体积")
            row.estimated_volume = _quantity6(payload.estimated_volume)
        if payload.estimated_gross_weight is not None:
            _require_non_negative(payload.estimated_gross_weight, "预估毛重")
            row.estimated_gross_weight = _quantity4(payload.estimated_gross_weight)
        if payload.estimated_net_weight is not None:
            _require_non_negative(payload.estimated_net_weight, "预估净重")
            row.estimated_net_weight = _quantity4(payload.estimated_net_weight)
        if payload.shipment_quantity is not None:
            _require_non_negative(payload.shipment_quantity, "出货数量")
            row.shipment_quantity = _quantity4(payload.shipment_quantity)
        if payload.unit is not None:
            row.unit = _required_text(payload.unit, "单位")
        if payload.actual_packages is not None:
            _require_non_negative(payload.actual_packages, "实际件数")
            row.actual_packages = _quantity4(payload.actual_packages)
        if payload.actual_volume is not None:
            _require_non_negative(payload.actual_volume, "实际体积")
            row.actual_volume = _quantity6(payload.actual_volume)
        if payload.status is not None:
            row.status = payload.status.value
        if payload.packing_list is not None:
            row.packing_list = payload.packing_list.strip() or None
        if payload.remarks is not None:
            row.remarks = payload.remarks.strip() or None
        row.updated_at = _next_timestamp(row.updated_at)
        batch_name = _batch_names(session, [row.source_attachment_batch_id]).get(row.source_attachment_batch_id)
        return _worklist_row_output(row, batch_name=batch_name)


def duplicate_shipment_worklist_row(
    payload: ShipmentWorklistRowDuplicateRequest,
    *,
    session_factory: sessionmaker[Session],
) -> ShipmentWorklistRow:
    with session_scope(session_factory) as session:
        source = session.get(ShipmentWorklistRowRecord, payload.row_id)
        if source is None:
            raise ShipmentWorklistNotFoundError(f"出货清单行 {payload.row_id} 不存在")
        new_id = payload.new_row_id or new_compact_id("shipment-worklist")
        if session.get(ShipmentWorklistRowRecord, new_id) is not None:
            raise ShipmentWorklistValidationError("新的出货清单行 ID 已存在")
        copy = ShipmentWorklistRowRecord(
            id=new_id,
            source_attachment_batch_id=source.source_attachment_batch_id,
            source_attachment_file_id=source.source_attachment_file_id,
            purchase_order_id=source.purchase_order_id,
            source_purchase_order_line_id=source.source_purchase_order_line_id,
            source_pi_line_id=source.source_pi_line_id,
            source_pi_sequence=source.source_pi_sequence,
            customer_id=source.customer_id,
            product_id=source.product_id,
            order_no=source.order_no,
            factory=source.factory,
            product_category=source.product_category,
            product_name=source.product_name,
            estimated_packages=source.estimated_packages,
            estimated_volume=source.estimated_volume,
            estimated_gross_weight=source.estimated_gross_weight,
            estimated_net_weight=source.estimated_net_weight,
            shipment_quantity=source.shipment_quantity,
            unit=source.unit,
            actual_packages=None,
            actual_volume=None,
            status=ShipmentWorklistStatus.IN_PRODUCTION.value,
            packing_list=None,
            remarks=payload.remarks.strip() if payload.remarks else source.remarks,
            created_at=_next_timestamp(source.created_at),
            updated_at=_next_timestamp(source.updated_at),
            snapshot={**(source.snapshot or {}), "copied_from_row_id": source.id},
        )
        session.add(copy)
        session.flush()
        batch_name = _batch_names(session, [copy.source_attachment_batch_id]).get(copy.source_attachment_batch_id)
        return _worklist_row_output(copy, batch_name=batch_name)


def _worklist_record_from_attachment_line(
    *,
    draft,
    batch: ContractAttachmentBatchRecord,
    file_record: ContractAttachmentFileRecord | None,
    group,
    line,
    product_facts: WorklistProductFacts,
    display_order_no: str,
    ledger_defaults: dict[str, str],
    order_snapshot: dict[str, Any],
    purchase_order_no: str,
    source_item_snapshot: dict[str, Any],
    now: str,
) -> ShipmentWorklistRowRecord:
    estimated_packages = _line_packages(line)
    if estimated_packages == 0:
        estimated_packages = _decimal(line.quantity)
    estimated_volume = _decimal(_snapshot_lookup(source_item_snapshot, "volume", "cbm", "estimated_volume"))
    estimated_gross_weight = _line_estimated_weight(
        line=line,
        snapshot=source_item_snapshot,
        keys=("estimated_gross_weight", "estimatedGrossWeight", "gross_weight", "grossWeight"),
    )
    estimated_net_weight = _line_estimated_weight(
        line=line,
        snapshot=source_item_snapshot,
        keys=("estimated_net_weight", "estimatedNetWeight", "net_weight", "netWeight"),
    )
    shipment_quantity = _decimal(line.quantity)
    unit = line.unit or group.unit or ""
    line_snapshot = _line_worklist_snapshot(
        source=source_item_snapshot,
        group=group,
        line=line,
        product_facts=product_facts,
        estimated_packages=estimated_packages,
        estimated_volume=estimated_volume,
        estimated_gross_weight=estimated_gross_weight,
        estimated_net_weight=estimated_net_weight,
    )
    return ShipmentWorklistRowRecord(
        id=new_compact_id("shipment-worklist"),
        source_attachment_batch_id=batch.id,
        source_attachment_file_id=file_record.id if file_record else None,
        purchase_order_id=str(getattr(line, "purchase_order_id", "") or "").strip() or draft.purchase_order_id,
        order_no=display_order_no,
        factory=group.factory or draft.supplier_name,
        product_category=group.product_category or group.product_name,
        product_name=product_facts.english_name or line.item_no,
        estimated_packages=_quantity4(estimated_packages),
        estimated_volume=_quantity6(estimated_volume),
        estimated_gross_weight=_quantity4(estimated_gross_weight),
        estimated_net_weight=_quantity4(estimated_net_weight),
        shipment_quantity=_quantity4(shipment_quantity),
        unit=unit,
        actual_packages=None,
        actual_volume=None,
        status=ShipmentWorklistStatus.IN_PRODUCTION.value,
        packing_list=None,
        remarks=None,
        created_at=now,
        updated_at=now,
        snapshot=_worklist_snapshot(
            draft=draft,
            group=group,
            lines=[line_snapshot],
            ledger_defaults=ledger_defaults,
            order_snapshot=order_snapshot,
            purchase_order_no=purchase_order_no,
            line=line,
            subtotal_text=line.subtotal_text or group.subtotal_text,
        ),
    )


def _apply_workflow_identity(
    row: ShipmentWorklistRowRecord,
    *,
    source_line: PurchaseOrderLineRecord | None,
    source_order: PurchaseOrderRecord | None,
) -> None:
    if source_line is None:
        return
    source_snapshot = source_line.snapshot if isinstance(source_line.snapshot, dict) else {}
    row.purchase_order_id = source_line.purchase_order_id
    row.source_purchase_order_line_id = source_line.id
    row.source_pi_line_id = source_line.source_pi_line_id
    row.source_pi_sequence = source_pi_sequence_for_purchase_line(source_line)
    row.customer_id = source_order.customer_id if source_order else None
    row.product_id = source_line.product_id
    row.pi_quantity = _quantity4(source_line.quantity)
    row.actual_quantity = _quantity4(source_line.quantity)
    row.actual_quantity_overridden = False
    row.actual_packages = row.estimated_packages
    row.actual_packages_overridden = False
    row.actual_gross_weight = row.estimated_gross_weight
    row.actual_gross_weight_overridden = False
    row.actual_net_weight = row.estimated_net_weight
    row.actual_net_weight_overridden = False
    row.actual_volume = row.estimated_volume
    row.actual_volume_overridden = False
    row.snapshot = {
        **inherited_customer_fields(source_snapshot, fallback_name=source_order.customer_name if source_order else ""),
        **(row.snapshot or {}),
        "source_purchase_order_line_id": source_line.id,
        "source_pi_line_id": source_line.source_pi_line_id,
        "source_pi_sequence": row.source_pi_sequence,
        "customer_id": source_order.customer_id if source_order else None,
        "product_id": source_line.product_id,
        "item_no": source_line.item_no,
        "purchase_order_line_snapshot": source_snapshot,
        "calculation_factors": {
            "outer_capacity": str(_decimal(_snapshot_lookup(source_snapshot, "outer_capacity") or "1")),
            "outer_gross_weight": str(_decimal(_snapshot_lookup(source_snapshot, "outer_gross_weight"))),
            "outer_net_weight": str(_decimal(_snapshot_lookup(source_snapshot, "outer_net_weight"))),
            "outer_volume": str(_decimal(_snapshot_lookup(source_snapshot, "outer_volume"))),
        },
    }


def _line_worklist_snapshot(
    *,
    source: dict[str, Any],
    group,
    line,
    product_facts: WorklistProductFacts,
    estimated_packages: Decimal,
    estimated_volume: Decimal,
    estimated_gross_weight: Decimal,
    estimated_net_weight: Decimal,
) -> dict[str, Any]:
    return {
        **source,
        "line_id": line.line_id,
        "purchase_order_id": str(getattr(line, "purchase_order_id", "") or ""),
        "purchase_order_no": str(getattr(line, "purchase_order_no", "") or ""),
        "order_no": str(getattr(line, "order_no", "") or ""),
        "product_id": line.product_id,
        "item_no": line.item_no,
        "product_name": product_facts.english_name or line.item_no,
        "english_product_name": product_facts.english_name or line.item_no,
        "chinese_product_name": product_facts.chinese_name,
        "product_category": group.product_category,
        "specification": line.specification,
        "quantity": line.quantity,
        "unit": line.unit,
        "color_detail": line.color_detail,
        "subtotal_text": line.subtotal_text,
        "moq_remark": line.moq_remark,
        "estimated_packages": _format_decimal_for_snapshot(estimated_packages),
        "estimated_volume": _format_decimal_for_snapshot(estimated_volume),
        "estimated_gross_weight": _format_decimal_for_snapshot(estimated_gross_weight),
        "estimated_net_weight": _format_decimal_for_snapshot(estimated_net_weight),
    }


def _worklist_snapshot(
    *,
    draft,
    group,
    lines: list[dict[str, Any]],
    ledger_defaults: dict[str, str],
    order_snapshot: dict[str, Any],
    purchase_order_no: str,
    line,
    subtotal_text: str,
) -> dict[str, Any]:
    if line.mark_from_master:
        ledger_defaults = {**ledger_defaults, "mark": line.mark, "mark_image_path": line.mark_image_path,
                           "mark_image_url": line.mark_image_path}
    first_line = lines[0] if lines else {}
    return {
        "source": "contract_attachment",
        "document_number": draft.document_number,
        "line_ids": [line["line_id"] for line in lines],
        "item_nos": [line["item_no"] for line in lines],
        "product_ids": [line["product_id"] for line in lines],
        "lines": lines,
        "subtotal_text": subtotal_text,
        "draft_delivery": draft.delivery.model_dump(mode="json"),
        "purchase_order_no": purchase_order_no,
        "ledger_defaults": ledger_defaults,
        "purchase_order": order_snapshot,
        "mark": ledger_defaults.get("mark", ""),
        "mark_image_url": ledger_defaults.get("mark_image_url", ""),
        "mark_image_path": ledger_defaults.get("mark_image_path", ""),
        "paid_amount": ledger_defaults.get("paid_amount", ""),
        "paid_currency": ledger_defaults.get("paid_currency", ""),
        "customer_merge_key": ledger_defaults.get("customer_merge_key", ""),
        "product_name": group.product_name,
        "english_product_name": str(first_line.get("english_product_name") or ""),
        "chinese_product_name": str(first_line.get("chinese_product_name") or ""),
        "product_category": group.product_category,
    }


def _normalize_multi_line_worklist_rows(session: Session) -> None:
    records = session.scalars(select(ShipmentWorklistRowRecord)).all()
    changed = False
    for record in records:
        lines = record.snapshot.get("lines") if isinstance(record.snapshot, dict) else None
        if not isinstance(lines, list) or len(lines) <= 1:
            continue
        normalized_rows = _split_existing_worklist_row(record, lines)
        first, *extra = normalized_rows
        _apply_worklist_record_values(record, first)
        for values in extra:
            copy = ShipmentWorklistRowRecord(
                id=new_compact_id("shipment-worklist"),
                source_attachment_batch_id=record.source_attachment_batch_id,
                source_attachment_file_id=record.source_attachment_file_id,
                purchase_order_id=values["purchase_order_id"],
                order_no=values["order_no"],
                factory=record.factory,
                product_category=record.product_category,
                product_name=record.product_name,
                estimated_packages=values["estimated_packages"],
                estimated_volume=values["estimated_volume"],
                estimated_gross_weight=values["estimated_gross_weight"],
                estimated_net_weight=values["estimated_net_weight"],
                shipment_quantity=values["shipment_quantity"],
                unit=values["unit"],
                actual_packages=values["actual_packages"],
                actual_volume=values["actual_volume"],
                status=record.status,
                packing_list=record.packing_list,
                remarks=record.remarks,
                created_at=record.created_at,
                updated_at=record.updated_at,
                snapshot=values["snapshot"],
            )
            session.add(copy)
        changed = True
    if changed:
        session.flush()


def _split_existing_worklist_row(record: ShipmentWorklistRowRecord, lines: list[Any]) -> list[dict[str, Any]]:
    line_records = [line for line in lines if isinstance(line, dict)]
    total_quantity = _decimal(record.shipment_quantity)
    total_packages = _decimal(record.estimated_packages)
    total_volume = _decimal(record.estimated_volume)
    total_gross_weight = _decimal(record.estimated_gross_weight)
    total_net_weight = _decimal(record.estimated_net_weight)
    actual_packages_total = _decimal(record.actual_packages) if record.actual_packages is not None else None
    actual_volume_total = _decimal(record.actual_volume) if record.actual_volume is not None else None
    values: list[dict[str, Any]] = []
    for line in line_records:
        quantity = _decimal(_snapshot_lookup(line, "quantity")) or total_quantity
        ratio = (quantity / total_quantity) if total_quantity > 0 else Decimal("0")
        estimated_packages = _decimal(_snapshot_lookup(line, "estimated_packages")) or _decimal(
            _packages_from_text(str(_snapshot_lookup(line, "subtotal_text") or ""))
        )
        if estimated_packages == 0:
            estimated_packages = (total_packages * ratio) if total_packages > 0 else quantity
        estimated_volume = _decimal(_snapshot_lookup(line, "estimated_volume"))
        if estimated_volume == 0:
            estimated_volume = (total_volume * ratio) if total_volume > 0 else Decimal("0")
        estimated_gross_weight = _decimal(_snapshot_lookup(line, "estimated_gross_weight", "gross_weight", "grossWeight"))
        if estimated_gross_weight == 0:
            estimated_gross_weight = (total_gross_weight * ratio) if total_gross_weight > 0 else Decimal("0")
        estimated_net_weight = _decimal(_snapshot_lookup(line, "estimated_net_weight", "net_weight", "netWeight"))
        if estimated_net_weight == 0:
            estimated_net_weight = (total_net_weight * ratio) if total_net_weight > 0 else Decimal("0")
        actual_packages = None
        if actual_packages_total is not None:
            actual_packages = _quantity4(actual_packages_total * ratio)
        actual_volume = None
        if actual_volume_total is not None:
            actual_volume = _quantity6(actual_volume_total * ratio)
        values.append(
            {
                "estimated_packages": _quantity4(estimated_packages),
                "estimated_volume": _quantity6(estimated_volume),
                "estimated_gross_weight": _quantity4(estimated_gross_weight),
                "estimated_net_weight": _quantity4(estimated_net_weight),
                "shipment_quantity": _quantity4(quantity),
                "unit": str(line.get("unit") or record.unit),
                "actual_packages": actual_packages,
                "actual_volume": actual_volume,
                "purchase_order_id": str(line.get("purchase_order_id") or record.purchase_order_id),
                "order_no": str(line.get("order_no") or record.order_no),
                "snapshot": {
                    **(record.snapshot or {}),
                    "line_ids": [line.get("line_id", "")],
                    "item_nos": [line.get("item_no", "")],
                    "product_ids": [line.get("product_id", "")],
                    "lines": [line],
                    "split_from_row_id": record.id,
                },
            }
        )
    return values or [
        {
            "estimated_packages": record.estimated_packages,
            "estimated_volume": record.estimated_volume,
            "estimated_gross_weight": record.estimated_gross_weight,
            "estimated_net_weight": record.estimated_net_weight,
            "shipment_quantity": record.shipment_quantity,
            "unit": record.unit,
            "actual_packages": record.actual_packages,
            "actual_volume": record.actual_volume,
            "snapshot": record.snapshot,
        }
    ]


def _apply_worklist_record_values(record: ShipmentWorklistRowRecord, values: dict[str, Any]) -> None:
    record.purchase_order_id = values.get("purchase_order_id") or record.purchase_order_id
    record.order_no = values.get("order_no") or record.order_no
    record.estimated_packages = values["estimated_packages"]
    record.estimated_volume = values["estimated_volume"]
    record.estimated_gross_weight = values["estimated_gross_weight"]
    record.estimated_net_weight = values["estimated_net_weight"]
    record.shipment_quantity = values["shipment_quantity"]
    record.unit = values["unit"]
    record.actual_packages = values["actual_packages"]
    record.actual_volume = values["actual_volume"]
    record.snapshot = values["snapshot"]


def _worklist_row_output(row: ShipmentWorklistRowRecord, *, batch_name: str | None) -> ShipmentWorklistRow:
    snapshot = row.snapshot or {}
    source_product_deleted = snapshot.get("source_product_deleted") is True
    return ShipmentWorklistRow(
        row_id=row.id,
        source_attachment_batch_id=row.source_attachment_batch_id,
        source_attachment_batch_name=batch_name,
        source_attachment_file_id=row.source_attachment_file_id,
        purchase_order_id=row.purchase_order_id,
        order_no=row.order_no,
        factory=row.factory,
        product_category=row.product_category,
        product_name=row.product_name,
        source_product_deleted=source_product_deleted,
        source_product_deleted_message=(
            str(snapshot.get("source_product_deleted_message") or DOWNSTREAM_DELETED_PRODUCT_MESSAGE)
            if source_product_deleted
            else None
        ),
        estimated_packages=str(_quantity4(row.estimated_packages)),
        estimated_volume=str(_quantity6(row.estimated_volume)),
        estimated_gross_weight=str(_quantity4(row.estimated_gross_weight)),
        estimated_net_weight=str(_quantity4(row.estimated_net_weight)),
        shipment_quantity=str(_quantity4(row.shipment_quantity)),
        unit=row.unit,
        actual_packages=str(_quantity4(row.actual_packages)) if row.actual_packages is not None else None,
        actual_volume=str(_quantity6(row.actual_volume)) if row.actual_volume is not None else None,
        status=ShipmentWorklistStatus(row.status),
        packing_list=row.packing_list,
        remarks=row.remarks,
        created_at=row.created_at,
        updated_at=row.updated_at,
        snapshot=snapshot,
    )


def _batch_names(session: Session, batch_ids: list[str]) -> dict[str, str]:
    if not batch_ids:
        return {}
    records = session.scalars(
        select(ContractAttachmentBatchRecord).where(ContractAttachmentBatchRecord.id.in_(set(batch_ids)))
    ).all()
    return {record.id: record.batch_name for record in records}


def _line_estimated_weight(*, line: Any, snapshot: dict[str, Any], keys: tuple[str, ...]) -> Decimal:
    for key in keys:
        value = getattr(line, key, None)
        if value is not None and str(value).strip():
            return _decimal(value)
    return _decimal(_snapshot_lookup(snapshot, *keys))


def _source_item_snapshot(line, snapshot: dict[str, Any]) -> dict[str, Any]:
    items = _snapshot_lookup(snapshot, "items")
    if not isinstance(items, list):
        return {}
    exact = [item for item in items if isinstance(item, dict) and item.get("line_id") == line.line_id]
    if not exact:
        exact = [item for item in items if isinstance(item, dict) and item.get("item_no") == line.item_no]
    if len(exact) != 1:
        return {}
    item = exact[0]
    nested = item.get("snapshot")
    return {**nested, **item} if isinstance(nested, dict) else dict(item)


def _line_packages(line) -> Decimal:
    package_count = _packages_from_text(line.subtotal_text)
    if package_count:
        return package_count
    return _decimal(_snapshot_lookup(_source_line_mapping(line), "estimated_packages", "packages", "cartons"))


def _source_line_mapping(line) -> dict[str, Any]:
    return {
        "line_id": line.line_id,
        "product_id": line.product_id,
        "item_no": line.item_no,
        "quantity": line.quantity,
        "unit": line.unit,
        "subtotal_text": line.subtotal_text,
    }


def _packages_from_text(value: str | None) -> Decimal:
    if not value:
        return Decimal("0")
    match = re.search(r"[-+]?\d+(?:\.\d+)?", value.replace(",", ""))
    if not match:
        return Decimal("0")
    return _decimal(match.group(0))


def _format_decimal_for_snapshot(value: Decimal) -> str:
    normalized = _decimal(value)
    text = format(normalized.normalize(), "f")
    return text if "." not in text else text.rstrip("0").rstrip(".")


def _snapshot_lookup(snapshot: Any, *keys: str) -> Any:
    if isinstance(snapshot, dict):
        for key in keys:
            if key in snapshot:
                return snapshot[key]
        for value in snapshot.values():
            nested = _snapshot_lookup(value, *keys)
            if nested is not None:
                return nested
    if isinstance(snapshot, list):
        for value in snapshot:
            nested = _snapshot_lookup(value, *keys)
            if nested is not None:
                return nested
    return None


def _ledger_defaults_from_snapshot(snapshot: dict[str, Any]) -> dict[str, str]:
    source = _snapshot_lookup(snapshot, "ledger_defaults")
    defaults: dict[str, str] = {}
    if isinstance(source, dict):
        defaults.update({str(key): str(value).strip() for key, value in source.items() if str(value).strip()})
    aliases = {
        "order_no": ("order_no", "orderNo"),
        "customer_merge_key": ("customer_merge_key", "customerMergeKey"),
        "customer_id": ("customer_id", "customerId"),
        "customer_name": ("customer_name", "customerName"),
        "customer_address": ("customer_address", "customerAddress"),
        "customer_phone": ("customer_phone", "customerPhone"),
        "consignee": ("consignee",),
        "mark": ("mark", "mark_text", "markText"),
        "mark_image_url": ("mark_image_url", "markImageUrl"),
        "mark_image_path": ("mark_image_path", "markImagePath"),
        "trade_terms": ("trade_terms", "tradeTerms"),
        "payment_terms": ("payment_terms", "paymentTerms"),
        "shipment": ("shipment",),
        "destination_port": ("destination_port", "destinationPort"),
        "paid_amount": ("paid_amount", "paidAmount"),
        "paid_currency": ("paid_currency", "paidCurrency"),
    }
    for canonical, keys in aliases.items():
        for key in keys:
            value = _snapshot_lookup(snapshot, key)
            if value is not None and str(value).strip():
                defaults[canonical] = str(value).strip()
                break
    if not defaults.get("mark_image_path") and defaults.get("mark_image_url"):
        defaults["mark_image_path"] = defaults["mark_image_url"]
    return defaults


def _sum_decimals(values) -> Decimal:
    total = Decimal("0")
    for value in values:
        total += _decimal(value)
    return total


def _decimal(value: Any) -> Decimal:
    if value is None:
        return Decimal("0")
    if isinstance(value, Decimal):
        return value
    try:
        return Decimal(str(value).strip() or "0")
    except (InvalidOperation, ValueError):
        return Decimal("0")


def _quantity4(value: Decimal) -> Decimal:
    return _decimal(value).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)


def _quantity6(value: Decimal) -> Decimal:
    return _decimal(value).quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP)


def _require_non_negative(value: Decimal, label: str) -> None:
    if value < 0:
        raise ShipmentWorklistValidationError(f"{label}不能小于 0")


def _required_text(value: str, label: str) -> str:
    normalized = value.strip()
    if not normalized:
        raise ShipmentWorklistValidationError(f"{label}不能为空")
    return normalized


def _next_timestamp(value: str) -> str:
    return datetime.now(UTC).isoformat()
