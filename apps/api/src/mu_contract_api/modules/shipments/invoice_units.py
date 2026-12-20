from __future__ import annotations

from mu_contract_api.modules.orders.models import PurchaseOrderLineRecord


def resolve_invoice_line_unit(
    *,
    source_pi_line_id: str | None,
    purchase_order_line: PurchaseOrderLineRecord | None,
    product_english_unit: str | None,
    fallback_unit: str | None,
) -> str:
    pi_line_id = str(source_pi_line_id or "").strip()
    if pi_line_id:
        if purchase_order_line is not None and purchase_order_line.source_pi_line_id == pi_line_id:
            snapshot = purchase_order_line.snapshot if isinstance(purchase_order_line.snapshot, dict) else {}
            english_unit = str(
                snapshot.get("english_unit")
                or snapshot.get("englishUnit")
                or ""
            ).strip()
            if english_unit:
                return english_unit
            if str(purchase_order_line.unit or "").strip():
                return str(purchase_order_line.unit).strip()
        return str(fallback_unit or "").strip()
    return str(product_english_unit or fallback_unit or "").strip()
