"""One sync client per API lifespan. Only concurrent, identical reads share a response."""

import logging
import ssl
from concurrent.futures import Future
from contextlib import contextmanager
from hashlib import sha256
from threading import Lock
from time import monotonic
from uuid import uuid4

import httpx

log = logging.getLogger(__name__)
_pools = {}
_lock = Lock()


def _strip_cookie(request):
    request.headers.pop("cookie", None)


def ledger_verify(ca_file):
    if not ca_file:
        return True
    return ssl.create_default_context(cafile=ca_file)


class StaffTransport:
    def __init__(self, settings, transport=None):
        self.client = httpx.Client(
            trust_env=False,
            follow_redirects=False,
            transport=transport,
            verify=ledger_verify(settings.ledger_ca_file),
            limits=httpx.Limits(
                max_connections=32, max_keepalive_connections=16, keepalive_expiry=20
            ),
            event_hooks={"request": [_strip_cookie]},
        )
        self.pending = {}
        self.lock = Lock()

    def post(self, operation, url, headers, payload):
        if operation != "introspect" or payload:
            return self.send(operation, url, headers, payload)
        identity = (
            url,
            sha256(headers["Authorization"].encode()).digest(),
            sha256(headers["X-Staff-Session"].encode()).digest(),
        )
        with self.lock:
            pending = self.pending.get(identity)
            if pending is None:
                self.pending[identity] = future = Future()
        if pending is not None:
            try:
                return pending.result(timeout=4)
            except TimeoutError:
                raise httpx.ReadTimeout("authority wait") from None
        try:
            response = self.send(operation, url, headers, payload)
        except BaseException as exc:
            with self.lock:
                del self.pending[identity]
            future.set_exception(exc)
            raise
        with self.lock:
            del self.pending[identity]
        future.set_result(response)
        return response

    def send(self, operation, url, headers, payload):
        trace = uuid4().hex
        headers["X-Request-ID"] = trace
        started = monotonic()
        read = operation in {"customers", "customerDetail", "introspect"}
        timeout = (
            httpx.Timeout(1.5, connect=0.75, pool=0.3)
            if operation in {"introspect", "logout"}
            else httpx.Timeout(6, connect=2, pool=1)
        )
        for attempt in (1, 2):
            try:
                response = self.client.post(url, headers=headers, json=payload, timeout=timeout)
            except httpx.TransportError as exc:
                log.warning(
                    "staff op=%s trace=%s attempt=%d error=%s ms=%d",
                    operation,
                    trace,
                    attempt,
                    type(exc).__name__,
                    (monotonic() - started) * 1000,
                )
                if (
                    attempt == 1
                    and read
                    and isinstance(exc, (httpx.RemoteProtocolError, httpx.ReadError))
                ):
                    continue
                raise
            if response.status_code != 200:
                log.warning(
                    "staff op=%s trace=%s attempt=%d status=%d ms=%d",
                    operation,
                    trace,
                    attempt,
                    response.status_code,
                    (monotonic() - started) * 1000,
                )
            if (
                attempt == 1
                and operation in {"customers", "customerDetail"}
                and response.status_code in (502, 503, 504)
            ):
                continue
            return response


def _pool_key(settings):
    # FastAPI dependencies and the invoice thread may reconstruct Settings.
    return (
        settings.staff_base_url,
        settings.ledger_ca_file,
        sha256(settings.staff_service_token.encode()).digest(),
        settings.database_url,
    )


@contextmanager
def staff_pool(settings, transport=None):
    pool = StaffTransport(settings, transport)
    with _lock:
        _pools.setdefault(_pool_key(settings), []).append(pool)
    try:
        yield pool
    finally:
        with _lock:
            key = _pool_key(settings)
            _pools[key].remove(pool)
            if not _pools[key]:
                del _pools[key]
        pool.client.close()


def staff_post(settings, operation, url, headers, payload, transport):
    with _lock:
        pools = _pools.get(_pool_key(settings))
        pool = pools[-1] if pools else None
    if pool is not None and transport is None:
        return pool.post(operation, url, headers, payload)
    # Standalone scripts and injected test transports own their client.
    isolated = StaffTransport(settings, transport)
    try:
        return isolated.post(operation, url, headers, payload)
    finally:
        isolated.client.close()
