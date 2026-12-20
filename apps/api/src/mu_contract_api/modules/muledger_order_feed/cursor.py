from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import re
from dataclasses import dataclass

from mu_contract_api.modules.muledger_order_feed.schemas import (
    MAX_CURSOR,
    validate_normal_pi_id,
)


MAX_SNAPSHOT_CURSOR_LENGTH = 256
_TOKEN_PATTERN = re.compile(r"^[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+$")


@dataclass(frozen=True)
class SnapshotCursor:
    last_pi_id: str
    event_high_watermark: int


def encode_snapshot_cursor(value: SnapshotCursor, *, secret: str) -> str:
    _validate_secret(secret)
    last_pi_id = validate_normal_pi_id(value.last_pi_id)
    watermark = _validate_watermark(value.event_high_watermark)
    payload = json.dumps(
        {"eventHighWatermark": watermark, "lastPiId": last_pi_id},
        ensure_ascii=True,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")
    encoded_payload = _encode_base64(payload)
    signature = hmac.new(secret.encode("utf-8"), payload, hashlib.sha256).digest()
    token = f"{encoded_payload}.{_encode_base64(signature)}"
    if len(token) > MAX_SNAPSHOT_CURSOR_LENGTH:
        raise ValueError("snapshot cursor exceeds the contract limit")
    return token


def decode_snapshot_cursor(value: str, *, secret: str) -> SnapshotCursor:
    _validate_secret(secret)
    if not 1 <= len(value) <= MAX_SNAPSHOT_CURSOR_LENGTH or _TOKEN_PATTERN.fullmatch(value) is None:
        raise ValueError("snapshot cursor format is invalid")
    encoded_payload, encoded_signature = value.split(".", 1)
    payload = _decode_base64(encoded_payload)
    signature = _decode_base64(encoded_signature)
    expected = hmac.new(secret.encode("utf-8"), payload, hashlib.sha256).digest()
    if not hmac.compare_digest(signature, expected):
        raise ValueError("snapshot cursor signature is invalid")
    try:
        decoded = json.loads(payload)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("snapshot cursor payload is invalid") from exc
    if not isinstance(decoded, dict) or set(decoded) != {"eventHighWatermark", "lastPiId"}:
        raise ValueError("snapshot cursor payload is invalid")
    last_pi_id = decoded.get("lastPiId")
    watermark = decoded.get("eventHighWatermark")
    if not isinstance(last_pi_id, str):
        raise ValueError("snapshot cursor PI ID is invalid")
    return SnapshotCursor(
        last_pi_id=validate_normal_pi_id(last_pi_id),
        event_high_watermark=_validate_watermark(watermark),
    )


def _validate_secret(secret: str) -> None:
    if not secret:
        raise ValueError("snapshot cursor secret is not configured")


def _validate_watermark(value: object) -> int:
    if type(value) is not int or not 0 <= value <= MAX_CURSOR:
        raise ValueError("snapshot cursor watermark is invalid")
    return value


def _encode_base64(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).decode("ascii").rstrip("=")


def _decode_base64(value: str) -> bytes:
    try:
        return base64.b64decode(value + "=" * (-len(value) % 4), altchars=b"-_", validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ValueError("snapshot cursor encoding is invalid") from exc
