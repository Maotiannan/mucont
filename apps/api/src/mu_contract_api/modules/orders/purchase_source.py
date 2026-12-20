"""Purchase handoff source identity and historical deletion markers."""

from decimal import Decimal, InvalidOperation
from typing import Any

SOURCE_PI_SEQUENCE_KEY = "source_pi_sequence"
PURCHASE_LINE_DELETED_MARKERS_KEY = "deleted_purchase_line_markers"


def _source_pi_sequence(payload: dict[str, Any], *, fallback: int = 0) -> int:
    value = _payload_text(payload, "sequence", "seq", SOURCE_PI_SEQUENCE_KEY)
    if not value:
        value = _payload_text(payload, "sourcePiSequence")
    try:
        parsed = int(Decimal(str(value))) if value else int(fallback)
    except (InvalidOperation, ValueError):
        parsed = int(fallback)
    return max(parsed, 0)


def _purchase_order_deleted_line_markers(snapshot: dict[str, Any] | None) -> dict[str, str]:
    if not isinstance(snapshot, dict):
        return {}
    raw = snapshot.get(PURCHASE_LINE_DELETED_MARKERS_KEY)
    if not isinstance(raw, dict):
        return {}
    markers: dict[str, str] = {}
    for key, value in raw.items():
        normalized_key = str(key or "").strip()
        normalized_value = str(value or "").strip()
        if normalized_key and normalized_value:
            markers[normalized_key] = normalized_value
    return markers


def _purchase_order_snapshot_with_deleted_line_markers(
    snapshot: dict[str, Any] | None,
    markers: dict[str, str],
) -> dict[str, Any]:
    next_snapshot = dict(snapshot or {})
    if markers:
        next_snapshot[PURCHASE_LINE_DELETED_MARKERS_KEY] = markers
    else:
        next_snapshot.pop(PURCHASE_LINE_DELETED_MARKERS_KEY, None)
    return next_snapshot


def _source_pi_payload_lines(payload: dict[str, Any]) -> list[dict[str, Any]]:
    for key in ("lines", "items"):
        values = payload.get(key)
        if isinstance(values, list):
            return [value for value in values if isinstance(value, dict)]
    source_pi = payload.get("source_pi")
    if isinstance(source_pi, dict):
        return _source_pi_payload_lines(source_pi)
    pi = payload.get("pi")
    if isinstance(pi, dict):
        return _source_pi_payload_lines(pi)
    return []


def _source_line_match_key(line: dict[str, Any]) -> str:
    return "|".join(
        [
            _normalized_match_text(_payload_text(line, "product_id", "productId")),
            _normalized_match_text(_payload_text(line, "item_no", "itemNo")),
        ]
    )


def _payload_text(payload: dict[str, Any], *keys: str) -> str:
    for key in keys:
        value = payload.get(key)
        if value is None and isinstance(payload.get("snapshot"), dict):
            value = payload["snapshot"].get(key)
        text = str(value).strip() if value is not None else ""
        if text:
            return text
    return ""


def _normalized_match_text(value: str) -> str:
    return str(value or "").strip().casefold()
