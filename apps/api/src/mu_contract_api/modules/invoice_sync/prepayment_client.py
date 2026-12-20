"""Bounded V2 calls, always outside source transactions; never log remote bodies."""

import re
from urllib.parse import quote, urlsplit, urlunsplit

import httpx

from mu_contract_api.core.config import LEDGER_DELIVERY
from mu_contract_api.modules.accounts.staff_transport import ledger_verify

from .prepayment_contract import (
    PlanResponse,
    PreviewRequest,
    PreviewResponse,
    ReleaseRequest,
    ReserveRequest,
    validate_response, schema_for,
)


class PrepaymentError(ValueError):
    def __init__(self, code, *, retryable=False):
        self.code = code
        self.retryable = retryable
        super().__init__(code)

    @property
    def operator_message(self):
        if self.code == "PREPAYMENT_SOURCE_CONFLICT":
            return "预付款来源与收款客户不符。请在发票小计核对收款客户，将开票 ORDER NO 改为该客户的订单后再生成。"
        return "未能核对本票预付款，请查看账务状态后重试。"


def invoice_headers(settings):
    headers = {"Authorization": "Bearer " + settings.muledger_invoice_delivery_token}
    if getattr(settings, "ledger_ca_file", ""):
        if settings.muledger_invoice_delivery_url != LEDGER_DELIVERY:
            raise PrepaymentError("prepayment_configuration_invalid")
        return headers
    if settings.muledger_invoice_delivery_url == LEDGER_DELIVERY:
        raise PrepaymentError("prepayment_configuration_invalid")
    for setting, header in (("muledger_host_header", "Host"), ("muledger_forwarded_proto", "X-Forwarded-Proto")):
        if value := getattr(settings, setting, "").strip():
            headers[header] = value
    return headers


def invoice_client(settings, timeout):
    return httpx.Client(
        timeout=timeout, follow_redirects=False, trust_env=False,
        verify=ledger_verify(getattr(settings, "ledger_ca_file", "")),
    )


def integration_base(settings, version=2):
    if version not in (2, 3):
        raise PrepaymentError("unsupported_schema")
    url = urlsplit(settings.muledger_invoice_delivery_url)
    if (
        url.scheme not in {"http", "https"}
        or not url.netloc
        or url.username
        or url.password
        or url.query
        or url.fragment
    ):
        raise PrepaymentError("prepayment_configuration_invalid")
    suffix = "/v1/invoice-generations"
    if not url.path.endswith(suffix):
        raise PrepaymentError("prepayment_configuration_invalid")
    return urlunsplit((url.scheme, url.netloc, url.path[: -len(suffix)] + f"/v{version}", "", ""))


class PrepaymentClient:
    def __init__(self, settings, *, client=None):
        self.base_url = integration_base(settings)
        self.version = 2
        if not settings.muledger_invoice_delivery_token:
            raise PrepaymentError("prepayment_configuration_missing")
        self.headers = invoice_headers(settings)
        self.settings = settings
        self.client = client

    def for_version(self, version):
        from copy import copy
        if version not in (2, 3):
            raise PrepaymentError("unsupported_schema")
        scoped = copy(self)
        scoped.base_url = self.base_url.rsplit("/", 1)[0] + f"/v{version}"
        scoped.version = version
        return scoped

    def _call(self, method, path, response_model, *, payload=None):
        if payload and "schemaVersion" in payload and payload["schemaVersion"] != self.version:
            return self.for_version(payload["schemaVersion"])._call(method, path, response_model, payload=payload)
        try:
            if self.client is None:
                with invoice_client(self.settings, httpx.Timeout(15, connect=3)) as client:
                    response = client.request(
                        method, self.base_url + path, json=payload, headers=self.headers, follow_redirects=False
                    )
            else:
                response = self.client.request(
                    method, self.base_url + path, json=payload, headers=self.headers, follow_redirects=False
                )
            if response.status_code != 200:
                code = f"prepayment_http_{response.status_code}"
                try:
                    remote = response.json().get("error", {}).get("code", "")
                    if isinstance(remote, str) and re.fullmatch(r"[A-Z][A-Z0-9_]{1,100}", remote):
                        code = remote
                except (ValueError, AttributeError):
                    pass
                raise PrepaymentError(
                    code,
                    retryable=response.status_code >= 500
                    or response.status_code in {408, 425, 429},
                )
            try:
                result = validate_response(response_model, response.json())
                if result.get("schemaVersion", self.version) != self.version:
                    raise ValueError("protocol_mismatch")
                return result
            except (ValueError, TypeError, KeyError):
                raise PrepaymentError("prepayment_invalid_response", retryable=True) from None
        except (httpx.HTTPError, OSError):
            raise PrepaymentError("prepayment_unavailable", retryable=True) from None

    def preview(self, snapshot):
        version = schema_for(snapshot) if snapshot["customers"] else self.version
        payload = PreviewRequest(schemaVersion=version, snapshot=snapshot).model_dump(mode="json")
        return self._call("POST", "/prepayments/preview", PreviewResponse, payload=payload)

    def reserve(self, request):
        payload = ReserveRequest.model_validate(request).model_dump(mode="json")
        return self._call("POST", "/prepayment-plans", PlanResponse, payload=payload)

    def get_by_request(self, request_id):
        return self._call(
            "GET", "/prepayment-plans?requestId=" + quote(request_id, safe=""), PlanResponse
        )

    def get(self, plan_id):
        return self._call("GET", "/prepayment-plans/" + quote(plan_id, safe=""), PlanResponse)

    def release(self, plan_id, request):
        payload = ReleaseRequest.model_validate(request).model_dump(mode="json")
        return self._call(
            "POST",
            "/prepayment-plans/" + quote(plan_id, safe="") + "/release",
            PlanResponse,
            payload=payload,
        )
