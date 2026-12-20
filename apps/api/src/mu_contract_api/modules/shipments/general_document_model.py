"""One frozen set of invoice facts for General INV and General PI.

No PI/product/packing calculations or database reads belong in these documents.
"""
import secrets
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

from pydantic import BaseModel, ConfigDict

from mu_contract_api.modules.shipments.invoice_document_model import (
    InvoiceCustomerDocumentContext,
    InvoiceDocumentLine,
    ordered_document_lines,
)


def fixed_document_date(saved: str | None, *, today: date, randbelow=secrets.randbelow) -> date:
    return date.fromisoformat(saved) if saved else today - timedelta(days=75 - randbelow(31))


def missing_general_fields(credit: dict, consignee: str | None) -> list[str]:
    missing = [label for key, label in (
        ("orderName", "信保 ORDER NAME"), ("companyName", "信保公司名称"),
        ("address", "信保公司地址"), ("phone", "信保公司电话"),
    ) if not str(credit.get(key) or "").strip()]
    if not (consignee or "").strip():
        missing.append("本票 Consignee")
    return missing


class GeneralDocumentInput(BaseModel):
    model_config = ConfigDict(frozen=True)
    schema_version: int = 1
    invoice_batch_id: str
    invoice_number: str
    order_name: str
    company_name: str
    address: str
    phone: str
    consignee: str
    container_no: str
    reference_date: date
    generated_date: date
    shipping_mark: str
    lines: tuple[InvoiceDocumentLine, ...]
    freight: Decimal
    total_volume: Decimal

    @property
    def reference_number(self) -> str:
        return f"{self.order_name}-{self.reference_date:%Y%m%d}"

    @property
    def goods_total(self) -> Decimal:
        return sum((line.quantity * line.unit_price for line in self.lines), Decimal(0)).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP)

    @property
    def inv_total(self) -> Decimal:
        return self.goods_total + self.freight

    @property
    def total_packages(self) -> Decimal:
        return sum((line.packages for line in self.lines), Decimal(0))

    @classmethod
    def from_contexts(cls, *, contexts: list[InvoiceCustomerDocumentContext], credit: dict, **fields):
        from mu_contract_api.modules.shipments.invoice_documents import (
            _largest_volume_context,
            _shipping_mark,
        )
        selected = _largest_volume_context(contexts)
        lines = tuple(ordered_document_lines(contexts))
        # Each customer carries the SAME whole-invoice freight table.
        summary = contexts[0].freight_summary if contexts else []
        volume = sum((row.volume for row in summary), Decimal(0)) if summary else sum(
            (line.cbm for line in lines), Decimal(0))
        return cls(**fields, order_name=str(credit["orderName"]).strip(),
            company_name=str(credit["companyName"]).strip(), address=str(credit["address"]).strip(),
            phone=str(credit["phone"]).strip(), shipping_mark=_shipping_mark(selected) if selected else "",
            lines=lines, total_volume=volume)
