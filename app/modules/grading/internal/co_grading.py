"""C07 co-grading lease: who is grading one essay item of one attempt right now (Gradescope-style claim).

The lease is advisory UX, **not** the guard against lost updates. Two teachers can never overwrite each other because
every manual rubric score is a compare-and-swap on the attempt's current grade (`expected_revision_no` under
`SELECT ... FOR UPDATE`, `internal/rubric_manual.py`); the lease only tells the second teacher early that someone is
already on that item, and lets the API refuse a score from someone who does not hold a live lease held by another.

* **Key.** ``grading:lease:{tenant}:{attempt}:{question_version}``: an attempt-level key (a grade id changes with every
  revision), tenant-prefixed so one tenant's lease can never be read through another's ids.
* **TTL.** ``DEFAULT_LEASE_SECONDS`` (5 min); claiming again as the holder renews it. Expiry frees an abandoned item.
* **Backends.** ``GRADING_LEASE_BACKEND``: "memory" (one process: dev/test) or "redis" (shared by every API worker;
  while Redis is unreachable the worker's memory answers, which at worst lets two workers each grant a lease; the
  database compare-and-swap still refuses the second write). Empty: memory in dev/test, redis elsewhere.
"""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from dataclasses import dataclass
from threading import Lock
from typing import Any, Protocol

log = logging.getLogger(__name__)

DEFAULT_LEASE_SECONDS = 300
MAX_LEASE_SECONDS = 1800

# Compare-and-delete / compare-and-renew: only the holder may release or extend its lease.
_RELEASE_LUA = "if redis.call('get', KEYS[1]) == ARGV[1] then return redis.call('del', KEYS[1]) else return 0 end"
_CLAIM_LUA = """
local current = redis.call('get', KEYS[1])
if (not current) or current == ARGV[1] then
  redis.call('set', KEYS[1], ARGV[1], 'EX', tonumber(ARGV[2]))
  return {ARGV[1], tonumber(ARGV[2])}
end
return {current, redis.call('ttl', KEYS[1])}
"""


@dataclass(frozen=True, slots=True)
class LeaseState:
    """`holder` owns the item for `ttl_seconds` more; `granted` is True when the caller is that holder."""

    holder: uuid.UUID
    ttl_seconds: int
    granted: bool


def lease_key(tenant_id: uuid.UUID, attempt_id: uuid.UUID, question_version_id: uuid.UUID) -> str:
    return f"grading:lease:{tenant_id}:{attempt_id}:{question_version_id}"


class GradingLeaseStore(Protocol):
    async def claim(self, key: str, holder: uuid.UUID, ttl_seconds: int) -> LeaseState: ...

    async def release(self, key: str, holder: uuid.UUID) -> bool: ...

    async def current(self, key: str) -> LeaseState | None: ...


class MemoryLeaseStore:
    """One process; thread-safe; expiry checked on read (monotonic clock, injectable for tests)."""

    def __init__(self, *, clock: Any = time.monotonic) -> None:
        self._entries: dict[str, tuple[uuid.UUID, float]] = {}
        self._lock = Lock()
        self._clock = clock

    def _live(self, key: str) -> tuple[uuid.UUID, float] | None:
        entry = self._entries.get(key)
        if entry is not None and entry[1] <= self._clock():
            del self._entries[key]
            return None
        return entry

    async def claim(self, key: str, holder: uuid.UUID, ttl_seconds: int) -> LeaseState:
        with self._lock:
            entry = self._live(key)
            if entry is None or entry[0] == holder:
                self._entries[key] = (holder, self._clock() + ttl_seconds)
                return LeaseState(holder, ttl_seconds, True)
            return LeaseState(entry[0], max(0, int(entry[1] - self._clock())), False)

    async def release(self, key: str, holder: uuid.UUID) -> bool:
        with self._lock:
            entry = self._live(key)
            if entry is None or entry[0] != holder:
                return False
            del self._entries[key]
            return True

    async def current(self, key: str) -> LeaseState | None:
        with self._lock:
            entry = self._live(key)
            return None if entry is None else LeaseState(entry[0], max(0, int(entry[1] - self._clock())), False)


class RedisLeaseStore:
    """Shared by every API worker (atomic Lua claim / release); the worker's memory answers while Redis is down."""

    def __init__(
        self, redis_url: str, *, fallback: MemoryLeaseStore, retry_after_error_seconds: float = 5.0, client: Any = None
    ) -> None:
        self._url, self._fallback, self._pause = redis_url, fallback, retry_after_error_seconds
        self._injected = client
        self._client: Any = client
        self._client_loop: asyncio.AbstractEventLoop | None = None
        self._paused_until = 0.0

    def _redis(self) -> Any:
        if self._injected is not None:
            return self._injected
        loop = asyncio.get_running_loop()
        if self._client is None or self._client_loop is not loop:
            from redis.asyncio import Redis

            self._client = Redis.from_url(
                self._url, socket_timeout=0.25, socket_connect_timeout=0.25, decode_responses=True
            )
            self._client_loop = loop
        return self._client

    def _available(self) -> bool:
        return time.monotonic() >= self._paused_until

    def _failed(self, exc: Exception) -> None:
        self._paused_until = time.monotonic() + self._pause
        log.warning("grading lease: Redis unavailable (%s), using this worker's memory", type(exc).__name__)

    async def claim(self, key: str, holder: uuid.UUID, ttl_seconds: int) -> LeaseState:
        if self._available():
            try:
                owner, ttl = await self._redis().eval(_CLAIM_LUA, 1, key, str(holder), str(ttl_seconds))
            except Exception as exc:  # noqa: BLE001
                self._failed(exc)
            else:
                owner_id = uuid.UUID(str(owner))
                return LeaseState(owner_id, max(0, int(ttl)), owner_id == holder)
        return await self._fallback.claim(key, holder, ttl_seconds)

    async def release(self, key: str, holder: uuid.UUID) -> bool:
        released = await self._fallback.release(key, holder)
        if self._available():
            try:
                return bool(await self._redis().eval(_RELEASE_LUA, 1, key, str(holder))) or released
            except Exception as exc:  # noqa: BLE001
                self._failed(exc)
        return released

    async def current(self, key: str) -> LeaseState | None:
        if self._available():
            try:
                r = self._redis()
                owner, ttl = await r.get(key), await r.ttl(key)
            except Exception as exc:  # noqa: BLE001
                self._failed(exc)
            else:
                return None if owner is None else LeaseState(uuid.UUID(str(owner)), max(0, int(ttl)), False)
        return await self._fallback.current(key)


_store: GradingLeaseStore | None = None


def configure_lease_store(store: GradingLeaseStore | None) -> None:
    """Install the process-wide lease store (tests, start-up); None goes back to the settings on the next use."""
    global _store
    _store = store


def get_lease_store() -> GradingLeaseStore:
    global _store
    if _store is None:
        from app.config import get_settings

        settings = get_settings()
        is_dev = settings.app_env.lower() in ("dev", "development", "test", "testing")
        backend = settings.grading_lease_backend.strip().lower() or ("memory" if is_dev else "redis")
        _store = (
            MemoryLeaseStore()
            if backend == "memory"
            else RedisLeaseStore(settings.redis_url, fallback=MemoryLeaseStore())
        )
    return _store
