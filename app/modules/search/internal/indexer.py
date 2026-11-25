"""The search projection of published lessons and questions (`search_documents`).

* `register_search_consumers`: the outbox consumer of `content.published` / `question.version.published`, run as
  ulp_worker_ingestion in the event's tenant (narrow column grants: it reads titles, stems and status columns, never
  an answer), indexes the item as it now stands;
* `reindex_tenant`: the same for every published item of a tenant, and removes the projection of anything no longer
  published (an archived or taken-down item emits no event). Run by the scheduled harvest and `reindex-search`.

A system tenant item is indexed SYSTEM_PUBLIC only while it is PUBLISHED, SYSTEM_PUBLIC and FREE, which is exactly
what `GET /api/v1/search/public` may show; any other published item is TENANT_PRIVATE (its own tenant's search).
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.contracts.events import EventEnvelopeContract
from app.modules.outbox.public import ConsumerRegistry, default_registry
from app.modules.search.internal.service import remove_search_document, upsert_search_document
from app.platform.models import SYSTEM_PUBLIC_TENANT_ID
from app.platform.tenancy import DbRole

log = logging.getLogger(__name__)

SEARCH_CONSUMER_NAME = "search.index_published"
CONTENT_EVENT = "content.published"
QUESTION_EVENT = "question.version.published"
MAX_BODY_CHARS = 20_000
_SKIP_KEYS = frozenset({"source", "legacy_id"})

_CONTENT_SQL = text(
    "SELECT ci.tenant_id, ci.visibility_scope, ci.publication_status, ci.rights_status, ci.access_tier, "
    "cv.title, cv.summary_md, cv.blocks_json FROM content_items ci "
    "JOIN content_versions cv ON cv.id = ci.current_version_id WHERE ci.id = :id"
)
_QUESTION_SQL = text(
    "SELECT q.tenant_id, q.visibility_scope, q.publication_status, q.rights_status, q.access_tier, q.stable_code, "
    "v.stem_json FROM questions q JOIN question_versions v ON v.id = q.current_version_id WHERE q.id = :id"
)


def _strings(value: Any) -> list[str]:
    """Reader-facing strings of a block payload (no provenance, no ids or asset references)."""
    out: list[str] = []
    stack = [value]
    while stack:
        current = stack.pop()
        if isinstance(current, str):
            if not current.startswith("asset://"):
                out.append(current)
        elif isinstance(current, Mapping):
            for key, item in current.items():
                name = str(key).lower()
                if name in _SKIP_KEYS or name.endswith("_id") or "asset" in name:
                    continue
                stack.append(item)
        elif isinstance(current, list):
            stack.extend(reversed(current))
    return out


def _visibility(tenant_id: uuid.UUID, scope: str, access_tier: str) -> str:
    public = tenant_id == SYSTEM_PUBLIC_TENANT_ID and scope == "SYSTEM_PUBLIC" and access_tier == "FREE"
    return "SYSTEM_PUBLIC" if public else "TENANT_PRIVATE"


def _published(status: str, rights: str) -> bool:
    return status == "PUBLISHED" and rights not in ("TAKEDOWN", "RESTRICTED", "PENDING_REVIEW")


async def index_entity(session: AsyncSession, *, doc_type: str, entity_id: uuid.UUID) -> str:
    """Bring the projection of one item in line with the item: INDEXED_PUBLIC | INDEXED_PRIVATE | REMOVED | MISSING."""
    if doc_type == "CONTENT":
        row = (await session.execute(_CONTENT_SQL, {"id": entity_id})).first()
    elif doc_type == "QUESTION":
        row = (await session.execute(_QUESTION_SQL, {"id": entity_id})).first()
    else:
        raise ValueError(f"unsupported doc_type {doc_type!r}")
    if row is None:
        return "MISSING"
    tenant_id, scope, status, rights, tier = row[0], row[1], row[2], row[3], row[4]
    if not _published(status, rights):
        await remove_search_document(session, tenant_id=tenant_id, entity_id=entity_id, doc_type=doc_type)
        return "REMOVED"
    if doc_type == "CONTENT":
        title, summary, blocks = row[5], row[6], row[7]
        body = "\n".join(filter(None, [summary or "", *_strings(blocks or [])]))
    else:
        stem = (row[6] or {}).get("text") if isinstance(row[6], Mapping) else ""
        body = str(stem or "")
        title = " ".join(body.split())[:160] or row[5]
    visibility = _visibility(tenant_id, scope, tier)
    await upsert_search_document(
        session, tenant_id=tenant_id, doc_type=doc_type, entity_id=entity_id, title=str(title or "").strip() or "—",
        body_plain=body[:MAX_BODY_CHARS], visibility_scope=visibility,
    )  # fmt: skip
    return "INDEXED_PUBLIC" if visibility == "SYSTEM_PUBLIC" else "INDEXED_PRIVATE"


async def handle_published_event(session: AsyncSession, envelope: EventEnvelopeContract) -> None:
    """The outbox consumer: index the content item / question the event names (idempotent: an upsert)."""
    doc_type = "CONTENT" if envelope.event_type == CONTENT_EVENT else "QUESTION"
    outcome = await index_entity(session, doc_type=doc_type, entity_id=envelope.aggregate_id)
    log.info("search index %s %s: %s", doc_type, envelope.aggregate_id, outcome)


def register_search_consumers(registry: ConsumerRegistry | None = None) -> None:
    """Subscribe the search indexer to the publication events. Safe to call more than once."""
    target = registry if registry is not None else default_registry
    for event_type in (CONTENT_EVENT, QUESTION_EVENT):
        if any(s.consumer_name == SEARCH_CONSUMER_NAME for s in target.subscribers(event_type)):
            continue
        target.subscribe(event_type, SEARCH_CONSUMER_NAME, handle_published_event, role=DbRole.WORKER_INGESTION)


@dataclass(slots=True)
class ReindexReport:
    indexed_public: int = 0
    indexed_private: int = 0
    removed: int = 0

    def as_dict(self) -> dict[str, int]:
        return {"indexed_public": self.indexed_public, "indexed_private": self.indexed_private, "removed": self.removed}


async def reindex_tenant(session: AsyncSession, *, tenant_id: uuid.UUID, dry_run: bool = False) -> ReindexReport:
    """Index every published lesson and question of the tenant and drop the projection of what is not published
    any more. Run in the tenant's transaction as ulp_app_rw."""
    report = ReindexReport()
    published = {
        "CONTENT": [r[0] for r in (await session.execute(text(
            "SELECT id FROM content_items WHERE tenant_id = :t AND publication_status = 'PUBLISHED' "
            "AND current_version_id IS NOT NULL"), {"t": tenant_id})).all()],
        "QUESTION": [r[0] for r in (await session.execute(text(
            "SELECT id FROM questions WHERE tenant_id = :t AND publication_status = 'PUBLISHED' "
            "AND current_version_id IS NOT NULL"), {"t": tenant_id})).all()],
    }  # fmt: skip
    indexed = {
        (r[0], r[1])
        for r in (
            await session.execute(
                text("SELECT doc_type, entity_id FROM search_documents WHERE tenant_id = :t AND doc_type IN "
                     "('CONTENT', 'QUESTION')"), {"t": tenant_id},
            )  # fmt: skip
        ).all()
    }
    public = set()
    if dry_run:  # what the indexer would mark SYSTEM_PUBLIC, without writing
        public = {r[0] for r in (await session.execute(text(
            "SELECT id FROM content_items WHERE tenant_id = :t AND tenant_id = :s AND publication_status = 'PUBLISHED' "
            "AND visibility_scope = 'SYSTEM_PUBLIC' AND access_tier = 'FREE' UNION ALL "
            "SELECT id FROM questions WHERE tenant_id = :t AND tenant_id = :s AND publication_status = 'PUBLISHED' "
            "AND visibility_scope = 'SYSTEM_PUBLIC' AND access_tier = 'FREE'"),
            {"t": tenant_id, "s": SYSTEM_PUBLIC_TENANT_ID})).all()}  # fmt: skip
    for doc_type, ids in published.items():
        for entity_id in ids:
            if dry_run:
                if entity_id in public:
                    report.indexed_public += 1
                else:
                    report.indexed_private += 1
                continue
            outcome = await index_entity(session, doc_type=doc_type, entity_id=entity_id)
            if outcome == "INDEXED_PUBLIC":
                report.indexed_public += 1
            elif outcome == "INDEXED_PRIVATE":
                report.indexed_private += 1
            elif outcome == "REMOVED":
                report.removed += 1
    live = {(d, i) for d, ids in published.items() for i in ids}
    for doc_type, entity_id in indexed - live:
        if not dry_run:
            await remove_search_document(session, tenant_id=tenant_id, entity_id=entity_id, doc_type=doc_type)
        report.removed += 1
    return report


async def content_slugs(session: AsyncSession, ids: list[uuid.UUID]) -> dict[uuid.UUID, str]:
    """Slug of each public content item (what the visitor's search links to)."""
    if not ids:
        return {}
    rows = await session.execute(
        text("SELECT id, slug FROM content_items WHERE id = ANY(CAST(:ids AS uuid[])) AND tenant_id = :s "
             "AND publication_status = 'PUBLISHED' AND visibility_scope = 'SYSTEM_PUBLIC' AND access_tier = 'FREE'"),
        {"ids": [str(i) for i in ids], "s": SYSTEM_PUBLIC_TENANT_ID},
    )  # fmt: skip
    return {r[0]: r[1] for r in rows.all()}
