"""Field-level audit snapshots written in the caller's business transaction."""
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy.orm import Session

from mu_contract_api.core.ids import new_compact_id
from mu_contract_api.modules.platform.audit import record_audit_event
from mu_contract_api.modules.platform.repository import persist_audit_event
from mu_contract_api.modules.platform.schemas import AuditEventInput


AUDITED_FIELDS = (
    "id", "shipment_id", "worklist_row_id", "invoice_batch_id", "shipment_allocation_id",
    "source_worklist_row_id", "source_pi_line_id", "order_no", "customer_id", "customer_name", "product_name", "unit",
    "actual_quantity", "reserved_quantity", "pending_return_quantity", "actual_cartons",
    "quantity", "packages", "gross_weight", "net_weight", "cbm",
    "actual_packages", "actual_gross_weight", "actual_net_weight", "actual_volume",
    "actual_quantity_overridden", "actual_packages_overridden", "actual_gross_weight_overridden",
    "actual_net_weight_overridden", "actual_volume_overridden", "packages_overridden",
    "gross_weight_overridden", "net_weight_overridden", "cbm_overridden", "used_overrides",
    "purchase_unit_price", "sales_unit_price", "invoice_number", "invoice_no", "invoice_date", "remarks", "container_no",
    "bill_of_lading_no", "consignee", "total_freight", "freight_currency", "order_no_sequence",
    "status", "edit_state", "working_version", "confirmed_version", "row_version",
)


def workflow_snapshot(record: Any) -> dict[str, Any]:
    result = {}
    for key in AUDITED_FIELDS:
        if hasattr(record, key):
            value = getattr(record, key)
            result[key] = str(value) if isinstance(value, Decimal) else value
    snapshot = getattr(record, "source_snapshot", None)
    if isinstance(snapshot, dict):
        result["commercial_fields"] = {
            key: snapshot.get(key) for key in
            ("product_name", "unit", "factory", "purchase_unit_price", "sales_unit_price")
        }
    header = getattr(record, "header_snapshot", None)
    if isinstance(header, dict):
        result["order_fees"] = header.get("order_fees") or {}
        result["prepayment_display"] = header.get("prepayment_display") or {}
        result["order_display_numbers"] = header.get("order_display_numbers")
        if header.get("order_display_number_overrides"):
            result["order_display_number_overrides"] = header["order_display_number_overrides"]
        result["volume_adjustment"] = header.get("volume_adjustment")
        result["carrier"] = header.get("carrier")
        result["credit_insurance"] = header.get("credit_insurance")
        result["logistics_dates"] = {key: header.get(key) for key in
            ("departure_date", "estimated_arrival_date", "release_date")}
        if isinstance(header.get("customer_profiles"), dict) and header["customer_profiles"]:
            result["customer_profiles"] = {customer_id: {
                "read_id": profile.get("read_id"), "muledger_customer_id": profile.get("muledger_customer_id"),
                "text": profile.get("text"),
            } for customer_id, profile in header["customer_profiles"].items() if isinstance(profile, dict)}
    source = snapshot if isinstance(snapshot, dict) else getattr(record, "snapshot", None)
    if isinstance(source, dict):
        result["provenance"] = {key: source[key] for key in ("__edited__", "pi_price_origin") if key in source}
    return result


def audit_workflow_change(
    session: Session, *, action: str, record: Any, object_type: str,
    before: dict[str, Any] | None, actor_account_id: str | None,
    source: str, metadata: dict[str, Any] | None = None, deleted: bool = False,
) -> None:
    event = record_audit_event(AuditEventInput(
        actor_account_id=actor_account_id, action=action, object_type=object_type,
        object_id=record.id, before=before,
        after=None if deleted else workflow_snapshot(record),
        metadata={"source": source, **(metadata or {})},
    ), now=datetime.now(UTC).isoformat())
    persist_audit_event(session, event, record_id=new_compact_id("audit"))
