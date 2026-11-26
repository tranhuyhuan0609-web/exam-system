"""API edge (`app/platform/edge.py`, `app/platform/sliding_window.py`): security headers on every response, a
sliding-window request limit counted per bearer token (else per client address), health/clock/preflight exempt, an
RFC 7807 429 with Retry-After, and a Redis outage answered from the worker's memory (never fail-open)."""

from __future__ import annotations

import asyncio

import pytest
from fastapi import FastAPI
from fastapi.responses import StreamingResponse
from fastapi.testclient import TestClient

from app.platform.edge import EdgeConfig, EdgeLimits, EdgeSecurityMiddleware
from app.platform.http_security import build_security_headers
from app.platform.sliding_window import MemorySlidingWindowLimiter, RedisSlidingWindowLimiter


class _Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def _app(limiter=None, *, anon: int = 3, auth: int = 5) -> FastAPI:
    app = FastAPI()

    @app.get("/api/v1/ping")
    async def ping():
        return {"ok": True}

    @app.get("/health")
    async def health():
        return {"status": "ok"}

    @app.get("/api/v1/custom")
    async def custom():
        from fastapi.responses import JSONResponse

        return JSONResponse({"ok": True}, headers={"X-Frame-Options": "SAMEORIGIN"})

    @app.get("/api/v1/stream")
    async def stream():
        async def gen():
            for i in range(3):
                yield f"data: {i}\n\n"

        return StreamingResponse(gen(), media_type="text/event-stream")

    app.add_middleware(
        EdgeSecurityMiddleware,
        config=EdgeConfig(
            security_headers=build_security_headers(hsts_enabled=True),
            limiter=limiter,
            limits=EdgeLimits(anonymous_per_window=anon, authenticated_per_window=auth, window_seconds=60.0),
        ),
    )
    return app


def test_security_headers_on_every_response_without_overriding_a_route():
    client = TestClient(_app())
    resp = client.get("/api/v1/ping")
    assert resp.headers["x-content-type-options"] == "nosniff"
    assert resp.headers["x-frame-options"] == "DENY"
    assert "frame-ancestors 'none'" in resp.headers["content-security-policy"]
    assert resp.headers["strict-transport-security"].startswith("max-age=")
    assert client.get("/api/v1/custom").headers["x-frame-options"] == "SAMEORIGIN"
    # streaming (SSE) passes through the pure ASGI middleware untouched, with the headers
    sse = client.get("/api/v1/stream")
    assert sse.text == "data: 0\n\ndata: 1\n\ndata: 2\n\n"
    assert sse.headers["x-content-type-options"] == "nosniff"


def test_anonymous_limit_per_address_with_problem_json_and_retry_after():
    clock = _Clock()
    client = TestClient(_app(MemorySlidingWindowLimiter(clock=clock), anon=3))
    for remaining in (2, 1, 0):
        ok = client.get("/api/v1/ping")
        assert ok.status_code == 200 and ok.headers["ratelimit-remaining"] == str(remaining)
    refused = client.get("/api/v1/ping")
    assert refused.status_code == 429
    assert refused.headers["content-type"] == "application/problem+json"
    assert refused.json()["error_code"] == "RATE_LIMIT_EXCEEDED"
    assert refused.headers["retry-after"] == "60"
    assert refused.headers["x-content-type-options"] == "nosniff"
    # exempt: health checks and CORS preflights
    assert client.get("/health").status_code == 200
    assert client.options("/api/v1/ping").status_code != 429
    # the window slides: 30 s later still refused, 60 s after the first hit one slot is free again
    clock.now += 30
    assert client.get("/api/v1/ping").status_code == 429
    clock.now += 30.5
    assert client.get("/api/v1/ping").status_code == 200


def test_bearer_calls_are_counted_per_token_not_per_shared_address():
    client = TestClient(_app(MemorySlidingWindowLimiter(clock=_Clock()), anon=1, auth=2))
    a, b = {"Authorization": "Bearer token-a"}, {"Authorization": "Bearer token-b"}
    assert [client.get("/api/v1/ping", headers=a).status_code for _ in range(3)] == [200, 200, 429]
    # same NAT address, another student: not affected by the first one's limit
    assert client.get("/api/v1/ping", headers=b).status_code == 200


def test_memory_limiter_validates_rules():
    limiter = MemorySlidingWindowLimiter()
    with pytest.raises(ValueError):
        limiter.hit_sync("k", limit=0, window_seconds=60)
    with pytest.raises(ValueError):
        limiter.hit_sync("k", limit=1, window_seconds=float("nan"))


class _BrokenRedis:
    def register_script(self, _script):
        async def run(**_kwargs):
            raise ConnectionError("redis down")

        return run


def test_redis_outage_falls_back_to_worker_memory_never_fail_open():
    clock = _Clock()
    fallback = MemorySlidingWindowLimiter(clock=clock)
    limiter = RedisSlidingWindowLimiter("redis://unused", fallback=fallback, clock=clock, client=_BrokenRedis())

    async def hits() -> list[bool]:
        return [(await limiter.hit("ip:1", limit=2, window_seconds=60)).allowed for _ in range(3)]

    assert asyncio.run(hits()) == [True, True, False]


def test_redis_sliding_window_shared_between_workers():
    """Against a real Redis when one is reachable (docker-compose); skipped otherwise."""
    redis_asyncio = pytest.importorskip("redis.asyncio")
    from app.config import get_settings

    url = get_settings().redis_url

    async def scenario() -> list[bool]:
        client = redis_asyncio.Redis.from_url(url, socket_connect_timeout=0.5, decode_responses=True)
        try:
            await client.ping()
        except Exception:  # noqa: BLE001
            pytest.skip("Redis not reachable")
        key = "test-edge-shared"
        await client.delete(f"ulp:rl-test:{key}")
        prefix = "ulp:rl-test"
        w1, w2 = (
            RedisSlidingWindowLimiter(url, fallback=MemorySlidingWindowLimiter(), key_prefix=prefix, client=client)
            for _ in range(2)
        )
        out = []
        for worker in (w1, w2, w1, w2):
            out.append((await worker.hit(key, limit=3, window_seconds=60)).allowed)
        await client.delete(f"ulp:rl-test:{key}")
        await client.aclose()
        return out

    assert asyncio.run(scenario()) == [True, True, True, False]
