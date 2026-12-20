"""Resolved invoice facts shared by INV, PL, PD and General PL renderers.

No database, storage or template access belongs in this module. Preserve the
serialized contract: existing snapshots and callers use these field names.
"""
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field


class InvoiceFreightSummaryLine(BaseModel):
    order_numbers: list[str]
    freight_allocation: Decimal
    volume: Decimal
    packages: Decimal


class InvoiceDocumentLine(BaseModel):
    line_id: str
    shipment_allocation_id: str | None = None
    source_worklist_row_id: str | None = None
    source_pi_line_id: str | None = None
    order_no: str
    item_no: str
    product_name: str
    specification: str | None = None
    packing: str | None = None
    quantity: Decimal
    unit: str
    unit_price: Decimal
    packages: Decimal
    gross_weight: Decimal
    net_weight: Decimal
    cbm: Decimal
    image_path: str | None = None
    shipping_mark: str | None = None
    shipment_entry_key: str | None = None
    display_position: int | None = Field(default=None, ge=0)


class InvoiceCustomerDocumentContext(BaseModel):
    invoice_batch_id: str
    confirmed_version: int | None = None
    invoice_number: str
    customer_id: str
    customer_name: str
    customer_address: str | None = None
    customer_phone: str | None = None
    muledger_customer_id: str | None = None
    customer_profile_read_id: str | None = None
    order_numbers: list[str]
    order_display_numbers: dict[str, str] = Field(default_factory=dict)
    invoice_date: str | None = None
    currency: str = "USD"
    carrier: str | None = None
    container_no: str | None = None
    consignee: str | None = None
    lines: list[InvoiceDocumentLine] = Field(default_factory=list)
    freight_allocation: Decimal = Decimal("0.00")
    order_fees: dict[str, Decimal] = Field(default_factory=dict)
    freight_summary: list[InvoiceFreightSummaryLine] = Field(default_factory=list)
    shipment_entry_key: str | None = None

    def for_rendering(self) -> "InvoiceCustomerDocumentContext":
        """Pure presentation copy. Source identity, claims and fees stay raw upstream."""
        if not self.order_display_numbers:
            return self
        def display(value):
            return self.order_display_numbers.get(value.strip().upper(), value)
        return self.model_copy(update={
            "order_numbers": [display(order) for order in self.order_numbers],
            "lines": [line.model_copy(update={"order_no":display(line.order_no)}) for line in self.lines],
            "order_fees": {display(order):amount for order,amount in self.order_fees.items()},
            "freight_summary": [row.model_copy(update={"order_numbers":[display(order) for order in row.order_numbers]})
                for row in self.freight_summary],
            "order_display_numbers": {},
        })


class InvoiceBatchDocumentModel(BaseModel):
    """One resolved confirmed version consumed by every invoice renderer."""

    model_config = ConfigDict(frozen=True)

    schema_version: int = 1
    invoice_batch_id: str
    invoice_number: str
    confirmed_version: int | None = None
    source_pi_ids: tuple[str, ...] = Field(default_factory=tuple)
    customers: tuple[InvoiceCustomerDocumentContext, ...] = Field(default_factory=tuple)

    @classmethod
    def from_customer_contexts(
        cls,
        *,
        invoice_batch_id: str,
        invoice_number: str,
        contexts: list[InvoiceCustomerDocumentContext] | tuple[InvoiceCustomerDocumentContext, ...],
        confirmed_version: int | None = None,
        source_pi_ids: list[str] | tuple[str, ...] = (),
    ) -> "InvoiceBatchDocumentModel":
        if any(context.invoice_batch_id != invoice_batch_id for context in contexts):
            raise ValueError("所有客户上下文必须属于同一个发票批次")
        context_invoice_numbers = {context.invoice_number for context in contexts}
        if len(context_invoice_numbers) > 1:
            raise ValueError("所有客户上下文必须使用同一个发票号")
        versions = {context.confirmed_version for context in contexts}
        if len(versions) > 1 or (versions and confirmed_version is not None and versions != {confirmed_version}):
            raise ValueError("所有客户上下文必须使用同一个确认版本")
        if confirmed_version is None and versions:
            confirmed_version = next(iter(versions))
        return cls(
            invoice_batch_id=invoice_batch_id,
            invoice_number=invoice_number,
            confirmed_version=confirmed_version,
            source_pi_ids=tuple(dict.fromkeys(str(value) for value in source_pi_ids if str(value).strip())),
            customers=tuple(contexts),
        )

    def general_context(self) -> InvoiceCustomerDocumentContext:
        """Build the General PL view without mutating customer contexts."""
        lines = ordered_document_lines(self.customers)
        first = self.customers[0] if self.customers else None
        return InvoiceCustomerDocumentContext(
            invoice_batch_id=self.invoice_batch_id,
            confirmed_version=self.confirmed_version,
            invoice_number=self.invoice_number,
            customer_id="general",
            customer_name="General Packing List",
            order_numbers=list(dict.fromkeys(line.order_no for line in lines)),
            invoice_date=next((context.invoice_date for context in self.customers if context.invoice_date), None),
            currency=first.currency if first else "USD",
            carrier=next((context.carrier for context in self.customers if context.carrier), None),
            container_no=next((context.container_no for context in self.customers if context.container_no), None),
            consignee=next((context.consignee for context in self.customers if context.consignee), None),
            lines=lines,
        )

    def source_manifest(self) -> dict:
        """Generation-time lineage only; not a frozen input or asset snapshot."""
        return {
            "schema_version": self.schema_version,
            "invoice_batch_id": self.invoice_batch_id,
            "confirmed_version": self.confirmed_version,
            "source_pi_ids": list(self.source_pi_ids),
            "lines": [
                {
                    "invoice_draft_line_id": line.line_id,
                    "shipment_allocation_id": line.shipment_allocation_id,
                    "worklist_row_id": line.source_worklist_row_id,
                    "pi_line_id": line.source_pi_line_id,
                }
                for line in ordered_document_lines(self.customers)
            ],
        }


def ordered_document_lines(contexts) -> list[InvoiceDocumentLine]:
    """Old snapshots retain their flattened order; new snapshots carry global rank."""
    lines = [line for context in contexts for line in context.lines]
    if not any(line.display_position is not None for line in lines):
        return lines
    positions = [line.display_position for line in lines]
    if None in positions or set(positions) != set(range(len(lines))):
        raise ValueError('发票生成输入的全局行顺序不完整或重复')
    return sorted(lines, key=lambda line:line.display_position)
