from __future__ import annotations

from collections import defaultdict
from copy import deepcopy
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from mu_contract_api.modules.orders.models import PurchaseOrderLineRecord, PurchaseOrderRecord
from mu_contract_api.modules.shipments.models import (
    InvoiceBatchRecord,
    InvoiceDraftLineRecord,
    InvoiceFileSlotRecord,
    InvoiceLineRecord,
    InvoiceSet,
    ShipmentAllocationRecord,
    ShipmentRecord,
    ShipmentWorklistRowRecord,
)
from mu_contract_api.modules.shipments.workflow_state import (
    InvoiceEditState,
    InvoiceFileStatus,
    ShipmentOrderStatus,
)

PUBLISHED_INVOICE_PRICE_LOCK_REASON = "已生成正式发票，PI 价格已锁定"
MISSING_PRICE_LINK_REASON = "该行缺少稳定的 PI 行关联，不能安全同步价格"

_PRICE_COMPARE_IGNORED_FIELDS = {
    "amount",
    "locked",
    "locked_reason",
    "price_editable",
    "price_locked_reason",
    "purchase_unit_price",
    "unit_price",
}
_SALES_PRICE_KEYS = (
    "sales_unit_price",
    "salesUnitPrice",
    "sales_price",
    "quote_unit_price",
    "quoteUnitPrice",
)
_PURCHASE_PRICE_KEYS = (
    "purchase_unit_price",
    "purchaseUnitPrice",
    "purchase_price",
    "purchasePrice",
    "default_purchase_unit_price",
)


class PiPricePropagationError(ValueError):
    pass


@dataclass(frozen=True)
class PiLinePriceChange:
    line_id: str
    sales_unit_price: Decimal
    purchase_unit_price: Decimal


@dataclass(frozen=True)
class PricePropagationResult:
    updated_records: int


@dataclass(frozen=True)
class PriceEditability:
    editable: bool
    reason: str | None = None


@dataclass
class _PriceChainContext:
    purchase_orders: list[PurchaseOrderRecord]
    purchase_lines: list[PurchaseOrderLineRecord]
    worklist_rows: list[ShipmentWorklistRowRecord]
    allocations: list[ShipmentAllocationRecord]
    invoice_lines: list[InvoiceDraftLineRecord]


def locked_pi_price_changes(
    current_lines: list[dict[str, Any]],
    next_lines: list[dict[str, Any]],
) -> list[PiLinePriceChange]:
    next_by_id = {
        _line_id(line): line
        for line in next_lines
        if isinstance(line, dict) and _line_id(line)
    }
    changes: list[PiLinePriceChange] = []
    for current in current_lines:
        if not isinstance(current, dict) or current.get("locked") is not True:
            continue
        line_id = _line_id(current)
        next_line = next_by_id.get(line_id)
        if not line_id or next_line is None or next_line.get("enabled") is False:
            raise PiPricePropagationError("已生成采购订单的 PI 行不能删除或禁用")
        if _line_without_prices(current) != _line_without_prices(next_line):
            raise PiPricePropagationError(
                "该 PI 行已生成采购订单，已锁定为只读；正式发票生成前只允许修改外销单价和采购单价"
            )
        current_sales = _decimal(current.get("unit_price"))
        next_sales = _decimal(next_line.get("unit_price"))
        current_purchase = _effective_purchase_price(current, sales_price=current_sales)
        next_purchase = _effective_purchase_price(next_line, sales_price=next_sales)
        if current_sales == next_sales and current_purchase == next_purchase:
            continue
        changes.append(
            PiLinePriceChange(
                line_id=line_id,
                sales_unit_price=next_sales,
                purchase_unit_price=next_purchase,
            )
        )
    return changes


def pi_line_price_editability(
    session: Session,
    *,
    pi_id: str,
    line_ids: list[str] | set[str],
) -> dict[str, PriceEditability]:
    normalized_ids = {_text(line_id) for line_id in line_ids if _text(line_id)}
    if not normalized_ids:
        return {}
    context = _load_price_chain_context(session, pi_id=pi_id, line_ids=normalized_ids)
    linked_ids = {_purchase_line_source_id(line) for line in context.purchase_lines}
    blocked_ids = _published_invoice_line_ids(session, context=context)
    result: dict[str, PriceEditability] = {}
    for line_id in normalized_ids:
        if line_id not in linked_ids:
            result[line_id] = PriceEditability(editable=False, reason=MISSING_PRICE_LINK_REASON)
        elif line_id in blocked_ids:
            result[line_id] = PriceEditability(editable=False, reason=PUBLISHED_INVOICE_PRICE_LOCK_REASON)
        else:
            result[line_id] = PriceEditability(editable=True, reason=None)
    return result


def published_pi_line_ids(
    session: Session,
    *,
    pi_id: str,
    line_ids: list[str] | set[str],
) -> set[str]:
    normalized_ids = {_text(line_id) for line_id in line_ids if _text(line_id)}
    if not normalized_ids:
        return set()
    context = _load_price_chain_context(session, pi_id=pi_id, line_ids=normalized_ids)
    return normalized_ids & _published_invoice_line_ids(session, context=context)


def propagate_pi_line_prices(
    session: Session,
    *,
    pi_id: str,
    changes: list[PiLinePriceChange],
) -> PricePropagationResult:
    if not changes:
        return PricePropagationResult(updated_records=0)
    changes_by_id = {change.line_id: change for change in changes}
    context = _load_price_chain_context(session, pi_id=pi_id, line_ids=set(changes_by_id))
    linked_ids = {_purchase_line_source_id(line) for line in context.purchase_lines}
    missing_ids = sorted(set(changes_by_id) - linked_ids)
    if missing_ids:
        raise PiPricePropagationError(
            "PI 行缺少稳定的下游关联，价格未保存：" + "、".join(missing_ids)
        )
    published_ids = sorted(set(changes_by_id) & _published_invoice_line_ids(session, context=context))
    if published_ids:
        raise PiPricePropagationError(
            "以下 PI 行已生成正式发票，价格不能再修改：" + "、".join(published_ids)
        )

    updated_records = 0
    changed_order_ids: set[str] = set()
    for line in context.purchase_lines:
        line_id = _purchase_line_source_id(line)
        change = changes_by_id.get(line_id)
        if change is None:
            continue
        line.unit_price = _quantity4(change.purchase_unit_price)
        line.amount = _money(line.quantity * line.unit_price)
        line.snapshot = _snapshot_with_prices(
            line.snapshot,
            change,
            purchase_context=True,
            amount=line.amount,
        )
        changed_order_ids.add(line.purchase_order_id)
        updated_records += 1

    for order in context.purchase_orders:
        if order.id not in changed_order_ids:
            continue
        order_lines = list(
            session.scalars(
                select(PurchaseOrderLineRecord).where(
                    PurchaseOrderLineRecord.purchase_order_id == order.id
                )
            )
        )
        total_amount = sum((line.amount for line in order_lines), Decimal(0))
        order.total_amount = _money(total_amount)
        order_snapshot = deepcopy(order.snapshot if isinstance(order.snapshot, dict) else {})
        for change in changes:
            order_snapshot = _snapshot_with_prices_for_source_line(order_snapshot, change)
        order_snapshot["total_amount"] = str(order.total_amount)
        order.snapshot = order_snapshot
        updated_records += 1

    worklist_line_ids: dict[str, str] = {}
    for row in context.worklist_rows:
        line_id = _worklist_source_id(row)
        change = changes_by_id.get(line_id)
        if change is None:
            continue
        row.snapshot = _snapshot_with_prices(row.snapshot, change)
        worklist_line_ids[row.id] = line_id
        updated_records += 1

    allocation_line_ids: dict[str, str] = {}
    for allocation in context.allocations:
        line_id = worklist_line_ids.get(allocation.worklist_row_id or "") or _snapshot_line_id(
            allocation.source_snapshot
        )
        change = changes_by_id.get(line_id)
        if change is None:
            continue
        allocation.source_snapshot = _snapshot_with_prices(allocation.source_snapshot, change)
        allocation_line_ids[allocation.id] = line_id
        updated_records += 1

    changed_batch_ids: set[str] = set()
    now = datetime.now(UTC).isoformat()
    for invoice_line in context.invoice_lines:
        line_id = (
            _text(invoice_line.source_pi_line_id)
            or worklist_line_ids.get(invoice_line.source_worklist_row_id)
            or allocation_line_ids.get(invoice_line.shipment_allocation_id)
        )
        change = changes_by_id.get(line_id)
        if change is None:
            continue
        invoice_line.sales_unit_price = _quantity4(change.sales_unit_price)
        invoice_line.purchase_unit_price = _quantity4(change.purchase_unit_price)
        invoice_line.snapshot = _snapshot_with_prices(invoice_line.snapshot, change)
        invoice_line.row_version += 1
        invoice_line.updated_at = now
        changed_batch_ids.add(invoice_line.invoice_batch_id)
        updated_records += 1

    if changed_batch_ids:
        for batch in session.scalars(
            select(InvoiceBatchRecord).where(InvoiceBatchRecord.id.in_(changed_batch_ids))
        ):
            if batch.edit_state != InvoiceEditState.DIRTY.value:
                if batch.confirmed_version == batch.working_version:
                    batch.working_version += 1
                batch.edit_state = InvoiceEditState.DIRTY.value
            batch.updated_at = now
            batch.row_version += 1
            updated_records += 1
            shipment = session.get(ShipmentRecord, batch.shipment_id)
            if shipment is not None and shipment.status == ShipmentOrderStatus.COMPLETED.value:
                shipment.status = ShipmentOrderStatus.WAITING_INVOICE.value
                shipment.row_version += 1
                updated_records += 1

    session.flush()
    return PricePropagationResult(updated_records=updated_records)


def _load_price_chain_context(
    session: Session,
    *,
    pi_id: str,
    line_ids: set[str],
) -> _PriceChainContext:
    purchase_orders = list(
        session.scalars(
            select(PurchaseOrderRecord).where(PurchaseOrderRecord.source_pi_id == pi_id)
        )
    )
    order_ids = {order.id for order in purchase_orders}
    all_purchase_lines = (
        list(
            session.scalars(
                select(PurchaseOrderLineRecord).where(
                    PurchaseOrderLineRecord.purchase_order_id.in_(order_ids)
                )
            )
        )
        if order_ids
        else []
    )
    purchase_lines = [
        line for line in all_purchase_lines if _purchase_line_source_id(line) in line_ids
    ]
    purchase_line_ids = {line.id for line in purchase_lines}
    all_worklist_rows = (
        list(
            session.scalars(
                select(ShipmentWorklistRowRecord).where(
                    ShipmentWorklistRowRecord.purchase_order_id.in_(order_ids)
                )
            )
        )
        if order_ids
        else []
    )
    worklist_rows = [
        row
        for row in all_worklist_rows
        if _worklist_source_id(row) in line_ids
        or _text(row.source_purchase_order_line_id) in purchase_line_ids
    ]
    worklist_ids = {row.id for row in worklist_rows}
    allocations = (
        list(
            session.scalars(
                select(ShipmentAllocationRecord).where(
                    ShipmentAllocationRecord.worklist_row_id.in_(worklist_ids)
                )
            )
        )
        if worklist_ids
        else []
    )
    invoice_lines = list(
        session.scalars(
            select(InvoiceDraftLineRecord).where(
                InvoiceDraftLineRecord.source_pi_line_id.in_(line_ids)
            )
        )
    )
    invoice_line_ids = {line.id for line in invoice_lines}
    if worklist_ids:
        for line in session.scalars(
            select(InvoiceDraftLineRecord).where(
                InvoiceDraftLineRecord.source_worklist_row_id.in_(worklist_ids)
            )
        ):
            if line.id not in invoice_line_ids:
                invoice_lines.append(line)
                invoice_line_ids.add(line.id)
    return _PriceChainContext(
        purchase_orders=purchase_orders,
        purchase_lines=purchase_lines,
        worklist_rows=worklist_rows,
        allocations=allocations,
        invoice_lines=invoice_lines,
    )


def _published_invoice_line_ids(
    session: Session,
    *,
    context: _PriceChainContext,
) -> set[str]:
    worklist_line_ids = {row.id: _worklist_source_id(row) for row in context.worklist_rows}
    allocation_line_ids = {
        allocation.id: worklist_line_ids.get(allocation.worklist_row_id or "")
        or _snapshot_line_id(allocation.source_snapshot)
        for allocation in context.allocations
    }
    batch_line_ids: dict[str, set[str]] = defaultdict(set)
    batch_customer_line_ids: dict[tuple[str, str], set[str]] = defaultdict(set)
    for invoice_line in context.invoice_lines:
        line_id = (
            _text(invoice_line.source_pi_line_id)
            or worklist_line_ids.get(invoice_line.source_worklist_row_id)
            or allocation_line_ids.get(invoice_line.shipment_allocation_id)
        )
        if line_id:
            batch_line_ids[invoice_line.invoice_batch_id].add(line_id)
            customer_id = _text(invoice_line.customer_id)
            if customer_id:
                batch_customer_line_ids[(invoice_line.invoice_batch_id, customer_id)].add(line_id)
    batch_ids = set(batch_line_ids)
    published_batch_ids: set[str] = set()
    if batch_ids:
        published_batch_ids.update(
            batch.id
            for batch in session.scalars(
                select(InvoiceBatchRecord).where(InvoiceBatchRecord.id.in_(batch_ids))
            )
            if batch.published_version is not None
        )
    result = {
        line_id
        for batch_id in published_batch_ids
        for line_id in batch_line_ids.get(batch_id, set())
    }
    if batch_ids:
        succeeded_customer_slots = session.execute(
            select(
                InvoiceFileSlotRecord.invoice_batch_id,
                InvoiceFileSlotRecord.customer_id,
            ).where(
                InvoiceFileSlotRecord.invoice_batch_id.in_(batch_ids),
                InvoiceFileSlotRecord.customer_id.is_not(None),
                InvoiceFileSlotRecord.status == InvoiceFileStatus.SUCCEEDED.value,
            )
        ).all()
        for batch_id, customer_id in succeeded_customer_slots:
            result.update(
                batch_customer_line_ids.get((_text(batch_id), _text(customer_id)), set())
            )

    allocation_pairs: dict[tuple[str, str], set[str]] = defaultdict(set)
    for allocation in context.allocations:
        line_id = allocation_line_ids.get(allocation.id, "")
        if line_id:
            allocation_pairs[(allocation.shipment_id, allocation.item_no)].add(line_id)
    shipment_ids = {shipment_id for shipment_id, _item_no in allocation_pairs}
    if shipment_ids:
        legacy_rows = session.execute(
            select(InvoiceSet.shipment_id, InvoiceLineRecord.item_no)
            .join(InvoiceLineRecord, InvoiceLineRecord.invoice_set_id == InvoiceSet.id)
            .where(InvoiceSet.shipment_id.in_(shipment_ids))
        ).all()
        for shipment_id, item_no in legacy_rows:
            result.update(allocation_pairs.get((_text(shipment_id), _text(item_no)), set()))
    return result


def _snapshot_with_prices(
    snapshot: Any,
    change: PiLinePriceChange,
    *,
    purchase_context: bool = False,
    amount: Decimal | None = None,
) -> dict[str, Any]:
    result = deepcopy(snapshot if isinstance(snapshot, dict) else {})
    sales_text = str(_quantity4(change.sales_unit_price))
    purchase_text = str(_quantity4(change.purchase_unit_price))
    _set_price_aliases(result, _SALES_PRICE_KEYS, sales_text)
    _set_price_aliases(result, _PURCHASE_PRICE_KEYS, purchase_text)
    if purchase_context:
        result["unit_price"] = purchase_text
        if amount is not None:
            result["amount"] = str(_money(amount))
    nested = result.get("purchase_order_line_snapshot")
    if isinstance(nested, dict):
        result["purchase_order_line_snapshot"] = _snapshot_with_prices(
            nested,
            change,
            purchase_context=True,
        )
    return result


def _snapshot_with_prices_for_source_line(
    snapshot: dict[str, Any],
    change: PiLinePriceChange,
) -> dict[str, Any]:
    result = deepcopy(snapshot)
    for key in ("items", "lines"):
        values = result.get(key)
        if not isinstance(values, list):
            continue
        result[key] = [
            _snapshot_with_prices(value, change, purchase_context=True)
            if isinstance(value, dict) and _snapshot_line_id(value) == change.line_id
            else value
            for value in values
        ]
    source_pi = result.get("source_pi")
    if isinstance(source_pi, dict):
        result["source_pi"] = _snapshot_with_prices_for_source_line(source_pi, change)
    return result


def _set_price_aliases(snapshot: dict[str, Any], keys: tuple[str, ...], value: str) -> None:
    snapshot[keys[0]] = value
    for key in keys[1:]:
        if key in snapshot:
            snapshot[key] = value


def _line_without_prices(line: dict[str, Any]) -> dict[str, Any]:
    normalized = deepcopy(line)
    for field in _PRICE_COMPARE_IGNORED_FIELDS:
        normalized.pop(field, None)
    normalized["enabled"] = normalized.get("enabled") is not False
    english_specification = (
        _text(normalized.get("english_specification"))
        or _text(normalized.get("specification"))
        or _text(normalized.get("display_specification"))
    )
    normalized["specification"] = english_specification
    normalized["display_specification"] = english_specification
    normalized["english_specification"] = english_specification
    english_unit = _text(normalized.get("english_unit")) or _text(normalized.get("unit"))
    normalized["unit"] = english_unit
    normalized["english_unit"] = english_unit
    return normalized


def _effective_purchase_price(line: dict[str, Any], *, sales_price: Decimal) -> Decimal:
    value = line.get("purchase_unit_price")
    return sales_price if value is None or _text(value) == "" else _decimal(value)


def _purchase_line_source_id(line: PurchaseOrderLineRecord) -> str:
    return _text(line.source_pi_line_id) or _snapshot_line_id(line.snapshot)


def _worklist_source_id(row: ShipmentWorklistRowRecord) -> str:
    return _text(row.source_pi_line_id) or _snapshot_line_id(row.snapshot)


def _snapshot_line_id(snapshot: Any) -> str:
    if not isinstance(snapshot, dict):
        return ""
    for key in ("source_pi_line_id", "line_id", "lineId", "id"):
        value = _text(snapshot.get(key))
        if value:
            return value
    return ""


def _line_id(line: dict[str, Any]) -> str:
    return _snapshot_line_id(line)


def _decimal(value: Any) -> Decimal:
    if value is None or _text(value) == "":
        return Decimal(0)
    return Decimal(str(value))


def _quantity4(value: Decimal) -> Decimal:
    return Decimal(value).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)


def _money(value: Decimal) -> Decimal:
    return Decimal(value).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _text(value: Any) -> str:
    return str(value or "").strip()
