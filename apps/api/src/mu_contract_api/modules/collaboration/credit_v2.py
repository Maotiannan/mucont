"""Invoice-local insurance overrides and recoverable explicit Ledger writeback."""

from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from hashlib import sha256
import json
from urllib.parse import quote

from fastapi import HTTPException
from sqlalchemy import select

from mu_contract_api.core.database import session_scope
from mu_contract_api.core.ids import new_compact_id
from mu_contract_api.modules.collaboration.auth import fail
from mu_contract_api.modules.collaboration.models import CollaborationCreditRequestRecord as Request
from mu_contract_api.modules.collaboration.packing_selection import _insert
from mu_contract_api.modules.shipments.models import InvoiceBatchRecord
from mu_contract_api.modules.shipments.workflow_locks import lock_invoice_batch
from mu_contract_api.modules.shipments.invoice_metadata import apply_invoice_metadata
from mu_contract_api.modules.shipments.workflow_audit import (
    workflow_snapshot,
    audit_workflow_change,
)

SOURCE_KEYS = (
    "creditRecordId",
    "orderName",
    "companyName",
    "creditAmount",
    "currency",
    "address",
    "phone",
    "customerCode",
    "creditCode",
    "creditState",
    "sourceVersion",
    "sourceUpdatedAt",
)


def _positive(value):
    try:
        amount = Decimal(value or "0")
        return amount.is_finite() and amount > 0
    except (InvalidOperation, TypeError, ValueError):
        return False


def valid_selection(value):
    return (
        isinstance(value, dict)
        and bool(value.get("creditRecordId"))
        and _positive(value.get("creditAmount"))
        and value.get("currency") == "USD"
        and bool(str(value.get("companyName") or "").strip())
    )


def _claim(session, batch_id, payload, operator):
    if not payload.request_id:
        fail(422, "validation_failed", "本次信保确认必须提供requestId")
    # Retry may explicitly supply the refreshed invoice version after a source
    # write succeeded. It cannot change the chosen source, mode or edited facts.
    digest = sha256(
        json.dumps(
            {
                "batch": batch_id,
                "payload": payload.model_dump(
                    mode="json", exclude={"expected_version"}, exclude_none=True
                ),
            },
            sort_keys=True,
        ).encode()
    ).hexdigest()
    session.connection().execute(
        _insert(session)(Request)
        .values(
            id=new_compact_id("creq"),
            actor_id=operator,
            request_id=payload.request_id,
            invoice_batch_id=batch_id,
            payload_sha256=digest,
            created_at=datetime.now(UTC).isoformat(),
        )
        .on_conflict_do_nothing(index_elements=["actor_id", "request_id"])
    )
    record = session.scalar(
        select(Request)
        .where(Request.actor_id == operator, Request.request_id == payload.request_id)
        .with_for_update()
    )
    if record.payload_sha256 != digest:
        fail(409, "request_id_reused", "此requestId已用于其他信保选择或修改内容")
    return record


def _batch(session, batch_id, expected_version, *, lock=False, source_written=False):
    batch = (
        lock_invoice_batch(session, batch_id) if lock else session.get(InvoiceBatchRecord, batch_id)
    )
    if batch is None:
        fail(404, "not_found", "发票不存在")
    if batch.row_version != expected_version:
        message = (
            "Ledger已回写成功，但发票同时有其他修改。请重新读取本票，再用原选择重试确认；不会重复回写。"
            if source_written
            else "发票已变化，请保留选择并重新读取后确认"
        )
        fail(409, "version_conflict", message)
    return batch


def _read_source(source, payload):
    if not payload.credit_record_id or not payload.source_version:
        fail(422, "validation_failed", "整票信保为必填，请选择正额度来源")
    record = source.get(source.path + "/" + quote(payload.credit_record_id, safe=""))
    if not isinstance(record, dict) or record.get("creditRecordId") != payload.credit_record_id:
        fail(502, "source_invalid", "信保来源身份不一致")
    if record.get("sourceVersion") != payload.source_version:
        fail(409, "source_version_conflict", "信保来源已变化，请重新读取")
    if record.get("creditState") != "AVAILABLE" or not _positive(record.get("creditAmount")):
        fail(422, "validation_failed", "只能选择CREDIT大于0的信保来源")
    return {key: record.get(key) for key in SOURCE_KEYS}


def _selection(record, payload):
    result = {key: record.get(key) for key in SOURCE_KEYS}
    if payload.mode == "override":
        result.update(payload.fields.model_dump(by_alias=True, exclude_unset=True))
    if not valid_selection(result):
        fail(422, "validation_failed", "信保须有公司名称及正数USD额度")
    return {
        **result,
        "selectionMode": payload.mode,
        "sourceSnapshot": record,
        "sourceContract": "credit-records/2.0.0",
    }


def select_credit_v2(factory, batch_id, payload, source, operator, *, execute):
    try:
        return _select_credit_v2(factory, batch_id, payload, source, operator, execute=execute)
    except HTTPException:
        # A sibling may have committed while this caller was awaiting Ledger.
        # Return the identical durable result instead of a late source error.
        if execute and payload.request_id:
            with session_scope(factory) as session:
                previous = session.scalar(
                    select(Request).where(
                        Request.actor_id == operator,
                        Request.request_id == payload.request_id,
                    )
                )
                if previous is not None and previous.result is not None:
                    return _claim(session, batch_id, payload, operator).result
        raise


def _select_credit_v2(factory, batch_id, payload, source, operator, *, execute):
    with factory() as session:
        if execute:
            # An already committed receipt wins over a stale browser version.
            previous = session.scalar(
                select(Request).where(
                    Request.actor_id == operator, Request.request_id == payload.request_id
                )
            )
            if previous and previous.result:
                with session_scope(factory) as replay:
                    return _claim(replay, batch_id, payload, operator).result
        _batch(session, batch_id, payload.expected_version)
    if not execute:
        record = _read_source(source, payload)
        # Preview edits locally even for writeback mode; never POST to Ledger.
        preview_payload = (
            payload.model_copy(update={"mode": "override"})
            if payload.mode == "writeback"
            else payload
        )
        selection = _selection(record, preview_payload)
        with factory() as session:
            batch = _batch(session, batch_id, payload.expected_version)
            previous = (batch.header_snapshot or {}).get("credit_insurance")
        return {
            "previous": previous,
            "selection": selection,
            "changed": previous != selection,
            "version": batch.row_version,
        }

    with session_scope(factory) as session:
        journal = _claim(session, batch_id, payload, operator)
        if journal.result:
            return journal.result
        saved_source = journal.source_result
    if payload.mode == "writeback":
        if not source.write_token or source.write_token == source.token:
            fail(503, "source_unavailable", "Ledger独立回写凭证未配置，未回写来源")
        if not saved_source:
            prepared = _read_source(source, payload)
            # Validate final values before a source mutation. Ledger remains the
            # final authority for its code/phone/alias maintenance constraints.
            _selection(prepared, payload.model_copy(update={"mode": "override"}))
            with session_scope(factory) as session:
                journal = _claim(session, batch_id, payload, operator)
                if journal.result:
                    return journal.result
                if journal.source_result is None:
                    journal.source_result = {"prepared": prepared}
                saved_source = journal.source_result
        if not saved_source.get("written"):
            request_id = (
                "mucont-"
                + sha256(f"{operator}:{batch_id}:{payload.request_id}".encode()).hexdigest()
            )
            info = factory.kw.get("info", {})
            extra_headers = {}
            if info.get("staff"):
                if not (info.get("staff_handle") and info.get("credit_writeback_owner_id")
                        and info.get("credit_writeback_customer_id")==payload.credit_record_id):
                    fail(403,"access_denied","缺少员工回写授权")
                extra_headers = {
                    "X-Staff-Session": info.get("staff_handle", ""),
                    "X-Staff-Owner-Id": info.get("credit_writeback_owner_id", ""),
                }
            saved_source = source.request(
                "POST",
                source.path + "/" + quote(payload.credit_record_id, safe="") + "/writeback",
                extra_headers=extra_headers,
                body={
                    "requestId": request_id,
                    "expectedSourceVersion": payload.source_version,
                    "confirmation": "MODIFY_WRITEBACK_CONFIRM",
                    "actor": {"id": operator, "name": operator},
                    "fields": payload.fields.model_dump(by_alias=True, exclude_unset=True),
                },
            )
            if (
                not isinstance(saved_source, dict)
                or saved_source.get("written") is not True
                or saved_source.get("requestId") != request_id
                or not isinstance(saved_source.get("record"), dict)
                or saved_source["record"].get("creditRecordId") != payload.credit_record_id
            ):
                fail(502, "source_invalid", "Ledger回写结果无法确认，请使用原请求重试")
            with session_scope(factory) as session:
                journal = _claim(session, batch_id, payload, operator)
                journal.source_result = saved_source
        record = {key: saved_source["record"].get(key) for key in SOURCE_KEYS}
    else:
        record = _read_source(source, payload)
    selection = _selection(record, payload)
    with session_scope(factory) as session:
        journal = _claim(session, batch_id, payload, operator)
        if journal.result:
            return journal.result
        batch = _batch(
            session,
            batch_id,
            payload.expected_version,
            lock=True,
            source_written=payload.mode == "writeback",
        )
        previous = (batch.header_snapshot or {}).get("credit_insurance")
        changed = previous != selection
        if changed:
            before = workflow_snapshot(batch)
            apply_invoice_metadata(batch, {"credit_insurance": selection})
            audit_workflow_change(
                session,
                action="invoice.credit_insurance.selected",
                record=batch,
                object_type="invoice_batch",
                before=before,
                actor_account_id=operator,
                source="operator",
                metadata={
                    "sourceContract": source.contract,
                    "selectionMode": payload.mode,
                    "requestId": payload.request_id,
                    "sourceAuditId": (saved_source or {}).get("auditId"),
                },
            )
        journal.result = {
            "previous": previous,
            "selection": selection,
            "changed": changed,
            "version": batch.row_version,
        }
        return journal.result


def request_result(session, batch_id, request_id, operator):
    row = session.scalar(
        select(Request).where(
            Request.actor_id == operator,
            Request.invoice_batch_id == batch_id,
            Request.request_id == request_id,
        )
    )
    if row is None:
        fail(404, "not_found", "信保请求尚未登记")
    return {
        "requestId": request_id,
        "sourceWritten": bool((row.source_result or {}).get("written")),
        "completed": row.result is not None,
        "result": row.result,
    }
