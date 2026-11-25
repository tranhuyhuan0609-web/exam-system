"""The content bank (/studio/content): the tenant's study material and the SYSTEM_PUBLIC one, as editors browse it.

The same reads as the question bank: newest first (cursor on created_at, id), filtered by type, statuses, a topic
and everything under it (ltree), and a search in the title, the slug and the summary. Row-level security already
limits the rows to the tenant's own and the visible system ones; the WHERE says it again.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import and_, func, literal_column, or_, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.content.internal.models import (
    ACCESS_TIERS,
    CLEARED_RIGHTS,
    CONTENT_TYPES,
    PUBLICATION_STATUSES,
    RIGHTS_STATUSES,
    VERIFICATION_STATUSES,
    VISIBILITY_SCOPES,
    ContentItem,
    ContentVersion,
)
from app.modules.content.internal.service import (
    ContentConflictError,
    ContentItemRecord,
    ContentNotFoundError,
    ContentVersionRecord,
    _item,
    _version,
)
from app.platform.models import SYSTEM_PUBLIC_TENANT_ID
from app.platform.pagination import CursorError, decode_cursor, encode_cursor

LIST_CONTENT_ROUTE = "/api/v1/content"
MAX_BANK_LIMIT = 200
PREVIEW_BLOCKS = 4
PREVIEW_CHARS = 600
_Q_MAX_LENGTH = 200
_MATH_SPAN_RE = re.compile(r"\$\$[\s\S]+?\$\$|\\\[[\s\S]+?\\\]|\\\([\s\S]+?\\\)|\$(?:\\.|[^$\\])+\$")


def _truncate_preserving_math(raw: str, limit: int) -> str:
    """Shorten preview prose at `limit` without cutting inside an opening/closing math delimiter."""
    if len(raw) <= limit:
        return raw
    cut = limit
    for m in _MATH_SPAN_RE.finditer(raw):
        if m.start() < limit < m.end():
            cut = m.start()
            break
    # If cutting right at a space/delimiter left an unpaired `$` / `$$` / `\[` / `\(` token, back up before it.
    head = raw[:cut]
    stripped = _MATH_SPAN_RE.sub("", head)
    for token in ("$$", "\\[", "\\(", "$"):
        idx = stripped.rfind(token)
        if idx != -1:
            # Find the last unmatched opening token position in `head`.
            pos = head.rfind(token)
            if pos > 0:
                cut = pos
                head = raw[:cut]
                break
    return (head.rstrip() or raw[:limit].rstrip()) + "…"


@dataclass(frozen=True, slots=True)
class ContentBankEntry:
    item: ContentItemRecord
    version: ContentVersionRecord  # the newest version (a DRAFT being edited, else the published one)
    taxonomy_code_path: str | None

    @property
    def block_count(self) -> int:
        return len(self.version.blocks)

    def blocks_preview(self) -> list[dict[str, Any]]:
        out = []
        for block in self.version.blocks[:PREVIEW_BLOCKS]:
            payload = dict(block.get("payload_json") or {})
            preview = {k: payload[k] for k in ("heading", "text", "solution_md") if isinstance(payload.get(k), str)}
            if not (preview.get("text") or "").strip():
                for alt_key in ("latex", "markdown", "md"):
                    val = payload.get(alt_key)
                    if isinstance(val, str) and val.strip():
                        preview["text"] = val
                        break
            for key in ("text", "solution_md"):
                if key in preview and len(preview[key]) > PREVIEW_CHARS:
                    preview[key] = _truncate_preserving_math(preview[key], PREVIEW_CHARS)
            out.append({"block_order": block.get("block_order"), "block_type": block.get("block_type"), **preview})
        return out


@dataclass(frozen=True, slots=True)
class ContentBankPage:
    items: tuple[ContentBankEntry, ...]
    next_cursor: str | None
    has_more: bool
    limit: int


@dataclass(frozen=True, slots=True)
class ContentBankDetail:
    entry: ContentBankEntry
    shown: ContentVersionRecord
    versions: tuple[ContentVersionRecord, ...]


@dataclass(frozen=True, slots=True)
class ContentTopicCount:
    taxonomy_node_id: uuid.UUID | None
    code_path: str | None
    content_type: str
    publication_status: str
    available: int


def _like(raw: str) -> str:
    escaped = raw.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def _check(value: str | None, allowed: Sequence[str], label: str) -> None:
    if value is not None and value not in allowed:
        raise ValueError(f"unsupported {label}: {value!r}")


async def _subtree_ids(
    session: AsyncSession, *, node_id: uuid.UUID | None, code_prefix: str | None
) -> list[uuid.UUID] | None:
    """The topic and everything under it (ltree), by id or by code path; None when no topic filter is asked."""
    if node_id is not None:
        rows = await session.execute(
            text(
                "SELECT t.id FROM taxonomy_nodes t "
                "WHERE t.code_path <@ (SELECT code_path FROM taxonomy_nodes WHERE id = :n)"
            ),
            {"n": node_id},
        )
        return [r.id for r in rows]
    if code_prefix:
        rows = await session.execute(
            text("SELECT t.id FROM taxonomy_nodes t WHERE t.code_path <@ CAST(:p AS ltree)"), {"p": code_prefix}
        )
        return [r.id for r in rows]
    return None


def _newest_version_id() -> Any:
    return (
        select(ContentVersion.id)
        .where(ContentVersion.content_item_id == ContentItem.id)
        .order_by(ContentVersion.version_no.desc())
        .limit(1)
        .correlate(ContentItem)
        .scalar_subquery()
    )


def _code_path() -> Any:
    return (
        select(literal_column("CAST(t.code_path AS text)"))
        .select_from(text("taxonomy_nodes t"))
        .where(text("t.id = content_items.primary_taxonomy_node_id"))
        .correlate(ContentItem)
        .scalar_subquery()
    )


async def list_content_bank(
    session: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    cursor_secret: str,
    limit: int = 50,
    cursor: str | None = None,
    content_type: str | None = None,
    publication_status: str | None = None,
    verification_status: str | None = None,
    primary_taxonomy_node_id: uuid.UUID | None = None,
    taxonomy_code_prefix: str | None = None,
    q: str | None = None,
) -> ContentBankPage:
    """The bank of the tenant plus the system material, newest first (see the module docstring). ARCHIVED items are
    left out unless asked for."""
    safe_limit = max(1, min(int(limit), MAX_BANK_LIMIT))
    _check(content_type, CONTENT_TYPES, "content_type")
    _check(publication_status, PUBLICATION_STATUSES, "publication_status")
    _check(verification_status, VERIFICATION_STATUSES, "verification_status")
    query = (q or "").strip()
    if len(query) > _Q_MAX_LENGTH:
        raise ValueError(f"q is longer than {_Q_MAX_LENGTH} characters")

    stmt = (
        select(ContentItem, ContentVersion, _code_path().label("code_path"))
        .join(
            ContentVersion,
            and_(ContentVersion.id == _newest_version_id(), ContentVersion.tenant_id == ContentItem.tenant_id),
        )
        .where(ContentItem.tenant_id.in_((tenant_id, SYSTEM_PUBLIC_TENANT_ID)))
    )
    if content_type is not None:
        stmt = stmt.where(ContentItem.content_type == content_type)
    if publication_status is not None:
        stmt = stmt.where(ContentItem.publication_status == publication_status)
    else:
        stmt = stmt.where(ContentItem.publication_status != "ARCHIVED")
    if verification_status is not None:
        stmt = stmt.where(ContentItem.verification_status == verification_status)
    subtree = await _subtree_ids(session, node_id=primary_taxonomy_node_id, code_prefix=taxonomy_code_prefix)
    if subtree is not None:
        stmt = stmt.where(ContentItem.primary_taxonomy_node_id.in_(subtree or [uuid.UUID(int=0)]))
    if query:
        pattern = _like(query)
        stmt = stmt.where(
            or_(
                ContentVersion.title.ilike(pattern, escape="\\"),
                ContentItem.slug.ilike(pattern, escape="\\"),
                ContentVersion.summary_md.ilike(pattern, escape="\\"),
            )
        )
    if cursor is not None:
        decoded = decode_cursor(
            cursor,
            secret=cursor_secret,
            allowed_sort_fields=frozenset({"created_at"}),
            expected_sort_field="created_at",
            expected_direction="desc",
            tenant_id=str(tenant_id),
            route=LIST_CONTENT_ROUTE,
        )
        try:
            after_at = datetime.fromisoformat(str(decoded.sort_value))
            after_id = uuid.UUID(decoded.tie_id)
        except ValueError as exc:
            raise CursorError("malformed cursor payload") from exc
        stmt = stmt.where(
            or_(
                ContentItem.created_at < after_at,
                and_(ContentItem.created_at == after_at, ContentItem.id < after_id),
            )
        )
    rows = (
        await session.execute(
            stmt.order_by(ContentItem.created_at.desc(), ContentItem.id.desc())
            .limit(safe_limit + 1)
            .execution_options(populate_existing=True)
        )
    ).all()
    has_more = len(rows) > safe_limit
    entries = tuple(ContentBankEntry(_item(i), _version(v), path) for i, v, path in rows[:safe_limit])
    next_cursor = None
    if has_more and entries:
        last = entries[-1].item
        next_cursor = encode_cursor(
            sort_field="created_at",
            sort_value=last.created_at.isoformat(),
            tie_id=str(last.id),
            direction="desc",
            secret=cursor_secret,
            tenant_id=str(tenant_id),
            route=LIST_CONTENT_ROUTE,
        )
    return ContentBankPage(entries, next_cursor, has_more, safe_limit)


async def content_bank_counts(session: AsyncSession, *, tenant_id: uuid.UUID) -> tuple[ContentTopicCount, ...]:
    """How many items each topic holds (by type and publication status), for the 4-level statistics table: the
    caller adds them up the tree (Môn > Chương > Bài > Dạng). ARCHIVED items are not counted."""
    rows = await session.execute(
        select(
            ContentItem.primary_taxonomy_node_id,
            _code_path().label("code_path"),
            ContentItem.content_type,
            ContentItem.publication_status,
            func.count(),
        )
        .where(ContentItem.tenant_id.in_((tenant_id, SYSTEM_PUBLIC_TENANT_ID)))
        .where(ContentItem.publication_status != "ARCHIVED")
        .group_by(
            ContentItem.primary_taxonomy_node_id, text("code_path"), ContentItem.content_type,
            ContentItem.publication_status,
        )  # fmt: skip
    )
    return tuple(ContentTopicCount(r[0], r[1], r[2], r[3], int(r[4])) for r in rows)


async def get_content_bank_detail(
    session: AsyncSession, item_id: uuid.UUID, *, tenant_id: uuid.UUID, version_id: uuid.UUID | None = None
) -> ContentBankDetail:
    """An item, the version asked for (else its newest) and every version of it."""
    row = (
        await session.execute(
            select(ContentItem, _code_path().label("code_path"))
            .where(ContentItem.id == item_id, ContentItem.tenant_id.in_((tenant_id, SYSTEM_PUBLIC_TENANT_ID)))
            .execution_options(populate_existing=True)
        )
    ).first()
    if row is None:
        raise ContentNotFoundError("content item not found")
    versions = tuple(
        _version(v)
        for v in await session.scalars(
            select(ContentVersion)
            .where(ContentVersion.content_item_id == item_id)
            .order_by(ContentVersion.version_no)
            .execution_options(populate_existing=True)
        )
    )
    if not versions:
        raise ContentNotFoundError("content item has no version")
    if version_id is None:
        shown = versions[-1]
    else:
        found = next((v for v in versions if v.id == version_id), None)
        if found is None:
            raise ContentNotFoundError("content version not found")
        shown = found
    return ContentBankDetail(ContentBankEntry(_item(row[0]), versions[-1], row[1]), shown, versions)


async def mark_content_verified(
    session: AsyncSession,
    item_id: uuid.UUID,
    *,
    tenant_id: uuid.UUID,
    rights_status: str,
    visibility_scope: str | None = None,
    access_tier: str | None = None,
) -> ContentItemRecord:
    """The reviewer's approval: VERIFIED with cleared rights (the publish gate), and SYSTEM_PUBLIC when the item is
    the system tenant's. Only the tenant's own items: a system item seen from a school is read only.

    `visibility_scope` / `access_tier`, when given, are set as well (the automatic content gate publishes FREE)."""
    if rights_status not in CLEARED_RIGHTS:
        raise ValueError(f"rights_status must be one of {', '.join(CLEARED_RIGHTS)}")
    _check(visibility_scope, VISIBILITY_SCOPES, "visibility_scope")
    _check(access_tier, ACCESS_TIERS, "access_tier")
    item = await session.scalar(
        select(ContentItem)
        .where(ContentItem.id == item_id, ContentItem.tenant_id == tenant_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if item is None:
        raise ContentNotFoundError("content item not found")
    if item.publication_status == "TAKEN_DOWN" or item.rights_status == "TAKEDOWN":
        raise ContentConflictError("CONTENT_TAKEN_DOWN", "the item was taken down")
    values: dict[str, Any] = {"verification_status": "VERIFIED", "rights_status": rights_status}
    if tenant_id == SYSTEM_PUBLIC_TENANT_ID:
        values["visibility_scope"] = "SYSTEM_PUBLIC"
    if visibility_scope is not None:
        values["visibility_scope"] = visibility_scope
    if access_tier is not None:
        values["access_tier"] = access_tier
    await session.execute(update(ContentItem).where(ContentItem.id == item_id).values(**values))
    fresh = await session.scalar(
        select(ContentItem).where(ContentItem.id == item_id).execution_options(populate_existing=True)
    )
    assert fresh is not None
    return _item(fresh)


async def list_content_gate_candidates(
    session: AsyncSession, *, tenant_id: uuid.UUID, rights_statuses: Sequence[str], limit: int
) -> list[uuid.UUID]:
    """The tenant's own DRAFT items with one of `rights_statuses`, oldest first: the automatic content gate's
    queue. Taken-down rows never qualify (their rights are TAKEDOWN, or their publication is TAKEN_DOWN)."""
    bad = [r for r in rights_statuses if r not in CLEARED_RIGHTS]
    if bad or not rights_statuses:
        raise ValueError(f"rights_statuses must be a non-empty subset of {', '.join(CLEARED_RIGHTS)}")
    rows = await session.scalars(
        select(ContentItem.id)
        .where(
            ContentItem.tenant_id == tenant_id,
            ContentItem.publication_status == "DRAFT",
            ContentItem.rights_status.in_(tuple(rights_statuses)),
        )
        .order_by(ContentItem.created_at, ContentItem.id)
        .limit(max(1, limit))
    )
    return list(rows)


async def republish_current_version(session: AsyncSession, item_id: uuid.UUID) -> ContentItemRecord:
    """An item whose newest version is already published (frozen) but that is not PUBLISHED itself (it was held
    back before the review): it is published as it stands, with that version as its current one."""
    newest = await session.scalar(
        select(ContentVersion)
        .where(ContentVersion.content_item_id == item_id)
        .order_by(ContentVersion.version_no.desc())
        .limit(1)
    )
    if newest is None or newest.status != "PUBLISHED":
        raise ContentConflictError("CONTENT_NOT_PUBLISHED", "the newest version is not published")
    await session.execute(
        update(ContentItem)
        .where(ContentItem.id == item_id)
        .values(publication_status="PUBLISHED", current_version_id=newest.id)
    )
    fresh = await session.scalar(
        select(ContentItem).where(ContentItem.id == item_id).execution_options(populate_existing=True)
    )
    assert fresh is not None
    return _item(fresh)


async def set_content_topic(
    session: AsyncSession, item_id: uuid.UUID, *, tenant_id: uuid.UUID, taxonomy_node_id: uuid.UUID | None
) -> ContentItemRecord:
    """Move one of the tenant's items to another topic (a Dạng of its lesson, usually). An item-level column: no
    version changes, so a published version stays frozen as it is."""
    if taxonomy_node_id is not None:
        visible = await session.scalar(text("SELECT 1 FROM taxonomy_nodes WHERE id = :n"), {"n": taxonomy_node_id})
        if visible is None:
            raise ContentNotFoundError("taxonomy node not found")
    moved = await session.scalar(
        update(ContentItem)
        .where(ContentItem.id == item_id, ContentItem.tenant_id == tenant_id)
        .values(primary_taxonomy_node_id=taxonomy_node_id)
        .returning(ContentItem.id)
    )
    if moved is None:
        raise ContentNotFoundError("content item not found")
    fresh = await session.scalar(
        select(ContentItem).where(ContentItem.id == item_id).execution_options(populate_existing=True)
    )
    assert fresh is not None
    return _item(fresh)


async def set_content_rights_status(
    session: AsyncSession, item_id: uuid.UUID, *, tenant_id: uuid.UUID, rights_status: str
) -> ContentItemRecord:
    """Update `rights_status` on a tenant's item (e.g. `PENDING_REVIEW` -> `ALLOWED_DERIVATIVE` after AI synthesis),
    refusing items that were taken down."""
    if rights_status not in RIGHTS_STATUSES:
        raise ValueError(f"rights_status must be one of {', '.join(RIGHTS_STATUSES)}")
    item = await session.scalar(
        select(ContentItem)
        .where(ContentItem.id == item_id, ContentItem.tenant_id == tenant_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if item is None:
        raise ContentNotFoundError("content item not found")
    if item.publication_status == "TAKEN_DOWN" or item.rights_status == "TAKEDOWN":
        raise ContentConflictError("CONTENT_TAKEN_DOWN", "the item was taken down")
    await session.execute(update(ContentItem).where(ContentItem.id == item_id).values(rights_status=rights_status))
    fresh = await session.scalar(
        select(ContentItem).where(ContentItem.id == item_id).execution_options(populate_existing=True)
    )
    assert fresh is not None
    return _item(fresh)
