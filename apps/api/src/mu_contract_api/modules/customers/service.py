from typing import Any
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from mu_contract_api.modules.customers.models import Customer
from mu_contract_api.modules.customers.schemas import (
    SYNCED_CUSTOMER_FIELD_NAMES,
    CustomerSyncSummary,
    ExistingCustomerSnapshot,
    MappedMULEDGERCustomer,
)


def _clean_text(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _clean_email(value: Any) -> str | None:
    text = _clean_text(value)
    return text.lower() if text else None


def _first_present(payload: dict[str, Any], keys: tuple[str, ...]) -> Any:
    for key in keys:
        if key in payload:
            return payload[key]
    return None


def map_muledger_customer_payload(payload: dict[str, Any]) -> MappedMULEDGERCustomer:
    if payload.get("completeness") == "MASTER_FULL":
        profile = payload["profile"]
        payload = {**profile, "id": payload["customerId"], "completeness": "MASTER_FULL",
                   "capturedAt": payload["capturedAt"], "shortName": profile.get("name"),
                   "legalName": profile.get("companyName") or profile.get("name"),
                   "billingAddress": profile.get("companyAddress"),
                   "shippingAddress": profile.get("companyAddress")}
    muledger_customer_id = _clean_text(_first_present(payload, ("id", "customerId", "uuid")))
    if muledger_customer_id is None:
        raise ValueError("MULEDGER customer payload requires a unique customer ID")

    short_name = _clean_text(_first_present(payload, ("shortName", "short_name", "name")))
    legal_name = _clean_text(_first_present(payload, ("legalName", "legal_name", "companyName", "name")))
    if legal_name is None:
        legal_name = short_name or muledger_customer_id

    language = (_clean_text(payload.get("defaultLanguage")) or "zh").lower()

    return MappedMULEDGERCustomer(
        muledger_customer_id=muledger_customer_id,
        customer_code=_clean_text(_first_present(payload, ("code", "customerCode", "customerNo"))),
        short_name=short_name,
        legal_name=legal_name,
        email=_clean_email(payload.get("email")),
        phone=_clean_text(payload.get("phone")),
        default_language=language,
        billing_address=_clean_text(_first_present(payload, ("billingAddress", "address"))),
        shipping_address=_clean_text(payload.get("shippingAddress")),
        tax_id=_clean_text(_first_present(payload, ("taxId", "taxNo"))),
        is_active=bool(payload.get("active", True)),
        source_updated_at=_clean_text(_first_present(payload, ("updatedAt", "lastModified"))),
        source_payload=dict(payload),
        synced_field_names=set(SYNCED_CUSTOMER_FIELD_NAMES),
    )


def customer_payload_from_order_profile_source(source_payload: dict[str, Any], profile: dict[str, Any]) -> dict[str, Any]:
    customer = source_payload.get("customer") if isinstance(source_payload.get("customer"), dict) else {}
    muledger_customer_id = _clean_text(
        customer.get("id")
        or source_payload.get("customerId")
        or source_payload.get("customer_id")
        or profile.get("customer_id")
    )
    if muledger_customer_id is None:
        raise ValueError("MU LEDGER order profile does not include a customer ID")

    display_name = _clean_text(
        customer.get("displayName")
        or customer.get("shortName")
        or customer.get("name")
        or profile.get("customer_name")
    )
    legal_name = _clean_text(customer.get("companyName") or customer.get("legalName") or profile.get("customer_name"))
    if legal_name is None:
        legal_name = display_name or muledger_customer_id

    address = _clean_text(
        customer.get("companyAddress")
        or customer.get("billingAddress")
        or customer.get("address")
        or profile.get("customer_address")
    )
    phone = _clean_text(customer.get("phone") or profile.get("customer_phone"))

    return {
        **customer,
        "completeness": "ORDER_PARTIAL",
        "id": muledger_customer_id,
        "customerId": muledger_customer_id,
        "shortName": display_name,
        "name": display_name or legal_name,
        "legalName": legal_name,
        "companyName": legal_name,
        "phone": phone,
        "billingAddress": address,
        "shippingAddress": address,
        "orderNo": profile.get("order_no") or source_payload.get("orderNo") or source_payload.get("order_no"),
        "mark": customer.get("mark") or profile.get("mark_text"),
    }


def upsert_customer_from_muledger_payload(session: Session, payload: dict[str, Any]) -> Customer:
    mapped = map_muledger_customer_payload(payload)
    customer = session.scalar(select(Customer).where(Customer.muledger_customer_id == mapped.muledger_customer_id))
    if customer is None:
        customer = Customer(
            id=str(uuid4()),
            muledger_customer_id=mapped.muledger_customer_id,
            customer_code=mapped.customer_code,
            short_name=mapped.short_name,
            legal_name=mapped.legal_name,
            default_language=mapped.default_language,
            email=mapped.email,
            phone=mapped.phone,
            billing_address=mapped.billing_address,
            shipping_address=mapped.shipping_address,
            tax_id=mapped.tax_id,
            source_updated_at=mapped.source_updated_at,
            source_payload=mapped.source_payload,
            is_active=mapped.is_active,
        )
        session.add(customer)
        session.flush()
        return customer

    completeness = payload.get("completeness")
    if completeness == "MASTER_FULL":
        # The V1 contract owns only these fields. Email, tax ID, language and
        # legacy codes are outside that contract and must remain local.
        for field in ("short_name", "legal_name", "phone", "billing_address", "shipping_address"):
            setattr(customer, field, getattr(mapped, field))
        customer.source_payload = {**(customer.source_payload or {}), **mapped.source_payload}
    elif completeness == "ORDER_PARTIAL":
        # An order fragment may enrich missing values; it cannot invalidate a
        # previously captured master profile, aliases or source revision.
        for field in ("short_name", "legal_name", "phone", "billing_address", "shipping_address"):
            value = getattr(mapped, field)
            if value and not getattr(customer, field):
                setattr(customer, field, value)
        customer.source_payload = {
            **{key: value for key, value in mapped.source_payload.items() if value not in (None, "", [])},
            **(customer.source_payload or {}),
        }
    else:
        for field in SYNCED_CUSTOMER_FIELD_NAMES - {"muledger_customer_id"}:
            setattr(customer, field, getattr(mapped, field))
        customer.source_updated_at = mapped.source_updated_at
        customer.source_payload = mapped.source_payload
    session.flush()
    return customer


def summarize_customer_sync_page(
    rows: list[dict[str, Any]],
    existing: dict[str, ExistingCustomerSnapshot],
    next_cursor: str | None,
) -> CustomerSyncSummary:
    added = 0
    updated = 0
    unchanged = 0
    disabled = 0
    changed_ids: list[str] = []

    for row in rows:
        mapped = map_muledger_customer_payload(row)
        current = existing.get(mapped.muledger_customer_id)
        if current is None:
            added += 1
            changed_ids.append(mapped.muledger_customer_id)
            continue
        if current.source_updated_at == mapped.source_updated_at and current.is_active == mapped.is_active:
            unchanged += 1
            continue
        if current.is_active and not mapped.is_active:
            disabled += 1
        else:
            updated += 1
        changed_ids.append(mapped.muledger_customer_id)

    return CustomerSyncSummary(
        added_count=added,
        updated_count=updated,
        unchanged_count=unchanged,
        disabled_count=disabled,
        changed_customer_ids=changed_ids,
        next_cursor=next_cursor,
    )
