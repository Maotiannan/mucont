from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.security import HTTPBearer
from sqlalchemy.orm import Session, sessionmaker

from mu_contract_api.core.dependencies import get_database_session_factory
from mu_contract_api.modules.collaboration import credentials
from mu_contract_api.modules.collaboration.credential_schemas import (
    CredentialCreate,
    CredentialIssued,
    CredentialPreview,
    CredentialUpdate,
    CredentialVersion,
    CredentialView,
)
from mu_contract_api.modules.collaboration.schemas import Page
from mu_contract_api.modules.platform.auth_dependency import authenticate_operator_request
from mu_contract_api.modules.platform.storage_access import storage_access

PREFIX = "/platform/collaboration/credentials"


def require_operator(request: Request, response: Response) -> str:
    response.headers["Cache-Control"] = "no-store"
    return authenticate_operator_request(request, request.app.state.settings).account_id


router = APIRouter(
    prefix=PREFIX,
    tags=["collaboration-credentials"],
    dependencies=[
        Depends(HTTPBearer(auto_error=False, scheme_name="OperatorSession")),
        Depends(require_operator),
    ],
)
Operator = Annotated[str, Depends(require_operator)]
Database = Annotated[sessionmaker[Session], Depends(get_database_session_factory)]


@router.get("", response_model=Page[CredentialView])
def credential_list(
    factory: Database,
    after: Annotated[str | None, Query(max_length=36)] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
):
    with factory() as session:
        return credentials.list_credentials(session, after, limit)


@router.post("/preview", response_model=CredentialPreview)
@storage_access("database_read")
def preview_create(payload: CredentialCreate, factory: Database):
    with factory() as session:
        return credentials.preview_create(session, payload)


@router.post("", response_model=CredentialIssued, status_code=201)
def create(payload: CredentialCreate, operator: Operator, factory: Database):
    return credentials.create_credential(factory, payload, operator)


@router.post("/{credential_id}/preview", response_model=CredentialPreview)
@storage_access("database_read")
def preview_update(credential_id: str, payload: CredentialUpdate, factory: Database):
    with factory() as session:
        return credentials.preview_update(session, credential_id, payload)


@router.patch("/{credential_id}", response_model=CredentialView)
def update(credential_id: str, payload: CredentialUpdate, operator: Operator, factory: Database):
    return credentials.update_credential(factory, credential_id, payload, operator)


@router.post("/{credential_id}/rotate", response_model=CredentialIssued)
def rotate(credential_id: str, payload: CredentialVersion, operator: Operator, factory: Database):
    return credentials.rotate_credential(factory, credential_id, payload, operator)
