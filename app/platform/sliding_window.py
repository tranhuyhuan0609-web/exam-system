"""Sliding-window request limiter for the API edge: in-process (dev/test, one worker) or shared through Redis.

The window is exact (a sorted set of request timestamps, not fixed buckets), so a burst at a minute boundary cannot
double the allowance. `RedisSlidingWindowLimiter` runs the trim + count + add of one request as a single Lua script, so
parallel API workers never both squeeze under the limit. If Redis cannot be reached the call is answered from the
worker's own memory limiter (degraded, never fail-open) and Redis is left alone for a short pause, the same rule as
`app/platform/login_throttle.py`. The clock is injectable so a test needs no sleeping.
"""

from __future__ import annotations

import asyncio
import logging
import math
import time
import uuid
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from threading import Lock
from typing import Any, Protocol

log = logging.getLogger(__name__)

# An address that stops sending must not keep its deque forever: entries idle for a whole window are dropped.
_MAX_MEMORY_KEYS = 200_000


@dataclass(frozen=True)
class WindowDecision:
    allowed: bool
    limit: int
    remaining: int
    retry_after_seconds: int = 0

    def headers(self) -> dict[str, str]:
        out = {"RateLimit-Limit": str(self.limit), "RateLimit-Remaining": str(self.remaining)}
        if not self.allowed:
            out["Retry-After"] = str(self.retry_after_seconds)
        return out


def _validate(limit: int, window_seconds: float) -> None:
    if isinstance(limit, bool) or not isinstance(limit, int) or limit <= 0:
        raise ValueError("limit must be a positive integer")
    if not math.isfinite(window_seconds) or window_seconds <= 0:
        raise ValueError("window_seconds must be a positive finite number")


def _retry_after(window_seconds: float, now: float, oldest_counted: float) -> int:
    return max(1, math.ceil(window_seconds - (now - oldest_counted)))


class SlidingWindowLimiter(Protocol):
    async def hit(self, key: str, *, limit: int, window_seconds: float) -> WindowDecision: ...


class MemorySlidingWindowLimiter:
    """One deque of timestamps per key; a refused request is not counted (it never reached the API)."""

    def __init__(self, *, clock: Callable[[], float] = time.monotonic, max_keys: int = _MAX_MEMORY_KEYS) -> None:
        self._clock, self._max_keys = clock, max_keys
        self._hits: dict[str, deque[float]] = {}
        self._lock = Lock()

    def _sweep(self, now: float, window_seconds: float) -> None:
        stale = [k for k, q in self._hits.items() if not q or now - q[-1] >= window_seconds]
        for k in stale:
            del self._hits[k]

    def hit_sync(self, key: str, *, limit: int, window_seconds: float) -> WindowDecision:
        _validate(limit, window_seconds)
        now = self._clock()
        with self._lock:
            q = self._hits.get(key)
            if q is None:
                if len(self._hits) >= self._max_keys:
                    self._sweep(now, window_seconds)
                q = self._hits.setdefault(key, deque())
            while q and now - q[0] >= window_seconds:
                q.popleft()
            if len(q) >= limit:
                return WindowDecision(False, limit, 0, _retry_after(window_seconds, now, q[len(q) - limit]))
            q.append(now)
            return WindowDecision(True, limit, limit - len(q))

    async def hit(self, key: str, *, limit: int, window_seconds: float) -> WindowDecision:
        return self.hit_sync(key, limit=limit, window_seconds=window_seconds)


# KEYS[1] = the window key; ARGV = now, window, limit, member. Returns {allowed (0/1), count, oldest_counted_score}.
_LUA_SLIDING_WINDOW = """
local key = KEYS[1]
local now = tonumber(ARGV[1])
local window = tonumber(ARGV[2])
local limit = tonumber(ARGV[3])
redis.call('ZREMRANGEBYSCORE', key, '-inf', now - window)
local count = redis.call('ZCARD', key)
if count >= limit then
  local oldest = redis.call('ZRANGE', key, count - limit, count - limit, 'WITHSCORES')
  return {0, count, oldest[2]}
end
redis.call('ZADD', key, now, ARGV[4])
redis.call('PEXPIRE', key, math.ceil(window * 1000))
return {1, count + 1, '0'}
"""


class RedisSlidingWindowLimiter:
    """The same window shared by every API worker (one sorted set per key, expiring with the window)."""

    def __init__(
        self,
        redis_url: str,
        *,
        fallback: MemorySlidingWindowLimiter,
        clock: Callable[[], float] = time.time,
        key_prefix: str = "ulp:rl",
        retry_after_error_seconds: float = 5.0,
        client: Any = None,
    ) -> None:
        self._url, self._fallback, self._clock = redis_url, fallback, clock
        self._prefix, self._pause = key_prefix, retry_after_error_seconds
        self._injected = client
        self._client: Any = client
        self._client_loop: asyncio.AbstractEventLoop | None = None
        self._script: Any = None
        self._paused_until = 0.0

    def _redis(self) -> Any:
        """One client per event loop: an asyncio connection cannot be used from another loop."""
        if self._injected is not None:
            return self._injected
        loop = asyncio.get_running_loop()
        if self._client is None or self._client_loop is not loop:
            from redis.asyncio import Redis

            self._client = Redis.from_url(
                self._url, socket_timeout=0.25, socket_connect_timeout=0.25, decode_responses=True
            )
            self._client_loop = loop
            self._script = None
        return self._client

    async def hit(self, key: str, *, limit: int, window_seconds: float) -> WindowDecision:
        _validate(limit, window_seconds)
        if self._clock() < self._paused_until:
            return await self._fallback.hit(key, limit=limit, window_seconds=window_seconds)
        now = self._clock()
        try:
            r = self._redis()
            if self._script is None:
                self._script = r.register_script(_LUA_SLIDING_WINDOW)
            allowed, count, oldest = await self._script(
                keys=[f"{self._prefix}:{key}"], args=[now, window_seconds, limit, uuid.uuid4().hex]
            )
        except Exception as exc:  # noqa: BLE001  (redis.RedisError, OSError, TimeoutError, bad URL ...)
            self._paused_until = self._clock() + self._pause
            log.warning("edge rate limit: Redis unavailable (%s), counting in this worker's memory", type(exc).__name__)
            return await self._fallback.hit(key, limit=limit, window_seconds=window_seconds)
        if int(allowed) == 1:
            return WindowDecision(True, limit, max(0, limit - int(count)))
        return WindowDecision(False, limit, 0, _retry_after(window_seconds, now, float(oldest)))
