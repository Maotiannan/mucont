"""Read only the current mark by stable customer ID; snapshots stay immutable."""
from copy import deepcopy
from dataclasses import dataclass
from time import monotonic

import httpx
from mu_contract_api.core.config import Settings
from .document_identity import DocumentCustomerRef, resolve_document_customers


class MasterMarkUnavailable(ValueError):
    def __init__(self, message, *, status_code=400):
        super().__init__(message)
        self.status_code = status_code


@dataclass(frozen=True)
class MasterMark:
    customer_id: str
    state: str
    mark: str | None = None
    source_version: str | None = None

    @property
    def available(self):
        return self.state == "current"

    def metadata(self):
        data = {"customerId": self.customer_id, "state": self.state, "sourceVersion": self.source_version}
        if not self.available:
            data["message"] = self.problem
        return data

    @property
    def problem(self):
        return {
            "unchecked": "生成时核实最新客户唛头",
            "missing": "客户主档查无此正式编码，请重新匹配客户",
            "unavailable": "客户主档暂不可用，未能核实最新客户唛头，请稍后重试",
            "conflict": "客户编码与已关联客户档案不一致，请重新匹配客户",
            "ambiguous": "该 ORDER NO 对应多个客户，请明确选择客户",
            "no_match": "当前账号在 Ledger 未匹配到该单号对应的客户，请核对单号或重新匹配客户",
            "inactive": "MuCont 本地客户档案已停用，请联系管理员核实或重新匹配其他有效客户",
            "unbound": "客户编码未能对应有效客户档案，请重新匹配客户",
        }[self.state]

    def require_current(self, order_no=""):
        if not self.available:
            prefix = f"ORDER NO {order_no}：" if order_no else ""
            raise MasterMarkUnavailable(prefix + self.problem, status_code=503 if self.state == "unavailable" else 400)


# Process-local cache only. Generation always bypasses it; no business writes.
_cache = {}


def fetch_master_marks(customer_ids, *, settings=None, fresh=False, strict=False):
    settings = settings or Settings()
    ids = sorted({value for value in customer_ids if value})
    if not ids:
        return {}
    key = (settings.muledger_base_url, settings.muledger_host_header, settings.muledger_customers_read_token)
    result = {}
    pending = []
    for identity in ids:
        cached = _cache.get((key, identity))
        if not fresh and cached and monotonic() - cached[0] < settings.muledger_customer_marks_cache_seconds:
            result[identity] = cached[1]
        else:
            pending.append(identity)
    if pending:
        headers = {"Authorization": "Bearer " + settings.muledger_customers_read_token}
        if settings.muledger_host_header: headers["Host"] = settings.muledger_host_header
        if settings.muledger_forwarded_proto: headers["X-Forwarded-Proto"] = settings.muledger_forwarded_proto
        try:
            if not settings.muledger_base_url or not settings.muledger_customers_read_token:
                raise ValueError("customer_mark_source_not_configured")
            with httpx.Client(base_url=settings.muledger_base_url, headers=headers, timeout=5,
                    trust_env=False, verify=settings.muledger_tls_verify) as client:
                for start in range(0, len(pending), 200):
                    chunk = pending[start:start + 200]
                    response = client.post("/api/integrations/mucont/v1/customers/marks", json={"customerIds":chunk})
                    response.raise_for_status()
                    payload = response.json()
                    items = payload["items"]
                    missing = payload["missingCustomerIds"]
                    returned = [item["customerId"] for item in items] + missing
                    if len(returned) != len(set(returned)) or set(returned) != set(chunk):
                        raise ValueError("invalid_customer_marks_response")
                    for item in items:
                        if not (item["mark"] is None or isinstance(item["mark"],str)) or not isinstance(item["sourceVersion"],str):
                            raise ValueError("invalid_customer_mark")
                        result[item["customerId"]] = MasterMark(item["customerId"], "current", item["mark"], item["sourceVersion"])
                    result.update({identity:MasterMark(identity,"missing") for identity in missing})
        except (httpx.HTTPError, ValueError, KeyError, TypeError):
            result.update({identity:MasterMark(identity,"unavailable") for identity in pending})
        for identity in pending:
            _cache[(key, identity)] = monotonic(), result[identity]
        # Bounded per-process cache, never an accumulating customer database.
        if len(_cache) > 4000:
            for old in list(_cache)[:len(_cache)-4000]: _cache.pop(old,None)
    if strict:
        for mark in result.values():
            mark.require_current()
    return result


def staff_marks(session, sources):
    from fastapi import HTTPException

    from .document_identity import staff_document_codes

    if not session.info["staff"].allows("customer"):
        raise HTTPException(403, "当前账号无客户读取权限，不能核实最新唛头")

    def checked(callback, argument, order_no):
        if not callable(callback):
            MasterMark("", "unavailable").require_current(order_no)
        try:
            return callback(argument)
        except HTTPException as exc:
            if exc.status_code == 403:
                raise HTTPException(403, "当前账号无法访问该客户，请核对 Ledger 客户权限或重新匹配客户") from None
            if exc.status_code == 503:
                MasterMark("", "unavailable").require_current(order_no)
            raise

    def lookup(order):
        return checked(session.info.get("match_order_customer"), order, order)

    codes = staff_document_codes(session, set(sources.values()), lookup)
    verified = {}
    result = {}
    for key, ref in sources.items():
        state, code = codes[ref]
        if state != "current":
            MasterMark("", state).require_current(ref.order_no)
        if code not in verified:
            profile = checked(session.info.get("verify_customer"), code, ref.order_no)["profile"]
            verified[code] = MasterMark(code, "current", profile["mark"] or "")
        result[key] = verified[code]
    return result


def generation_marks(customer_ids, *, session_factory, settings=None):
    return local_customer_marks(
        customer_ids, session_factory=session_factory, fresh=True, strict=True,
        settings=settings,
    )


def local_customer_marks(
    customer_ids, *, session_factory, fresh=False, strict=False, settings=None,
):
    # The key identifies the caller's row/order. The same placeholder can belong
    # to different ORDER NOs and cannot itself key a batch of document facts.
    sources = customer_ids if isinstance(customer_ids, dict) else {
        identity: DocumentCustomerRef(identity)
        for identity in customer_ids
    }
    with session_factory() as session:
        if session.info.get("staff"):
            if not strict:
                return {key: MasterMark("", "unchecked") for key in sources}
            return staff_marks(session, sources)
        matches = resolve_document_customers(session, set(sources.values()))
    bindings = {}
    result = {}
    for key, ref in sources.items():
        match = matches[ref]
        if match.customer is None:
            result[key] = MasterMark("", match.state)
            if strict:
                result[key].require_current(ref.order_no)
        else:
            bindings[key] = match.customer.muledger_customer_id
    if not (settings or Settings()).muledger_base_url:
        marks = {
            row.muledger_customer_id: MasterMark(row.muledger_customer_id, "current",
                                                 row.source_payload.get("mark"), row.source_updated_at)
            for match in matches.values() if (row := match.customer) and row.is_active
        }
        for code in bindings.values():
            marks.setdefault(code, MasterMark(code, "missing"))
    else:
        marks = fetch_master_marks(bindings.values(), settings=settings, fresh=fresh)
    for key, ledger_id in bindings.items():
        result[key] = marks[ledger_id]
        if strict:
            result[key].require_current(sources[key].order_no)
    return result


def mark_snapshot(snapshot, mark):
    """Projection only: empty master mark explicitly clears every legacy alias."""
    output = deepcopy(snapshot or {})
    if mark.state == "unchecked":
        output.pop("mark_sync", None)
        return output
    output["mark_sync"] = mark.metadata()
    if mark.available:
        for field in ("mark", "mark_text", "markText", "shipping_mark", "shippingMark"):
            output[field] = mark.mark or ""
    return output


def project_invoice_model(model, marks):
    return model.model_copy(update={"customers":tuple(context.model_copy(update={
        "lines":[line.model_copy(update={"shipping_mark":marks[context.customer_id].mark or ""}) for line in context.lines],
    }) for context in model.customers)})
