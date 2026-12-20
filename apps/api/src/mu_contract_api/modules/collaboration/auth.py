"""Service credentials are intentionally independent of operator/legacy tokens."""

from dataclasses import dataclass, field
import hashlib
import re

from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from mu_contract_api.core.dependencies import get_database_session_factory
from mu_contract_api.modules.collaboration.models import CollaborationCredentialRecord

PREFIX = "/integrations/collaboration/v1"
_bearer = HTTPBearer(auto_error=False, scheme_name="CollaborationService")


def fail(status: int, code: str, message: str) -> None:
    raise HTTPException(
        status_code=status,
        detail={"code": code, "message": message},
        headers={"WWW-Authenticate": "Bearer"} if status == 401 else None,
    )


@dataclass(frozen=True)
class Principal:
    credential_id: str
    service_id: str
    scopes: frozenset[str]
    factory_ids: tuple[str, ...]
    token_sha256: str = field(repr=False)

    def require(self, scope: str, factory_id: str | None = None) -> None:
        if scope not in self.scopes or (
            factory_id is not None and factory_id not in self.factory_ids and 'factories:all' not in self.scopes
        ):
            fail(403, "forbidden", "当前服务身份无此访问权限")


def require_service(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> Principal:
    if not request.app.state.settings.collaboration_enabled:
        fail(503, "source_unavailable", "协作接口未启用")
    token = credentials.credentials if credentials else ""
    if not re.fullmatch(r"mc_collab_[A-Za-z0-9_-]{43,128}", token):
        fail(401, "unauthenticated", "独立服务凭证无效")
    with session_factory() as session:
        credential = session.scalar(
            select(CollaborationCredentialRecord).where(
                CollaborationCredentialRecord.token_sha256
                == hashlib.sha256(token.encode()).hexdigest(),
                CollaborationCredentialRecord.enabled.is_(True),
            )
        )
        if credential is None:
            fail(401, "unauthenticated", "独立服务凭证无效")
        scopes = frozenset(credential.scopes)
        # A factory credential must never acquire the logistics customer's data.
        if (credential.factory_ids or 'factories:all' in scopes) and any(scope.startswith("invoices:") for scope in scopes):
            fail(403, "forbidden", "工厂与单证授权必须使用独立服务身份")
        return Principal(
            credential.id,
            credential.service_id,
            scopes,
            tuple(credential.factory_ids),
            credential.token_sha256,
        )
