"""Authorize invoice-local credit selection before contacting the service-level source."""

from urllib.parse import quote

from fastapi import HTTPException

from ..accounts.customer_workflow import may_handle
from ..accounts.models import BusinessOwnership
from ..accounts.staff import staff_call
from ..shipments.models import InvoiceBatchRecord
from .credit_v2 import SOURCE_KEYS, _positive


def require_invoice(factory, batch_id):
    with factory() as db:
        staff = db.info.get("staff")
        if not staff:
            return
        if not batch_id or not db.get(InvoiceBatchRecord, batch_id):
            raise HTTPException(404, "发票不存在")
        owner = db.get(BusinessOwnership, ("invoice_batches", batch_id))
        if not may_handle(db, owner):
            raise HTTPException(403, "当前账号不能修改该发票")


def authorize_choice(factory, batch_id, payload):
    info = factory.kw.get("info", {})
    if not info.get("staff"):
        return
    require_invoice(factory, batch_id)
    staff = info["staff"]
    if payload.mode == "writeback" and not (
        payload.credit_record_id
        and info.get("staff_handle")
        and staff.allows("customer", "write")
        and staff.allows("finance", "write")
    ):
        raise HTTPException(403, "缺少客户或财务回写权限")
    if payload.credit_record_id:
        detail = info["verify_customer"](payload.credit_record_id)
        if payload.mode == "writeback":
            owner = detail.get("ownerUserId")
            if (
                detail.get("customerId") != payload.credit_record_id
                or detail.get("canWriteCredit") is not True
                or not isinstance(owner, str)
                or not staff.manages(owner)
                or not owner.isascii()
                or not owner.isprintable()
                or owner.strip() != owner
            ):
                raise HTTPException(403, "无法核实该信保来源的回写权限")
            info["credit_writeback_owner_id"] = owner
            info["credit_writeback_customer_id"] = payload.credit_record_id


def authorized_page(request, factory, source, batch_id, cursor):
    require_invoice(factory, batch_id)
    args = {"search": "", "limit": 12}
    if cursor:
        args["cursor"] = cursor
    data = staff_call(request.app.state.settings, "customers", args, request.state.staff_handle)
    rows = data.get("customers")
    next_cursor = data.get("nextCursor")
    if (
        not isinstance(rows, list)
        or len(rows) > args["limit"]
        or (
            next_cursor is not None
            and (
                not isinstance(next_cursor, str)
                or not next_cursor
                or next_cursor == cursor
                or not rows
            )
        )
    ):
        raise HTTPException(503, "授权客户分页无效")
    items = []
    for row in rows:
        code = row.get("id") if isinstance(row, dict) else None
        if not isinstance(code, str) or not code.strip() or code in {".", ".."}:
            raise HTTPException(503, "授权客户编号无效")
        try:
            record = source.get(source.path + "/" + quote(code, safe=""))
        except HTTPException as error:
            if error.status_code == 404:
                continue
            raise
        if not isinstance(record, dict) or record.get("creditRecordId") != code:
            raise HTTPException(502, "信保来源身份不一致")
        if record.get("creditState") == "AVAILABLE" and _positive(record.get("creditAmount")):
            items.append({key: record.get(key) for key in SOURCE_KEYS})
    return {"items": items, "hasMore": bool(next_cursor), "nextCursor": next_cursor}


def visible_result(factory, result, *, recheck=False):
    """Never disclose the replaced customer or the source snapshot via a receipt."""
    info = factory.kw.get("info", {})
    if not info.get("staff") or result is None:
        return result
    selection = result.get("selection") or {}
    if recheck:
        code = selection.get("creditRecordId")
        if not code or info["verify_customer"](code).get("customerId") != code:
            raise HTTPException(403, "无权查看信保来源")
    return {
        **result,
        "previous": None,
        "selection": {k: v for k, v in selection.items() if k != "sourceSnapshot"},
    }
