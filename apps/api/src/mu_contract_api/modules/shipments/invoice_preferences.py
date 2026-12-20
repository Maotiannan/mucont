"""Presentation choices kept outside the historic document and money models."""

from typing import Any


def prepayment_display_enabled(header: dict[str, Any], customer_id: str) -> bool:
    preferences = header.get("prepayment_display", {})
    if not isinstance(preferences, dict):
        raise ValueError("预付款显示设置格式无效")
    value = preferences.get(customer_id, True)
    if not isinstance(value, bool):
        raise ValueError("预付款显示设置必须为布尔值")
    return value
