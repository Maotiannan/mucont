"""Bounded, payload-free request timing using the existing application log."""
from contextvars import ContextVar
from contextlib import contextmanager
import json
import logging
from time import perf_counter
from uuid import uuid4

from starlette.datastructures import MutableHeaders

request_id_context: ContextVar[str | None] = ContextVar("request_id", default=None)
pi_save_metrics_context: ContextVar[dict | None] = ContextVar("pi_save_metrics", default=None)
zip_timing_context: ContextVar[dict | None] = ContextVar("zip_timing", default=None)
LOGGER = logging.getLogger("uvicorn.error.request_metrics")
_SAVE_STAGES = frozenset({"prepare", "record_lock", "identity", "line_guard", "discount_guard", "price_propagation",
                          "write", "image_links", "order_feed", "detail", "commit", "handler"})


@contextmanager
def measure_pi_save_stage(stage: str):
    metrics = pi_save_metrics_context.get()
    if metrics is None or stage not in _SAVE_STAGES:
        yield
        return
    started = perf_counter()
    try:
        yield
    finally:
        stages = metrics["stages_ms"]
        stages[stage] = stages.get(stage, 0.0) + (perf_counter() - started) * 1000


@contextmanager
def measure_zip_stage(stage: str):
    timing = zip_timing_context.get()
    if timing is None:
        yield
        return
    start = perf_counter()
    try:
        yield
    finally:
        timing["stages_ms"][stage] = (perf_counter() - start) * 1000


def mark_pi_save_handler(*, line_count: int, image_count: int) -> None:
    metrics = pi_save_metrics_context.get()
    if metrics is not None:
        metrics["before_handler_ms"] = (perf_counter() - metrics["started"]) * 1000
        metrics["line_count"] = line_count
        metrics["image_count"] = image_count


class RequestMetricsMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        identifier = uuid4()
        request_id = identifier.hex
        token = request_id_context.set(request_id)
        scope.setdefault("state", {})["request_id"] = request_id
        started = perf_counter()
        status = 500
        is_pi_save = scope["method"] in {"PUT", "PATCH"} and scope.get("path", "").startswith("/real-flow/pi-records/")
        is_zip = scope["method"] == "POST" and scope.get("path") in {
            "/products/kaiyue/preview", "/products/kaiyue/execute",
        }
        metrics = {"started": started, "body_receive_ms": 0.0, "request_bytes": 0,
                   "response_send_ms": 0.0, "stages_ms": {}} if is_pi_save or is_zip else None
        metrics_token = pi_save_metrics_context.set(metrics if is_pi_save else None)
        if is_zip:
            metrics.update(body_complete=False, disconnected=False)
            zip_token = zip_timing_context.set(metrics)

        async def timed_receive():
            before = perf_counter()
            message = await receive()
            if metrics is not None:
                if message["type"] == "http.request":
                    metrics["body_receive_ms"] += (perf_counter() - before) * 1000
                    metrics["request_bytes"] += len(message.get("body", b""))
                    if is_zip and not message.get("more_body", False):
                        metrics["body_complete"] = True
                elif is_zip and message["type"] == "http.disconnect" and not metrics["body_complete"]:
                    metrics["disconnected"] = True
                    metrics["body_receive_ms"] += (perf_counter() - before) * 1000
            return message

        async def timed_send(message):
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                headers = MutableHeaders(scope=message)
                headers["X-Request-ID"] = request_id
                headers.append("Server-Timing", f"app;dur={(perf_counter() - started) * 1000:.2f}")
            before = perf_counter()
            await send(message)
            if metrics is not None:
                metrics["response_send_ms"] += (perf_counter() - before) * 1000

        try:
            await self.app(scope, timed_receive if metrics is not None else receive, timed_send)
        finally:
            elapsed_ms = (perf_counter() - started) * 1000
            # Route templates omit object IDs; raw URL/query/body/headers never enter logs.
            route = getattr(scope.get("route"), "path", "unmatched")
            if status >= 500 or elapsed_ms >= 1000 or identifier.int % 100 == 0:
                LOGGER.info("request_timing request_id=%s method=%s route=%s status=%s duration_ms=%.2f",
                            request_id, scope["method"], route, status, elapsed_ms)
                if metrics is not None and route == "/real-flow/pi-records/{pi_id}":
                    payload = {"request_id": request_id, "status": status, "total_ms": round(elapsed_ms, 2),
                               "body_receive_ms": round(metrics["body_receive_ms"], 2),
                               "request_bytes": metrics["request_bytes"],
                               "line_count": metrics.get("line_count"), "image_count": metrics.get("image_count"),
                               "before_handler_ms": round(metrics.get("before_handler_ms", 0), 2),
                               "response_send_ms": round(metrics["response_send_ms"], 2),
                               "stages_ms": {key: round(value, 2) for key, value in metrics["stages_ms"].items()}}
                    LOGGER.info("pi_save_timing %s", json.dumps(payload, separators=(",", ":")),
                                extra={"pi_save_timing": payload})
            if is_zip:
                zip_timing_context.reset(zip_token)
                payload = {k: v for k, v in metrics.items() if k != "started"}
                payload.update(status=status, total_ms=elapsed_ms)
                LOGGER.info("zip_timing request_id=%s route=%s %s", request_id, route,
                            json.dumps(payload, separators=(",", ":")), extra={"zip_timing": payload})
            pi_save_metrics_context.reset(metrics_token)
            request_id_context.reset(token)
