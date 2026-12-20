"""Pure, immutable financial projection of the successful generation input."""
import hashlib
import json
from datetime import UTC
from decimal import Decimal

from mu_contract_api.modules.shipments.invoice_amounts import invoice_amounts


def stable_json(value) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def digest(value) -> str:
    return hashlib.sha256(stable_json(value).encode()).hexdigest()


def model_digest(model) -> str:
    return digest(model.model_dump(mode="json"))


def text(value, *, limit=128):
    value = str(value or "").strip()
    if not value or len(value) > limit:
        raise ValueError("invalid_identity")
    return value


def amount(value, *, signed=False):
    if not value.is_finite() or abs(value) >= Decimal("10000000000000000") or (not signed and value < 0):
        raise ValueError("invalid_amount")
    return format(value.copy_abs() if value == 0 else value, ".2f")


def build_snapshot(model, *, generation_id, publication_sequence, generated_at):
    if not model.confirmed_version or not model.customers:
        raise ValueError("missing_confirmed_generation")
    customers = []
    groups = set()
    total = Decimal(0)
    for context in model.customers:
        group = text(context.customer_id)
        ledger_id = text(context.muledger_customer_id)
        if ledger_id.startswith("local:") or group in groups or context.currency != "USD":
            raise ValueError("invalid_customer_binding")
        if (context.invoice_batch_id != model.invoice_batch_id
                or context.confirmed_version != model.confirmed_version
                or context.invoice_number != model.invoice_number):
            raise ValueError("inconsistent_generation")
        groups.add(group)
        numbers = list(dict.fromkeys(order.strip() for order in context.order_numbers if order.strip()))
        if not numbers:
            raise ValueError("missing_order_refs")
        values = invoice_amounts(context)
        if values.goods + values.adjustment + values.freight != values.total:
            raise ValueError("inconsistent_amounts")
        marks = dict.fromkeys((line.shipping_mark or "").strip() for line in context.lines
                             if (line.shipping_mark or "").strip())
        customers.append({"billingGroupId": group, "muledgerCustomerId": ledger_id,
            "customerSnapshot": {"mark": "\n".join(marks), "name": context.customer_name,
                                 "phone": context.customer_phone, "city": None},
            "orderRefs": [{"sourceOrderNo": text(order, limit=191),
                "displayOrderNo": text(context.order_display_numbers.get(order.upper(), order), limit=191)}
                for order in numbers],
            "goodsAmount": amount(values.goods), "adjustmentAmount": amount(values.adjustment, signed=True),
            "freightAmount": amount(values.freight), "totalAmount": amount(values.total)})
        total += values.total
    return {"schemaVersion": 1, "source": "MUCONT", "generationId": text(generation_id),
        "publicationSequence": publication_sequence, "invoiceBatchId": text(model.invoice_batch_id),
        "invoiceNo": text(model.invoice_number), "generatedAt": generated_at.astimezone(UTC).isoformat().replace("+00:00", "Z"),
        "documentVersion": model.confirmed_version, "currency": "USD",
        "invoiceTotal": amount(total), "customers": customers}
