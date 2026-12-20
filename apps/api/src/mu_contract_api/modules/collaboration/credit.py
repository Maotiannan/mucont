"""Explicit invoice insurance selection; never inferred from a PI or customer."""

from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from urllib.parse import quote, urlsplit
from typing import Literal

import httpx
from fastapi import Depends
from pydantic import Field, model_validator

from mu_contract_api.core.config import Settings, get_settings
from mu_contract_api.core.database import session_scope
from mu_contract_api.modules.accounts.staff_transport import ledger_verify
from mu_contract_api.modules.collaboration.auth import fail
from mu_contract_api.modules.collaboration.schemas import ContractModel
from mu_contract_api.modules.shipments.invoice_metadata import apply_invoice_metadata
from mu_contract_api.modules.shipments.workflow_locks import lock_invoice_batch
from mu_contract_api.modules.shipments.models import InvoiceBatchRecord
from mu_contract_api.modules.shipments.workflow_audit import (
    audit_workflow_change,
    workflow_snapshot,
)

CONTRACT = "credit-records/1.0.0"
PATH = "/api/integrations/collaboration/v1/credit-records"


class CreditEdits(ContractModel):
    order_name: str | None = Field(default=None, max_length=191)
    credit_amount: str | None = Field(default=None, pattern=r"^\d{1,16}(\.\d{1,2})?$")
    company_name: str | None = Field(default=None, max_length=10000)
    address: str | None = Field(default=None, max_length=10000)
    phone: str | None = Field(default=None, max_length=191)
    customer_code: str | None = Field(default=None, max_length=191)
    credit_code: str | None = Field(default=None, max_length=191)


class CreditSelection(ContractModel):
    expected_version: int = Field(strict=True, ge=1)
    credit_record_id: str | None = Field(max_length=191)
    source_version: str | None = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    mode: Literal["confirm", "override", "writeback"] = "confirm"
    fields: CreditEdits | None = None
    request_id: str | None = Field(
        default=None, min_length=1, max_length=128, pattern=r"^[A-Za-z0-9_-]+$"
    )

    @model_validator(mode="after")
    def explicit_writeback(self):
        if self.mode == "confirm" and self.fields is not None:
            raise ValueError("直接确认不能携带修改字段")
        if self.mode != "confirm" and (self.fields is None or not self.fields.model_fields_set):
            raise ValueError("修改后确认必须明确提供修改字段")
        if self.mode == "writeback" and not self.request_id:
            raise ValueError("回写确认必须提供requestId")
        return self


class CreditSource:
    def __init__(self, base_url: str, token: str, *, transport=None, protocol="v1", write_token="", ca_file=""):
        self.ca_file = ca_file
        self.base_url, self.token, self.transport = base_url, token, transport
        self.protocol, self.write_token = protocol, write_token
        self.contract = "credit-records/2.0.0" if protocol == "v2" else CONTRACT
        self.path = PATH.replace("/v1/", "/v2/") if protocol == "v2" else PATH

    def get(self, path: str, params=None):
        return self.request("GET", path, params=params)

    def request(self, method, path, *, params=None, body=None, extra_headers=None):
        token = self.write_token if method == "POST" else self.token
        url = urlsplit(self.base_url)
        if (
            not token
            or not url.hostname
            or url.username
            or url.password
            or url.query
            or url.fragment
            or (
                url.scheme != "https"
                and not (url.scheme == "http" and url.hostname in {"localhost", "127.0.0.1", "::1"})
            )
        ):
            fail(503, "source_unavailable", "信保来源未配置，原发票仍可正常使用")
        try:
            with httpx.Client(
                base_url=self.base_url,
                headers={"Authorization": f"Bearer {token}", **(extra_headers or {})},
                timeout=15,
                follow_redirects=False,
                trust_env=False,
                transport=self.transport,
                verify=ledger_verify(self.ca_file),
            ) as client:
                with client.stream(method, path, params=params, json=body) as response:
                    if response.status_code==403 and extra_headers:
                        fail(403,"access_denied","信保回写授权已失效，请重新核实客户和权限")
                    if response.status_code == 404:
                        fail(404, "source_not_found", "此信保来源已不存在，历史选择保留")
                    if response.status_code == 429:
                        fail(429, "rate_limited", "信保来源暂时限流，请稍后重试")
                    if response.status_code == 409:
                        fail(
                            409,
                            "source_version_conflict",
                            "Ledger资料已变化或请求冲突，请重新读取；未将失败结果保存为信保选择",
                        )
                    if response.status_code in {400, 422}:
                        fail(
                            422,
                            "source_validation_failed",
                            "Ledger未接受修改：请检查客人编码、信保代码、名称、电话和正数额度",
                        )
                    if (
                        response.status_code != 200
                        or response.headers.get("X-Collaboration-Contract") != self.contract
                    ):
                        fail(503, "source_unavailable", "信保来源暂不可用，未更新本次选择")
                    content = bytearray()
                    for chunk in response.iter_bytes():
                        content.extend(chunk)
                        if len(content) > 2 * 1024 * 1024:
                            fail(502, "source_invalid", "信保来源响应超出限制")
                    import json

                    return json.loads(content)
        except (httpx.HTTPError, ValueError):
            fail(503, "source_unavailable", "信保来源暂不可用，未更新本次选择")

    def page(self, cursor: str | None):
        data = self.get(self.path, {"limit": 50, **({"cursor": cursor} if cursor else {})})
        if (
            not isinstance(data, dict)
            or not isinstance(data.get("items"), list)
            or type(data.get("hasMore")) is not bool
            or (data["hasMore"] and (not data.get("nextCursor") or data["nextCursor"] == cursor))
            or (not data["hasMore"] and data.get("nextCursor") is not None)
        ):
            fail(502, "source_invalid", "信保来源分页不符合契约")
        # Keep one source page. Do not pretend a partial page is a full catalog.
        if self.protocol == "v2":
            from mu_contract_api.modules.collaboration.credit_v2 import _positive

            data = {
                **data,
                "items": [
                    record
                    for record in data["items"]
                    if isinstance(record, dict)
                    and record.get("creditState") == "AVAILABLE"
                    and _positive(record.get("creditAmount"))
                ],
            }
        return data

    def selection(self, payload: CreditSelection):
        if payload.credit_record_id is None:
            if payload.source_version is not None:
                fail(422, "validation_failed", "清空信保时不得指定来源版本")
            return None
        record = self.get(self.path + "/" + quote(payload.credit_record_id, safe=""))
        if not isinstance(record, dict) or record.get("creditRecordId") != payload.credit_record_id:
            fail(502, "source_invalid", "信保来源身份不一致")
        if record.get("sourceVersion") != payload.source_version:
            fail(409, "source_version_conflict", "信保来源已变化，请重新读取并预览")
        try:
            amount = Decimal(record.get("creditAmount") or "0")
            valid_amount = amount.is_finite() and amount > 0
        except (InvalidOperation, TypeError, ValueError):
            valid_amount = False
        if (
            record.get("creditState") != "AVAILABLE"
            or not valid_amount
            or record.get("currency") != "USD"
            or not str(record.get("companyName") or "").strip()
        ):
            fail(422, "validation_failed", "请选择有有效额度且公司名称完整的信保来源")
        return {
            key: record.get(key)
            for key in (
                "creditRecordId",
                "companyName",
                "creditAmount",
                "currency",
                "sourceVersion",
                "sourceUpdatedAt",
            )
        }


def get_credit_source(settings: Settings = Depends(get_settings)):
    return CreditSource(
        settings.collaboration_credit_base_url,
        settings.collaboration_credit_token,
        protocol=settings.collaboration_credit_api_version,
        write_token=settings.collaboration_credit_write_token,
        ca_file=settings.ledger_ca_file,
    )


def select_credit(
    factory,
    batch_id: str,
    payload: CreditSelection,
    source: CreditSource,
    operator: str,
    *,
    execute: bool,
):
    if source.protocol == "v2":
        from mu_contract_api.modules.collaboration.credit_v2 import select_credit_v2

        return select_credit_v2(factory, batch_id, payload, source, operator, execute=execute)
    if payload.mode != "confirm":
        fail(503, "source_unavailable", "修改信保需Ledger V2接口，未回写旧来源")
    # Read remote source before opening a write transaction; revalidate its
    # exact version on save, never accept browser-supplied company text.
    selection = source.selection(payload)
    with session_scope(factory) as session:
        batch = (
            lock_invoice_batch(session, batch_id)
            if execute
            else session.get(InvoiceBatchRecord, batch_id)
        )
        if batch is None:
            fail(404, "not_found", "发票批次不存在")
        if batch.row_version != payload.expected_version:
            fail(409, "version_conflict", "发票已变化，请保留选择并重新预览")
        previous = (batch.header_snapshot or {}).get("credit_insurance")
        changed = previous != selection
        if execute and changed:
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
                metadata={"selectedAt": datetime.now(UTC).isoformat(), "sourceContract": CONTRACT},
            )
        return {
            "previous": previous,
            "selection": selection,
            "changed": changed,
            "version": batch.row_version,
        }
