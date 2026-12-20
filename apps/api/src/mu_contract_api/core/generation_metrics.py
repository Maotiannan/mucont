"""Small, allowlisted generation timings through the existing bounded app log."""
import json
import logging
import math
import re
import time
from contextlib import contextmanager
from collections.abc import Mapping
from typing import Literal

from mu_contract_api.core.request_metrics import request_id_context

LOGGER = logging.getLogger("uvicorn.error.generation_metrics")
_FIELDS = frozenset({
    "line_count", "image_count", "file_count", "reused_file_count", "xlsx_bytes", "pdf_bytes",
    "xlsx_render_seconds", "libreoffice_seconds", "storage_seconds", "transaction_seconds",
    "quote_update_seconds", "image_prepare_seconds", "image_cache_hits", "image_cache_misses",
    "total_seconds", "prepare_seconds", "template_seconds", "render_seconds", "queue_seconds",
    "settings_seconds", "source_materialize_seconds", "workbook_seconds",
    "pdf_publish_seconds", "xlsx_publish_seconds",
})
_IDENTIFIER = re.compile(r"[A-Za-z0-9_-]{1,64}\Z")


def emit_generation_timing(
    kind: Literal["pi", "invoice"], task_id: str | None, timing: Mapping[str, object],
    *, outcome: Literal["queued", "succeeded", "failed", "duplicate"],
) -> dict:
    """Never accept business payload fields or arbitrary identifier text into logs."""
    values = {
        key: round(value, 6) if isinstance(value, float) else value
        for key, value in timing.items()
        if key in _FIELDS and type(value) in (int, float) and math.isfinite(value) and value >= 0
    }
    payload = {
        "kind": kind, "task_id": task_id if task_id and _IDENTIFIER.fullmatch(task_id) else None,
        "request_id": request_id_context.get(), "outcome": outcome, "timing": values,
    }
    LOGGER.info("generation_timing %s", json.dumps(payload, separators=(",", ":")),
                extra={"generation_timing": payload})
    return payload


@contextmanager
def measure_generation_stage(timing: dict, field: str):
    started = time.perf_counter()
    try:
        yield
    finally:
        timing[field] = timing.get(field, 0.0) + time.perf_counter() - started
