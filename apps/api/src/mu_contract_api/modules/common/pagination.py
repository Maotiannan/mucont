from __future__ import annotations

import base64
import json
from collections.abc import Callable, Mapping, Sequence
from typing import TypeVar

T = TypeVar("T")


def encode_cursor(values: Mapping[str, object]) -> str:
    normalized = {
        str(key): "" if value is None else str(value)
        for key, value in sorted(values.items(), key=lambda item: str(item[0]))
    }
    payload = json.dumps(normalized, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return base64.urlsafe_b64encode(payload).decode("ascii").rstrip("=")


def decode_cursor(cursor: str | None) -> dict[str, str]:
    if not cursor:
        return {}
    try:
        padding = "=" * (-len(cursor) % 4)
        decoded = base64.urlsafe_b64decode(f"{cursor}{padding}".encode("ascii"))
        payload = json.loads(decoded.decode("utf-8"))
    except (ValueError, json.JSONDecodeError, UnicodeDecodeError):
        return {}
    if not isinstance(payload, dict):
        return {}
    return {str(key): str(value) for key, value in payload.items() if value is not None}


def cursor_page(
    items: Sequence[T],
    *,
    page_size: int,
    cursor_factory: Callable[[T], Mapping[str, object]],
) -> tuple[list[T], str | None, bool]:
    normalized_size = max(1, page_size)
    page_items = list(items[:normalized_size])
    has_more = len(items) > normalized_size
    if not has_more or not page_items:
        return page_items, None, False
    return page_items, encode_cursor(cursor_factory(page_items[-1])), True
