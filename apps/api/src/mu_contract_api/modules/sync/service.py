from dataclasses import dataclass
from typing import Any

from mu_contract_api.modules.accounts.models import AccountKind, InternalRole
from mu_contract_api.modules.accounts.service import map_muledger_role


@dataclass(frozen=True)
class MappedMULEDGERUser:
    muledger_user_id: str
    email: str
    name: str | None
    account_kind: AccountKind
    internal_role: InternalRole
    hierarchy_level: int
    muledger_parent_user_id: str | None
    is_active: bool


@dataclass(frozen=True)
class MULEDGERPaidInfo:
    amount: str
    currency: str = "USD"
    raw_payload: dict[str, Any] | None = None


@dataclass(frozen=True)
class MULEDGEROrderProfile:
    order_no: str
    customer_id: str | None
    customer_merge_key: str | None
    customer_name: str | None
    customer_address: str | None
    customer_phone: str | None
    consignee: str | None
    mark_text: str | None
    mark_image_url: str | None
    trade_terms: str | None
    payment_terms: str | None
    pi_number: str | None
    delivery_days: int | None
    shipment: str | None
    destination_port: str | None
    paid: MULEDGERPaidInfo | None
    source_payload: dict[str, Any]


def map_muledger_user_payload(payload: dict[str, Any]) -> MappedMULEDGERUser:
    role = str(payload["role"])
    level = int(payload["level"])
    return MappedMULEDGERUser(
        muledger_user_id=str(payload["id"]),
        email=str(payload["email"]).strip().lower(),
        name=payload.get("name"),
        account_kind=AccountKind.INTERNAL,
        internal_role=map_muledger_role(role, level),
        hierarchy_level=level,
        muledger_parent_user_id=payload.get("parentId"),
        is_active=bool(payload.get("active", True)),
    )


def map_muledger_order_profile_payload(payload: dict[str, Any]) -> MULEDGEROrderProfile:
    order_no = _clean_text(_first_present(payload, ("orderNo", "order_no", "ORDER NO", "orderNumber")))
    if order_no is None:
        raise ValueError("MU LEDGER order profile requires ORDER NO")

    return MULEDGEROrderProfile(
        order_no=order_no,
        customer_id=_clean_text(_first_present(payload, ("customerId", "customer_id"))),
        customer_merge_key=_clean_text(
            _first_present(payload, ("customerMergeKey", "customer_merge_key", "customerGroupKey", "mergeKey"))
        ),
        customer_name=_clean_text(
            _first_present(payload, ("customerName", "customer_name", "buyerName", "buyer_name", "name"))
        ),
        customer_address=_clean_text(
            _first_present(payload, ("customerAddress", "customer_address", "buyerAddress", "address"))
        ),
        customer_phone=_clean_text(
            _first_present(payload, ("customerPhone", "customer_phone", "buyerPhone", "phone", "tel"))
        ),
        consignee=_clean_text(_first_present(payload, ("consignee", "consigneeName", "consignee_name"))),
        mark_text=_clean_text(_first_present(payload, ("mark", "markText", "mark_text", "shippingMark", "shipping_mark"))),
        mark_image_url=_clean_text(
            _first_present(payload, ("markImageUrl", "mark_image_url", "markImage", "mark_image"))
        ),
        trade_terms=_clean_text(_first_present(payload, ("tradeTerms", "trade_terms", "incoterm"))),
        payment_terms=_clean_text(_first_present(payload, ("paymentTerms", "payment_terms"))),
        pi_number=_clean_text(_first_present(payload, ("piNumber", "pi_number", "invoiceNo", "invoice_no"))),
        delivery_days=_clean_int(_first_present(payload, ("deliveryDays", "delivery_days"))),
        shipment=_clean_text(_first_present(payload, ("shipment", "shipmentMethod", "shipment_method"))),
        destination_port=_clean_text(
            _first_present(payload, ("destinationPort", "destination_port", "portOfDestination"))
        ),
        paid=_map_paid_info_from_order_payload(payload),
        source_payload=dict(payload),
    )


def _clean_text(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _clean_int(value: Any) -> int | None:
    text = _clean_text(value)
    if text is None:
        return None
    try:
        return int(float(text))
    except ValueError:
        return None


def _first_present(payload: dict[str, Any], keys: tuple[str, ...]) -> Any:
    for key in keys:
        if key not in payload:
            continue
        value = payload[key]
        if value is None:
            continue
        if isinstance(value, str) and not value.strip():
            continue
        return value
    return None


def _map_paid_info(value: Any) -> MULEDGERPaidInfo | None:
    if not isinstance(value, dict):
        return None
    amount = _clean_text(_first_present(value, ("amount", "paidAmount", "paid_amount")))
    if amount is None:
        return None
    return MULEDGERPaidInfo(
        amount=amount,
        currency=_clean_text(_first_present(value, ("currency", "paidCurrency", "paid_currency"))) or "USD",
        raw_payload=dict(value),
    )


def _map_paid_info_from_order_payload(payload: dict[str, Any]) -> MULEDGERPaidInfo | None:
    nested = _map_paid_info(
        _first_present(payload, ("paid", "deposit", "advancePayment", "advance_payment"))
    )
    if nested is not None:
        return nested

    amount = _clean_text(
        _first_present(
            payload,
            (
                "paidAmount",
                "paid_amount",
                "depositAmount",
                "deposit_amount",
                "advancePaymentAmount",
                "advance_payment_amount",
            ),
        )
    )
    if amount is None:
        return None
    currency = (
        _clean_text(
            _first_present(
                payload,
                (
                    "paidCurrency",
                    "paid_currency",
                    "depositCurrency",
                    "deposit_currency",
                    "advancePaymentCurrency",
                    "advance_payment_currency",
                ),
            )
        )
        or "USD"
    )
    return MULEDGERPaidInfo(
        amount=amount,
        currency=currency,
        raw_payload={
            "amount": amount,
            "currency": currency,
        },
    )
