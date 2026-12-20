import hmac

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from mu_contract_api.core.config import Settings


_bearer = HTTPBearer(auto_error=False)


def require_muledger_order_sync_token(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
) -> str:
    settings = getattr(request.app.state, "settings", None)
    configured = (
        settings.muledger_order_sync_token.strip() if isinstance(settings, Settings) else ""
    )
    if not configured:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="MULEDGER order synchronization is not configured",
        )
    if (
        credentials is None
        or credentials.scheme.lower() != "bearer"
        or not hmac.compare_digest(credentials.credentials, configured)
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid MULEDGER order synchronization token",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return configured
