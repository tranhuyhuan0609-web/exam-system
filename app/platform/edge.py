"""API edge middleware: baseline security headers on every response and a sliding-window request limit.

A pure ASGI middleware (not `BaseHTTPMiddleware`), so streaming responses (SSE) pass through untouched and the
limiter runs once per request, before any route or database work.

* **Who is counted.** A request with a bearer token is counted per token (a SHA-256 of it, never the token): a school
  behind one NAT puts hundreds of students on one address during an exam, so the address alone would lock a whole
  exam room out. A request without one is counted per client address (`X-Forwarded-For` believed only through
  `TRUSTED_PROXIES`, `app/platform/client_ip.py`).
* **What is never limited.** Health checks, the server clock, CORS preflights and the local media mounts.
* **Headers.** `build_security_headers()` is applied without overriding a header a route set itself. The interactive
  API docs (dev only) load their assets from a CDN, so their pages get every header except the CSP.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Awaitable, Callable, MutableMapping
from dataclasses import dataclass, field
from typing import Any

from app.platform.client_ip import resolve_client_ip
from app.platform.errors import PlatformErrorCode, build_problem_detail
from app.platform.http_security import build_security_headers
from app.platform.sliding_window import SlidingWindowLimiter

Scope = MutableMapping[str, Any]
Message = MutableMapping[str, Any]
Receive = Callable[[], Awaitable[Message]]
Send = Callable[[Message], Awaitable[None]]
ASGIApp = Callable[[Scope, Receive, Send], Awaitable[None]]

EXEMPT_EXACT_PATHS = frozenset({"/health", "/health/db", "/api/v1/health/ready", "/metrics", "/api/time"})
EXEMPT_PATH_PREFIXES = ("/media/",)
DOCS_PATHS = frozenset({"/docs", "/docs/oauth2-redirect", "/redoc"})


@dataclass(frozen=True)
class EdgeLimits:
    anonymous_per_window: int = 300
    authenticated_per_window: int = 1200
    window_seconds: float = 60.0


@dataclass
class EdgeConfig:
    security_headers: dict[str, str] = field(default_factory=build_security_headers)
    limiter: SlidingWindowLimiter | None = None  # None: no request limit (dev/test default)
    limits: EdgeLimits = field(default_factory=EdgeLimits)
    trusted_proxies: str = ""


def _header(scope: Scope, name: bytes) -> str | None:
    for key, value in scope.get("headers") or ():
        if key.lower() == name:
            return value.decode("latin-1")
    return None


def rate_limit_key(scope: Scope, trusted_proxies: str) -> tuple[str, bool]:
    """(`key`, `authenticated`): the token's hash for a bearer call, else the client address."""
    auth = _header(scope, b"authorization") or ""
    if auth[:7].lower() == "bearer " and auth[7:].strip():
        digest = hashlib.sha256(auth[7:].strip().encode("utf-8")).hexdigest()[:32]
        return f"tok:{digest}", True
    client = scope.get("client")
    peer = client[0] if client else None
    return f"ip:{resolve_client_ip(peer, _header(scope, b'x-forwarded-for'), trusted_proxies)}", False


def is_exempt(scope: Scope) -> bool:
    path: str = scope.get("path", "")
    return (
        scope.get("method") == "OPTIONS"
        or path in EXEMPT_EXACT_PATHS
        or any(path.startswith(prefix) for prefix in EXEMPT_PATH_PREFIXES)
    )


class EdgeSecurityMiddleware:
    def __init__(self, app: ASGIApp, config: EdgeConfig) -> None:
        self.app, self.config = app, config
        self._headers = [(k.lower().encode("latin-1"), v.encode("latin-1")) for k, v in config.security_headers.items()]
        self._docs_headers = [h for h in self._headers if h[0] != b"content-security-policy"]

    def _with_headers(self, scope: Scope, send: Send, extra: dict[str, str] | None = None) -> Send:
        baseline = self._docs_headers if scope.get("path") in DOCS_PATHS else self._headers
        added = baseline + [(k.lower().encode("latin-1"), v.encode("latin-1")) for k, v in (extra or {}).items()]

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = list(message.get("headers") or [])
                present = {k.lower() for k, _ in headers}
                headers.extend(h for h in added if h[0] not in present)
                message["headers"] = headers
            await send(message)

        return send_with_headers

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        limiter = self.config.limiter
        if limiter is None or is_exempt(scope):
            await self.app(scope, receive, self._with_headers(scope, send))
            return
        key, authenticated = rate_limit_key(scope, self.config.trusted_proxies)
        limits = self.config.limits
        decision = await limiter.hit(
            key,
            limit=limits.authenticated_per_window if authenticated else limits.anonymous_per_window,
            window_seconds=limits.window_seconds,
        )
        if decision.allowed:
            await self.app(scope, receive, self._with_headers(scope, send, decision.headers()))
            return
        problem = build_problem_detail(
            code=PlatformErrorCode.RATE_LIMIT_EXCEEDED,
            detail=f"too many requests, retry after {decision.retry_after_seconds}s",
            instance=scope.get("path", ""),
        )
        body = json.dumps(problem.to_dict()).encode("utf-8")
        await self._with_headers(scope, send, decision.headers())(
            {
                "type": "http.response.start",
                "status": 429,
                "headers": [
                    (b"content-type", b"application/problem+json"),
                    (b"content-length", str(len(body)).encode("latin-1")),
                ],
            }
        )
        await send({"type": "http.response.body", "body": body})
