from decimal import Decimal
from pathlib import Path

from mu_contract_api.modules.shipments.schemas import (
    CustomerAllocationInput,
    InvoiceHeader,
    InvoiceLine,
    InvoiceSetSnapshot,
    PackingDetailFile,
    PackingDetailReplacementAudit,
    PackingDetailReplacementResult,
    PackingListLine,
    PackingScheme,
    ShipmentAllocation,
    ShipmentAllocationInput,
)


class ShipmentCalculationError(ValueError):
    pass


def select_default_packing_scheme(
    schemes: list[PackingScheme],
    product_id: str,
    customer_id: str | None = None,
    supplier_id: str | None = None,
) -> PackingScheme:
    matching_product = [scheme for scheme in schemes if scheme.product_id == product_id]
    customer_specific = [scheme for scheme in matching_product if scheme.customer_id == customer_id and customer_id]
    if customer_specific:
        return customer_specific[0]

    product_defaults = [scheme for scheme in matching_product if scheme.is_product_default]
    if product_defaults:
        return product_defaults[0]

    supplier_specific = [scheme for scheme in matching_product if scheme.supplier_id == supplier_id and supplier_id]
    if supplier_specific:
        return supplier_specific[0]

    if matching_product:
        return matching_product[0]
    raise ShipmentCalculationError("No packing scheme is available for this product")


def _require_positive(value: Decimal, label: str) -> None:
    if value <= 0:
        raise ShipmentCalculationError(f"{label} must be greater than zero")


def calculate_shipment_allocation(payload: ShipmentAllocationInput) -> ShipmentAllocation:
    scheme = payload.packing_scheme
    _require_positive(scheme.conversion_value, "Packing conversion value")
    if payload.actual_quantity is None and payload.actual_cartons is None:
        raise ShipmentCalculationError("Actual quantity or actual carton count is required")

    if payload.actual_cartons is not None:
        _require_positive(payload.actual_cartons, "Actual carton count")
        calculated_cartons = payload.actual_cartons
        calculated_quantity = payload.actual_cartons * scheme.conversion_value
    else:
        if payload.actual_quantity is None:
            raise ShipmentCalculationError("Actual quantity is required")
        _require_positive(payload.actual_quantity, "Actual quantity")
        calculated_quantity = payload.actual_quantity
        calculated_cartons = payload.actual_quantity / scheme.conversion_value

    actual_quantity = _override_decimal(payload.final_quantity_override, calculated_quantity)
    actual_cartons = _override_decimal(payload.final_cartons_override, calculated_cartons)
    gross_weight = _override_decimal(
        payload.gross_weight_override,
        actual_cartons * scheme.carton_gross_weight,
    )
    net_weight = _override_decimal(
        payload.net_weight_override,
        actual_cartons * scheme.carton_net_weight,
    )
    cbm = _override_decimal(payload.cbm_override, actual_cartons * scheme.carton_volume)

    return ShipmentAllocation(
        detail_id=payload.detail.id,
        contract_id=payload.detail.contract_id,
        customer_id=payload.detail.customer_id,
        product_id=payload.detail.product_id,
        item_no=payload.detail.item_no,
        packing_scheme_id=scheme.id,
        actual_quantity=actual_quantity,
        actual_cartons=actual_cartons,
        unit=payload.detail.unit,
        carton_unit=scheme.carton_unit,
        gross_weight=gross_weight,
        net_weight=net_weight,
        cbm=cbm,
        remarks=payload.remarks,
        used_overrides=any(
            value is not None
            for value in (
                payload.final_quantity_override,
                payload.final_cartons_override,
                payload.gross_weight_override,
                payload.net_weight_override,
                payload.cbm_override,
            )
        ),
    )


def _override_decimal(override: Decimal | None, calculated: Decimal) -> Decimal:
    return override if override is not None else calculated


def _money(value: Decimal) -> Decimal:
    return value.quantize(Decimal("0.01"))


def create_invoice_set_snapshot(
    invoice_number: str,
    contract_id: str,
    customer_id: str,
    header: InvoiceHeader,
    allocations: list[ShipmentAllocation],
    unit_prices_by_item_no: dict[str, Decimal],
    packing_detail_file: PackingDetailFile | None = None,
    contract_ids: list[str] | None = None,
    order_numbers: list[str] | None = None,
    document_invoice_number: str | None = None,
) -> InvoiceSetSnapshot:
    invoice_lines: list[InvoiceLine] = []
    packing_list_lines: list[PackingListLine] = []
    total = Decimal("0")

    for allocation in allocations:
        unit_price = unit_prices_by_item_no[allocation.item_no]
        amount = _money(allocation.actual_quantity * unit_price)
        total += amount
        invoice_lines.append(
            InvoiceLine(
                item_no=allocation.item_no,
                quantity=allocation.actual_quantity,
                unit=allocation.unit,
                unit_price=unit_price,
                currency=header.currency,
                amount=amount,
            )
        )
        packing_list_lines.append(
            PackingListLine(
                item_no=allocation.item_no,
                quantity=allocation.actual_quantity,
                unit=allocation.unit,
                packages=allocation.actual_cartons,
                gross_weight=allocation.gross_weight,
                net_weight=allocation.net_weight,
                cbm=allocation.cbm,
            )
        )

    return InvoiceSetSnapshot(
        invoice_number=invoice_number,
        document_invoice_number=document_invoice_number,
        contract_id=contract_id,
        contract_ids=_unique_text_values(contract_ids or [contract_id]),
        order_numbers=_unique_text_values(order_numbers or []),
        customer_id=customer_id,
        header=header,
        invoice_lines=invoice_lines,
        packing_list_lines=packing_list_lines,
        invoice_total=_money(total),
        packing_detail_file=packing_detail_file,
    )


def _unique_text_values(values: list[str]) -> list[str]:
    unique: list[str] = []
    for value in values:
        text = str(value).strip()
        if text and text not in unique:
            unique.append(text)
    return unique


def can_generate_official_multi_customer_exports(rows: list[CustomerAllocationInput]) -> bool:
    if not rows:
        return False
    return all(
        row.confirmed
        and row.package_count is not None
        and row.cbm is not None
        and row.space is not None
        and row.freight_allocation is not None
        for row in rows
    )


def replace_packing_detail_file(
    current: PackingDetailFile | None,
    new_file_name: str,
    new_storage_path: str,
    new_file_size: int,
    new_file_hash: str,
    replaced_by_account_id: str,
    replaced_at: str,
    reason: str | None = None,
) -> PackingDetailReplacementResult:
    new_file = PackingDetailFile(
        file_name=new_file_name,
        storage_path=new_storage_path,
        file_size=new_file_size,
        file_hash=new_file_hash,
    )
    if current is None:
        return PackingDetailReplacementResult(current=new_file, audit=None)

    old_path = Path(current.storage_path)
    deleted_old_file = False
    if old_path.exists():
        old_path.unlink()
        deleted_old_file = True

    return PackingDetailReplacementResult(
        current=new_file,
        audit=PackingDetailReplacementAudit(
            old_file_name=current.file_name,
            old_storage_path=current.storage_path,
            old_file_size=current.file_size,
            old_file_hash=current.file_hash,
            replaced_by_account_id=replaced_by_account_id,
            replaced_at=replaced_at,
            reason=reason,
            deleted_old_file=deleted_old_file,
        ),
    )
