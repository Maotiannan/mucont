from datetime import datetime
import hashlib
import secrets

from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from mu_contract_api.core.database import session_scope
from mu_contract_api.core.ids import new_compact_id
from mu_contract_api.modules.platform.models import ExternalApiCredentialRecord

FACTORY_PROFILE_READ_SCOPE = "factory_profile:read"


class ExternalApiCredentialInput(BaseModel):
    name: str
    scopes: list[str] = Field(default_factory=lambda: [FACTORY_PROFILE_READ_SCOPE])


class ExternalApiCredentialOutput(BaseModel):
    id: str
    name: str
    token_prefix: str
    scopes: list[str]
    status: str
    last_used_at: str | None = None
    created_at: str
    disabled_at: str | None = None
    token: str | None = None


class ExternalApiCredentialListOutput(BaseModel):
    credentials: list[ExternalApiCredentialOutput]


class ExternalCredentialError(ValueError):
    pass


class ExternalCredentialPermissionError(PermissionError):
    pass


def create_external_api_credential(
    *,
    session_factory: sessionmaker[Session],
    payload: ExternalApiCredentialInput,
) -> ExternalApiCredentialOutput:
    clean_name = _clean_required(payload.name, "凭证名称")
    scopes = _clean_scopes(payload.scopes)
    token = _new_token()
    now = datetime.now().isoformat()
    record = ExternalApiCredentialRecord(
        id=new_compact_id("extcred"),
        name=clean_name,
        token_hash=_token_hash(token),
        token_prefix=token[:12],
        scopes=scopes,
        status="active",
        last_used_at=None,
        created_at=now,
        disabled_at=None,
    )
    with session_scope(session_factory) as session:
        session.add(record)
        output = _credential_output(record)
    output.token = token
    return output


def list_external_api_credentials(
    *,
    session_factory: sessionmaker[Session],
) -> ExternalApiCredentialListOutput:
    with session_factory() as session:
        records = session.scalars(select(ExternalApiCredentialRecord).order_by(ExternalApiCredentialRecord.created_at.desc())).all()
        return ExternalApiCredentialListOutput(credentials=[_credential_output(record) for record in records])


def disable_external_api_credential(
    *,
    session_factory: sessionmaker[Session],
    credential_id: str,
) -> ExternalApiCredentialOutput:
    now = datetime.now().isoformat()
    with session_scope(session_factory) as session:
        record = session.get(ExternalApiCredentialRecord, credential_id)
        if record is None:
            raise LookupError("凭证不存在")
        record.status = "disabled"
        record.disabled_at = now
        return _credential_output(record)


def rotate_external_api_credential(
    *,
    session_factory: sessionmaker[Session],
    credential_id: str,
) -> ExternalApiCredentialOutput:
    token = _new_token()
    with session_scope(session_factory) as session:
        record = session.get(ExternalApiCredentialRecord, credential_id)
        if record is None:
            raise LookupError("凭证不存在")
        record.token_hash = _token_hash(token)
        record.token_prefix = token[:12]
        record.status = "active"
        record.disabled_at = None
        record.last_used_at = None
        output = _credential_output(record)
    output.token = token
    return output


def verify_external_api_token(
    *,
    session_factory: sessionmaker[Session],
    token: str | None,
    required_scope: str,
) -> ExternalApiCredentialOutput:
    clean_token = (token or "").strip()
    if not clean_token:
        raise ExternalCredentialError("缺少外部查询凭证")
    digest = _token_hash(clean_token)
    with session_factory() as session:
        record = session.scalar(select(ExternalApiCredentialRecord).where(ExternalApiCredentialRecord.token_hash == digest))
        if record is None or record.status != "active":
            raise ExternalCredentialError("外部查询凭证无效或已停用")
        scopes = record.scopes or []
        if required_scope not in scopes:
            raise ExternalCredentialPermissionError("当前凭证没有工厂信息读取权限")
        return _credential_output(record)


def _credential_output(record: ExternalApiCredentialRecord) -> ExternalApiCredentialOutput:
    return ExternalApiCredentialOutput(
        id=record.id,
        name=record.name,
        token_prefix=record.token_prefix,
        scopes=list(record.scopes or []),
        status=record.status,
        last_used_at=record.last_used_at,
        created_at=record.created_at,
        disabled_at=record.disabled_at,
    )


def _new_token() -> str:
    return f"muc_{secrets.token_urlsafe(32)}"


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _clean_required(value: str, field_name: str) -> str:
    cleaned = value.strip()
    if not cleaned:
        raise ValueError(f"{field_name}不能为空")
    return cleaned


def _clean_scopes(scopes: list[str]) -> list[str]:
    cleaned = []
    for scope in scopes:
        value = scope.strip()
        if value and value not in cleaned:
            cleaned.append(value)
    return cleaned or [FACTORY_PROFILE_READ_SCOPE]
