from dataclasses import dataclass
from typing import Any

import httpx


@dataclass(frozen=True)
class SyncPage:
    items: list[dict[str, Any]]
    next_cursor: str | None


class MULEDGERClient:
    def __init__(
        self,
        http_client: httpx.AsyncClient,
        token: str,
        *,
        default_headers: dict[str, str] | None = None,
        order_lookup_path: str = "/api/orders/profile",
        order_batch_lookup_path: str = "/api/orders/profiles",
        order_consignee_write_path: str | None = "/api/customers/order-consignee/write",
    ) -> None:
        self._http_client = http_client
        self._token = token
        self._default_headers = {
            key: value
            for key, value in (default_headers or {}).items()
            if key.strip() and value.strip()
        }
        self._order_lookup_path = _normalize_path(order_lookup_path)
        self._order_batch_lookup_path = _normalize_path(order_batch_lookup_path)
        self._order_consignee_write_path = _normalize_optional_path(order_consignee_write_path)

    def _headers(self) -> dict[str, str]:
        return {**self._default_headers, "Authorization": f"Bearer {self._token}"}

    async def fetch_users_since(self, cursor: str | None) -> SyncPage:
        response = await self._http_client.get(
            "/api/sync/users",
            params={"since": cursor or ""},
            headers=self._headers(),
        )
        response.raise_for_status()
        payload = response.json()
        return SyncPage(
            items=list(payload.get("items", [])),
            next_cursor=payload.get("nextCursor"),
        )

    async def fetch_customers_since(self, cursor: str | None) -> SyncPage:
        response = await self._http_client.get(
            "/api/sync/customers",
            params={"since": cursor or ""},
            headers=self._headers(),
        )
        response.raise_for_status()
        payload = response.json()
        return SyncPage(
            items=list(payload.get("items", [])),
            next_cursor=payload.get("nextCursor"),
        )

    async def fetch_customer_options(self, *, q: str = "", limit: int = 20, cursor: str | None = None) -> dict[str, Any]:
        response = await self._http_client.get(
            "/api/integrations/mucont/v1/customers/options",
            params={"q": q, "limit": limit, **({"cursor": cursor} if cursor is not None else {})},
            headers=self._headers(),
        )
        response.raise_for_status()
        return response.json()

    async def fetch_customer_marks(self, customer_ids: list[str]) -> dict[str, Any]:
        response = await self._http_client.post("/api/integrations/mucont/v1/customers/marks",
            json={"customerIds": list(dict.fromkeys(customer_ids))}, headers=self._headers())
        response.raise_for_status()
        return response.json()

    async def fetch_customer_detail(self, customer_id: str) -> dict[str, Any]:
        from urllib.parse import quote

        response = await self._http_client.get(
            "/api/integrations/mucont/v1/customers/" + quote(customer_id, safe=""),
            headers=self._headers(),
        )
        response.raise_for_status()
        return response.json()

    async def fetch_order_profile(self, order_no: str, path: str | None = None) -> dict[str, Any]:
        normalized_path = _normalize_path(path or self._order_lookup_path)
        if _is_by_orders_path(normalized_path):
            page = await self.fetch_order_profiles([order_no], path=normalized_path)
            for item in page.items:
                if item.get("success") is False:
                    continue
                if str(item.get("orderNo") or item.get("order_no") or "").strip() == order_no.strip():
                    return dict(item)
            raise ValueError(f"MU LEDGER did not return customer data for ORDER NO {order_no.strip()}")
        response = await self._http_client.get(
            normalized_path,
            params={"order_no": order_no.strip()},
            headers=self._headers(),
        )
        response.raise_for_status()
        payload = response.json()
        if isinstance(payload, dict) and isinstance(payload.get("profile"), dict):
            return dict(payload["profile"])
        return dict(payload)

    async def fetch_order_profiles(self, order_nos: list[str], path: str | None = None) -> SyncPage:
        clean_order_nos = [order_no.strip() for order_no in order_nos if order_no.strip()]
        normalized_path = _normalize_path(path or self._order_batch_lookup_path)
        body_key = "orderNos" if _is_by_orders_path(normalized_path) else "order_nos"
        response = await self._http_client.post(
            normalized_path,
            json={body_key: clean_order_nos},
            headers=self._headers(),
        )
        response.raise_for_status()
        payload = response.json()
        if isinstance(payload, list):
            return SyncPage(items=[_normalize_order_profile_item(dict(item)) for item in payload], next_cursor=None)
        items = _extract_order_profile_items(payload)
        return SyncPage(
            items=[_normalize_order_profile_item(dict(item)) for item in items],
            next_cursor=payload.get("nextCursor") or payload.get("next_cursor"),
        )

    async def write_order_consignee(self, *, order_no: str, consignee: str) -> dict[str, Any]:
        if self._order_consignee_write_path is None:
            raise ValueError("MU LEDGER order consignee write path is not configured")
        response = await self._http_client.post(
            self._order_consignee_write_path,
            json={"orderNo": order_no.strip(), "consignee": consignee.strip()},
            headers=self._headers(),
        )
        response.raise_for_status()
        payload = response.json()
        return dict(payload) if isinstance(payload, dict) else {"payload": payload}


def _normalize_path(path: str) -> str:
    clean = path.strip() or "/"
    return clean if clean.startswith("/") else f"/{clean}"


def _normalize_optional_path(path: str | None) -> str | None:
    clean = (path or "").strip()
    if not clean:
        return None
    return _normalize_path(clean)


def _is_by_orders_path(path: str) -> bool:
    return _normalize_path(path).rstrip("/") == "/api/sync/customers/by-orders"


def _extract_order_profile_items(payload: dict[str, Any]) -> list[dict[str, Any]]:
    data = payload.get("data") if isinstance(payload.get("data"), dict) else None
    source = data or payload
    if isinstance(source.get("results"), list):
        return [dict(item) for item in source["results"]]
    if isinstance(source.get("items"), list):
        return [dict(item) for item in source["items"]]
    return []


def _normalize_order_profile_item(item: dict[str, Any]) -> dict[str, Any]:
    if item.get("success") is False:
        return item
    customer = item.get("customer") if isinstance(item.get("customer"), dict) else {}
    normalized = {
        **item,
        "orderNo": _first_present(item, ("orderNo", "order_no")) or item.get("orderNo"),
        "customerId": _first_present(item, ("customerId", "customer_id")) or customer.get("id"),
        "customerName": _first_present(
            item,
            ("customerName", "customer_name", "buyerName", "buyer_name", "name"),
        )
        or _first_present(customer, ("companyName", "displayName", "name")),
        "customerAddress": _first_present(
            item,
            ("customerAddress", "customer_address", "buyerAddress", "address"),
        )
        or _first_present(customer, ("companyAddress", "address")),
        "customerPhone": _first_present(item, ("customerPhone", "customer_phone", "buyerPhone", "phone", "tel"))
        or customer.get("phone"),
        "consignee": _first_present(item, ("consignee", "consigneeName", "consignee_name"))
        or customer.get("consignee"),
        "mark": _first_present(item, ("mark", "markText", "mark_text", "shippingMark", "shipping_mark"))
        or customer.get("mark"),
        "source_payload": item,
    }
    if item.get("invNo") and not normalized.get("piNumber"):
        normalized["invoiceNo"] = item["invNo"]
    return normalized


def _first_present(payload: dict[str, Any], keys: tuple[str, ...]) -> Any:
    for key in keys:
        value = payload.get(key)
        if value is None:
            continue
        if isinstance(value, str) and not value.strip():
            continue
        return value
    return None
