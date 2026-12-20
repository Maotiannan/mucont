from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_CEILING, ROUND_HALF_UP, Decimal

from mu_contract_api.modules.real_flow.errors import BusinessPiValidationError
from mu_contract_api.modules.real_flow.schemas import (
    BusinessComputedLine,
    BusinessPiDraftInput,
    BusinessPiDraftLineInput,
)

MONEY = Decimal("0.01")
QUANTITY = Decimal("0.0001")
CBM = Decimal("0.000001")


@dataclass(frozen=True)
class PiTotals:
    subtotal: Decimal
    discount_amount: Decimal
    total_amount: Decimal
    packages: Decimal
    volume: Decimal
    gross_weight: Decimal
    net_weight: Decimal


def enabled_pi_lines_with_sequence(pi: BusinessPiDraftInput) -> list[BusinessPiDraftLineInput]:
    return [
        line.model_copy(update={"sequence": sequence})
        for sequence, line in enumerate(
            (line for line in pi.lines if line.enabled is not False),
            start=1,
        )
    ]


def compute_pi_line(line: BusinessPiDraftLineInput) -> BusinessComputedLine:
    packages = line.packages if line.packages is not None else _packages(line.order_quantity, line.outer_capacity)
    amount = line.amount if line.amount is not None else line.order_quantity * line.unit_price
    volume = line.volume if line.volume is not None else packages * line.carton_volume
    gross_weight = line.gross_weight if line.gross_weight is not None else packages * line.carton_gross_weight
    net_weight = line.net_weight if line.net_weight is not None else packages * line.carton_net_weight
    return BusinessComputedLine(
        sequence=line.sequence,
        product_id=line.product_id,
        item_no=line.item_no,
        product_name=line.product_name,
        chinese_name=line.chinese_name,
        specification=line.specification,
        display_specification=line.display_specification,
        english_specification=line.english_specification,
        chinese_specification=line.chinese_specification,
        chinese_packing=line.chinese_packing,
        specification_packing=line.specification_packing,
        color_detail=line.color_detail,
        order_quantity=line.order_quantity,
        unit=line.unit,
        unit_price=line.unit_price,
        amount=amount.quantize(MONEY, rounding=ROUND_HALF_UP),
        packages=packages,
        volume=volume.quantize(CBM, rounding=ROUND_HALF_UP),
        gross_weight=gross_weight.quantize(QUANTITY, rounding=ROUND_HALF_UP),
        net_weight=net_weight.quantize(QUANTITY, rounding=ROUND_HALF_UP),
        package_unit=line.package_unit,
        image_paths=line.image_paths,
        large_image=line.large_image,
        moq_remark=line.moq_remark,
        factory=line.factory,
        purchase_unit_price=line.purchase_unit_price,
        product_category=line.product_category,
    )


def compute_pi_lines(pi: BusinessPiDraftInput) -> list[BusinessComputedLine]:
    return [compute_pi_line(line) for line in enabled_pi_lines_with_sequence(pi)]


def compute_pi_totals(pi: BusinessPiDraftInput) -> PiTotals:
    lines = compute_pi_lines(pi)
    subtotal = sum((line.amount for line in lines), Decimal(0)).quantize(MONEY, rounding=ROUND_HALF_UP)
    discount_amount = Decimal(pi.discount_amount).quantize(MONEY, rounding=ROUND_HALF_UP)
    validate_discount(subtotal=subtotal, discount_amount=discount_amount)
    return PiTotals(
        subtotal=subtotal,
        discount_amount=discount_amount,
        total_amount=(subtotal - discount_amount).quantize(MONEY, rounding=ROUND_HALF_UP),
        packages=sum((line.packages for line in lines), Decimal(0)),
        volume=sum((line.volume for line in lines), Decimal(0)),
        gross_weight=sum((line.gross_weight for line in lines), Decimal(0)),
        net_weight=sum((line.net_weight for line in lines), Decimal(0)),
    )


def validate_discount(*, subtotal: Decimal, discount_amount: Decimal) -> None:
    if discount_amount > subtotal:
        raise BusinessPiValidationError("折扣不能超过 PI 商品总额")


def _packages(quantity: Decimal, outer_capacity: Decimal) -> Decimal:
    if outer_capacity <= 0:
        return Decimal(0)
    return (quantity / outer_capacity).quantize(Decimal(1), rounding=ROUND_CEILING)
