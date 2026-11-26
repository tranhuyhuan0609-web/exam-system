"""Server-Sent Events (`text/event-stream`) by polling a snapshot: the shape both live streams of the API share.

A stream never holds a database connection between two polls: `load()` opens its own short transaction (under the
caller's tenant RLS), and the stream only sends an event when the snapshot changed, with a comment line as a
keep-alive in between so proxies keep the connection open. It ends when the client goes away, when the snapshot says
it is final (`is_final`), when the thing it watches disappears (`load()` returns None: event `gone`), or after
`max_seconds` (event `reconnect`; an `EventSource` reconnects by itself, re-checking the caller's token and rights).
Stdlib only.
"""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from typing import Any

SSE_HEADERS = {
    "Cache-Control": "no-cache, no-store",
    "Connection": "keep-alive",
    "X-Accel-Buffering": "no",  # nginx: do not buffer the stream
}
RETRY_MILLISECONDS = 3000


def format_sse(event: str, data: Mapping[str, Any] | list[Any], *, event_id: int | None = None) -> bytes:
    """One SSE frame; the data is a single line of JSON (so no line of it can end the frame early)."""
    lines = []
    if event_id is not None:
        lines.append(f"id: {event_id}")
    lines.append(f"event: {event}")
    lines.append("data: " + json.dumps(data, separators=(",", ":"), ensure_ascii=False, default=str))
    return ("\n".join(lines) + "\n\n").encode("utf-8")


async def poll_event_stream(
    load: Callable[[], Awaitable[Mapping[str, Any] | None]],
    *,
    event: str,
    is_disconnected: Callable[[], Awaitable[bool]],
    interval_seconds: float = 2.0,
    keepalive_seconds: float = 15.0,
    max_seconds: float = 900.0,
    is_final: Callable[[Mapping[str, Any]], bool] | None = None,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> AsyncIterator[bytes]:
    started = last_sent = clock()
    last_fingerprint: str | None = None
    sequence = 0
    yield f"retry: {RETRY_MILLISECONDS}\n\n".encode()
    while True:
        if await is_disconnected():
            return
        snapshot = await load()
        if snapshot is None:
            yield format_sse("gone", {"reason": "NOT_FOUND"})
            return
        fingerprint = json.dumps(snapshot, sort_keys=True, default=str)
        if fingerprint != last_fingerprint:
            sequence += 1
            last_fingerprint, last_sent = fingerprint, clock()
            yield format_sse(event, snapshot, event_id=sequence)
        elif clock() - last_sent >= keepalive_seconds:
            last_sent = clock()
            yield b": keep-alive\n\n"
        if is_final is not None and is_final(snapshot):
            yield format_sse("end", {"reason": "FINAL"})
            return
        if clock() - started >= max_seconds:
            yield format_sse("reconnect", {"reason": "MAX_DURATION"})
            return
        await sleep(interval_seconds)
