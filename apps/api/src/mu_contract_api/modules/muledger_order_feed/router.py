from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session, sessionmaker

from mu_contract_api.core.dependencies import get_database_session_factory
from mu_contract_api.modules.muledger_order_feed.auth import require_muledger_order_sync_token
from mu_contract_api.modules.muledger_order_feed.schemas import (
    MAX_CURSOR,
    MuLedgerOrderEventPage,
    MuLedgerOrderSnapshotPage,
)
from mu_contract_api.modules.muledger_order_feed.service import (
    MAX_PAGE_LIMIT,
    list_order_events,
    list_order_snapshot,
)


router = APIRouter(prefix="/integrations/muledger", tags=["muledger-order-feed"])
ORDER_FEED_PATHS = frozenset(
    {
        "/integrations/muledger/order-events",
        "/integrations/muledger/order-snapshot",
    }
)


@router.get("/order-events", response_model=MuLedgerOrderEventPage)
def order_events(
    token: Annotated[str, Depends(require_muledger_order_sync_token)],
    session_factory: Annotated[sessionmaker[Session], Depends(get_database_session_factory)],
    after: Annotated[str, Query()] = "0",
    limit: Annotated[str, Query()] = "100",
) -> MuLedgerOrderEventPage:
    del token
    try:
        parsed_after = _parse_event_cursor(after)
        parsed_limit = _parse_limit(limit)
        with session_factory() as session:
            return list_order_events(session, after=parsed_after, limit=parsed_limit)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/order-snapshot", response_model=MuLedgerOrderSnapshotPage)
def order_snapshot(
    token: Annotated[str, Depends(require_muledger_order_sync_token)],
    session_factory: Annotated[sessionmaker[Session], Depends(get_database_session_factory)],
    after: Annotated[str | None, Query()] = None,
    limit: Annotated[str, Query()] = "100",
) -> MuLedgerOrderSnapshotPage:
    try:
        parsed_limit = _parse_limit(limit)
        with session_factory() as session:
            return list_order_snapshot(
                session,
                after=after,
                limit=parsed_limit,
                secret=token,
            )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def _parse_event_cursor(value: str) -> int:
    if not value.isascii() or not value.isdigit() or (len(value) > 1 and value.startswith("0")):
        raise ValueError("event cursor must be a canonical unsigned integer")
    parsed = int(value)
    if parsed > MAX_CURSOR:
        raise ValueError("event cursor exceeds the supported range")
    return parsed


def _parse_limit(value: str) -> int:
    if not value.isascii() or not value.isdigit() or (len(value) > 1 and value.startswith("0")):
        raise ValueError("limit must be an integer between 1 and 500")
    parsed = int(value)
    if not 1 <= parsed <= MAX_PAGE_LIMIT:
        raise ValueError("limit must be between 1 and 500")
    return parsed
