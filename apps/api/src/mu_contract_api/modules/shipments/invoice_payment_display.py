"""Immutable presentation sidecar; never changes legacy document serialization."""

from dataclasses import dataclass
from decimal import Decimal


@dataclass(frozen=True)
class InvoicePaymentDisplay:
    total_amount: Decimal
    prepayment_amount: Decimal
    paid_before_amount: Decimal
    remaining_amount: Decimal
    enabled: bool = True

    def __post_init__(self):
        for value in (
            self.total_amount,
            self.prepayment_amount,
            self.paid_before_amount,
            self.remaining_amount,
        ):
            if not value.is_finite() or value < 0 or value != value.quantize(Decimal(".01")):
                raise ValueError("invalid_payment_display_amount")
        if (
            self.total_amount
            != self.prepayment_amount + self.paid_before_amount + self.remaining_amount
        ):
            raise ValueError("inconsistent_payment_display_amounts")
        if not isinstance(self.enabled, bool):
            raise ValueError("invalid_payment_display_preference")

    def rows(self, total: Decimal) -> list[tuple[str, Decimal]]:
        if self.total_amount != total:
            raise ValueError("payment_display_receivable_mismatch")
        if not self.enabled:
            return []
        return [
            (label, -amount)
            for label, amount in (
                ("DEPOSIT", self.prepayment_amount),
                ("LESS: PAYMENTS RECEIVED", self.paid_before_amount),
            )
            if amount
        ]
