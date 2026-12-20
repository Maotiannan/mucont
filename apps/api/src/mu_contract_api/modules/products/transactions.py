"""产品的销售/采购交易记录（实时派生）。

- 销售记录：扫描所有状态的 PI（business_pi_records）里 product_id 匹配的行，字段直接取 PI 行。
- 采购记录：扫描所有状态的采购订单行（purchase_order_lines）里 product_id 匹配的行；
  其「(PI 中的)」字段值回溯到该采购订单的源 PI（source_pi_id）对应行去取，另加一列工厂名字。

均为实时查询：PI / 采购订单的增删改会自动反映，不另存历史表。
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from mu_contract_api.modules.orders.models import PurchaseOrderLineRecord, PurchaseOrderRecord
from mu_contract_api.modules.products.schemas import (
    ProductTransactionHistoryResult,
    ProductTransactionRow,
)
from mu_contract_api.modules.real_flow.models import BusinessPiRecord


def _text(value: object) -> str:
    if value is None:
        return ""
    return str(value).strip()


def _snapshot_text(snapshot: dict | None, *keys: str) -> str:
    data = snapshot or {}
    for key in keys:
        if key in data:
            text = _text(data[key])
            if text:
                return text
    return ""


def _pi_line_values(line: dict) -> dict[str, str]:
    """从一条 PI 行提取需要展示的字段（不含 order_no/factory）。"""
    return {
        "unit_price": _text(line.get("unit_price")),
        "purchase_unit_price": _text(line.get("purchase_unit_price")),
        "unit": _text(line.get("unit") or line.get("purchase_unit") or line.get("english_unit")),
        "specification": _text(
            line.get("specification")
            or line.get("chinese_specification")
            or line.get("display_specification")
        ),
        "english_packing": _text(
            line.get("specification_packing")
            or line.get("english_packing")
            or line.get("englishPacking")
        ),
        "order_quantity": _text(line.get("order_quantity") or line.get("quantity")),
    }


def _pi_lines(pi: BusinessPiRecord) -> list[dict]:
    payload = pi.pi_payload or {}
    lines = payload.get("lines")
    return lines if isinstance(lines, list) else []


def get_product_transaction_history(
    *,
    session_factory: sessionmaker[Session],
    product_id: str,
) -> ProductTransactionHistoryResult:
    product_id = _text(product_id)
    with session_factory() as session:
        pis = session.scalars(select(BusinessPiRecord)).all()
        pi_by_id = {pi.id: pi for pi in pis}

        # 销售记录：所有 PI 里命中该产品的行。
        sales: list[ProductTransactionRow] = []
        for pi in pis:
            for line in _pi_lines(pi):
                if _text(line.get("product_id")) != product_id:
                    continue
                sales.append(ProductTransactionRow(order_no=_text(pi.order_no), **_pi_line_values(line)))

        # 采购记录：所有采购订单行里命中该产品的行，值回溯到源 PI。
        po_lines = session.scalars(
            select(PurchaseOrderLineRecord).where(PurchaseOrderLineRecord.product_id == product_id)
        ).all()
        order_ids = {line.purchase_order_id for line in po_lines}
        orders = (
            {
                order.id: order
                for order in session.scalars(
                    select(PurchaseOrderRecord).where(PurchaseOrderRecord.id.in_(order_ids))
                ).all()
            }
            if order_ids
            else {}
        )

        purchases: list[ProductTransactionRow] = []
        for po_line in po_lines:
            order = orders.get(po_line.purchase_order_id)
            factory = _snapshot_text(po_line.snapshot, "factory", "production_factory")
            order_no = _snapshot_text(po_line.snapshot, "order_no") or (
                _text(order.purchase_order_no) if order is not None else ""
            )
            source_line = _find_source_pi_line(pi_by_id, order, po_line, product_id)
            if source_line is not None:
                values = _pi_line_values(source_line)
            else:
                # 回溯不到源 PI 行时退回采购行快照，避免空行。
                values = {
                    "unit_price": _snapshot_text(po_line.snapshot, "quoteUnitPrice", "quote_unit_price", "unit_price"),
                    "purchase_unit_price": _snapshot_text(po_line.snapshot, "purchase_unit_price", "purchaseUnitPrice"),
                    "unit": _text(po_line.unit) or _snapshot_text(po_line.snapshot, "unit"),
                    "specification": _snapshot_text(po_line.snapshot, "specification", "chinese_specification"),
                    "english_packing": _snapshot_text(
                        po_line.snapshot, "english_packing", "englishPacking", "specification_packing"
                    ),
                    "order_quantity": _snapshot_text(po_line.snapshot, "order_quantity", "quantity")
                    or _text(po_line.quantity),
                }
            purchases.append(ProductTransactionRow(order_no=order_no, factory=factory, **values))

    return ProductTransactionHistoryResult(sales=sales, purchases=purchases)


def _find_source_pi_line(
    pi_by_id: dict[str, BusinessPiRecord],
    order: PurchaseOrderRecord | None,
    po_line: PurchaseOrderLineRecord,
    product_id: str,
) -> dict | None:
    if order is None or not order.source_pi_id:
        return None
    pi = pi_by_id.get(order.source_pi_id)
    if pi is None:
        return None
    candidates = [line for line in _pi_lines(pi) if _text(line.get("product_id")) == product_id]
    if not candidates:
        return None
    # 同一产品在 PI 里有多行时，优先按 item_no 精确匹配，否则取第一条。
    item_no = _text(po_line.item_no)
    for line in candidates:
        if _text(line.get("item_no")) == item_no:
            return line
    return candidates[0]
