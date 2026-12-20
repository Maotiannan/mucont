from __future__ import annotations

import re
from datetime import datetime
from decimal import Decimal, InvalidOperation
from html import unescape
from zoneinfo import ZoneInfo

import httpx
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from mu_contract_api.core.database import session_scope
from mu_contract_api.core.ids import new_compact_id
from mu_contract_api.modules.platform.models import ExchangeRateRecord

PAIR_USD_CNY = "USD/CNY"
BEIJING_TZ = ZoneInfo("Asia/Shanghai")


class ExchangeRateManualInput(BaseModel):
    beijing_date: str | None = None
    rate: Decimal = Field(gt=0)
    source: str = "manual"
    updated_by_account_id: str | None = None


class ExchangeRateRefreshInput(BaseModel):
    beijing_date: str | None = None


class ExchangeRateOutput(BaseModel):
    pair: str
    beijing_date: str
    requested_date: str
    effective_date: str
    is_fallback: bool
    rate: Decimal
    source: str
    manual: bool
    fetched_at: str


class ExchangeRateError(RuntimeError):
    pass


def get_usd_cny_rate(
    *,
    session_factory: sessionmaker[Session],
    beijing_date: str | None = None,
    now: datetime | None = None,
) -> ExchangeRateOutput:
    normalized_date = _beijing_date(beijing_date, now=now)
    with session_factory() as session:
        existing = _find_latest_rate(session, PAIR_USD_CNY, normalized_date)
        if existing is None:
            raise ExchangeRateError("没有可用的美元/人民币汇率，请刷新今日汇率或手动输入后保存")
        return _to_output(existing, requested_date=normalized_date)


def refresh_usd_cny_rate(
    *,
    session_factory: sessionmaker[Session],
    provider_url: str,
    timeout_seconds: float,
    beijing_date: str | None = None,
    now: datetime | None = None,
) -> ExchangeRateOutput:
    normalized_date = _beijing_date(beijing_date, now=now)
    with session_factory() as session:
        existing = _find_rate(session, PAIR_USD_CNY, normalized_date)
        if existing is not None:
            return _to_output(existing, requested_date=normalized_date)

    try:
        provider_rate = fetch_usd_cny_rate(provider_url=provider_url, timeout_seconds=timeout_seconds)
    except Exception as exc:
        with session_factory() as session:
            fallback = _find_latest_rate(session, PAIR_USD_CNY, normalized_date)
            if fallback is not None:
                return _to_output(fallback, requested_date=normalized_date)
        raise ExchangeRateError(f"无法自动读取当天美元/人民币汇率，请手动输入后保存：{exc}") from exc

    return _save_automatic_rate_if_absent(
        session_factory=session_factory,
        beijing_date=normalized_date,
        rate=provider_rate,
        source=provider_url,
        now=now,
    )


def save_usd_cny_rate(
    *,
    session_factory: sessionmaker[Session],
    payload: ExchangeRateManualInput,
    manual: bool = True,
    now: datetime | None = None,
) -> ExchangeRateOutput:
    normalized_date = _beijing_date(payload.beijing_date, now=now)
    fetched_at = _now(now).isoformat()
    with session_scope(session_factory) as session:
        record = _find_rate(session, PAIR_USD_CNY, normalized_date)
        if record is None:
            record = ExchangeRateRecord(
                id=new_compact_id("fx"),
                pair=PAIR_USD_CNY,
                beijing_date=normalized_date,
                rate=payload.rate,
                source=payload.source.strip() or "manual",
                manual=manual,
                fetched_at=fetched_at,
                updated_by_account_id=payload.updated_by_account_id,
            )
            session.add(record)
        else:
            record.rate = payload.rate
            record.source = payload.source.strip() or "manual"
            record.manual = manual
            record.fetched_at = fetched_at
            record.updated_by_account_id = payload.updated_by_account_id
        session.flush()
        return _to_output(record, requested_date=normalized_date)


def fetch_usd_cny_rate(*, provider_url: str, timeout_seconds: float) -> Decimal:
    response = httpx.get(provider_url, timeout=timeout_seconds)
    response.raise_for_status()
    rate_value = extract_boc_usd_cny_settlement_rate(response.text)
    if rate_value is None:
        try:
            payload = response.json()
        except Exception as exc:
            raise ExchangeRateError("接口返回不是可识别的中行汇率表或 JSON 汇率数据") from exc
        rate_value = _extract_cny_rate(payload)
    if rate_value is None or rate_value <= 0:
        raise ExchangeRateError("接口返回里没有有效的美元结汇人民币汇率")
    return rate_value


def extract_boc_usd_cny_settlement_rate(html: str) -> Decimal | None:
    """Read Bank of China USD spot-buying quote, quoted as RMB per 100 USD."""
    for row in re.findall(r"<tr[^>]*>(.*?)</tr>", html, flags=re.IGNORECASE | re.DOTALL):
        if "美元" not in row and "USD" not in row.upper():
            continue
        cells = [_clean_html_cell(cell) for cell in re.findall(r"<td[^>]*>(.*?)</td>", row, flags=re.IGNORECASE | re.DOTALL)]
        if len(cells) < 2:
            continue
        try:
            quoted_per_100_usd = Decimal(cells[1].replace(",", ""))
        except InvalidOperation:
            quoted_per_100_usd = None
        if quoted_per_100_usd is None:
            continue
        if quoted_per_100_usd > 0:
            return quoted_per_100_usd / Decimal(100)
    return None


def _extract_cny_rate(payload: object) -> Decimal | None:
    if not isinstance(payload, dict):
        return None
    candidates = [
        _nested(payload, "rates", "CNY"),
        _nested(payload, "conversion_rates", "CNY"),
        _nested(payload, "quotes", "USDCNY"),
        payload.get("CNY"),
    ]
    for candidate in candidates:
        if candidate is None:
            continue
        try:
            rate = Decimal(str(candidate))
        except (InvalidOperation, TypeError, ValueError):
            rate = None
        if rate is not None:
            return rate
    return None


def _clean_html_cell(value: str) -> str:
    text = re.sub(r"<[^>]+>", "", value)
    return unescape(text).replace("\xa0", " ").strip()


def _find_rate(session: Session, pair: str, beijing_date: str) -> ExchangeRateRecord | None:
    return session.scalar(
        select(ExchangeRateRecord).where(
            ExchangeRateRecord.pair == pair,
            ExchangeRateRecord.beijing_date == beijing_date,
        )
    )


def _find_latest_rate(session: Session, pair: str, beijing_date: str) -> ExchangeRateRecord | None:
    return session.scalar(
        select(ExchangeRateRecord)
        .where(
            ExchangeRateRecord.pair == pair,
            ExchangeRateRecord.beijing_date <= beijing_date,
            ExchangeRateRecord.rate > 0,
        )
        .order_by(ExchangeRateRecord.beijing_date.desc())
        .limit(1)
    )


def _save_automatic_rate_if_absent(
    *,
    session_factory: sessionmaker[Session],
    beijing_date: str,
    rate: Decimal,
    source: str,
    now: datetime | None,
) -> ExchangeRateOutput:
    try:
        with session_scope(session_factory) as session:
            existing = _find_rate(session, PAIR_USD_CNY, beijing_date)
            if existing is not None:
                return _to_output(existing, requested_date=beijing_date)
            record = ExchangeRateRecord(
                id=new_compact_id("fx"),
                pair=PAIR_USD_CNY,
                beijing_date=beijing_date,
                rate=rate,
                source=source,
                manual=False,
                fetched_at=_now(now).isoformat(),
                updated_by_account_id=None,
            )
            session.add(record)
            session.flush()
            return _to_output(record, requested_date=beijing_date)
    except IntegrityError:
        with session_factory() as session:
            existing = _find_rate(session, PAIR_USD_CNY, beijing_date)
            if existing is not None:
                return _to_output(existing, requested_date=beijing_date)
        raise


def _to_output(record: ExchangeRateRecord, *, requested_date: str) -> ExchangeRateOutput:
    return ExchangeRateOutput(
        pair=record.pair,
        beijing_date=record.beijing_date,
        requested_date=requested_date,
        effective_date=record.beijing_date,
        is_fallback=record.beijing_date != requested_date,
        rate=record.rate,
        source=record.source,
        manual=record.manual,
        fetched_at=record.fetched_at,
    )


def _beijing_date(value: str | None, *, now: datetime | None = None) -> str:
    if value:
        return value.strip()
    return _now(now).date().isoformat()


def _now(value: datetime | None = None) -> datetime:
    current = value or datetime.now(tz=BEIJING_TZ)
    if current.tzinfo is None:
        return current.replace(tzinfo=BEIJING_TZ)
    return current.astimezone(BEIJING_TZ)


def _nested(payload: dict[str, object], *keys: str) -> object | None:
    current: object = payload
    for key in keys:
        if not isinstance(current, dict):
            return None
        current = current.get(key)
    return current
