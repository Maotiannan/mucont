from decimal import Decimal

import pytest

from mu_contract_api.modules.real_flow.errors import BusinessPiValidationError
from mu_contract_api.modules.real_flow.renderers import compute_pi_snapshot
from mu_contract_api.modules.real_flow.schemas import (
    BusinessCustomerInput,
    BusinessPiInput,
    BusinessPiLineInput,
)


def _line(
    *,
    line_id: str,
    item_no: str,
    sequence: int,
    enabled: bool,
    quantity: str,
    unit_price: str,
) -> BusinessPiLineInput:
    return BusinessPiLineInput(
        line_id=line_id,
        item_no=item_no,
        sequence=sequence,
        enabled=enabled,
        product_name=item_no,
        specification_packing="100PCS/CTN",
        order_quantity=Decimal(quantity),
        unit="PC",
        unit_price=Decimal(unit_price),
        outer_capacity=Decimal(quantity),
        carton_volume=Decimal("0.1"),
        carton_gross_weight=Decimal(10),
        carton_net_weight=Decimal(9),
    )


def _pi(*, discount_amount: str = "0", detail_remark: str = "") -> BusinessPiInput:
    return BusinessPiInput(
        order_no="PI-ADJUSTMENT-01",
        pi_date="2026-08-24",
        delivery_date="2026-10-24",
        customer=BusinessCustomerInput(name="Adjustment Customer"),
        discount_amount=Decimal(discount_amount),
        detail_remark=detail_remark,
        lines=[
            _line(
                line_id="line-a",
                item_no="ITEM-A",
                sequence=1,
                enabled=True,
                quantity="10",
                unit_price="2",
            ),
            _line(
                line_id="line-b",
                item_no="ITEM-B",
                sequence=2,
                enabled=False,
                quantity="100",
                unit_price="9",
            ),
            _line(
                line_id="line-c",
                item_no="ITEM-C",
                sequence=3,
                enabled=True,
                quantity="5",
                unit_price="3",
            ),
        ],
    )


def test_disabled_lines_are_resequenced_and_excluded_from_totals() -> None:
    snapshot = compute_pi_snapshot(_pi(discount_amount="5"))

    assert [line["item_no"] for line in snapshot["lines"]] == ["ITEM-A", "ITEM-C"]
    assert [line["sequence"] for line in snapshot["lines"]] == [1, 2]
    assert snapshot["subtotal_amount"] == "35.00"
    assert snapshot["discount_amount"] == "5.00"
    assert snapshot["total_amount"] == "30.00"
    assert snapshot["total_packages"] == "2"
    assert snapshot["total_volume"] == "0.2"
    assert snapshot["total_gross_weight"] == "20"
    assert snapshot["total_net_weight"] == "18"


def test_positive_discount_cannot_exceed_enabled_subtotal() -> None:
    with pytest.raises(BusinessPiValidationError, match="折扣不能超过 PI 商品总额"):
        compute_pi_snapshot(_pi(discount_amount="35.01"))


def test_negative_discount_increases_total_and_uses_charge_label() -> None:
    snapshot = compute_pi_snapshot(_pi(discount_amount="-2.50"))

    assert snapshot["adjustment_label"] == "ADDITIONAL CHARGE"
    assert snapshot["adjustment_amount"] == "2.50"
    assert snapshot["total_amount"] == "37.50"


def test_pi_schema_preserves_discount_and_internal_detail_remark() -> None:
    pi = _pi(discount_amount="1.25", detail_remark="内部跟进备注")

    assert pi.discount_amount == Decimal("1.25")
    assert pi.detail_remark == "内部跟进备注"
