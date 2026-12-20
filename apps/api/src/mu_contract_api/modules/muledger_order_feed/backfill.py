from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from mu_contract_api.modules.muledger_order_feed.models import MuLedgerOrderProjection
from mu_contract_api.modules.muledger_order_feed.service import (
    record_formal_generation_best_effort,
    record_order_change_best_effort,
)
from mu_contract_api.modules.muledger_order_feed.schemas import (
    validate_normal_order_no,
    validate_normal_pi_id,
)
from mu_contract_api.modules.real_flow.models import BusinessPiRecord, BusinessWorkflowRun


BEIJING_TZ = ZoneInfo("Asia/Shanghai")
_MAX_AMOUNT = Decimal("9999999999999999.99")


@dataclass(frozen=True)
class SkippedRow:
    pi_id: str
    reason: str

    def to_dict(self) -> dict[str, str]:
        return {"pi_id": self.pi_id, "reason": self.reason}


@dataclass
class BackfillReport:
    scanned: int = 0
    eligible: int = 0
    skipped: int = 0
    created_or_updated: int = 0
    skipped_rows: list[SkippedRow] = field(default_factory=list)

    def to_dict(self) -> dict[str, object]:
        return {
            "scanned": self.scanned,
            "eligible": self.eligible,
            "skipped": self.skipped,
            "created_or_updated": self.created_or_updated,
            "skipped_rows": [row.to_dict() for row in self.skipped_rows],
        }


@dataclass(frozen=True)
class _FormalCandidate:
    amount: Decimal
    currency: str
    generated_at: datetime
    generation_run_id: str


@dataclass(frozen=True)
class _BackfillCandidate:
    pi_id: str
    order_no: str
    pi_created_at: datetime
    occurred_at: datetime
    formal: _FormalCandidate | None


class _CandidateRejected(RuntimeError):
    pass


def backfill_muledger_order_projection(
    session_factory: sessionmaker[Session],
    *,
    apply: bool,
    batch_size: int = 200,
) -> BackfillReport:
    if type(batch_size) is not int or not 1 <= batch_size <= 1_000:
        raise ValueError("batch size must be between 1 and 1000")
    report = BackfillReport()
    last_pi_id = ""
    while True:
        session = session_factory()
        try:
            statement = select(BusinessPiRecord).order_by(BusinessPiRecord.id.asc()).limit(batch_size)
            if last_pi_id:
                statement = statement.where(BusinessPiRecord.id > last_pi_id)
            records = list(session.scalars(statement).all())
            if not records:
                break
            last_pi_id = records[-1].id
            runs = {
                run.id: run
                for run in session.scalars(
                    select(BusinessWorkflowRun).where(
                        BusinessWorkflowRun.id.in_([record.id for record in records]),
                        BusinessWorkflowRun.workflow_kind == "pi",
                        BusinessWorkflowRun.status == "generated",
                    )
                ).all()
            }
            for record in records:
                report.scanned += 1
                try:
                    candidate = _candidate_from_record(record, runs.get(record.id))
                except ValueError as exc:
                    _skip(report, record.id, str(exc))
                    continue
                report.eligible += 1
                projection = session.get(MuLedgerOrderProjection, candidate.pi_id)
                if not _needs_update(projection, candidate):
                    continue
                if not apply:
                    report.created_or_updated += 1
                    continue
                if not _apply_candidate(session, candidate):
                    report.eligible -= 1
                    _skip(report, record.id, "feed writer rejected the row")
                    continue
                report.created_or_updated += 1
            if apply:
                session.commit()
            else:
                session.rollback()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()
    return report


def _candidate_from_record(
    record: BusinessPiRecord,
    run: BusinessWorkflowRun | None,
) -> _BackfillCandidate:
    pi_id = validate_normal_pi_id(str(record.id))
    order_no = _source_order_no(record).strip()
    if not order_no:
        raise ValueError("ORDER NO is blank")
    order_no = validate_normal_order_no(order_no)
    formal = _formal_candidate(run) if run is not None else None
    return _BackfillCandidate(
        pi_id=pi_id,
        order_no=order_no,
        pi_created_at=_as_aware(record.created_at),
        occurred_at=_as_aware(record.updated_at),
        formal=formal,
    )


def _formal_candidate(run: BusinessWorkflowRun) -> _FormalCandidate:
    snapshot = run.snapshot if isinstance(run.snapshot, dict) else {}
    try:
        amount = Decimal(str(snapshot.get("total_amount") or ""))
    except InvalidOperation as exc:
        raise ValueError("formal data is invalid: amount") from exc
    currency = str(snapshot.get("currency") or "").strip()
    if (
        not amount.is_finite()
        or not Decimal("0") <= amount <= _MAX_AMOUNT
        or len(currency) != 3
        or not currency.isascii()
        or not currency.isalpha()
        or currency != currency.upper()
    ):
        raise ValueError("formal data is invalid: amount or currency")
    return _FormalCandidate(
        amount=amount,
        currency=currency,
        generated_at=_as_aware(run.updated_at),
        generation_run_id=validate_normal_pi_id(run.id),
    )


def _apply_candidate(session: Session, candidate: _BackfillCandidate) -> bool:
    try:
        with session.begin_nested():
            if not record_order_change_best_effort(
                session,
                pi_id=candidate.pi_id,
                order_no=candidate.order_no,
                pi_created_at=candidate.pi_created_at,
                occurred_at=candidate.occurred_at,
            ):
                raise _CandidateRejected
            if candidate.formal is not None and not record_formal_generation_best_effort(
                session,
                pi_id=candidate.pi_id,
                order_no=candidate.order_no,
                pi_created_at=candidate.pi_created_at,
                amount=candidate.formal.amount,
                currency=candidate.formal.currency,
                generation_run_id=candidate.formal.generation_run_id,
                generated_at=candidate.formal.generated_at,
            ):
                raise _CandidateRejected
    except _CandidateRejected:
        return False
    return True


def _needs_update(
    projection: MuLedgerOrderProjection | None,
    candidate: _BackfillCandidate,
) -> bool:
    if projection is None or not projection.active or projection.order_no != candidate.order_no:
        return True
    formal = candidate.formal
    if formal is None:
        return False
    return not (
        projection.official_amount == formal.amount
        and projection.currency == formal.currency
        and projection.official_generation_run_id == formal.generation_run_id
        and projection.official_generated_at is not None
        and _stored_feed_aware(projection.official_generated_at)
        == formal.generated_at.astimezone(UTC)
    )


def _source_order_no(record: BusinessPiRecord) -> str:
    if isinstance(record.pi_payload, dict) and "order_no" in record.pi_payload:
        return str(record.pi_payload.get("order_no") or "")
    return str(record.order_no or "")


def _as_aware(value: datetime) -> datetime:
    if not isinstance(value, datetime):
        raise ValueError("timestamp is invalid")
    if value.tzinfo is None or value.utcoffset() is None:
        return value.replace(tzinfo=BEIJING_TZ).astimezone(UTC)
    return value.astimezone(UTC)


def _stored_feed_aware(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _skip(report: BackfillReport, pi_id: str, reason: str) -> None:
    report.skipped += 1
    report.skipped_rows.append(SkippedRow(pi_id=str(pi_id), reason=reason[:200]))
