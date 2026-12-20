"""Ledger invoice-cancellation-v1. Only the original publication is a financial identity."""

from typing import Literal

import httpx
from pydantic import Field, model_validator

from .prepayment_client import PrepaymentError, integration_base, invoice_client, invoice_headers
from .prepayment_contract import ContractObject, Hash, Identity, Money, Version
from .snapshot import digest


class PublicationKey(ContractObject):
    generationId: Identity
    publicationSequence: Version
    payloadHash: Hash


class Preview(PublicationKey):
    requestId: Identity
    invoiceBatchId: Identity
    actorAccountId: Identity


class Commit(Preview):
    expectedRevision: Hash


class Reply(Preview):
    ledgerInvoiceNo: Identity | None = None
    receivableAmount: Money | None = None
    depositReturnAmount: Money | None = None
    unassociatedReturnAmount: Money | None = None
    status: Literal["READY", "CANCELLED", "BLOCKED"]
    ledgerRevision: Hash | None
    reasonCodes: list[Identity] = Field(max_length=64)
    receiptId: Identity | None

    @model_validator(mode="after")
    def check_status(self):
        amounts = {"depositReturnAmount", "unassociatedReturnAmount"}
        if amounts & self.model_fields_set and (
            self.status != "READY"
            or self.depositReturnAmount is None
            or self.unassociatedReturnAmount is None
        ):
            raise ValueError("invalid return amounts")
        if self.status == "READY" and (not self.ledgerInvoiceNo or self.receivableAmount is None):
            raise ValueError("missing preview")
        if self.status == "BLOCKED":
            if not self.reasonCodes or self.receiptId:
                raise ValueError("invalid refusal")
        elif (
            self.reasonCodes
            or not self.ledgerRevision
            or bool(self.receiptId) != (self.status == "CANCELLED")
        ):
            raise ValueError("invalid receipt")
        return self


def applied_key(row):
    """Reject stale, incomplete, forged or reordered evidence. Never rebuild mutable inputs."""
    if not row or row.delivery_state != "delivered" or not row.delivered_at:
        return None
    payload, receipt = row.payload, row.receipt
    if not isinstance(payload, dict) or not isinstance(receipt, dict):
        return None
    version = payload.get("schemaVersion")
    snapshot = payload if version == 1 else payload.get("snapshot")
    if (
        type(version) is not int
        or version not in (1, 2, 3)
        or not isinstance(snapshot, dict)
        or payload.get("source") != "MUCONT"
        or not snapshot.get("customers")
        or snapshot.get("invoiceBatchId") != row.invoice_batch_id
        or payload.get("documentVersion") != row.document_version
        or payload.get("generationId") != row.generation_id
        or type(payload.get("publicationSequence")) is not int
        or payload["publicationSequence"] != row.publication_sequence
        or row.payload_sha256 != digest(payload)
        or receipt.get("result") not in ("APPLIED", "DUPLICATE")
        or not receipt.get("ledgerInvoiceId")
        or receipt.get("schemaVersion") != version
        or receipt.get("invoiceBatchId") != row.invoice_batch_id
        or receipt.get("generationId") != row.generation_id
        or type(receipt.get("publicationSequence")) is not int
        or receipt.get("publicationSequence") != row.publication_sequence
    ):
        return None
    if version in (2, 3):
        if not payload.get("plan") or receipt.get("plan") != payload["plan"]:
            return None
        if receipt["result"] == "DUPLICATE" and (row.evidence or {}).get(
            "verified_duplicate"
        ) != digest([row.payload_sha256, receipt]):
            return None
    try:
        return PublicationKey(
            generationId=row.generation_id,
            publicationSequence=row.publication_sequence,
            payloadHash=row.payload_sha256,
        ).model_dump()
    except ValueError:
        return None


def send(settings, action, command, handle):
    """No database transaction, browser credentials, redirects or request body logging."""
    from ..shipments.invoice_batches import InvoiceBatchConflictError

    if (
        not handle
        or not settings.muledger_invoice_delivery_enabled
        or not settings.muledger_invoice_delivery_token
    ):
        raise InvoiceBatchConflictError("未启用账务撤销通道或员工登录已失效，已保留发票")
    try:
        model = Preview if action == "preview" else Commit
        request = model.model_validate(command)
        base = integration_base(settings).rsplit("/", 1)[0] + "/v1/invoice-cancellations/"
        headers = {**invoice_headers(settings), "X-Staff-Session": handle}
        with invoice_client(settings, httpx.Timeout(12, connect=3)) as client:
            response = client.post(
                base + action, headers=headers, json=request.model_dump(), follow_redirects=False
            )
        if response.status_code in (401, 403):
            raise PermissionError
        if response.status_code != 200:
            raise ValueError
        reply = Reply.model_validate(response.json())
        if any(
            getattr(reply, key) != value
            for key, value in request.model_dump(exclude={"expectedRevision"}).items()
        ):
            raise ValueError
        if reply.status != "BLOCKED":
            if action == "preview" and reply.status != "READY":
                raise ValueError
            if action != "preview" and (
                reply.status != "CANCELLED" or reply.ledgerRevision != request.expectedRevision
            ):
                raise ValueError
        return reply
    except PermissionError:
        raise InvoiceBatchConflictError(
            "当前账号无法核实账务撤销权限，请重新登录或由有权管理员处理；发票已保留"
        ) from None
    except (httpx.HTTPError, OSError, ValueError, PrepaymentError):
        raise InvoiceBatchConflictError(
            "未能核实账务撤销结果，发票已保留。请稍后在原票重试，勿重复开票"
        ) from None
