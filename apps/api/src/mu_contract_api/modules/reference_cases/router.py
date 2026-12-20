from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session, sessionmaker

from mu_contract_api.core.config import Settings, get_settings
from mu_contract_api.core.dependencies import get_database_session_factory
from mu_contract_api.modules.reference_cases.format_audit import (
    build_persisted_reference_case_format_audit,
)
from mu_contract_api.modules.reference_cases.service import (
    build_persisted_reference_case_catalog,
    build_persisted_reference_case_release_review,
)
from mu_contract_api.modules.platform.storage_access import storage_access

router = APIRouter(prefix="/reference-cases", tags=["reference-cases"])


@router.get("/catalog")
@storage_access("file_read")
def reference_case_catalog(
    include_files: bool = False,
    limit: int = Query(default=50, ge=0, le=500),
    settings: Settings = Depends(get_settings),
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict:
    with session_factory() as session:
        result = build_persisted_reference_case_catalog(
            session,
            configured_roots=settings.reference_case_roots,
            include_files=include_files,
            limit=limit,
        )
    return result.model_dump(mode="json")


@router.get("/format-audit")
@storage_access("file_read")
def reference_case_format_audit(
    include_files: bool = False,
    limit: int = Query(default=50, ge=0, le=500),
    settings: Settings = Depends(get_settings),
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict:
    with session_factory() as session:
        result = build_persisted_reference_case_format_audit(
            session,
            configured_roots=settings.reference_case_roots,
            include_files=include_files,
            limit=limit,
        )
    return result.model_dump(mode="json")


@router.get("/release-review")
@storage_access("file_read")
def reference_case_release_review(
    limit: int = Query(default=50, ge=0, le=500),
    settings: Settings = Depends(get_settings),
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict:
    with session_factory() as session:
        result = build_persisted_reference_case_release_review(
            session,
            configured_roots=settings.reference_case_roots,
            limit=limit,
        )
    return result.model_dump(mode="json")
