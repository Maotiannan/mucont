from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
from typing import Any

from pydantic import BaseModel

from mu_contract_api.core.config import Settings


class AuthLoginInput(BaseModel):
    account: str
    password: str


class AuthTokenInput(BaseModel):
    token: str | None = None


class AuthSessionOutput(BaseModel):
    authenticated: bool
    account: str
    account_id: str
    token: str | None = None
    expires_at: str


class AuthLogoutOutput(BaseModel):
    authenticated: bool = False


class AuthTokenError(ValueError):
    pass


def authenticate_operator(payload: AuthLoginInput, settings: Settings, now: float | None = None) -> AuthSessionOutput:
    _ensure_auth_configured(settings)
    if not (
        hmac.compare_digest(payload.account.strip().encode(), settings.auth_operator_account.encode())
        and hmac.compare_digest(payload.password.encode(), settings.auth_operator_password.encode())
    ):
        raise ValueError("账户或密码不正确")
    return issue_auth_token(payload.account.strip(), settings=settings, now=now)


def issue_auth_token(account: str, settings: Settings, now: float | None = None) -> AuthSessionOutput:
    issued_at = int(now if now is not None else time.time())
    expires_at = issued_at + settings.auth_token_ttl_seconds
    payload = {
        "version": 2,
        "account": account,
        "account_id": settings.auth_operator_account_id,
        "issued_at": issued_at,
        "expires_at": expires_at,
        "nonce": secrets.token_urlsafe(12),
    }
    encoded_payload = _b64encode(json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8"))
    signature = _sign(encoded_payload, settings)
    return AuthSessionOutput(
        authenticated=True,
        account=account,
        account_id=settings.auth_operator_account_id,
        token=f"{encoded_payload}.{signature}",
        expires_at=_iso_utc(expires_at),
    )


def verify_auth_token(token: str, settings: Settings, now: float | None = None) -> AuthSessionOutput:
    _ensure_auth_configured(settings)
    try:
        encoded_payload, signature = token.split(".", 1)
    except ValueError as exc:
        raise AuthTokenError("登录已失效，请重新登录") from exc
    expected_signature = _sign(encoded_payload, settings)
    if not hmac.compare_digest(signature, expected_signature):
        raise AuthTokenError("登录已失效，请重新登录")
    payload = _decode_payload(encoded_payload)
    if payload.get("version") != 2:
        raise AuthTokenError("登录已失效，请重新登录")
    account = _payload_string(payload, "account")
    account_id = _payload_string(payload, "account_id")
    expires_at = _payload_int(payload, "expires_at")
    current_time = int(now if now is not None else time.time())
    if expires_at <= current_time:
        raise AuthTokenError("登录已失效，请重新登录")
    if not hmac.compare_digest(account, settings.auth_operator_account):
        raise AuthTokenError("登录已失效，请重新登录")
    if not hmac.compare_digest(account_id, settings.auth_operator_account_id):
        raise AuthTokenError("登录已失效，请重新登录")
    return AuthSessionOutput(
        authenticated=True,
        account=account,
        account_id=account_id,
        expires_at=_iso_utc(expires_at),
    )


def _ensure_auth_configured(settings: Settings) -> None:
    if (
        not settings.auth_operator_account
        or not settings.auth_operator_account_id
        or not settings.auth_operator_password
        or not settings.auth_token_secret
    ):
        raise RuntimeError("登录服务未配置账号密码或签名密钥")


def _decode_payload(encoded_payload: str) -> dict[str, Any]:
    try:
        decoded = _b64decode(encoded_payload)
        payload = json.loads(decoded.decode("utf-8"))
    except (ValueError, json.JSONDecodeError) as exc:
        raise AuthTokenError("登录已失效，请重新登录") from exc
    if not isinstance(payload, dict):
        raise AuthTokenError("登录已失效，请重新登录")
    return payload


def _payload_string(payload: dict[str, Any], key: str) -> str:
    value = payload.get(key)
    if not isinstance(value, str) or not value:
        raise AuthTokenError("登录已失效，请重新登录")
    return value


def _payload_int(payload: dict[str, Any], key: str) -> int:
    value = payload.get(key)
    if not isinstance(value, int):
        raise AuthTokenError("登录已失效，请重新登录")
    return value


def _sign(encoded_payload: str, settings: Settings) -> str:
    # Credential-bound, domain-separated signing invalidates every old session
    # when the configured password changes. No password verifier is sent to clients,
    # and the shared master secret used by purchase edit baselines stays unchanged.
    credential = json.dumps(
        ["mu-contract/session/v2", settings.auth_operator_account,
         settings.auth_operator_account_id, settings.auth_operator_password],
        separators=(",", ":"), ensure_ascii=False,
    ).encode("utf-8")
    key = hmac.new(settings.auth_token_secret.encode("utf-8"), credential, hashlib.sha256).digest()
    signature = hmac.new(key, encoded_payload.encode("utf-8"), hashlib.sha256).digest()
    return _b64encode(signature)


def _b64encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _b64decode(value: str) -> bytes:
    padded = value + "=" * (-len(value) % 4)
    return base64.urlsafe_b64decode(padded.encode("ascii"))


def _iso_utc(epoch_seconds: int) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(epoch_seconds))
