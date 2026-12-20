"""The exact INV amount rules, shared by rendering and generated-ledger snapshots."""
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP


def money(value: Decimal) -> Decimal:
    return value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def document_whole_dollars(value: Decimal) -> Decimal:
    """Print the cent-denominated invoice amount to the nearest dollar."""
    return money(value).to_integral_value(rounding=ROUND_HALF_UP)


def order_fees(context) -> list[tuple[str, Decimal]]:
    orders = dict.fromkeys(order.strip() for order in context.order_numbers if order.strip())
    return [(order, money(context.order_fees[order])) for order in orders if context.order_fees.get(order)]


@dataclass(frozen=True)
class InvoiceAmounts:
    goods: Decimal
    adjustment: Decimal
    freight: Decimal
    total: Decimal


def invoice_amounts(context) -> InvoiceAmounts:
    # The receivable sums unrounded quantity*price lines before settling to cents.
    raw_goods = sum((line.quantity * line.unit_price for line in context.lines), Decimal(0))
    freight = money(context.freight_allocation)
    adjustment = sum((value for _, value in order_fees(context)), Decimal(0))
    return InvoiceAmounts(money(raw_goods), money(adjustment), freight,
                          money(raw_goods + freight + adjustment))
