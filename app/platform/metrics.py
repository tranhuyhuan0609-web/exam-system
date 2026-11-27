"""Prometheus metrics of the API process (`GET /metrics`): HTTP latency, the submit burst, autosave in flight.

* **Zero PII by construction.** Labels are the HTTP method, the *route template* FastAPI matched
  (``/api/v1/attempts/{attempt_id}/submit``, never the concrete path), the status class (``2xx`` ...) and, for the
  exam-room series, nothing else. A path no route matched is ``__unmatched__`` (a scanner cannot blow up cardinality
  or plant a string in a label). No query string, header, body, user, tenant or attempt id is ever read.
* **Series.**
  ``ulp_http_requests_total{method,route,status_class}``, ``ulp_http_request_duration_seconds{method,route}``
  (histogram), ``ulp_http_requests_in_flight``; ``ulp_exam_submit_total{status_class}`` and
  ``ulp_exam_submit_duration_seconds`` (the end-of-exam burst); ``ulp_autosave_requests_total{status_class}``,
  ``ulp_autosave_in_flight`` and ``ulp_autosave_duration_seconds`` (server side of the autosave queue: the
  learner's queue itself lives in the browser, Dexie/IndexedDB).
* **Several workers.** With ``PROMETHEUS_MULTIPROC_DIR`` set (uvicorn ``--workers N``), each worker writes its values
  there and the scrape aggregates them (``MultiProcessCollector``); otherwise the process registry is served.
* **Access.** ``METRICS_TOKEN`` (mandatory outside dev/test, `app/config.py`) is checked in constant time against
  ``Authorization: Bearer``; the endpoint is not rate limited (edge exemption) and not shown in the OpenAPI schema.
"""

from __future__ import annotations

import hmac
import os
import time
from collections.abc import Awaitable, Callable, MutableMapping
from pathlib import Path
from typing import Any

from prometheus_client import (
    CONTENT_TYPE_LATEST,
    CollectorRegistry,
    Counter,
    Gauge,
    Histogram,
    generate_latest,
)

Scope = MutableMapping[str, Any]
Message = MutableMapping[str, Any]
Receive = Callable[[], Awaitable[Message]]
Send = Callable[[Message], Awaitable[None]]
ASGIApp = Callable[[Scope, Receive, Send], Awaitable[None]]

UNMATCHED_ROUTE = "__unmatched__"
SUBMIT_ROUTE = "/api/v1/attempts/{attempt_id}/submit"
AUTOSAVE_ROUTE = "/api/v1/attempts/{attempt_id}/responses/{question_version_id}"
NOT_MEASURED = frozenset({"/metrics"})
LATENCY_BUCKETS = (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 0.75, 1.0, 2.5, 5.0, 10.0)

REGISTRY = CollectorRegistry(auto_describe=True)
HTTP_REQUESTS = Counter(
    "ulp_http_requests_total", "HTTP requests by route template", ("method", "route", "status_class"),
    registry=REGISTRY,
)  # fmt: skip
HTTP_LATENCY = Histogram(
    "ulp_http_request_duration_seconds", "HTTP request latency by route template", ("method", "route"),
    buckets=LATENCY_BUCKETS, registry=REGISTRY,
)  # fmt: skip
HTTP_IN_FLIGHT = Gauge(
    "ulp_http_requests_in_flight", "HTTP requests being served", registry=REGISTRY, multiprocess_mode="livesum"
)
SUBMIT_TOTAL = Counter("ulp_exam_submit_total", "Exam submissions", ("status_class",), registry=REGISTRY)
SUBMIT_LATENCY = Histogram(
    "ulp_exam_submit_duration_seconds", "Exam submission latency", buckets=LATENCY_BUCKETS, registry=REGISTRY
)
AUTOSAVE_TOTAL = Counter("ulp_autosave_requests_total", "Autosave requests", ("status_class",), registry=REGISTRY)
AUTOSAVE_IN_FLIGHT = Gauge(
    "ulp_autosave_in_flight", "Autosave requests being served", registry=REGISTRY, multiprocess_mode="livesum"
)
AUTOSAVE_LATENCY = Histogram(
    "ulp_autosave_duration_seconds", "Autosave latency", buckets=LATENCY_BUCKETS, registry=REGISTRY
)


def status_class(code: int) -> str:
    return f"{code // 100}xx" if 100 <= code <= 599 else "other"


def route_template(scope: Scope) -> str:
    """The template of the route Starlette matched (set on the scope by the router), never the concrete path."""
    route = scope.get("route")
    path = getattr(route, "path", None)
    return path if isinstance(path, str) and path else UNMATCHED_ROUTE


class PrometheusMiddleware:
    """Pure ASGI middleware (no BaseHTTPMiddleware: no extra task per request, streaming responses untouched)."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope.get("type") != "http" or scope.get("path") in NOT_MEASURED:
            await self.app(scope, receive, send)
            return
        method = str(scope.get("method", "GET")).upper()
        is_autosave = method == "PUT" and str(scope.get("path", "")).startswith("/api/v1/attempts/")
        status_code = 500
        started = time.perf_counter()

        async def send_wrapper(message: Message) -> None:
            nonlocal status_code
            if message.get("type") == "http.response.start":
                status_code = int(message.get("status", 500))
            await send(message)

        HTTP_IN_FLIGHT.inc()
        if is_autosave:
            AUTOSAVE_IN_FLIGHT.inc()
        try:
            await self.app(scope, receive, send_wrapper)
        finally:
            elapsed = time.perf_counter() - started
            HTTP_IN_FLIGHT.dec()
            if is_autosave:
                AUTOSAVE_IN_FLIGHT.dec()
            route = route_template(scope)
            klass = status_class(status_code)
            HTTP_REQUESTS.labels(method, route, klass).inc()
            HTTP_LATENCY.labels(method, route).observe(elapsed)
            if method == "POST" and route == SUBMIT_ROUTE:
                SUBMIT_TOTAL.labels(klass).inc()
                SUBMIT_LATENCY.observe(elapsed)
            elif method == "PUT" and route == AUTOSAVE_ROUTE:
                AUTOSAVE_TOTAL.labels(klass).inc()
                AUTOSAVE_LATENCY.observe(elapsed)


def metrics_authorized(authorization: str | None, token: str) -> bool:
    """Empty token: open (dev/test only; settings refuse it elsewhere). Otherwise a constant-time bearer match."""
    if not token:
        return True
    scheme, _, presented = (authorization or "").partition(" ")
    if scheme.lower() != "bearer" or not presented:
        return False
    return hmac.compare_digest(presented.strip().encode(), token.encode())


def _pid_alive(pid: int) -> bool:
    if pid == os.getpid():
        return True
    if os.name == "nt":  # os.kill(pid, 0) would terminate the process on Windows
        import ctypes

        kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        handle = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return False
        try:
            code = ctypes.c_ulong()
            return bool(kernel32.GetExitCodeProcess(handle, ctypes.byref(code))) and code.value == 259  # STILL_ACTIVE
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def reap_dead_workers(directory: str) -> list[int]:
    """Forget the live gauges (in flight) of workers that exited: a worker uvicorn restarted mid-request would
    otherwise keep its in-flight count forever. Counters and histograms of the dead worker are kept (totals)."""
    from prometheus_client import multiprocess

    dead = set()
    for path in Path(directory).glob("gauge_live*_*.db"):
        pid = path.stem.rpartition("_")[2]
        if pid.isdigit() and not _pid_alive(int(pid)):
            dead.add(int(pid))
    for pid in dead:
        multiprocess.mark_process_dead(pid, directory)
    return sorted(dead)


def render_metrics() -> tuple[bytes, str]:
    """The exposition body and its content type (aggregated over workers when PROMETHEUS_MULTIPROC_DIR is set)."""
    if directory := os.environ.get("PROMETHEUS_MULTIPROC_DIR"):
        from prometheus_client import multiprocess

        reap_dead_workers(directory)
        registry = CollectorRegistry()
        multiprocess.MultiProcessCollector(registry)
        return generate_latest(registry), CONTENT_TYPE_LATEST
    return generate_latest(REGISTRY), CONTENT_TYPE_LATEST
