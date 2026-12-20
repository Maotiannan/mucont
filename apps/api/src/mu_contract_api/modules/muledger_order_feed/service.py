from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Literal
from uuid import uuid4

from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from mu_contract_api.modules.muledger_order_feed.cursor import (
    SnapshotCursor,
    decode_snapshot_cursor,
    encode_snapshot_cursor,
)
from mu_contract_api.modules.muledger_order_feed.models import (
    MuLedgerOrderEvent,
    MuLedgerOrderProjection,
)
from mu_contract_api.modules.muledger_order_feed.schemas import (
    MAX_CURSOR,
    EventReason,
    EventType,
    MuLedgerOrderEventPage,
    MuLedgerOrderEventPayload,
    MuLedgerOrderSnapshotItem,
    MuLedgerOrderSnapshotPage,
    utc_z,
    validate_normal_order_no,
    validate_normal_pi_id,
)


logger = logging.getLogger(__name__)
MAX_PAGE_LIMIT = 500
_CENT = Decimal("0.01")
_MAX_AMOUNT = Decimal("9999999999999999.99")
_FEED_LOCK_NAMESPACE = 0x4D55434F
_FEED_LOCK_KEY = 0x4F524446
DeactivationReason = Literal["PI_DELETED", "ORDER_UNLINKED"]


@dataclass(frozen=True)
class OfficialAmountInput:
    value: Decimal
    currency: str
    generated_at: datetime
    generation_run_id: str


def record_order_change_best_effort(
    session: Session,
    *,
    pi_id: str,
    order_no: str | None,
    pi_created_at: datetime,
    occurred_at: datetime,
    previous_order_no: str | None = None,
) -> bool:
    return _run_best_effort(
        session,
        pi_id=pi_id,
        operation=lambda: record_order_change_in_transaction(
            session,
            pi_id=pi_id,
            order_no=order_no,
            pi_created_at=pi_created_at,
            occurred_at=occurred_at,
            previous_order_no=previous_order_no,
        ),
    )


def record_order_change_in_transaction(
    session: Session,
    *,
    pi_id: str,
    order_no: str | None,
    pi_created_at: datetime,
    occurred_at: datetime,
    previous_order_no: str | None = None,
) -> MuLedgerOrderEvent | None:
    _acquire_feed_write_lock(session)
    return _record_order_change(
        session,
        pi_id=pi_id,
        order_no=order_no,
        pi_created_at=pi_created_at,
        occurred_at=occurred_at,
        previous_order_no=previous_order_no,
    )


def record_formal_generation_best_effort(
    session: Session,
    *,
    pi_id: str,
    order_no: str,
    pi_created_at: datetime,
    amount: Decimal | str,
    currency: str,
    generation_run_id: str,
    generated_at: datetime,
) -> bool:
    return _run_best_effort(
        session,
        pi_id=pi_id,
        operation=lambda: record_formal_generation_in_transaction(
            session,
            pi_id=pi_id,
            order_no=order_no,
            pi_created_at=pi_created_at,
            amount=amount,
            currency=currency,
            generation_run_id=generation_run_id,
            generated_at=generated_at,
        ),
    )


def record_formal_generation_in_transaction(
    session: Session,
    *,
    pi_id: str,
    order_no: str,
    pi_created_at: datetime,
    amount: Decimal | str,
    currency: str,
    generation_run_id: str,
    generated_at: datetime,
) -> MuLedgerOrderEvent | None:
    _acquire_feed_write_lock(session)
    return _record_formal_generation(
        session,
        pi_id=pi_id,
        order_no=order_no,
        pi_created_at=pi_created_at,
        official_amount=OfficialAmountInput(
            value=_normalize_amount(amount),
            currency=_normalize_currency(currency),
            generated_at=_require_aware(generated_at),
            generation_run_id=_normalize_run_id(generation_run_id),
        ),
    )


def record_deactivation_best_effort(
    session: Session,
    *,
    pi_id: str,
    reason: DeactivationReason,
    occurred_at: datetime,
) -> bool:
    return _run_best_effort(
        session,
        pi_id=pi_id,
        operation=lambda: record_deactivation_in_transaction(
            session,
            pi_id=pi_id,
            reason=reason,
            occurred_at=occurred_at,
        ),
    )


def record_deactivation_in_transaction(
    session: Session,
    *,
    pi_id: str,
    reason: DeactivationReason,
    occurred_at: datetime,
) -> MuLedgerOrderEvent | None:
    _acquire_feed_write_lock(session)
    return _record_deactivation(
        session,
        pi_id=pi_id,
        reason=reason,
        occurred_at=occurred_at,
    )


def list_order_events(
    session: Session,
    *,
    after: int,
    limit: int,
) -> MuLedgerOrderEventPage:
    _validate_page_limit(limit)
    if type(after) is not int or not 0 <= after <= MAX_CURSOR:
        raise ValueError("event cursor is invalid")
    rows = list(
        session.scalars(
            select(MuLedgerOrderEvent)
            .where(MuLedgerOrderEvent.cursor > after)
            .order_by(MuLedgerOrderEvent.cursor.asc())
            .limit(limit + 1)
        ).all()
    )
    has_more = len(rows) > limit
    visible = rows[:limit]
    events = [_validated_stored_event(row) for row in visible]
    return MuLedgerOrderEventPage.model_validate(
        {
            "schemaVersion": 1,
            "events": [event.model_dump(mode="json", by_alias=True) for event in events],
            "nextCursor": str(visible[-1].cursor) if visible else None,
            "hasMore": has_more,
        }
    )


def list_order_snapshot(
    session: Session,
    *,
    after: str | None,
    limit: int,
    secret: str,
) -> MuLedgerOrderSnapshotPage:
    _validate_page_limit(limit)
    if after is None:
        watermark = int(session.scalar(select(func.max(MuLedgerOrderEvent.cursor))) or 0)
        last_pi_id = ""
    else:
        cursor = decode_snapshot_cursor(after, secret=secret)
        watermark = cursor.event_high_watermark
        last_pi_id = cursor.last_pi_id

    valid_items: list[MuLedgerOrderSnapshotItem] = []
    scan_after = last_pi_id
    batch_size = limit + 1
    while len(valid_items) <= limit:
        statement = (
            select(MuLedgerOrderProjection)
            .where(MuLedgerOrderProjection.last_event_cursor <= watermark)
            .order_by(MuLedgerOrderProjection.source_pi_id.asc())
            .limit(batch_size)
        )
        if scan_after:
            statement = statement.where(MuLedgerOrderProjection.source_pi_id > scan_after)
        rows = list(session.scalars(statement).all())
        if not rows:
            break
        for row in rows:
            scan_after = row.source_pi_id
            try:
                valid_items.append(_projection_to_snapshot_item(row))
            except ValueError as exc:
                logger.warning(
                    "muledger_order_feed_projection_skipped",
                    extra={
                        "source_pi_id": row.source_pi_id,
                        "error_type": type(exc).__name__,
                    },
                )
            if len(valid_items) > limit:
                break
        if len(valid_items) > limit or len(rows) < batch_size:
            break

    has_more = len(valid_items) > limit
    visible = valid_items[:limit]
    next_after = None
    if has_more:
        next_after = encode_snapshot_cursor(
            SnapshotCursor(
                last_pi_id=visible[-1].source.pi_id,
                event_high_watermark=watermark,
            ),
            secret=secret,
        )
    return MuLedgerOrderSnapshotPage.model_validate(
        {
            "schemaVersion": 1,
            "items": [item.model_dump(mode="json", by_alias=True) for item in visible],
            "eventHighWatermark": str(watermark),
            "nextAfter": next_after,
            "hasMore": has_more,
        }
    )


def _run_best_effort(session: Session, *, pi_id: str, operation) -> bool:
    try:
        with session.begin_nested():
            operation()
        return True
    except (ValueError, SQLAlchemyError):
        logger.exception(
            "muledger_order_feed_write_skipped",
            extra={"source_pi_id": str(pi_id)[:64]},
        )
        return False


def _acquire_feed_write_lock(session: Session) -> None:
    if session.get_bind().dialect.name != "postgresql":
        return
    # Sequence values are allocated before commit. Serializing feed writers keeps
    # cursor order, commit visibility, and per-PI source versions in one order.
    session.execute(
        select(func.pg_advisory_xact_lock(_FEED_LOCK_NAMESPACE, _FEED_LOCK_KEY))
    ).scalar_one_or_none()


def _record_order_change(
    session: Session,
    *,
    pi_id: str,
    order_no: str | None,
    pi_created_at: datetime,
    occurred_at: datetime,
    previous_order_no: str | None,
) -> MuLedgerOrderEvent | None:
    normalized_pi_id = validate_normal_pi_id(pi_id)
    normalized_order_no = (order_no or "").strip()
    projection = session.get(
        MuLedgerOrderProjection,
        normalized_pi_id,
        populate_existing=True,
    )
    if not normalized_order_no:
        if projection is None or not projection.active:
            return None
        return _record_event(
            session,
            pi_id=normalized_pi_id,
            order_no=projection.order_no,
            event_type="PI_SOURCE_DEACTIVATED",
            reason="ORDER_UNLINKED",
            occurred_at=occurred_at,
            pi_created_at=projection.pi_created_at,
            active=False,
        )
    normalized_order_no = validate_normal_order_no(normalized_order_no)
    if projection is not None and projection.active and projection.order_no == normalized_order_no:
        return None
    normalized_previous_order_no = (previous_order_no or "").strip()
    if projection is None and normalized_previous_order_no:
        normalized_previous_order_no = validate_normal_order_no(normalized_previous_order_no)
        if normalized_previous_order_no != normalized_order_no:
            return _record_event(
                session,
                pi_id=normalized_pi_id,
                order_no=normalized_order_no,
                event_type="PI_ORDER_RENAMED",
                reason="ORDER_CHANGED",
                occurred_at=occurred_at,
                pi_created_at=pi_created_at,
                previous_order_no=normalized_previous_order_no,
            )
    if projection is None or not projection.active:
        return _record_event(
            session,
            pi_id=normalized_pi_id,
            order_no=normalized_order_no,
            event_type="PI_ORDER_LINKED",
            reason="ORDER_ASSIGNED",
            occurred_at=occurred_at,
            pi_created_at=pi_created_at,
        )
    return _record_event(
        session,
        pi_id=normalized_pi_id,
        order_no=normalized_order_no,
        event_type="PI_ORDER_RENAMED",
        reason="ORDER_CHANGED",
        occurred_at=occurred_at,
        pi_created_at=projection.pi_created_at,
        previous_order_no=projection.order_no,
    )


def _record_formal_generation(
    session: Session,
    *,
    pi_id: str,
    order_no: str,
    pi_created_at: datetime,
    official_amount: OfficialAmountInput,
) -> MuLedgerOrderEvent | None:
    normalized_pi_id = validate_normal_pi_id(pi_id)
    normalized_order_no = validate_normal_order_no(order_no.strip())
    projection = session.get(
        MuLedgerOrderProjection,
        normalized_pi_id,
        populate_existing=True,
    )
    if projection is not None and projection.active and projection.order_no != normalized_order_no:
        raise ValueError("formal generation ORDER NO differs from the current projection")
    if projection is not None and _same_official_amount(projection, official_amount):
        return None
    reason: EventReason = (
        "FORMAL_PDF_REGENERATED"
        if projection is not None and projection.official_generated_at is not None
        else "FORMAL_PDF_GENERATED"
    )
    return _record_event(
        session,
        pi_id=normalized_pi_id,
        order_no=normalized_order_no,
        event_type="PI_FORMAL_PDF_GENERATED",
        reason=reason,
        occurred_at=official_amount.generated_at,
        pi_created_at=projection.pi_created_at if projection is not None else pi_created_at,
        official_amount=official_amount,
    )


def _same_official_amount(
    projection: MuLedgerOrderProjection,
    value: OfficialAmountInput,
) -> bool:
    return (
        projection.official_amount == value.value
        and projection.currency == value.currency
        and projection.official_generation_run_id == value.generation_run_id
        and projection.official_generated_at is not None
        and _database_aware(projection.official_generated_at) == value.generated_at
    )


def _record_deactivation(
    session: Session,
    *,
    pi_id: str,
    reason: DeactivationReason,
    occurred_at: datetime,
) -> MuLedgerOrderEvent | None:
    normalized_pi_id = validate_normal_pi_id(pi_id)
    if reason not in {"PI_DELETED", "ORDER_UNLINKED"}:
        raise ValueError("deactivation reason is invalid")
    projection = session.get(
        MuLedgerOrderProjection,
        normalized_pi_id,
        populate_existing=True,
    )
    if projection is None or not projection.active:
        return None
    return _record_event(
        session,
        pi_id=normalized_pi_id,
        order_no=projection.order_no,
        event_type="PI_SOURCE_DEACTIVATED",
        reason=reason,
        occurred_at=occurred_at,
        pi_created_at=projection.pi_created_at,
        active=False,
    )


def _record_event(
    session: Session,
    *,
    pi_id: str,
    order_no: str,
    event_type: EventType,
    reason: EventReason,
    occurred_at: datetime,
    pi_created_at: datetime,
    previous_order_no: str | None = None,
    official_amount: OfficialAmountInput | None = None,
    active: bool = True,
) -> MuLedgerOrderEvent:
    occurred_at = _require_aware(occurred_at)
    projection = session.get(MuLedgerOrderProjection, pi_id)
    pi_created_at = (
        _require_aware(pi_created_at)
        if projection is None
        else _database_aware(projection.pi_created_at)
    )
    source_version = (projection.source_version if projection is not None else 0) + 1
    current_official = official_amount or _official_amount_from_projection(projection)
    event = MuLedgerOrderEvent(
        event_id=str(uuid4()),
        source_pi_id=pi_id,
        source_version=source_version,
        event_type=event_type,
        payload={},
        occurred_at=occurred_at,
    )
    session.add(event)
    session.flush()
    payload = MuLedgerOrderEventPayload.model_validate(
        {
            "cursor": str(event.cursor),
            "eventId": event.event_id,
            "eventType": event_type,
            "reason": reason,
            "occurredAt": utc_z(occurred_at),
            "source": {"system": "MU_CONTRACT", "piId": pi_id, "version": source_version},
            "order": {
                "orderNo": order_no,
                "previousOrderNo": previous_order_no,
                "piCreatedAt": utc_z(_database_aware(projection.pi_created_at))
                if projection is not None
                else utc_z(pi_created_at),
                "active": active,
                "deletedAt": None if active else utc_z(occurred_at),
            },
            "officialAmount": _official_amount_payload(current_official),
        }
    )
    event.payload = payload.model_dump(mode="json", by_alias=True)

    if projection is None:
        projection = MuLedgerOrderProjection(source_pi_id=pi_id)
        session.add(projection)
    projection.source_version = source_version
    projection.order_no = order_no
    projection.pi_created_at = (
        pi_created_at if projection.pi_created_at is None else projection.pi_created_at
    )
    projection.active = active
    projection.source_deleted_at = None if active else occurred_at
    projection.last_event_cursor = event.cursor
    projection.updated_at = occurred_at
    if current_official is not None:
        projection.official_amount = current_official.value
        projection.currency = current_official.currency
        projection.official_generated_at = current_official.generated_at
        projection.official_generation_run_id = current_official.generation_run_id
    session.flush()
    return event


def _official_amount_from_projection(
    projection: MuLedgerOrderProjection | None,
) -> OfficialAmountInput | None:
    if projection is None:
        return None
    values = (
        projection.official_amount,
        projection.currency,
        projection.official_generated_at,
        projection.official_generation_run_id,
    )
    if all(value is None for value in values):
        return None
    if any(value is None for value in values):
        raise ValueError("stored official amount is incomplete")
    return OfficialAmountInput(
        value=_normalize_amount(projection.official_amount),
        currency=_validate_stored_currency(projection.currency),
        generated_at=_database_aware(projection.official_generated_at),
        generation_run_id=_normalize_run_id(projection.official_generation_run_id),
    )


def _official_amount_payload(value: OfficialAmountInput | None) -> dict[str, str] | None:
    if value is None:
        return None
    return {
        "currency": value.currency,
        "value": f"{value.value:.2f}",
        "generatedAt": utc_z(value.generated_at),
        "generationRunId": value.generation_run_id,
    }


def _validated_stored_event(row: MuLedgerOrderEvent) -> MuLedgerOrderEventPayload:
    event = MuLedgerOrderEventPayload.model_validate(row.payload)
    if (
        event.cursor != str(row.cursor)
        or event.event_id != row.event_id
        or event.source.pi_id != row.source_pi_id
        or event.source.version != row.source_version
        or event.event_type != row.event_type
    ):
        raise ValueError("stored event envelope does not match its database row")
    return event


def _projection_to_snapshot_item(row: MuLedgerOrderProjection) -> MuLedgerOrderSnapshotItem:
    official = _official_amount_from_projection(row)
    return MuLedgerOrderSnapshotItem.model_validate(
        {
            "source": {
                "system": "MU_CONTRACT",
                "piId": validate_normal_pi_id(row.source_pi_id),
                "version": row.source_version,
            },
            "order": {
                "orderNo": validate_normal_order_no(row.order_no),
                "previousOrderNo": None,
                "piCreatedAt": utc_z(_database_aware(row.pi_created_at)),
                "active": row.active,
                "deletedAt": None
                if row.source_deleted_at is None
                else utc_z(_database_aware(row.source_deleted_at)),
            },
            "officialAmount": _official_amount_payload(official),
        }
    )


def _normalize_amount(value: object) -> Decimal:
    try:
        amount = Decimal(str(value)).quantize(_CENT, rounding=ROUND_HALF_UP)
    except (InvalidOperation, ValueError) as exc:
        raise ValueError("official amount is invalid") from exc
    if not amount.is_finite() or not Decimal("0") <= amount <= _MAX_AMOUNT:
        raise ValueError("official amount is outside the supported range")
    return amount


def _normalize_currency(value: object) -> str:
    currency = str(value or "").strip().upper()
    if len(currency) != 3 or not currency.isascii() or not currency.isalpha():
        raise ValueError("official currency is invalid")
    return currency


def _validate_stored_currency(value: object) -> str:
    currency = str(value or "")
    if (
        len(currency) != 3
        or not currency.isascii()
        or not currency.isalpha()
        or currency != currency.upper()
    ):
        raise ValueError("stored official currency is invalid")
    return currency


def _normalize_run_id(value: object) -> str:
    run_id = str(value or "").strip()
    if not 1 <= len(run_id) <= 64:
        raise ValueError("formal generation run ID is invalid")
    return run_id


def _require_aware(value: datetime) -> datetime:
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("feed timestamps must be timezone-aware")
    return value.astimezone(UTC)


def _database_aware(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _validate_page_limit(limit: int) -> None:
    if type(limit) is not int or not 1 <= limit <= MAX_PAGE_LIMIT:
        raise ValueError("page limit must be between 1 and 500")
