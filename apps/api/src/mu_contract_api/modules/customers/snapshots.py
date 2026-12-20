"""Copy saved customer facts through the business chain without a source read."""

from copy import deepcopy
from typing import Any

CUSTOMER_SNAPSHOT_FIELDS = (
    "muledger_customer_id",
    "customer_profile",
    "customer_profile_read_id",
    "customer_name",
    "customer_address",
    "customer_phone",
    "mark",
    "consignee",
)


def inherited_customer_fields(
    snapshot: dict[str, Any], *, fallback_name: str = ""
) -> dict[str, Any]:
    result = {key: deepcopy(snapshot[key]) for key in CUSTOMER_SNAPSHOT_FIELDS if key in snapshot}
    if "customer_name" not in result and fallback_name:
        result["customer_name"] = fallback_name
    return result


def document_profile(profile):
    """Only document text and binding evidence travel beyond the original read."""
    if not isinstance(profile, dict):
        return None
    return {
        key: profile[key]
        for key in (
            "read_id", "target_kind", "target_id", "purpose", "captured_at", "customer_id",
            "muledger_customer_id", "text", "refreshed_fields", "overridden_fields",
        )
        if key in profile
    }


def document_snapshot(snapshot):
    """Old PI clients also copied the whole read into nested purchase defaults."""
    result = dict(snapshot or {})
    result.pop("customerRead", None)
    if "customer_profile" in result:
        result["customer_profile"] = document_profile(result["customer_profile"])
    for key in ("ledger_defaults", "snapshot", "purchase_order", "source_pi",
                "purchase_order_snapshot", "purchase_order_line_snapshot"):
        if isinstance(result.get(key), dict):
            result[key] = document_snapshot(result[key])
    if isinstance(result.get("items"), list):
        result["items"] = [
            document_snapshot(item) if isinstance(item, dict) else item for item in result["items"]
        ]
    return result


def document_snapshot_for(record, snapshot):
    """Apply the employee projection to saved downstream documents, including legacy copies."""
    from sqlalchemy.orm import object_session

    db = object_session(record)
    return document_snapshot(snapshot) if db and db.info.get("staff") else snapshot
