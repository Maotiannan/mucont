import re
from dataclasses import dataclass

from mu_contract_api.modules.customers.models import Customer


def normalize_order(value: str) -> str:
    return value.strip().upper()


def order_aliases(customer: Customer) -> set[str]:
    payload = customer.source_payload if isinstance(customer.source_payload, dict) else {}
    values = payload.get("orderNames")
    values = list(values) if isinstance(values, list) else []
    values.extend([payload.get("orderName"), payload.get("orderNo")])
    return {normalize_order(str(value)) for value in values if value and str(value).strip()}


@dataclass(frozen=True, slots=True)
class OrderCustomerResolution:
    match_type: str
    reason: str
    customer: Customer | None = None
    candidates: tuple[Customer, ...] = ()


def resolve_order_customer(order_no: str, customers: list[Customer]) -> OrderCustomerResolution:
    active = [customer for customer in customers if customer.is_active and not customer.muledger_customer_id.startswith("local:")]
    normalized = normalize_order(order_no)
    if not normalized:
        return OrderCustomerResolution("unmatched", "ORDER NO 为空")
    for match_type, key in (
        ("exact", normalized),
        ("legacy_base", re.sub(r"-\d+$", "", normalized)),
    ):
        if not key:
            continue
        matches = [customer for customer in active if key in order_aliases(customer)]
        if matches:
            if len(matches) == 1:
                reason = "标准化 ORDER NO 完全匹配" if match_type == "exact" else "历史基础 ORDER NO 兼容匹配"
                return OrderCustomerResolution(match_type, reason, matches[0], (matches[0],))
            return OrderCustomerResolution(
                "ambiguous",
                "多个客户拥有相同 ORDER NO 别名，禁止自动选择",
                candidates=tuple(matches),
            )
    return OrderCustomerResolution("unmatched", "没有唯一客户别名匹配")


def match_order_customer(order_no: str, customers: list[Customer]) -> Customer | None:
    return resolve_order_customer(order_no, customers).customer
