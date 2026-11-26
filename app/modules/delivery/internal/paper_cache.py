"""Read-through cache of a locked paper's structure (`assessment_versions` + `assessment_items` + the answer-free
question rows), so 5,000 students opening the same paper do not each run the same four queries.

* **What is cached.** Per assessment version: its items (question version, section, position, stimulus, item type),
  each question's stem, numeric parse policy and options, and its stimuli (`body_json`, `max_plays`). Content is passed
  through the exam paper's allowlist sanitizer *before* it is stored, so the cache never holds an answer, a rubric, a
  solution or a listening transcript (`transcript_json` is never read): it holds strictly less than what
  `ulp_exam_session_rw` may read, and every response is sanitized again on the way out.
* **What is never cached.** A version that is not `is_immutable` (a DRAFT that can still be reassembled): it is read
  from the database every time.
* **Who may read it.** The entry is keyed by the version id only; callers reach it through an attempt (or an
  assignment / publish) that RLS already let them see, so the cache never decides visibility.
* **Staleness.** Entries expire after `PAPER_CACHE_TTL_SECONDS` (15 min by default). A legal takedown of a question
  drops every cached paper holding it at once: G02 announces `rights.takedown.executed`, the delivery consumer
  (`internal/consumers.py`) calls `invalidate_question`, which follows the reverse index `question id -> cache keys`
  written next to each entry (no cross-tenant database read: a SYSTEM_PUBLIC question sits in many tenants' papers).
  The next sitting reloads the version under RLS and, the question being gone, gets PAPER_UNAVAILABLE.
* **Backends.** `PAPER_CACHE_BACKEND`: "memory" (per process), "redis" (shared, with the process memory as a fallback
  while Redis is unreachable; a Redis error never fails a request) or "off". Empty: memory in dev/test, redis
  elsewhere.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
import uuid
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass
from threading import Lock
from typing import Any, Protocol

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.delivery.internal.sanitizer import _sanitize_content_dict

log = logging.getLogger(__name__)

CACHE_SCHEMA = "v2"  # v2: each item carries its question id (takedown reverse index)
DEFAULT_TTL_SECONDS = 900
MEMORY_MAX_ENTRIES = 512
# Types whose grade needs a rubric (the AI or a teacher): everything else is graded deterministically by C07.
RUBRIC_ITEM_TYPES = frozenset({"ESSAY"})


@dataclass(frozen=True, slots=True)
class CachedItem:
    question_version_id: uuid.UUID
    section_code: str
    sequence_order: int
    stimulus_id: uuid.UUID | None
    item_type: str
    stem_json: dict[str, Any]
    numeric_parse_policy_json: dict[str, Any] | None
    options: tuple[dict[str, Any], ...]
    question_id: uuid.UUID | None = None


@dataclass(frozen=True, slots=True)
class VersionStructure:
    assessment_version_id: uuid.UUID
    items: tuple[CachedItem, ...]
    stimuli: dict[uuid.UUID, dict[str, Any]]
    complete: bool = True  # every item's question is still readable (a cached structure always is)

    @property
    def item_types(self) -> frozenset[str]:
        return frozenset(i.item_type for i in self.items)

    @property
    def question_ids(self) -> frozenset[uuid.UUID]:
        return frozenset(i.question_id for i in self.items if i.question_id is not None)

    @property
    def is_objective_only(self) -> bool:
        """Every item is graded deterministically (no ESSAY): the whole score is known right after the fast lane."""
        return not (self.item_types & RUBRIC_ITEM_TYPES)

    def to_json(self) -> str:
        return json.dumps(
            {
                "schema": CACHE_SCHEMA,
                "assessment_version_id": str(self.assessment_version_id),
                "items": [
                    {
                        "question_version_id": str(i.question_version_id),
                        "section_code": i.section_code,
                        "sequence_order": i.sequence_order,
                        "stimulus_id": str(i.stimulus_id) if i.stimulus_id else None,
                        "item_type": i.item_type,
                        "stem_json": i.stem_json,
                        "numeric_parse_policy_json": i.numeric_parse_policy_json,
                        "options": list(i.options),
                        "question_id": str(i.question_id) if i.question_id else None,
                    }
                    for i in self.items
                ],
                "stimuli": {str(k): v for k, v in self.stimuli.items()},
            },
            separators=(",", ":"),
            ensure_ascii=False,
        )

    @classmethod
    def from_json(cls, raw: str) -> VersionStructure:
        data = json.loads(raw)
        if data.get("schema") != CACHE_SCHEMA:
            raise ValueError("stale paper cache schema")
        return cls(
            assessment_version_id=uuid.UUID(data["assessment_version_id"]),
            items=tuple(
                CachedItem(
                    question_version_id=uuid.UUID(i["question_version_id"]),
                    section_code=i["section_code"],
                    sequence_order=int(i["sequence_order"]),
                    stimulus_id=uuid.UUID(i["stimulus_id"]) if i["stimulus_id"] else None,
                    item_type=i["item_type"],
                    stem_json=i["stem_json"],
                    numeric_parse_policy_json=i["numeric_parse_policy_json"],
                    options=tuple(i["options"]),
                    question_id=uuid.UUID(i["question_id"]) if i.get("question_id") else None,
                )
                for i in data["items"]
            ),
            stimuli={uuid.UUID(k): v for k, v in data["stimuli"].items()},
        )


class PaperCache(Protocol):
    async def get(self, key: str) -> str | None: ...

    async def set(self, key: str, value: str, ttl_seconds: int) -> None: ...

    async def delete(self, key: str) -> None: ...

    async def index_questions(self, key: str, question_ids: frozenset[uuid.UUID], ttl_seconds: int) -> None:
        """Remember that the entry `key` holds these questions (for `invalidate_question`)."""
        ...

    async def invalidate_question(self, question_id: uuid.UUID) -> int:
        """Drop every entry holding the question; returns how many keys were known for it."""
        ...


def _question_index_key(question_id: uuid.UUID) -> str:
    return f"ulp:paper:{CACHE_SCHEMA}:byq:{question_id}"


class MemoryPaperCache:
    """A small LRU with expiry, per process."""

    def __init__(self, *, max_entries: int = MEMORY_MAX_ENTRIES, clock: Callable[[], float] = time.monotonic) -> None:
        self._max, self._clock = max_entries, clock
        self._data: OrderedDict[str, tuple[float, str]] = OrderedDict()
        self._by_question: dict[uuid.UUID, set[str]] = {}
        self._lock = Lock()

    async def get(self, key: str) -> str | None:
        with self._lock:
            hit = self._data.get(key)
            if hit is None:
                return None
            if hit[0] <= self._clock():
                del self._data[key]
                return None
            self._data.move_to_end(key)
            return hit[1]

    async def set(self, key: str, value: str, ttl_seconds: int) -> None:
        with self._lock:
            self._data[key] = (self._clock() + ttl_seconds, value)
            self._data.move_to_end(key)
            while len(self._data) > self._max:
                self._data.popitem(last=False)

    async def delete(self, key: str) -> None:
        with self._lock:
            self._data.pop(key, None)

    async def index_questions(self, key: str, question_ids: frozenset[uuid.UUID], ttl_seconds: int) -> None:
        with self._lock:
            for qid in question_ids:
                keys = self._by_question.setdefault(qid, set())
                keys.intersection_update(self._data)  # forget keys already evicted
                keys.add(key)

    async def invalidate_question(self, question_id: uuid.UUID) -> int:
        with self._lock:
            keys = self._by_question.pop(question_id, set())
            for key in keys:
                self._data.pop(key, None)
            return len(keys)


class RedisPaperCache:
    """Shared by every API worker; while Redis is unreachable the process memory answers (and Redis is retried)."""

    def __init__(
        self,
        redis_url: str,
        *,
        fallback: MemoryPaperCache,
        retry_after_error_seconds: float = 5.0,
        client: Any = None,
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
        log.warning("paper cache: Redis unavailable (%s), using this worker's memory", type(exc).__name__)

    async def get(self, key: str) -> str | None:
        if self._available():
            try:
                value = await self._redis().get(key)
            except Exception as exc:  # noqa: BLE001
                self._failed(exc)
            else:
                return value
        return await self._fallback.get(key)

    async def set(self, key: str, value: str, ttl_seconds: int) -> None:
        await self._fallback.set(key, value, ttl_seconds)
        if self._available():
            try:
                await self._redis().set(key, value, ex=ttl_seconds)
            except Exception as exc:  # noqa: BLE001
                self._failed(exc)

    async def delete(self, key: str) -> None:
        await self._fallback.delete(key)
        if self._available():
            try:
                await self._redis().delete(key)
            except Exception as exc:  # noqa: BLE001
                self._failed(exc)

    async def index_questions(self, key: str, question_ids: frozenset[uuid.UUID], ttl_seconds: int) -> None:
        await self._fallback.index_questions(key, question_ids, ttl_seconds)
        if not question_ids or not self._available():
            return
        try:
            async with self._redis().pipeline(transaction=False) as pipe:
                for qid in question_ids:
                    index = _question_index_key(qid)
                    pipe.sadd(index, key)
                    pipe.expire(index, ttl_seconds * 2)  # outlives every entry it points to
                await pipe.execute()
        except Exception as exc:  # noqa: BLE001
            self._failed(exc)

    async def invalidate_question(self, question_id: uuid.UUID) -> int:
        """Raises when Redis cannot be reached: the takedown consumer must retry, not report success."""
        dropped = await self._fallback.invalidate_question(question_id)
        r = self._redis()
        index = _question_index_key(question_id)
        keys = list(await r.smembers(index))
        if keys:
            await r.delete(*keys)
        await r.delete(index)
        return max(dropped, len(keys))


class _NoCache:
    async def get(self, key: str) -> str | None:
        return None

    async def set(self, key: str, value: str, ttl_seconds: int) -> None:
        return None

    async def delete(self, key: str) -> None:
        return None

    async def index_questions(self, key: str, question_ids: frozenset[uuid.UUID], ttl_seconds: int) -> None:
        return None

    async def invalidate_question(self, question_id: uuid.UUID) -> int:
        return 0


_cache: PaperCache | None = None
_ttl: int = DEFAULT_TTL_SECONDS


def configure_paper_cache(cache: PaperCache | None, *, ttl_seconds: int = DEFAULT_TTL_SECONDS) -> None:
    """Install the process-wide cache (tests, app start-up); None goes back to the settings on the next use."""
    global _cache, _ttl
    _cache, _ttl = cache, ttl_seconds


def get_paper_cache() -> PaperCache:
    global _cache, _ttl
    if _cache is None:
        from app.config import get_settings

        settings = get_settings()
        is_dev = settings.app_env.lower() in ("dev", "development", "test", "testing")
        backend = settings.paper_cache_backend.strip().lower() or ("memory" if is_dev else "redis")
        _ttl = settings.paper_cache_ttl_seconds
        if backend == "off":
            _cache = _NoCache()
        elif backend == "memory":
            _cache = MemoryPaperCache()
        else:
            _cache = RedisPaperCache(settings.redis_url, fallback=MemoryPaperCache())
    return _cache


def cache_key(version_id: uuid.UUID) -> str:
    return f"ulp:paper:{CACHE_SCHEMA}:{version_id}"


async def _load_from_db(session: AsyncSession, version_id: uuid.UUID) -> tuple[VersionStructure, bool] | None:
    """(structure, cacheable) from the tables the exam room may read; None if the version is not visible."""
    is_immutable = await session.scalar(
        text("SELECT is_immutable FROM assessment_versions WHERE id = :v"), {"v": version_id}
    )
    if is_immutable is None:
        return None
    rows = (
        await session.execute(
            text(
                "SELECT i.question_version_id, i.section_code, i.sequence_order, v.stimulus_id, q.item_type, "
                "       v.stem_json, v.numeric_parse_policy_json, q.id AS question_id "
                "FROM assessment_items i "
                "JOIN question_versions v ON v.id = i.question_version_id "
                "JOIN questions q ON q.id = v.question_id "
                # a legally taken-down question leaves every paper (RLS already hides a SYSTEM_PUBLIC one; this
                # covers the tenant's own questions too): the paper becomes incomplete -> PAPER_UNAVAILABLE
                "WHERE i.assessment_version_id = :v "
                "  AND q.publication_status <> 'TAKEN_DOWN' AND q.rights_status <> 'TAKEDOWN' "
                "ORDER BY i.sequence_order"
            ),
            {"v": version_id},
        )
    ).all()
    stored = await session.scalar(
        text("SELECT count(*) FROM assessment_items WHERE assessment_version_id = :v"), {"v": version_id}
    )
    # a question RLS no longer shows (taken down) makes the paper incomplete: never cache that
    complete = bool(rows) and len(rows) == stored
    ids = [r.question_version_id for r in rows]
    options: dict[uuid.UUID, list[dict[str, Any]]] = {}
    if ids:
        for o in (
            await session.execute(
                text(
                    "SELECT question_version_id, option_key, content_json, sequence_order "
                    "FROM question_options WHERE question_version_id = ANY(:ids) "
                    "ORDER BY question_version_id, sequence_order"
                ),
                {"ids": ids},
            )
        ).all():
            options.setdefault(o.question_version_id, []).append(
                {
                    "option_key": o.option_key,
                    "content_json": _sanitize_content_dict(o.content_json),
                    "sequence_order": o.sequence_order,
                }
            )
    stimulus_ids = sorted({r.stimulus_id for r in rows if r.stimulus_id is not None}, key=str)
    stimuli: dict[uuid.UUID, dict[str, Any]] = {}
    if stimulus_ids:
        # never `transcript_json` (the answer of a listening task; the exam room's role cannot read it anyway)
        for s in (
            await session.execute(
                text("SELECT id, body_json, max_plays FROM question_stimuli WHERE id = ANY(:ids)"),
                {"ids": stimulus_ids},
            )
        ).all():
            body = {**(s.body_json or {}), **({"max_plays": s.max_plays} if s.max_plays is not None else {})}
            stimuli[s.id] = _sanitize_content_dict(body)
    structure = VersionStructure(
        assessment_version_id=version_id,
        items=tuple(
            CachedItem(
                question_version_id=r.question_version_id,
                section_code=r.section_code,
                sequence_order=r.sequence_order,
                stimulus_id=r.stimulus_id,
                item_type=r.item_type,
                stem_json=_sanitize_content_dict(r.stem_json),
                numeric_parse_policy_json=r.numeric_parse_policy_json,
                options=tuple(options.get(r.question_version_id, ())),
                question_id=r.question_id,
            )
            for r in rows
        ),
        stimuli=stimuli,
        complete=complete,
    )
    return structure, bool(is_immutable) and complete


async def get_version_structure(session: AsyncSession, version_id: uuid.UUID) -> VersionStructure | None:
    """The structure of a version: from the cache when it is there, else from the database (and cached if locked)."""
    cache = get_paper_cache()
    key = cache_key(version_id)
    raw = await cache.get(key)
    if raw is not None:
        try:
            return VersionStructure.from_json(raw)
        except (ValueError, KeyError, TypeError):
            await cache.delete(key)
    loaded = await _load_from_db(session, version_id)
    if loaded is None:
        return None
    structure, cacheable = loaded
    if cacheable:
        await _store(cache, structure)
    return structure


async def _store(cache: PaperCache, structure: VersionStructure) -> None:
    key = cache_key(structure.assessment_version_id)
    await cache.set(key, structure.to_json(), _ttl)
    await cache.index_questions(key, structure.question_ids, _ttl)


async def warm_version_structure(session: AsyncSession, version_id: uuid.UUID) -> bool:
    """Pre-load a locked version into the cache (a teacher assigns or publishes it). True when it is now cached.

    Best effort: any error is logged and swallowed, so warming never fails the action that triggered it.
    """
    try:
        loaded = await _load_from_db(session, version_id)
        if loaded is None or not loaded[1]:
            return False
        await _store(get_paper_cache(), loaded[0])
        return True
    except Exception:  # noqa: BLE001
        log.warning("paper cache: warming version %s failed", version_id, exc_info=True)
        return False


async def prewarm_paper(tenant_id: uuid.UUID, version_id: uuid.UUID) -> bool:
    """Warm the cache right after a teacher assigns or publishes a paper, in a short transaction of its own (after
    the action committed) as the exam room's role, so exactly what a sitting may read is cached. Never raises."""
    from app.platform.tenancy import DbRole, tenant_transaction

    try:
        async with tenant_transaction(tenant_id, role=DbRole.EXAM_SESSION_RW) as session:
            return await warm_version_structure(session, version_id)
    except Exception:  # noqa: BLE001
        log.warning("paper cache: pre-warm of version %s failed", version_id, exc_info=True)
        return False


async def invalidate_version_structure(version_id: uuid.UUID) -> None:
    await get_paper_cache().delete(cache_key(version_id))


async def invalidate_question(question_id: uuid.UUID) -> int:
    """Drop every cached paper that holds the question (a takedown). Returns how many entries were known."""
    return await get_paper_cache().invalidate_question(question_id)
