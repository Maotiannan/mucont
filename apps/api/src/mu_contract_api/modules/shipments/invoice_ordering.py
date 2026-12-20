"""Stable invoice display order, independent of customer/price/volume changes.

The persisted order contains invoice line identities only. Legacy fallback is
read-only; callers freeze it under the batch lock before a business edit.
"""
from __future__ import annotations

import re
from decimal import Decimal
from typing import Any, TypeVar

T = TypeVar('T')
LINE_ORDER_KEY = 'line_order'


def line_id(line: Any) -> str:
    return str(getattr(line, 'line_id', None) or line.id)


def legacy_invoice_order(lines: list[T]) -> list[T]:
    volumes: dict[str, Decimal] = {}
    for line in lines:
        volumes[line.customer_id] = volumes.get(line.customer_id, Decimal(0)) + Decimal(str(line.cbm))
    return sorted(lines, key=lambda line: (
        -volumes[line.customer_id], _descending_natural_order_key(line.order_no), line.pi_sequence,
    ))


def ordered_invoice_lines(snapshot: dict, lines: list[T]) -> list[T]:
    saved = snapshot.get(LINE_ORDER_KEY)
    if not isinstance(saved, list):
        return legacy_invoice_order(lines)
    by_id = {line_id(line):line for line in lines}
    sequence = dict.fromkeys(key for key in saved if isinstance(key, str) and key in by_id)
    sequence.update(dict.fromkeys(by_id))
    groups: dict[str, list[T]] = {}
    for key in sequence:
        line = by_id[key]
        groups.setdefault(line.order_no.strip(), []).append(line)
    return [line for group in groups.values() for line in group]


def validate_invoice_move(current: list[Any], requested: list[str], *, scope: str) -> None:
    by_id = {line_id(line):line for line in current}
    if len(requested) != len(by_id) or len(set(requested)) != len(requested) or set(requested) != set(by_id):
        raise ValueError('发票行已变化，排序必须完整包含当前全部明细且不可重复，请刷新后重试')
    old_groups = _groups(current)
    new_lines = [by_id[key] for key in requested]
    new_groups = _groups(new_lines)
    # A drag never changes ORDER NO membership or splits a group.
    transitions = [line.order_no.strip() for index, line in enumerate(new_lines)
                   if index == 0 or line.order_no.strip() != new_lines[index-1].order_no.strip()]
    if len(transitions) != len(new_groups):
        raise ValueError('同一 ORDER NO 的明细必须连续显示，不能跨订单移动')
    if scope == 'group':
        if old_groups != new_groups:
            raise ValueError('整组拖动不可修改 ORDER NO 内部明细顺序')
    elif list(old_groups) != list(new_groups) or sum(old_groups[key] != new_groups[key] for key in old_groups) > 1:
        raise ValueError('明细仅可在同一 ORDER NO 内拖动，整组顺序请使用整组手柄')


def _groups(lines: list[Any]) -> dict[str, list[str]]:
    groups: dict[str, list[str]] = {}
    for line in lines:
        groups.setdefault(line.order_no.strip(), []).append(line_id(line))
    return groups


def _descending_natural_order_key(value: str) -> tuple:
    normalized = value.strip().casefold()
    match = re.fullmatch(r'(.*?)(\d+)', normalized)
    prefix = match.group(1) if match else normalized
    sequence = int(match.group(2)) if match else -1
    return tuple(-ord(character) for character in prefix), -sequence, tuple(-ord(character) for character in normalized)
