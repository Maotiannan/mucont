from __future__ import annotations

from copy import deepcopy
from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any, Literal

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from mu_contract_api.core.database import session_scope
from mu_contract_api.core.ids import new_compact_id
from mu_contract_api.modules.orders.models import PurchaseOrderLineRecord, PurchaseOrderRecord
from mu_contract_api.modules.platform.audit import record_audit_event
from mu_contract_api.modules.platform.repository import persist_audit_event
from mu_contract_api.modules.platform.schemas import AuditEventInput
from mu_contract_api.modules.real_flow.errors import BusinessPiValidationError
from mu_contract_api.modules.real_flow.models import BusinessPiRecord
from mu_contract_api.modules.real_flow.pi_price_propagation import (
    PiLinePriceChange,
    pi_line_price_editability,
    published_pi_line_ids,
)
from mu_contract_api.modules.real_flow.renderers import compute_pi_snapshot
from mu_contract_api.modules.real_flow.schemas import (
    BusinessPiDraftInput,
    BusinessPiLinePriceUpdate,
    BusinessPiLinePriceUpdateResult,
)
from mu_contract_api.modules.shipments.invoice_batches import mark_invoice_batch_dirty
from mu_contract_api.modules.shipments.models import (
    InvoiceBatchRecord,
    InvoiceDraftLineRecord,
    ShipmentAllocationRecord,
    ShipmentWorklistRowRecord,
)
from mu_contract_api.modules.shipments.workflow_locks import lock_invoice_batch, lock_shipment, lock_worklist_rows

PriceKind = Literal["sales", "purchase"]
PRICE_ORIGIN_KEY = "pi_price_origin"
LINKED_TO_PI = "linked_to_pi"
MANUAL_OVERRIDE = "manual_override"
MONEY = Decimal("0.01")
PRICE = Decimal("0.0001")
STAGE_PURCHASE = "采购订单"
STAGE_WORKLIST = "配货"
STAGE_SHIPMENT = "出货"
STAGE_INVOICE = "发票草稿"
SALES_PRICE_KEYS = (
    "sales_unit_price",
    "salesUnitPrice",
    "quote_unit_price",
    "quoteUnitPrice",
)
PURCHASE_PRICE_KEYS = (
    "purchase_unit_price",
    "purchaseUnitPrice",
    "purchase_price",
    "purchasePrice",
)


def update_pi_line_prices(
    *,
    pi_id: str,
    line_id: str,
    payload: BusinessPiLinePriceUpdate,
    session_factory: sessionmaker[Session],
) -> BusinessPiLinePriceUpdateResult:
    requested_fields = payload.model_fields_set & {"unit_price", "purchase_unit_price"}
    if not requested_fields:
        raise BusinessPiValidationError("请至少修改销售单价或采购单价")
    if "unit_price" in requested_fields and payload.unit_price is None:
        raise BusinessPiValidationError("销售单价不能为空")

    with session_scope(session_factory) as session:
        record = _get_pi_record_for_update(session, pi_id=pi_id)
        if record is None:
            raise LookupError(f"PI {pi_id} 不存在")
        pi = BusinessPiDraftInput.model_validate(record.pi_payload)
        line_index = next(
            (index for index, line in enumerate(pi.lines) if (line.line_id or "").strip() == line_id.strip()),
            None,
        )
        if line_index is None:
            raise LookupError(f"PI 行 {line_id} 不存在")
        old_line = pi.lines[line_index]
        next_line = old_line
        if "unit_price" in requested_fields and payload.unit_price is not None:
            next_line = next_line.model_copy(
                update={
                    "unit_price": payload.unit_price,
                    "amount": _money(next_line.order_quantity * payload.unit_price),
                }
            )
        if "purchase_unit_price" in requested_fields:
            next_line = next_line.model_copy(update={"purchase_unit_price": payload.purchase_unit_price})

        old_prices = {
            "sales": _price(old_line.unit_price),
            "purchase": _effective_purchase_price(old_line.unit_price, old_line.purchase_unit_price),
        }
        next_prices = {
            "sales": _price(next_line.unit_price),
            "purchase": _effective_purchase_price(next_line.unit_price, next_line.purchase_unit_price),
        }
        changes = {
            kind: (old_prices[kind], next_prices[kind])
            for kind in ("sales", "purchase")
            if old_prices[kind] != next_prices[kind]
        }
        if not changes:
            from mu_contract_api.modules.real_flow.service import get_pi_record

            return BusinessPiLinePriceUpdateResult(
                record=get_pi_record(pi_id, session_factory=session_factory),
            )

        timestamp = _now()
        updated_counts, preserved_counts = propagate_linked_pi_prices_in_session(
            session,
            pi_id=pi_id,
            changes=[
                PiLinePriceChange(
                    line_id=line_id,
                    sales_unit_price=next_prices["sales"],
                    purchase_unit_price=next_prices["purchase"],
                )
            ],
            timestamp=timestamp,
        )

        next_lines = list(pi.lines)
        next_lines[line_index] = next_line
        next_pi = pi.model_copy(update={"lines": next_lines})
        before = {
            "unit_price": _price_text(old_prices["sales"]),
            "purchase_unit_price": _price_text(old_prices["purchase"]),
        }

        record.pi_payload = next_pi.model_dump(mode="json")
        record.snapshot = compute_pi_snapshot(next_pi)
        record.total_amount = str(record.snapshot["total_amount"])
        record.price_changed_since_generation = True
        record.updated_at = datetime.now(UTC).replace(tzinfo=None)

        persist_audit_event(
            session,
            record_audit_event(
                AuditEventInput(
                    actor_account_id=payload.actor_account_id,
                    action="pi.line_prices_updated",
                    object_type="business_pi_line",
                    object_id=line_id,
                    before=before,
                    after={
                        "unit_price": _price_text(next_prices["sales"]),
                        "purchase_unit_price": _price_text(next_prices["purchase"]),
                    },
                    metadata={
                        "pi_id": pi_id,
                        "updated_counts": updated_counts,
                        "preserved_manual_counts": preserved_counts,
                    },
                ),
                now=timestamp,
            ),
            record_id=new_compact_id("audit"),
        )

    from mu_contract_api.modules.real_flow.service import get_pi_record

    return BusinessPiLinePriceUpdateResult(
        record=get_pi_record(pi_id, session_factory=session_factory),
        updated_counts=updated_counts,
        preserved_manual_counts=preserved_counts,
    )


def propagate_linked_pi_prices_in_session(
    session: Session,
    *,
    pi_id: str,
    changes: list[PiLinePriceChange],
    timestamp: str | None = None,
) -> tuple[dict[str, int], dict[str, int]]:
    if not changes:
        return {}, {}
    record = _get_pi_record_for_update(session, pi_id=pi_id)
    if record is None:
        raise LookupError(f"PI {pi_id} 不存在")
    pi = BusinessPiDraftInput.model_validate(record.pi_payload)
    current_lines = {
        str(line.line_id or "").strip(): line
        for line in pi.lines
        if str(line.line_id or "").strip()
    }
    changes_by_id = {change.line_id.strip(): change for change in changes if change.line_id.strip()}
    missing_ids = sorted(set(changes_by_id) - set(current_lines))
    if missing_ids:
        raise BusinessPiValidationError("PI 行不存在：" + "、".join(missing_ids))

    _lock_price_workflows(session, set(changes_by_id))

    editability = pi_line_price_editability(
        session,
        pi_id=pi_id,
        line_ids=set(changes_by_id),
    )
    blocked = [
        result.reason or "这条 PI 明细不能修改价格"
        for line_id, result in editability.items()
        if line_id in changes_by_id and not result.editable
    ]
    if blocked:
        raise BusinessPiValidationError(blocked[0])

    updated = _stage_sets()
    preserved = _stage_sets()
    changed_at = timestamp or _now()
    for line_id, change in changes_by_id.items():
        current = current_lines[line_id]
        old_prices = {
            "sales": _price(current.unit_price),
            "purchase": _effective_purchase_price(current.unit_price, current.purchase_unit_price),
        }
        next_prices = {
            "sales": _price(change.sales_unit_price),
            "purchase": _price(change.purchase_unit_price),
        }
        field_changes = {
            kind: (old_prices[kind], next_prices[kind])
            for kind in ("sales", "purchase")
            if old_prices[kind] != next_prices[kind]
        }
        if not field_changes:
            continue
        _update_purchase_order_prices(
            session,
            source_pi_line_id=line_id,
            changes=field_changes,
            timestamp=changed_at,
            updated=updated,
            preserved=preserved,
        )
        _update_worklist_prices(
            session,
            source_pi_line_id=line_id,
            changes=field_changes,
            timestamp=changed_at,
            updated=updated,
            preserved=preserved,
        )
        _update_shipment_prices(
            session,
            source_pi_line_id=line_id,
            changes=field_changes,
            timestamp=changed_at,
            updated=updated,
            preserved=preserved,
        )
        _update_invoice_draft_prices(
            session,
            source_pi_line_id=line_id,
            changes=field_changes,
            timestamp=changed_at,
            updated=updated,
            preserved=preserved,
        )
    return _stage_counts(updated), _stage_counts(preserved)


def _lock_price_workflows(session: Session, line_ids: set[str]) -> None:
    """Use the shipment workflow lock order before touching shared prices.

    Recheck links after the worklist lock: an allocation created during root
    discovery requires a retry, never an inverse root lock while holding stock.
    """
    def shipment_ids() -> set[str]:
        allocated = session.scalars(select(ShipmentAllocationRecord.shipment_id).join(
            ShipmentWorklistRowRecord, ShipmentWorklistRowRecord.id == ShipmentAllocationRecord.worklist_row_id
        ).where(ShipmentWorklistRowRecord.source_pi_line_id.in_(line_ids))).all()
        invoiced = session.scalars(select(InvoiceBatchRecord.shipment_id).join(
            InvoiceDraftLineRecord, InvoiceDraftLineRecord.invoice_batch_id == InvoiceBatchRecord.id
        ).where(InvoiceDraftLineRecord.source_pi_line_id.in_(line_ids))).all()
        return set(allocated) | set(invoiced)

    roots = shipment_ids()
    for shipment_id in sorted(roots):
        lock_shipment(session, shipment_id)
    batch_ids = session.scalars(select(InvoiceBatchRecord.id).where(
        InvoiceBatchRecord.shipment_id.in_(roots)).order_by(InvoiceBatchRecord.id)).all()
    for batch_id in batch_ids:
        lock_invoice_batch(session, batch_id)
    row_ids = session.scalars(select(ShipmentWorklistRowRecord.id).where(
        ShipmentWorklistRowRecord.source_pi_line_id.in_(line_ids))).all()
    lock_worklist_rows(session, row_ids)
    if not shipment_ids().issubset(roots):
        raise BusinessPiValidationError("配货出货关系已变化，请刷新后重试 PI 改价")


def ensure_pi_discount_edit_allowed(
    record: BusinessPiRecord,
    old_payload: dict[str, Any],
    next_payload: dict[str, Any],
    *,
    session: Session,
) -> bool:
    old_discount = _price(old_payload.get("discount_amount"))
    next_discount = _price(next_payload.get("discount_amount"))
    if old_discount == next_discount:
        return False
    line_ids = [
        str(line.get("line_id") or line.get("lineId") or "").strip()
        for line in next_payload.get("lines", [])
        if isinstance(line, dict)
    ]
    if published_pi_line_ids(
        session,
        pi_id=record.id,
        line_ids=[line_id for line_id in line_ids if line_id],
    ):
        raise BusinessPiValidationError("这份 PI 已生成正式发票，不能修改折扣")
    return _pi_has_purchase_lines(session, pi_id=record.id)


def linked_pi_price_origin(
    *,
    sales_price: Decimal | str | None,
    purchase_price: Decimal | str | None,
    updated_at: str,
) -> dict[str, dict[str, str]]:
    return {
        "sales": _origin_entry(LINKED_TO_PI, _price(sales_price), updated_at=updated_at),
        "purchase": _origin_entry(LINKED_TO_PI, _price(purchase_price), updated_at=updated_at),
    }


def mark_snapshot_price_manual(
    snapshot: dict[str, Any] | None,
    *,
    kind: PriceKind,
    current_value: Decimal | str | None,
    updated_at: str | None = None,
) -> dict[str, Any]:
    next_snapshot = deepcopy(snapshot if isinstance(snapshot, dict) else {})
    origin = _origin_map(next_snapshot)
    current = origin.get(kind) if isinstance(origin.get(kind), dict) else {}
    last_linked = _optional_price(current.get("last_linked_value"))
    if last_linked is None:
        last_linked = _price(current_value)
    origin[kind] = _origin_entry(
        MANUAL_OVERRIDE,
        last_linked,
        updated_at=updated_at or _now(),
    )
    next_snapshot[PRICE_ORIGIN_KEY] = origin
    return next_snapshot


def _update_purchase_order_prices(
    session: Session,
    *,
    source_pi_line_id: str,
    changes: dict[str, tuple[Decimal, Decimal]],
    timestamp: str,
    updated: dict[str, set[str]],
    preserved: dict[str, set[str]],
) -> None:
    rows = session.scalars(
        select(PurchaseOrderLineRecord)
        .where(PurchaseOrderLineRecord.source_pi_line_id == source_pi_line_id)
        .with_for_update()
    ).all()
    affected_orders: set[str] = set()
    for row in rows:
        snapshot = deepcopy(row.snapshot or {})
        row_updated = False
        row_preserved = False
        for kind, (old_price, next_price) in changes.items():
            current = row.unit_price if kind == "purchase" else _snapshot_price(snapshot, kind)
            snapshot, linked = _synchronize_snapshot_price(
                snapshot,
                kind=kind,
                current_value=current,
                old_pi_value=old_price,
                next_pi_value=next_price,
                updated_at=timestamp,
            )
            if linked:
                row_updated = True
                if kind == "purchase":
                    row.unit_price = next_price
                    row.amount = _money(row.quantity * next_price)
            else:
                row_preserved = True
        row.snapshot = snapshot
        row.row_version += 1
        if row_updated:
            updated[STAGE_PURCHASE].add(row.id)
            affected_orders.add(row.purchase_order_id)
        if row_preserved:
            preserved[STAGE_PURCHASE].add(row.id)
    for order_id in affected_orders:
        order = session.scalar(
            select(PurchaseOrderRecord)
            .where(PurchaseOrderRecord.id == order_id)
            .with_for_update()
        )
        if order is None:
            continue
        order.snapshot = _synchronize_purchase_order_snapshot(
            order.snapshot,
            source_pi_line_id=source_pi_line_id,
            changes=changes,
            updated_at=timestamp,
        )
        lines = session.scalars(
            select(PurchaseOrderLineRecord)
            .where(PurchaseOrderLineRecord.purchase_order_id == order_id)
            .with_for_update()
        ).all()
        order.total_amount = _money(sum((line.amount for line in lines), Decimal(0)))
        order.snapshot = {**(order.snapshot or {}), "total_amount": str(order.total_amount)}


def _update_worklist_prices(
    session: Session,
    *,
    source_pi_line_id: str,
    changes: dict[str, tuple[Decimal, Decimal]],
    timestamp: str,
    updated: dict[str, set[str]],
    preserved: dict[str, set[str]],
) -> None:
    rows = session.scalars(
        select(ShipmentWorklistRowRecord)
        .where(ShipmentWorklistRowRecord.source_pi_line_id == source_pi_line_id)
        .with_for_update()
    ).all()
    for row in rows:
        snapshot, row_updated, row_preserved = _synchronize_snapshot_changes(
            row.snapshot,
            changes=changes,
            updated_at=timestamp,
        )
        row.snapshot = snapshot
        if row_updated or row_preserved:
            row.row_version += 1
            row.updated_at = timestamp
        if row_updated:
            updated[STAGE_WORKLIST].add(row.id)
        if row_preserved:
            preserved[STAGE_WORKLIST].add(row.id)


def _update_shipment_prices(
    session: Session,
    *,
    source_pi_line_id: str,
    changes: dict[str, tuple[Decimal, Decimal]],
    timestamp: str,
    updated: dict[str, set[str]],
    preserved: dict[str, set[str]],
) -> None:
    rows = session.scalars(
        select(ShipmentAllocationRecord)
        .join(
            ShipmentWorklistRowRecord,
            ShipmentWorklistRowRecord.id == ShipmentAllocationRecord.worklist_row_id,
        )
        .where(ShipmentWorklistRowRecord.source_pi_line_id == source_pi_line_id)
        .with_for_update(of=ShipmentAllocationRecord)
    ).all()
    for row in rows:
        snapshot, row_updated, row_preserved = _synchronize_snapshot_changes(
            row.source_snapshot,
            changes=changes,
            updated_at=timestamp,
        )
        row.source_snapshot = snapshot
        if row_updated or row_preserved:
            row.row_version += 1
        if row_updated:
            updated[STAGE_SHIPMENT].add(row.id)
        if row_preserved:
            preserved[STAGE_SHIPMENT].add(row.id)


def _update_invoice_draft_prices(
    session: Session,
    *,
    source_pi_line_id: str,
    changes: dict[str, tuple[Decimal, Decimal]],
    timestamp: str,
    updated: dict[str, set[str]],
    preserved: dict[str, set[str]],
) -> None:
    rows = session.scalars(
        select(InvoiceDraftLineRecord)
        .where(InvoiceDraftLineRecord.source_pi_line_id == source_pi_line_id)
        .with_for_update()
    ).all()
    dirty_batch_ids: set[str] = set()
    for row in rows:
        snapshot = deepcopy(row.snapshot or {})
        row_updated = False
        row_preserved = False
        for kind, (old_price, next_price) in changes.items():
            current = row.sales_unit_price if kind == "sales" else row.purchase_unit_price
            snapshot, linked = _synchronize_snapshot_price(
                snapshot,
                kind=kind,
                current_value=current,
                old_pi_value=old_price,
                next_pi_value=next_price,
                updated_at=timestamp,
            )
            if linked:
                row_updated = True
                if kind == "sales":
                    row.sales_unit_price = next_price
                else:
                    row.purchase_unit_price = next_price
            else:
                row_preserved = True
        row.snapshot = snapshot
        if row_updated or row_preserved:
            row.row_version += 1
            row.updated_at = timestamp
        if row_updated:
            updated[STAGE_INVOICE].add(row.id)
            dirty_batch_ids.add(row.invoice_batch_id)
        if row_preserved:
            preserved[STAGE_INVOICE].add(row.id)
    for batch_id in dirty_batch_ids:
        batch = session.scalar(
            select(InvoiceBatchRecord)
            .where(InvoiceBatchRecord.id == batch_id)
            .with_for_update()
        )
        if batch is not None:
            mark_invoice_batch_dirty(batch)


def _synchronize_snapshot_changes(
    source: dict[str, Any] | None,
    *,
    changes: dict[str, tuple[Decimal, Decimal]],
    updated_at: str,
) -> tuple[dict[str, Any], bool, bool]:
    snapshot = deepcopy(source if isinstance(source, dict) else {})
    row_updated = False
    row_preserved = False
    for kind, (old_price, next_price) in changes.items():
        current = _snapshot_price(snapshot, kind)
        snapshot, linked = _synchronize_snapshot_price(
            snapshot,
            kind=kind,
            current_value=current,
            old_pi_value=old_price,
            next_pi_value=next_price,
            updated_at=updated_at,
        )
        if linked:
            row_updated = True
        else:
            row_preserved = True
    return snapshot, row_updated, row_preserved


def _synchronize_purchase_order_snapshot(
    source: dict[str, Any] | None,
    *,
    source_pi_line_id: str,
    changes: dict[str, tuple[Decimal, Decimal]],
    updated_at: str,
) -> dict[str, Any]:
    snapshot = deepcopy(source if isinstance(source, dict) else {})
    for key in ("items", "lines"):
        values = snapshot.get(key)
        if not isinstance(values, list):
            continue
        next_values: list[Any] = []
        for value in values:
            if not isinstance(value, dict) or _snapshot_line_id(value) != source_pi_line_id:
                next_values.append(value)
                continue
            next_value = deepcopy(value)
            for kind, (old_price, next_price) in changes.items():
                current = _optional_price(next_value.get("unit_price")) if kind == "purchase" else None
                if current is None:
                    current = _snapshot_price(next_value, kind)
                next_value, linked = _synchronize_snapshot_price(
                    next_value,
                    kind=kind,
                    current_value=current,
                    old_pi_value=old_price,
                    next_pi_value=next_price,
                    updated_at=updated_at,
                )
                if linked and kind == "purchase":
                    next_value["unit_price"] = _price_text(next_price)
                    quantity = _optional_price(next_value.get("quantity"))
                    if quantity is not None:
                        next_value["amount"] = str(_money(quantity * next_price))
            next_values.append(next_value)
        snapshot[key] = next_values
    source_pi = snapshot.get("source_pi")
    if isinstance(source_pi, dict):
        snapshot["source_pi"] = _synchronize_purchase_order_snapshot(
            source_pi,
            source_pi_line_id=source_pi_line_id,
            changes=changes,
            updated_at=updated_at,
        )
    return snapshot


def _synchronize_snapshot_price(
    snapshot: dict[str, Any],
    *,
    kind: PriceKind,
    current_value: Decimal | str | None,
    old_pi_value: Decimal,
    next_pi_value: Decimal,
    updated_at: str,
) -> tuple[dict[str, Any], bool]:
    origin = _origin_map(snapshot)
    metadata = origin.get(kind) if isinstance(origin.get(kind), dict) else {}
    state = str(metadata.get("state") or "").strip()
    current = _optional_price(current_value)
    if state not in {LINKED_TO_PI, MANUAL_OVERRIDE}:
        state = LINKED_TO_PI if current is None or current == old_pi_value else MANUAL_OVERRIDE
    if state == MANUAL_OVERRIDE:
        last_linked = _optional_price(metadata.get("last_linked_value"))
        if last_linked is None:
            last_linked = old_pi_value
        origin[kind] = _origin_entry(MANUAL_OVERRIDE, last_linked, updated_at=updated_at)
        snapshot[PRICE_ORIGIN_KEY] = origin
        return snapshot, False

    _write_snapshot_price(snapshot, kind=kind, value=next_pi_value)
    origin[kind] = _origin_entry(LINKED_TO_PI, next_pi_value, updated_at=updated_at)
    snapshot[PRICE_ORIGIN_KEY] = origin
    return snapshot, True


def _pi_has_purchase_lines(session: Session, *, pi_id: str) -> bool:
    match = session.scalar(
        select(PurchaseOrderLineRecord.id)
        .join(PurchaseOrderRecord, PurchaseOrderRecord.id == PurchaseOrderLineRecord.purchase_order_id)
        .where(PurchaseOrderRecord.source_pi_id == pi_id)
        .limit(1)
    )
    return match is not None


def _origin_map(snapshot: dict[str, Any]) -> dict[str, Any]:
    value = snapshot.get(PRICE_ORIGIN_KEY)
    return deepcopy(value) if isinstance(value, dict) else {}


def _origin_entry(state: str, last_linked_value: Decimal, *, updated_at: str) -> dict[str, str]:
    return {
        "state": state,
        "last_linked_value": _price_text(last_linked_value),
        "updated_at": updated_at,
    }


def _write_snapshot_price(snapshot: dict[str, Any], *, kind: PriceKind, value: Decimal) -> None:
    keys = SALES_PRICE_KEYS if kind == "sales" else PURCHASE_PRICE_KEYS
    text = _price_text(value)
    for key in keys:
        snapshot[key] = text


def _snapshot_price(snapshot: dict[str, Any], kind: PriceKind) -> Decimal | None:
    keys = SALES_PRICE_KEYS if kind == "sales" else PURCHASE_PRICE_KEYS
    for key in keys:
        value = _optional_price(snapshot.get(key))
        if value is not None:
            return value
    return None


def _snapshot_line_id(snapshot: dict[str, Any]) -> str:
    for key in ("source_pi_line_id", "line_id", "lineId", "id"):
        value = str(snapshot.get(key) or "").strip()
        if value:
            return value
    return ""


def _effective_purchase_price(unit_price: Decimal, purchase_unit_price: Decimal | None) -> Decimal:
    return _price(purchase_unit_price if purchase_unit_price is not None else unit_price)


def _price(value: Decimal | str | Any | None) -> Decimal:
    parsed = _optional_price(value)
    return parsed if parsed is not None else Decimal(0).quantize(PRICE)


def _optional_price(value: Any) -> Decimal | None:
    if value is None or value == "":
        return None
    try:
        return Decimal(str(value).replace(",", "").strip()).quantize(PRICE, rounding=ROUND_HALF_UP)
    except (InvalidOperation, ValueError):
        return None


def _price_text(value: Decimal) -> str:
    return format(_price(value), ".4f")


def _money(value: Decimal) -> Decimal:
    return value.quantize(MONEY, rounding=ROUND_HALF_UP)


def _stage_sets() -> dict[str, set[str]]:
    return {
        STAGE_PURCHASE: set(),
        STAGE_WORKLIST: set(),
        STAGE_SHIPMENT: set(),
        STAGE_INVOICE: set(),
    }


def _stage_counts(stages: dict[str, set[str]]) -> dict[str, int]:
    return {stage: len(record_ids) for stage, record_ids in stages.items() if record_ids}


def _get_pi_record_for_update(session: Session, *, pi_id: str) -> BusinessPiRecord | None:
    return session.scalar(_pi_record_for_update_statement(pi_id))


def _pi_record_for_update_statement(pi_id: str):
    return (
        select(BusinessPiRecord)
        .where(BusinessPiRecord.id == pi_id)
        .with_for_update()
    )


def _now() -> str:
    return datetime.now(UTC).isoformat()
