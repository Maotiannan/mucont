"""Two short source transactions around each authorized, idempotent Ledger operation."""

import hmac
import json
from time import time
from uuid import uuid4

from fastapi import HTTPException
from pydantic import BaseModel
from sqlalchemy import select

from ..accounts.models import StaffSession
from ..invoice_sync import cancellation_contract as ledger
from ..invoice_sync.models import InvoiceGenerationPublication as Publication
from ..invoice_sync.prepayment_workflow import unfinished_funding_jobs
from ..invoice_sync.snapshot import stable_json
from ..platform.models import DocumentJobRecord
from .invoice_batches import (
    InvoiceBatchConflictError as Conflict,
)
from .invoice_batches import (
    InvoiceBatchNotFoundError,
    _check_delete_scope,
    _delete_locked_batch,
)
from .models import InvoiceFileSlotRecord
from .workflow_audit import audit_workflow_change, workflow_snapshot
from .workflow_locks import lock_invoice_batch
from .workflow_state import InvoiceFileStatus, ShipmentOrderStatus

KEY = "whole_invoice_deletion"


class DeletePreview(BaseModel):
    state: str
    confirmation: str
    invoice_number: str | None
    ledger_invoice_no: str | None = None
    receivable_amount: str | None = None
    deposit_return_amount: str | None = None
    unassociated_return_amount: str | None = None
    ledger_revision: str | None = None
    request_id: str | None = None


def _lock(db, payload):
    batch = lock_invoice_batch(db, payload.invoice_batch_id, deleting=True)
    if not batch:
        raise InvoiceBatchNotFoundError("发票已删除或不可见，请刷新目录")
    _check_delete_scope(db, batch)
    if batch.row_version != payload.expected_version:
        raise Conflict("发票已变化，请刷新后重新核对")
    return batch


def _authority(db):
    staff = db.info.get("staff")
    if not (
        staff
        and staff.role == "ADMIN"
        and staff.level in (1, 2)
        and staff.ledgerAccess
        and staff.allows("customer")
        and all(
            staff.allows(resource, action)
            for resource in ("invoice", "finance", "shipment")
            for action in ("read", "write")
        )
    ):
        raise HTTPException(403, "已入账发票需由具备整票及账务权限的管理员处理")
    entry = db.get(StaffSession, db.info.get("staff_session_digest") or "", with_for_update=True)
    if (
        not entry
        or entry.purpose != "session"
        or entry.expires_at <= time()
        or entry.user_id != staff.userId
        or entry.session_version != staff.sessionVersion
    ):
        raise HTTPException(401, "登录已失效，请重新登录后继续核对原票")
    return staff.userId, entry.secret


def has_publication_evidence(db, batch):
    """A missing outbox row alone cannot prove a legacy batch was never issued."""
    header = batch.header_snapshot or {}
    return bool(
        batch.published_version is not None
        or batch.status == ShipmentOrderStatus.COMPLETED.value
        or header.get("prepayment_plan")
        or header.get("invoice_cancelled")
        or db.scalar(
            select(InvoiceFileSlotRecord.id)
            .where(
                InvoiceFileSlotRecord.invoice_batch_id == batch.id,
                InvoiceFileSlotRecord.output_kind != "pd_xlsx",
                (
                    InvoiceFileSlotRecord.generated_file_id.is_not(None)
                    | InvoiceFileSlotRecord.status.in_(
                        [InvoiceFileStatus.SUCCEEDED.value, InvoiceFileStatus.RUNNING.value]
                    )
                ),
            )
            .limit(1)
        )
    )


def _publication(db, batch):
    rows = list(
        db.scalars(
            select(Publication)
            .where(Publication.invoice_batch_id == batch.id)
            .order_by(Publication.publication_sequence.desc().nulls_last())
            .with_for_update()
        )
    )
    if any(
        row.delivery_state != "delivered" or row.lease_token or not row.publication_sequence
        for row in rows
    ):
        raise Conflict("整票正在交付或结果未确认，请先核对账务同步状态。发票已保留")
    active = db.scalar(
        select(DocumentJobRecord.id)
        .where(
            DocumentJobRecord.object_id == batch.id,
            DocumentJobRecord.object_type == "invoice_batch",
            DocumentJobRecord.status.in_(("queued", "running")),
        )
        .limit(1)
    )
    if active or unfinished_funding_jobs(db, batch.id):
        raise Conflict("发票生成或预付款任务尚未结束，请完成后再删除")
    if not rows:
        if has_publication_evidence(db, batch):
            raise Conflict("历史发票缺少可核对的发布证据，请先核实原账单")
        return None
    if (batch.header_snapshot or {}).get("line_removal_intent"):
        raise Conflict("该票有尚未完成的明细调整，请先核实账务同步状态")
    key = ledger.applied_key(rows[0])
    if not key:
        raise Conflict("最新发布未能证实已入账，请核对原账单及交付回执")
    return key


def _sign(handle, body):
    return hmac.digest(handle.encode(), ("invoice-delete-v1:" + body).encode(), "sha256").hex()


def preview_delete(payload, *, session_factory, settings):
    with session_factory() as db:
        batch = _lock(db, payload)
        key = _publication(db, batch)
        intent = (batch.header_snapshot or {}).get(KEY)
        number = batch.invoice_number
        if not key:
            if intent:
                raise Conflict("原请求缺少发布记录，不能删除")
            return DeletePreview(state="LOCAL", invoice_number=number, confirmation="LOCAL")
        user, handle = _authority(db)
        actor = db.info["actor_id"]
        batch_id, version = batch.id, batch.row_version
    if intent:
        state = "RESUME" if intent["request"]["actorAccountId"] == user else "RECEIPT"
    else:
        request = {
            **key,
            "requestId": uuid4().hex,
            "invoiceBatchId": batch_id,
            "actorAccountId": user,
        }
        reply = ledger.send(settings, "preview", request, handle)
        if reply.status != "READY":
            raise _blocked(reply)
        state = "POSTED"
        intent = {
            "request": request,
            "originalLocalActor": actor,
            "expectedRevision": reply.ledgerRevision,
            "ledgerInvoiceNo": reply.ledgerInvoiceNo,
            "receivableAmount": reply.receivableAmount,
            "depositReturnAmount": reply.depositReturnAmount or "0.00",
            "unassociatedReturnAmount": reply.unassociatedReturnAmount or "0.00",
        }
    if not payload.supports_payment_returns and any(
        intent.get(key, "0.00") != "0.00"
        for key in ("depositReturnAmount", "unassociatedReturnAmount")
    ):
        raise Conflict("当前页面无法核对退回金额，请刷新后重新预览")
    body = stable_json([version, number, actor, state, intent, int(time()) + 600])
    return DeletePreview(
        state=state,
        confirmation=_sign(handle, body) + "." + body,
        invoice_number=number,
        ledger_invoice_no=intent["ledgerInvoiceNo"],
        receivable_amount=intent["receivableAmount"],
        deposit_return_amount=intent.get("depositReturnAmount", "0.00"),
        unassociated_return_amount=intent.get("unassociatedReturnAmount", "0.00"),
        ledger_revision=intent["expectedRevision"],
        request_id=intent["request"]["requestId"],
    )


def _confirmed(payload, batch, actor, handle, user, publication):
    signature, _, body = (payload.confirmation or "").partition(".")
    error = Conflict("预览已失效，请重新核对发票和账务金额")
    if not hmac.compare_digest(signature.encode(), _sign(handle, body).encode()):
        raise error
    version, number, local_actor, state, intent, expiry = json.loads(body)
    current = (batch.header_snapshot or {}).get(KEY)
    request = intent["request"]
    if (
        expiry <= time()
        or version != batch.row_version
        or number != batch.invoice_number
        or actor != local_actor
        or request["invoiceBatchId"] != batch.id
        or any(request[k] != v for k, v in publication.items())
        or (current is None and (state != "POSTED" or request["actorAccountId"] != user))
        or (current is not None and current != intent)
    ):
        raise error
    return intent


def _store(db, batch, value, actor, action):
    header = dict(batch.header_snapshot or {})
    old = header.pop(KEY, None)
    if value:
        header[KEY] = value
    batch.header_snapshot = header
    audit_workflow_change(
        db,
        action=action,
        record=batch,
        object_type="invoice_batch",
        before=workflow_snapshot(batch),
        actor_account_id=actor,
        source="invoice_delete",
        metadata={"intent": value or old},
    )


def _recheck(db, payload, intent):
    batch = _lock(db, payload)
    if (batch.header_snapshot or {}).get(KEY) != intent:
        raise Conflict("删除请求已变化，请重新读取原票")
    key = _publication(db, batch)
    if not key or any(intent["request"].get(k) != v for k, v in key.items()):
        raise Conflict("原发布身份发生变化，已停止删除")
    return batch


def _blocked(reply):
    if "FUNDS_LINKED" in reply.reasonCodes:
        return Conflict("存在待签、冻结、在审、旧转款或归属不明的资金，请先核对。原票已保留")
    return Conflict("账务状态已变化或仍有待办，不能撤销。请核对后再试")


def execute_delete(payload, *, session_factory, storage, recovery_days, settings):
    with session_factory.begin() as db:
        batch = _lock(db, payload)
        publication = _publication(db, batch)
        actor = db.info.get("actor_id") or payload.actor_account_id
        if not publication:
            if (batch.header_snapshot or {}).get(KEY) or payload.confirmation not in (
                None,
                "LOCAL",
            ):
                raise Conflict("原请求缺少发布记录，不能删除")
            return _delete_locked_batch(db, batch, actor, storage, recovery_days, {})
        user, handle = _authority(db)
        intent = _confirmed(payload, batch, actor, handle, user, publication)
        if not (batch.header_snapshot or {}).get(KEY):
            _store(db, batch, intent, actor, "invoice.deletion_committing")

    command = {**intent["request"], "expectedRevision": intent["expectedRevision"]}
    action = "commit" if command["actorAccountId"] == user else "receipt"
    reply = ledger.send(settings, action, command, handle)
    if reply.status != "CANCELLED":
        if action != "commit" or "NO_RECEIPT" in reply.reasonCodes:
            raise Conflict("尚未取得原撤账回执，请原操作员登录后继续。发票仍受保护")
        if reply.ledgerRevision != command["expectedRevision"]:
            raise Conflict("账务拒绝回执版本未核实，已保留原删除请求")
        with session_factory.begin() as db:
            batch = _recheck(db, payload, intent)
            _store(db, batch, None, actor, "invoice.deletion_refused")
            batch.row_version += 1
        raise _blocked(reply)
    with session_factory.begin() as db:
        batch = _recheck(db, payload, intent)
        _authority(db)
        return _delete_locked_batch(
            db,
            batch,
            actor,
            storage,
            recovery_days,
            {
                **intent,
                "publication": publication,
                "receiptId": reply.receiptId,
                "completedBy": user,
                "completionMode": action,
            },
        )
