"""Promotion of a school's published lessons to the system tenant (SEO Phase 0).

The copy keeps the source's slug, topic nodes, title, summary and blocks. Its first block carries the provenance
`payload_json.source.promoted_from = {tenant_id, content_item_id, version_id}` (the `source` key is provenance, never
shown to a reader nor counted as text by the content gate): it is what makes a run idempotent. The copy of the same
source version is left alone, a newer source version becomes the copy's next version, and a system item with the same
slug but no marker (made by the system tenant itself) is never touched.

Only the staging is here (an item and/or a DRAFT version). The caller runs the content gate on it, which approves (A09),
marks it VERIFIED and SYSTEM_PUBLIC (system tenant), materialises the blocks and publishes with the outbox event.
"""

from __future__ import annotations

import copy
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.content.internal.models import ContentItem, ContentVersion
from app.modules.content.internal.service import (
    ContentConflictError,
    blocks_from_json,
    create_content_item,
    create_next_version,
    set_draft_version_blocks,
)
from app.platform.models import SYSTEM_PUBLIC_TENANT_ID

PROMOTABLE_RIGHTS = ("OWNED", "ALLOWED_DERIVATIVE")

STAGED_NEW = "CREATE"
STAGED_NEXT_VERSION = "UPDATE"
UNCHANGED = "UNCHANGED"
REPUBLISH = "REPUBLISH"
SKIPPED = "SKIPPED"


def _sources(blocks: Sequence[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    out = []
    for block in blocks:
        payload = block.get("payload_json") if isinstance(block, Mapping) else None
        source = payload.get("source") if isinstance(payload, Mapping) else None
        out.append(source if isinstance(source, Mapping) else {})
    return out


def is_ai_rewritten(blocks: Sequence[Mapping[str, Any]]) -> bool:
    """Every block was written by the synthesis (`source.synthesized_by_ai`), none is a verbatim extract."""
    sources = _sources(blocks)
    return bool(sources) and all(s.get("synthesized_by_ai") is True for s in sources)


def folder_path_of(blocks: Sequence[Mapping[str, Any]]) -> str:
    return next((str(s["folder_path"]) for s in _sources(blocks) if s.get("folder_path")), "")


def promotion_marker(blocks: Sequence[Mapping[str, Any]]) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID] | None:
    ordered = sorted((b for b in blocks if isinstance(b, Mapping)), key=lambda b: b.get("block_order", 0))
    if not ordered:
        return None
    found = (_sources(ordered[:1])[0]).get("promoted_from")
    if not isinstance(found, Mapping):
        return None
    try:
        return (
            uuid.UUID(str(found["tenant_id"])),
            uuid.UUID(str(found["content_item_id"])),
            uuid.UUID(str(found["version_id"])),
        )
    except (KeyError, ValueError):
        return None


def with_marker(
    blocks: Sequence[Mapping[str, Any]], *, tenant_id: uuid.UUID, item_id: uuid.UUID, version_id: uuid.UUID
) -> list[dict[str, Any]]:
    out = [copy.deepcopy(dict(b)) for b in sorted(blocks, key=lambda b: b.get("block_order", 0))]
    if out:
        payload = dict(out[0].get("payload_json") or {})
        source = dict(payload.get("source") or {})
        source["promoted_from"] = {
            "tenant_id": str(tenant_id), "content_item_id": str(item_id), "version_id": str(version_id)
        }  # fmt: skip
        payload["source"] = source
        out[0]["payload_json"] = payload
    return out


@dataclass(frozen=True, slots=True)
class ContentPromotionSource:
    tenant_id: uuid.UUID
    item_id: uuid.UUID
    version_id: uuid.UUID
    content_type: str
    slug: str
    curriculum_node_id: uuid.UUID | None
    primary_taxonomy_node_id: uuid.UUID | None
    rights_status: str
    title: str
    summary_md: str | None
    blocks: tuple[dict[str, Any], ...]

    @property
    def ai_rewritten(self) -> bool:
        return is_ai_rewritten(self.blocks)

    @property
    def folder_path(self) -> str:
        return folder_path_of(self.blocks)


def _eligible() -> list[Any]:
    return [
        ContentItem.publication_status == "PUBLISHED",
        ContentItem.verification_status == "VERIFIED",
        ContentItem.rights_status.in_(PROMOTABLE_RIGHTS),
        ContentItem.access_tier == "FREE",
        ContentItem.current_version_id.is_not(None),
    ]


async def list_content_promotion_sources(
    session: AsyncSession, *, tenant_id: uuid.UUID, limit: int | None = None
) -> list[ContentPromotionSource]:
    """The tenant's promotable lessons (PUBLISHED, VERIFIED, OWNED / ALLOWED_DERIVATIVE, FREE) with their current
    version, oldest first. Run in the source tenant's transaction."""
    stmt = (
        select(ContentItem, ContentVersion)
        .join(ContentVersion, ContentVersion.id == ContentItem.current_version_id)
        .where(ContentItem.tenant_id == tenant_id, *_eligible())
        .order_by(ContentItem.created_at, ContentItem.id)
        .execution_options(populate_existing=True)
    )
    if limit is not None:
        stmt = stmt.limit(limit)
    return [
        ContentPromotionSource(
            tenant_id=i.tenant_id,
            item_id=i.id,
            version_id=v.id,
            content_type=i.content_type,
            slug=i.slug,
            curriculum_node_id=i.curriculum_node_id,
            primary_taxonomy_node_id=i.primary_taxonomy_node_id,
            rights_status=i.rights_status,
            title=v.title,
            summary_md=v.summary_md,
            blocks=tuple(dict(b) for b in (v.blocks_json or ())),
        )  # fmt: skip
        for i, v in (await session.execute(stmt)).all()
    ]


async def ineligible_source_slugs(session: AsyncSession, *, tenant_id: uuid.UUID, slugs: Sequence[str]) -> set[str]:
    """Of `slugs`, those whose source item is no longer promotable, or gone. Run in the source tenant."""
    wanted = list(dict.fromkeys(slugs))
    if not wanted:
        return set()
    still = set(
        await session.scalars(
            select(ContentItem.slug).where(
                ContentItem.tenant_id == tenant_id, ContentItem.slug.in_(wanted), *_eligible()
            )
        )
    )
    return set(wanted) - still


@dataclass(frozen=True, slots=True)
class PromotedContentCopy:
    item_id: uuid.UUID
    slug: str
    publication_status: str
    source_version_id: uuid.UUID


async def _newest_version(session: AsyncSession, item_id: uuid.UUID) -> ContentVersion | None:
    return await session.scalar(
        select(ContentVersion)
        .where(ContentVersion.content_item_id == item_id)
        .order_by(ContentVersion.version_no.desc())
        .limit(1)
        .execution_options(populate_existing=True)
    )


async def list_promoted_content_copies(
    session: AsyncSession, *, source_tenant_id: uuid.UUID
) -> dict[str, PromotedContentCopy]:
    """The system tenant's copies made from `source_tenant_id`, by slug (marker of their newest version)."""
    rows = (
        await session.execute(
            text(
                "SELECT DISTINCT ON (ci.id) ci.id, ci.slug, ci.publication_status, cv.blocks_json "
                "FROM content_items ci JOIN content_versions cv ON cv.content_item_id = ci.id "
                "WHERE ci.tenant_id = :sys ORDER BY ci.id, cv.version_no DESC"
            ),
            {"sys": SYSTEM_PUBLIC_TENANT_ID},
        )
    ).all()
    out = {}
    for item_id, slug, status, blocks in rows:
        marker = promotion_marker(blocks or [])
        if marker is not None and marker[0] == source_tenant_id:
            out[slug] = PromotedContentCopy(item_id, slug, status, marker[2])
    return out


async def _visible(session: AsyncSession, table: str, node_id: uuid.UUID | None) -> bool:
    if node_id is None:
        return True
    # table is one of two literals chosen here, never input
    found = await session.scalar(
        text(f"SELECT 1 FROM {table} WHERE id = :id AND tenant_id = :t"), {"id": node_id, "t": SYSTEM_PUBLIC_TENANT_ID}
    )
    return found is not None


@dataclass(frozen=True, slots=True)
class StagedContent:
    action: str  # CREATE | UPDATE | UNCHANGED | REPUBLISH | SKIPPED
    item_id: uuid.UUID | None = None
    draft_version_id: uuid.UUID | None = None
    reason: str | None = None
    details: tuple[str, ...] = field(default_factory=tuple)


async def stage_promoted_content(
    session: AsyncSession,
    source: ContentPromotionSource,
    *,
    created_by: uuid.UUID,
    blocks: Sequence[Mapping[str, Any]],
    dry_run: bool = False,
) -> StagedContent:
    """Create or bring up to date the system copy of `source` as a DRAFT version (nothing is published here).

    `blocks` are the source blocks with their asset ids already mapped to the system copies. Run in the system
    tenant's transaction (as ulp_app_rw)."""
    if not await _visible(session, "taxonomy_nodes", source.primary_taxonomy_node_id):
        return StagedContent(SKIPPED, reason="PRIVATE_TAXONOMY_NODE")
    if not await _visible(session, "curriculum_nodes", source.curriculum_node_id):
        return StagedContent(SKIPPED, reason="PRIVATE_CURRICULUM_NODE")
    marked = blocks_from_json(
        with_marker(blocks, tenant_id=source.tenant_id, item_id=source.item_id, version_id=source.version_id)
    )
    existing = await session.scalar(
        select(ContentItem)
        .where(ContentItem.tenant_id == SYSTEM_PUBLIC_TENANT_ID, ContentItem.slug == source.slug)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if existing is None:
        if dry_run:
            return StagedContent(STAGED_NEW)
        item, version = await create_content_item(
            session, tenant_id=SYSTEM_PUBLIC_TENANT_ID, created_by=created_by, content_type=source.content_type,
            slug=source.slug, title=source.title, summary_md=source.summary_md, blocks=marked,
            curriculum_node_id=source.curriculum_node_id, primary_taxonomy_node_id=source.primary_taxonomy_node_id,
            visibility_scope="SYSTEM_PUBLIC", access_tier="FREE", rights_status=source.rights_status,
        )  # fmt: skip
        return StagedContent(STAGED_NEW, item.id, version.id)

    newest = await _newest_version(session, existing.id)
    marker = promotion_marker(newest.blocks_json or []) if newest is not None else None
    if newest is None or marker is None or marker[0] != source.tenant_id:
        return StagedContent(SKIPPED, existing.id, reason="SLUG_TAKEN_UNMANAGED")
    if existing.publication_status == "TAKEN_DOWN" or existing.rights_status == "TAKEDOWN":
        return StagedContent(SKIPPED, existing.id, reason="COPY_TAKEN_DOWN")
    if marker[2] == source.version_id and newest.status == "PUBLISHED":
        if existing.publication_status == "PUBLISHED":
            return StagedContent(UNCHANGED, existing.id)
        if not dry_run:
            await session.execute(
                update(ContentItem)
                .where(ContentItem.id == existing.id)
                .values(publication_status="PUBLISHED", current_version_id=newest.id)
            )
        return StagedContent(REPUBLISH, existing.id, newest.id)
    if dry_run:
        return StagedContent(STAGED_NEXT_VERSION, existing.id)
    if existing.rights_status != source.rights_status:
        await session.execute(
            update(ContentItem).where(ContentItem.id == existing.id).values(rights_status=source.rights_status)
        )
    try:
        if newest.status == "DRAFT":  # an earlier run staged it and the gate held it back: replace its content
            draft = await set_draft_version_blocks(
                session, newest.id, marked, title=source.title, summary_md=source.summary_md
            )
        else:
            draft = await create_next_version(
                session, existing.id, created_by=created_by, title=source.title, summary_md=source.summary_md,
                blocks=marked,
            )  # fmt: skip
    except ContentConflictError as exc:
        return StagedContent(SKIPPED, existing.id, reason=exc.code)
    return StagedContent(STAGED_NEXT_VERSION, existing.id, draft.id)


async def archive_promoted_content(session: AsyncSession, item_id: uuid.UUID) -> bool:
    """Withdraw a system copy whose source is no longer promotable (ARCHIVED: out of every public read)."""
    moved = await session.scalar(
        update(ContentItem)
        .where(
            ContentItem.id == item_id,
            ContentItem.tenant_id == SYSTEM_PUBLIC_TENANT_ID,
            ContentItem.publication_status == "PUBLISHED",
        )
        .values(publication_status="ARCHIVED")
        .returning(ContentItem.id)
    )
    return moved is not None
