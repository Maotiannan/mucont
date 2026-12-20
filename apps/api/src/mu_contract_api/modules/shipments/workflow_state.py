import re
from dataclasses import dataclass
from decimal import Decimal, ROUND_CEILING, ROUND_HALF_UP
from enum import StrEnum


class ShipmentOrderStatus(StrEnum):
    SHIPPING = "出货中"
    WAITING_INVOICE = "等待发票"
    COMPLETED = "已完成"


class InvoiceEditState(StrEnum):
    CLEAN = "正常"
    DIRTY = "有修改"
    CONFIRMED = "待生成"


class InvoiceFileStatus(StrEnum):
    PENDING = "待生成"
    RUNNING = "生成中"
    SUCCEEDED = "已生成"
    FAILED = "生成失败"


class WorklistStatus(StrEnum):
    PENDING = "待出货"
    PARTIALLY_SHIPPED = "部分出货"
    SHIPPED = "已出货"
    PARTIALLY_INVOICED = "部分生成发票"
    INVOICED = "全部生成发票"


CUSTOMER_BLOCKING_OUTPUTS = frozenset(
    {"ci_xlsx", "customer_combined_pdf"}
)
CUSTOMER_NON_BLOCKING_OUTPUTS = frozenset({"pd_xlsx"})
GENERAL_BLOCKING_OUTPUTS = frozenset({"general_pl_xlsx", "general_pl_pdf"})


@dataclass(frozen=True)
class CartonMetrics:
    packages: Decimal
    gross_weight: Decimal
    net_weight: Decimal
    cbm: Decimal


@dataclass(frozen=True)
class InvoiceOutputPlan:
    customer_blocking: frozenset[str]
    customer_non_blocking: frozenset[str]
    general_blocking: frozenset[str]


def derive_worklist_status(
    actual_quantity: Decimal,
    shipped_quantity: Decimal,
    invoiced_quantity: Decimal,
) -> str:
    actual = _non_negative(actual_quantity, "实际数量")
    shipped = _non_negative(shipped_quantity, "已出货数量")
    invoiced = _non_negative(invoiced_quantity, "已开票数量")
    if actual > 0 and invoiced >= actual:
        return WorklistStatus.INVOICED.value
    if invoiced > 0:
        return WorklistStatus.PARTIALLY_INVOICED.value
    if actual > 0 and shipped >= actual:
        return WorklistStatus.SHIPPED.value
    if shipped > 0:
        return WorklistStatus.PARTIALLY_SHIPPED.value
    return WorklistStatus.PENDING.value


def calculate_carton_metrics(
    *,
    quantity: Decimal,
    conversion_value: Decimal,
    package_override: Decimal | None,
    gross_per_package: Decimal,
    net_per_package: Decimal,
    cbm_per_package: Decimal,
    gross_weight_override: Decimal | None = None,
    net_weight_override: Decimal | None = None,
    cbm_override: Decimal | None = None,
) -> CartonMetrics:
    normalized_quantity = _non_negative(quantity, "数量")
    conversion = _non_negative(conversion_value, "装箱率")
    if package_override is None:
        if normalized_quantity > 0 and conversion == 0:
            raise ValueError("装箱率必须大于 0")
        packages = (
            (normalized_quantity / conversion).to_integral_value(rounding=ROUND_CEILING)
            if conversion > 0
            else Decimal("0")
        )
    else:
        packages = _non_negative(package_override, "外箱数")

    packages = _quantity4(packages)
    gross_weight = _quantity4(
        _non_negative(gross_weight_override, "毛重")
        if gross_weight_override is not None
        else packages * _non_negative(gross_per_package, "每箱毛重")
    )
    net_weight = _quantity4(
        _non_negative(net_weight_override, "净重")
        if net_weight_override is not None
        else packages * _non_negative(net_per_package, "每箱净重")
    )
    cbm = _quantity6(
        _non_negative(cbm_override, "体积")
        if cbm_override is not None
        else packages * _non_negative(cbm_per_package, "每箱体积")
    )
    return CartonMetrics(
        packages=packages,
        gross_weight=gross_weight,
        net_weight=net_weight,
        cbm=cbm,
    )


def invoice_line_sort_key(
    *,
    customer_cbm: Decimal,
    customer_name: str,
    order_no: str,
    pi_sequence: int,
) -> tuple[Decimal, str, tuple[tuple[int, ...], int, tuple[int, ...]], int]:
    return (
        -_non_negative(customer_cbm, "客户体积"),
        customer_name.casefold(),
        _descending_natural_order_key(order_no),
        max(0, pi_sequence),
    )


def required_invoice_output_kinds(*, customer_count: int) -> InvoiceOutputPlan:
    if customer_count < 1:
        raise ValueError("发票至少需要一个客户")
    return InvoiceOutputPlan(
        customer_blocking=CUSTOMER_BLOCKING_OUTPUTS,
        customer_non_blocking=CUSTOMER_NON_BLOCKING_OUTPUTS,
        general_blocking=GENERAL_BLOCKING_OUTPUTS if customer_count > 1 else frozenset(),
    )


def _descending_natural_order_key(
    value: str,
) -> tuple[tuple[int, ...], int, tuple[int, ...]]:
    normalized = value.strip().casefold()
    match = re.fullmatch(r"(.*?)(\d+)", normalized)
    prefix = match.group(1) if match else normalized
    sequence = int(match.group(2)) if match else -1
    return (_descending_text_key(prefix), -sequence, _descending_text_key(normalized))


def _descending_text_key(value: str) -> tuple[int, ...]:
    return tuple(-ord(character) for character in value)


def _non_negative(value: Decimal, label: str) -> Decimal:
    normalized = value if isinstance(value, Decimal) else Decimal(str(value))
    if normalized < 0:
        raise ValueError(f"{label}不能小于 0")
    return normalized


def _quantity4(value: Decimal) -> Decimal:
    return value.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)


def _quantity6(value: Decimal) -> Decimal:
    return value.quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP)
