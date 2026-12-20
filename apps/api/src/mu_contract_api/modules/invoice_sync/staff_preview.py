"""Read-only employee delegation, separate from service-authenticated issuance."""

from fastapi import HTTPException

from ..accounts.staff import staff_call
from .prepayment_contract import PreviewRequest, PreviewResponse, schema_for, validate_response


def interactive_reader(settings, factory):
    info = getattr(factory, "kw", {}).get("info", {})
    staff = info.get("staff")
    if not staff and not getattr(settings, "staff_enabled", False):
        return None
    handle = info.get("finance_handle")
    if (
        not handle
        or not staff
        or not all(staff.allows(k) for k in ("invoice", "customer", "finance"))
    ):
        raise HTTPException(403, "缺少账务核对权限")

    def read(operation, payload):
        return staff_call(settings, operation, payload, handle)

    return read


def staff_payment_preview(read, snapshot):
    version = schema_for(snapshot)
    payload = PreviewRequest(schemaVersion=version, snapshot=snapshot).model_dump(mode="json")
    result = validate_response(PreviewResponse, read("prepaymentPreview", payload))
    if result["schemaVersion"] != version:
        raise ValueError("protocol_mismatch")
    return result
