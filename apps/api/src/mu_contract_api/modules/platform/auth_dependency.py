from __future__ import annotations

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy.orm import Session, sessionmaker

from mu_contract_api.core.config import Settings, get_settings
from mu_contract_api.core.database import create_session_factory
from mu_contract_api.modules.accounts.models import Account, AccountKind
from mu_contract_api.modules.platform.auth import AuthSessionOutput, AuthTokenError, verify_auth_token
from mu_contract_api.modules.platform.permissions import ExecutionActor


def require_operator(
    request: Request,
    settings: Settings = Depends(get_settings),
) -> AuthSessionOutput:
    return authenticate_operator_request(request, settings)


def authenticate_operator_request(request: Request, settings: Settings) -> AuthSessionOutput:
    if settings.staff_enabled:
        from ..accounts.router import authenticate
        return authenticate(request, settings)
    token = request.cookies.get(settings.auth_cookie_name) or _bearer_token(request)
    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="请先登录",
            headers={"WWW-Authenticate": "Bearer"},
        )
    try:
        session = verify_auth_token(token, settings=settings)
    except RuntimeError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc
    except AuthTokenError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=str(exc),
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc
    request.state.operator = session
    return session


def authenticated_execution_actor(request: Request) -> ExecutionActor:
    session = getattr(request.state, "operator", None)
    if not isinstance(session, AuthSessionOutput):
        raise RuntimeError("authenticated operator is unavailable")
    actor = getattr(request.state, "staff_actor", None) or getattr(request.app.state, "operator_execution_actor", None)
    if not isinstance(actor, ExecutionActor) or actor.account_id != session.account_id:
        raise RuntimeError("authenticated operator is unavailable")
    return actor.model_copy(deep=True)


def load_configured_operator_actor(settings: Settings) -> ExecutionActor:
    session_factory = create_session_factory(settings.database_url)
    try:
        return _load_operator_actor(
            account_id=settings.auth_operator_account_id,
            session_factory=session_factory,
        )
    finally:
        bind = session_factory.kw.get("bind")
        if bind is not None:
            bind.dispose()


def _load_operator_actor(
    *,
    account_id: str,
    session_factory: sessionmaker[Session],
) -> ExecutionActor:
    with session_factory() as database_session:
        from ..accounts.ownership import require_staff_after_cutover
        require_staff_after_cutover(database_session)
        account = database_session.get(Account, account_id)
        if (
            account is None
            or not account.is_active
            or account.account_kind != AccountKind.INTERNAL
            or account.internal_role is None
        ):
            raise RuntimeError("configured operator account is unavailable")
        return ExecutionActor(
            account_id=account.id,
            account_kind=account.account_kind,
            internal_role=account.internal_role,
        )


def auth_enforcement_enabled(settings: Settings) -> bool:
    return settings.staff_enabled or not (
        settings.env == "test"
        and not settings.auth_operator_password
        and not settings.auth_token_secret
    )


def _bearer_token(request: Request) -> str | None:
    authorization = request.headers.get("Authorization", "").strip()
    scheme, separator, token = authorization.partition(" ")
    if not separator or scheme.lower() != "bearer" or not token.strip():
        return None
    return token.strip()
