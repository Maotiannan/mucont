import hmac

from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

_bearer = HTTPBearer(auto_error=False)


def is_invoice_feed_path(path):
    return path == "/integrations/muledger/invoice-snapshot" or path.startswith("/integrations/muledger/invoices/")


def require_invoice_read_token(request: Request, credentials: HTTPAuthorizationCredentials | None = Depends(_bearer)):
    configured = request.app.state.settings.muledger_invoice_read_token.strip()
    if not configured:
        raise HTTPException(503, detail={"code": "source_unavailable", "message": "Invoice source access is not configured"})
    if credentials is None or credentials.scheme.lower() != "bearer" or not hmac.compare_digest(credentials.credentials, configured):
        raise HTTPException(401, detail={"code": "unauthenticated", "message": "Invalid invoice source credential"},
                            headers={"WWW-Authenticate": "Bearer"})
    return configured
