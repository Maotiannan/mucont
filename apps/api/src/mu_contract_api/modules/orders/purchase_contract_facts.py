from __future__ import annotations

from typing import Any

from mu_contract_api.modules.orders.models import PurchaseOrderLineRecord, PurchaseOrderRecord
from mu_contract_api.modules.real_flow.models import BusinessPiRecord


def purchase_contract_no_for_purchase_line(
    line: PurchaseOrderLineRecord,
    order: PurchaseOrderRecord | None,
    source_pi: BusinessPiRecord | None,
    *,
    prefer_live: bool = False,
) -> str:
    frozen = frozen_purchase_contract_no(line)
    live = source_pi_purchase_contract_no(source_pi)
    if order is not None and source_pi is not None and order.source_pi_id != source_pi.id:
        live = ""
    return (live or frozen) if prefer_live else (frozen or live)


def frozen_purchase_contract_no(line: PurchaseOrderLineRecord) -> str:
    return _mapping_text(line.snapshot, "purchase_contract_no", "purchaseContractNo")


def contract_no_from_values(*values: Any) -> str:
    return next((text for value in values if (text := _text(value))), "")


def source_pi_purchase_contract_no(source_pi: BusinessPiRecord | None) -> str:
    if source_pi is None:
        return ""
    direct = _text(source_pi.purchase_contract_no)
    if direct:
        return direct
    return _mapping_text(
        source_pi.pi_payload,
        "purchase_contract_no",
        "purchaseContractNo",
    ) or _mapping_text(
        source_pi.snapshot,
        "purchase_contract_no",
        "purchaseContractNo",
    )


def _mapping_text(value: Any, *keys: str) -> str:
    if not isinstance(value, dict):
        return ""
    return contract_no_from_values(*(value.get(key) for key in keys))


def _text(value: Any) -> str:
    return str(value or "").strip()
