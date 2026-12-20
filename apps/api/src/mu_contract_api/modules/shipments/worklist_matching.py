from __future__ import annotations

from mu_contract_api.modules.shipments.workflow_schemas import WorklistRowOutput


def normalize_worklist_search_query(query: str | None) -> str:
    return (query or "").strip().casefold()


def worklist_parent_matches(
    normalized_query: str,
    *,
    order_no: str | None,
    purchase_contract_no: str | None,
) -> bool:
    return _contains_any(normalized_query, order_no, purchase_contract_no)


def worklist_child_matches(normalized_query: str, output: WorklistRowOutput) -> bool:
    return child_fields_match(
        normalized_query,
        output.chinese_product_name,
        output.item_no,
        output.factory,
        output.inbound_operation_no,
    )


def child_fields_match(normalized_query, chinese_name, item_no, factory, inbound_operation_no):
    return _contains_any(normalized_query, chinese_name, item_no, factory, inbound_operation_no)


def _contains_any(normalized_query: str, *values: str | None) -> bool:
    return bool(normalized_query) and any(normalized_query in str(value or "").casefold() for value in values)
