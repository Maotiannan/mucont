from __future__ import annotations

import logging
from collections.abc import Callable
from contextlib import AbstractContextManager, nullcontext
from dataclasses import dataclass
from datetime import date, datetime, time
from pathlib import Path
from threading import Event, Lock, Thread
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy.orm import Session, sessionmaker

from mu_contract_api.modules.products.sync import (
    ProductSyncExecuteRequest,
    ProductSyncExecuteResult,
    execute_product_sync,
)

ProductSyncExecutor = Callable[[ProductSyncExecuteRequest], ProductSyncExecuteResult]
ProductSyncWriteGuard = Callable[[], AbstractContextManager[None]]

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ProductSyncSchedulerConfig:
    enabled: bool
    daily_time: str
    timezone_name: str
    poll_seconds: int


class ProductSyncScheduler:
    def __init__(
        self,
        *,
        config: ProductSyncSchedulerConfig,
        executor: ProductSyncExecutor,
        write_guard: ProductSyncWriteGuard | None = None,
    ) -> None:
        self.config = config
        self._executor = executor
        self._write_guard = write_guard
        self._stop_event = Event()
        self._lock = Lock()
        self._thread: Thread | None = None
        self._running = False
        self._last_run_date: date | None = None
        self._last_started_at: str | None = None
        self._last_completed_at: str | None = None
        self._last_error: str | None = None
        self._last_result: dict[str, Any] | None = None

    def start(self) -> None:
        if not self.config.enabled:
            return
        if self._thread is not None and self._thread.is_alive():
            return
        validate_timezone(self.config.timezone_name)
        parse_daily_time(self.config.daily_time)
        self._thread = Thread(target=self._run_loop, name="product-sync-scheduler", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=5)

    def tick(self, now: datetime | None = None) -> bool:
        if not self.config.enabled:
            return False
        current = now or datetime.now(validate_timezone(self.config.timezone_name))
        scheduled_time = parse_daily_time(self.config.daily_time)
        with self._lock:
            if self._running or not should_run_product_sync(
                now=current,
                daily_time=scheduled_time,
                last_run_date=self._last_run_date,
            ):
                return False
            self._running = True
            self._last_started_at = current.isoformat()
            self._last_error = None

        try:
            guard = self._write_guard() if self._write_guard is not None else nullcontext()
            with guard:
                result = self._executor(
                    ProductSyncExecuteRequest(
                        source_name="scheduled-kaiyue-product-sync",
                        now=current.isoformat(),
                        use_database_source=True,
                        import_run_id=f"product-sync-scheduled-{current.date().isoformat()}",
                    )
                )
            with self._lock:
                self._last_run_date = current.date()
                self._last_result = result.model_dump(mode="json")
                self._last_completed_at = datetime.now(validate_timezone(self.config.timezone_name)).isoformat()
            return True
        except Exception as exc:  # pragma: no cover - log path is still exposed through status()
            logger.exception("Scheduled product sync failed")
            with self._lock:
                self._last_error = str(exc)
                self._last_completed_at = datetime.now(validate_timezone(self.config.timezone_name)).isoformat()
            return False
        finally:
            with self._lock:
                self._running = False

    def status(self) -> dict[str, Any]:
        with self._lock:
            return {
                "enabled": self.config.enabled,
                "daily_time": self.config.daily_time,
                "timezone": self.config.timezone_name,
                "poll_seconds": self.config.poll_seconds,
                "running": self._running,
                "last_run_date": self._last_run_date.isoformat() if self._last_run_date else None,
                "last_started_at": self._last_started_at,
                "last_completed_at": self._last_completed_at,
                "last_error": self._last_error,
                "last_result": self._last_result,
            }

    def _run_loop(self) -> None:
        while not self._stop_event.is_set():
            self.tick()
            self._stop_event.wait(max(1, self.config.poll_seconds))


def build_product_sync_executor(
    *,
    session_factory: sessionmaker[Session],
    project_root: Path,
    product_xlsx_path: Path,
    photo_map_path: Path,
    source_database_url: str | None,
    user_id: str,
) -> ProductSyncExecutor:
    def _execute(request: ProductSyncExecuteRequest) -> ProductSyncExecuteResult:
        use_database_source = bool(source_database_url) and request.use_database_source
        return execute_product_sync(
            request.model_copy(update={"use_database_source": use_database_source}),
            session_factory=session_factory,
            product_xlsx_path=resolve_project_path(project_root, product_xlsx_path),
            photo_map_path=resolve_project_path(project_root, photo_map_path),
            source_database_url=source_database_url,
            user_id=user_id,
        )

    return _execute


def parse_daily_time(value: str) -> time:
    parts = value.strip().split(":")
    if len(parts) != 2:
        raise ValueError("product sync daily time must use HH:MM")
    try:
        hour = int(parts[0])
        minute = int(parts[1])
    except ValueError as exc:
        raise ValueError("product sync daily time must use HH:MM") from exc
    if hour < 0 or hour > 23 or minute < 0 or minute > 59:
        raise ValueError("product sync daily time must be a valid 24-hour time")
    return time(hour=hour, minute=minute)


def should_run_product_sync(
    *,
    now: datetime,
    daily_time: time,
    last_run_date: date | None,
) -> bool:
    if last_run_date == now.date():
        return False
    return now.time().replace(tzinfo=None) >= daily_time


def validate_timezone(timezone_name: str) -> ZoneInfo:
    try:
        return ZoneInfo(timezone_name)
    except ZoneInfoNotFoundError as exc:
        raise ValueError(f"unknown product sync timezone: {timezone_name}") from exc


def resolve_project_path(project_root: Path, value: Path) -> Path:
    if value.is_absolute():
        return value
    return project_root / value
