"""Deep readiness probe (`GET /api/v1/health/ready`) for the load balancer, Kubernetes and the staging healthcheck.

* **What is checked.** PostgreSQL always (``SELECT 1`` through the application pool). Redis when something in this
  process depends on it (a ``redis`` login throttle, edge limiter, paper cache or grading lease, including the
  outside-dev defaults). Vault when PII keys live there (``KEY_SERVICE_BACKEND=vault``): ``/v1/sys/health`` must say
  initialized and unsealed (200 active, 429 standby, 472/473 DR / performance standby); 501 / 503 (sealed) is down.
  A dependency that is not used is reported ``skipped`` and never fails the probe.
* **Answer.** 200 ``{"status": "ready"}`` when every required check passes, else 503 ``{"status": "not_ready"}``;
  each check reports ``up`` / ``down`` / ``skipped`` and its latency. A failure carries only the exception class name
  (never a URL, a host, a token or a message that could carry them).
* **Bounded.** Checks run concurrently, each under ``timeout_seconds`` (2 s by default), so a hung dependency answers
  503 in time instead of hanging the probe.
* **Liveness** stays ``GET /health`` (process up, no dependency): a lost database must take an instance out of the
  load balancer, not get it restarted in a loop.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import Any

Check = Callable[[], Awaitable[None]]

DEFAULT_TIMEOUT_SECONDS = 2.0
VAULT_READY_STATUSES = frozenset({200, 429, 472, 473})


class DependencyDown(RuntimeError):
    """A check reached its dependency and got a not-ready answer (e.g. Vault sealed)."""


@dataclass(frozen=True, slots=True)
class ReadinessReport:
    ready: bool
    checks: dict[str, dict[str, Any]]

    def as_json(self) -> dict[str, Any]:
        return {"status": "ready" if self.ready else "not_ready", "checks": self.checks}


async def _run_one(check: Check, timeout_seconds: float) -> dict[str, Any]:
    started = time.perf_counter()
    try:
        await asyncio.wait_for(check(), timeout=timeout_seconds)
    except TimeoutError:
        outcome: dict[str, Any] = {"status": "down", "error": "Timeout"}
    except Exception as exc:  # noqa: BLE001 - any failure of a dependency is "down"; only its class name is reported
        outcome = {"status": "down", "error": type(exc).__name__}
    else:
        outcome = {"status": "up"}
    outcome["latency_ms"] = round((time.perf_counter() - started) * 1000, 1)
    return outcome


async def run_readiness(
    checks: Mapping[str, Check | None], *, timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS
) -> ReadinessReport:
    """Run the checks concurrently; a ``None`` check is a dependency this process does not use (``skipped``)."""
    names = [n for n, c in checks.items() if c is not None]
    results = await asyncio.gather(*(_run_one(checks[n], timeout_seconds) for n in names))  # type: ignore[arg-type]
    report: dict[str, dict[str, Any]] = {n: {"status": "skipped"} for n, c in checks.items() if c is None}
    report.update(dict(zip(names, results, strict=True)))
    ready = all(r["status"] == "up" for r in results)
    return ReadinessReport(ready=ready, checks=dict(sorted(report.items())))


# --- the real checks ------------------------------------------------------------------------------------------------


def database_check(session_factory: Callable[[], Any]) -> Check:
    async def check() -> None:
        from sqlalchemy import text

        async with session_factory() as session:
            await session.execute(text("SELECT 1"))

    return check


def redis_check(redis_url: str) -> Check:
    async def check() -> None:
        from redis.asyncio import Redis

        client = Redis.from_url(redis_url, socket_timeout=1.0, socket_connect_timeout=1.0)
        try:
            if not await client.ping():
                raise DependencyDown("redis did not answer PONG")
        finally:
            await client.aclose()

    return check


def vault_check(vault_addr: str, *, client_factory: Callable[[], Any] | None = None) -> Check:
    """Unauthenticated ``/v1/sys/health``: no token leaves the process for a probe."""

    async def check() -> None:
        import httpx

        url = vault_addr.rstrip("/") + "/v1/sys/health"
        factory = client_factory or (lambda: httpx.AsyncClient(timeout=1.5))
        async with factory() as client:
            response = await client.get(url)
        if response.status_code not in VAULT_READY_STATUSES:
            raise DependencyDown("vault sealed or not initialized")

    return check


def redis_in_use(settings: Any) -> bool:
    """Whether any Redis-backed component of the API process is configured (dev/test defaults are memory)."""
    is_dev = settings.app_env.lower() in ("dev", "development", "test", "testing")
    default = "off" if is_dev else "redis"
    backends = (
        settings.login_throttle_backend,
        settings.edge_rate_limit_backend.strip() or default,
        settings.paper_cache_backend.strip() or ("memory" if is_dev else "redis"),
        settings.grading_lease_backend.strip() or ("memory" if is_dev else "redis"),
    )
    return any(b.strip().lower() == "redis" for b in backends)


def default_checks(settings: Any, session_factory: Callable[[], Any]) -> dict[str, Check | None]:
    return {
        "database": database_check(session_factory),
        "redis": redis_check(settings.redis_url) if redis_in_use(settings) else None,
        "vault": (
            vault_check(settings.vault_addr) if settings.key_service_backend.strip().lower() == "vault" else None
        ),
    }
