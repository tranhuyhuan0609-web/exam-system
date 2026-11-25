"""Backfill of the study material already stored by the Drive ingest: blocks cleaned and cut again (watermark, page
numbers, `repair_latex`, WORKED_EXAMPLE with its `solution_md`), and the "Dạng k" sections of a lesson moved into
their own LESSON items on the lesson's SKILL nodes (`k12.<subject>.<grade>.cX.bY.dZ`).

Only items the Drive ingest wrote are touched (a block with `source.drive_file_id`); an author's lesson never is.
Frozen versions are never changed (`trg_freeze_content_blocks`, `IMMUTABLE_VIOLATION`): a published item gets a new
DRAFT version (`create_next_version`) for a reviewer to publish; a draft is edited in place. Idempotent: a second run
finds the same blocks and the per-Dạng slugs already there, and writes nothing.

Three steps, no transaction held across them: read the bank (tenant), ensure the SKILL nodes (system tenant), write
(tenant). `dry_run` stops after the plan.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import text as sql_text

from app.config import get_settings
from app.infrastructure.ai_solver import AiSolver, TaxonomyHint
from app.modules.assets.public import AssetNotFoundError, fetch_asset_bytes, locate_asset
from app.modules.content.public import (
    ContentBankEntry,
    ContentConflictError,
    blocks_from_json,
    blocks_to_json,
    create_content_item,
    create_next_version,
    list_content_bank,
    set_content_topic,
    set_draft_version_blocks,
)
from app.modules.drive_sync.internal.public_drive import DOCX_MIME, PDF_MIME
from app.modules.drive_sync.internal.study_dang import (
    block_drafts,
    is_skill_node,
    match_dang_sections,
    match_file_dang_hint,
    rebuild_study_text,
    skill_children,
)
from app.modules.drive_sync.internal.thpt_ingest import (
    _doc_text,
    _ensure_skill_hints,
    _load_scope_maps,
    extract_study_guide_text_for_ai,
)
from app.modules.drive_sync.internal.thpt_manifest import extract_dang_spec
from app.modules.parsers.public import (
    StudyGuideBlock,
    has_broken_study_math,
    split_study_guide,
    split_study_guide_by_dang,
)
from app.platform.models import SYSTEM_PUBLIC_TENANT_ID
from app.platform.tenancy import DbRole, tenant_transaction

log = logging.getLogger(__name__)

STUDY_BLOCK_TYPES = frozenset({"THEORY_SUMMARY", "FORMULA_BOX", "METHOD_STEPS", "TIP_WARNING", "WORKED_EXAMPLE"})
_PAGE = 200
_SLUG_EXISTS = sql_text("SELECT id FROM content_items WHERE tenant_id = :t AND slug = :s LIMIT 1")


@dataclass(frozen=True, slots=True)
class _DangItem:
    slug: str
    title: str
    taxonomy_node_id: uuid.UUID | None
    blocks: tuple[Any, ...]


@dataclass(frozen=True, slots=True)
class _Plan:
    entry: ContentBankEntry
    blocks: list[dict[str, Any]]  # the item's own blocks, as stored JSON
    source: dict[str, Any]
    dangs: tuple[_DangItem, ...]
    target_taxonomy_node_id: uuid.UUID | None = None


@dataclass(slots=True)
class BackfillReport:
    scanned: int = 0
    eligible: int = 0
    edited_in_place: int = 0
    forked: int = 0
    unchanged: int = 0
    reassigned: int = 0
    reextracted: int = 0
    dang_items_created: int = 0
    dang_items_existing: int = 0
    skipped: list[str] = field(default_factory=list)  # "<slug>: <why>"


def _drive_source(entry: ContentBankEntry) -> dict[str, Any] | None:
    for block in entry.version.blocks:
        source = (block.get("payload_json") or {}).get("source")
        if isinstance(source, dict) and source.get("drive_file_id"):
            return dict(source)
    return None


def _eligible(entry: ContentBankEntry, tenant_id: uuid.UUID) -> bool:
    return (
        entry.item.tenant_id == tenant_id
        and entry.item.publication_status not in ("TAKEN_DOWN", "ARCHIVED")
        and bool(entry.version.blocks)
        and all(b.get("block_type") in STUDY_BLOCK_TYPES for b in entry.version.blocks)
        and _drive_source(entry) is not None
    )


async def _read_bank(tenant_id: uuid.UUID) -> list[ContentBankEntry]:
    entries: list[ContentBankEntry] = []
    cursor: str | None = None
    secret = get_settings().secret_key
    async with tenant_transaction(tenant_id, role=DbRole.APP_RW) as session:
        while True:
            page = await list_content_bank(
                session, tenant_id=tenant_id, cursor_secret=secret, limit=_PAGE, cursor=cursor
            )
            entries.extend(page.items)
            if not page.has_more or page.next_cursor is None:
                return entries
            cursor = page.next_cursor


async def _reextract_from_asset(
    tenant_id: uuid.UUID, dv_id_raw: str, *, title: str = "", solver: AiSolver | None = None
) -> str | None:
    """Re-read raw PDF/DOCX bytes stored in `document_versions` -> S3 so truncated items regain full detail."""
    try:
        dv_id = uuid.UUID(str(dv_id_raw))
    except ValueError:
        return None
    try:
        async with tenant_transaction(tenant_id, role=DbRole.APP_RW) as session:
            raw_asset_id = await session.scalar(
                sql_text("SELECT raw_asset_id FROM document_versions WHERE id = :id LIMIT 1"),
                {"id": dv_id},
            )
            if raw_asset_id is None:
                return None
            loc = await locate_asset(session, asset_id=raw_asset_id)
        raw_bytes = await fetch_asset_bytes(loc)
    except (AssetNotFoundError, Exception):
        return None
    if not raw_bytes:
        return None
    extracted = (await asyncio.to_thread(_doc_text, raw_bytes, loc.mime_type)).strip()
    ext = ".pdf" if loc.mime_type == PDF_MIME else (".docx" if loc.mime_type == DOCX_MIME else "")
    recovered = await extract_study_guide_text_for_ai(
        raw_bytes,
        loc.mime_type,
        filename=f"{title or 'study-guide'}{ext}",
        doc_text=extracted,
        solver=solver,
    )
    return recovered.strip() or None


async def _plan(
    entry: ContentBankEntry,
    maps: Any,
    *,
    dry_run: bool,
    prefetched_text: str | None = None,
) -> tuple[_Plan, bool]:
    source = _drive_source(entry) or {}
    lesson: TaxonomyHint | None = (
        maps.hint_by_id.get(entry.item.primary_taxonomy_node_id) if entry.item.primary_taxonomy_node_id else None
    )
    if prefetched_text and lesson is not None and is_skill_node(lesson):
        secs, _ = split_study_guide_by_dang(prefetched_text)
        numbered = [s for s in secs if s.dang_index is not None and s.blocks]
        if len(numbered) >= 2:
            # Split child item on a SKILL node must keep only its own Dạng rather than swallowing the omnibus file.
            own_spec = extract_dang_spec(entry.version.title)
            matched = [s for s in numbered if own_spec is not None and f"d{s.dang_index}" == own_spec[0]]
            if len(matched) == 1:
                prefetched_text = "\n\n".join(b.text for b in matched[0].blocks if b.text)
            else:
                prefetched_text = None

    stored_text = rebuild_study_text(entry.version.blocks)
    text = stored_text
    did_reextract = False
    if prefetched_text and (
        has_broken_study_math(stored_text)
        or len(prefetched_text) > len(stored_text) + 120
        or prefetched_text.count("$") >= stored_text.count("$") + 4
        or ("$" in prefetched_text and "$" not in stored_text)
    ):
        text = prefetched_text
        did_reextract = True
    whole = split_study_guide(text).blocks
    own_blocks: tuple[StudyGuideBlock, ...] | list[StudyGuideBlock] = whole
    dangs: tuple[_DangItem, ...] = ()
    target_tax_id: uuid.UUID | None = None

    file_dang = extract_dang_spec(entry.version.title) or extract_dang_spec(entry.item.slug)
    if lesson is not None and not is_skill_node(lesson) and file_dang is not None:
        skill = match_file_dang_hint(file_dang[1], skill_children(maps.hint_by_id.values(), lesson))
        if skill is None:
            if not dry_run:
                created = await _ensure_skill_hints(
                    maps, parent_tax_id=lesson.id, parent_curr_id=entry.item.curriculum_node_id, dang_specs=[file_dang]
                )
                skill = created.get(file_dang[0])
            else:
                cpath = f"{lesson.code_path or lesson.code}.{file_dang[0]}"
                skill = maps.hint_by_id.get(
                    maps.taxonomy_by_code.get(cpath) or maps.taxonomy_by_code.get(f"{lesson.code}.{file_dang[0]}")
                )
        if skill is not None and skill.id != entry.item.primary_taxonomy_node_id:
            target_tax_id = skill.id
    elif lesson is not None and not is_skill_node(lesson):
        sections, _exercises = split_study_guide_by_dang(text)
        matches = match_dang_sections(sections, skill_children(maps.hint_by_id.values(), lesson))
        if matches:
            missing = [(f"d{m.section.dang_index}", m.section.dang_title) for m in matches if m.skill is None]
            created = (
                await _ensure_skill_hints(
                    maps, parent_tax_id=lesson.id, parent_curr_id=entry.item.curriculum_node_id, dang_specs=missing
                )
                if missing and not dry_run  # a dry run writes nothing, not even a SKILL node
                else {}
            )
            common = next((s for s in sections if s.dang_index is None), None)
            own_blocks = common.blocks if common is not None and common.blocks else ()
            used_slugs: set[str] = {entry.item.slug}
            planned_dangs: list[_DangItem] = []
            for m in matches:
                if not m.section.blocks:
                    continue
                base_slug = f"{entry.item.slug}-d{m.section.dang_index}"[:248]
                cand_slug = base_slug
                dup_n = 2
                while cand_slug in used_slugs:
                    cand_slug = f"{base_slug[:242]}-{dup_n}"
                    dup_n += 1
                used_slugs.add(cand_slug)
                planned_dangs.append(
                    _DangItem(
                        cand_slug,
                        m.section.dang_title[:500],
                        (m.skill or created.get(f"d{m.section.dang_index}") or lesson).id,
                        m.section.blocks,
                    )
                )
            dangs = tuple(planned_dangs)

    fallback = entry.version.title
    if own_blocks or not dangs:
        drafts = block_drafts(own_blocks, fallback_text=fallback, source=source)
    else:
        outline = "\n".join(f"- {d.title}" for d in dangs)
        summary_block = StudyGuideBlock(
            block_type="THEORY_SUMMARY",
            heading="Tổng quan các dạng bài trong chuyên đề",
            text=f"{fallback}\n\nCác dạng toán trọng tâm đã tách chi tiết:\n{outline}",
        )
        drafts = block_drafts((summary_block,), fallback_text=fallback, source=source)
    return _Plan(entry, blocks_to_json(drafts), source, dangs, target_tax_id), did_reextract


async def backfill_content_by_dang(
    tenant_id: uuid.UUID,
    *,
    created_by: uuid.UUID,
    dry_run: bool = False,
    reextract: bool = False,
    use_ai: bool = False,
) -> BackfillReport:
    """See the module docstring."""
    report = BackfillReport()
    entries = await _read_bank(tenant_id)
    report.scanned = len(entries)
    eligible = [e for e in entries if _eligible(e, tenant_id)]
    report.eligible = len(eligible)
    async with tenant_transaction(SYSTEM_PUBLIC_TENANT_ID, role=DbRole.APP_RW) as sys_session:
        maps = await _load_scope_maps(sys_session, [])
    prefetched: list[str | None] = [None] * len(eligible)
    if reextract:
        solver = AiSolver(get_settings()) if use_ai else None
        sem = asyncio.Semaphore(4 if solver is not None else 6)
        cache: dict[str, str | None] = {}
        inflight: dict[str, asyncio.Task[str | None]] = {}

        async def _grab_dv(dv_key: str, item_title: str) -> str | None:
            async with sem:
                return await _reextract_from_asset(tenant_id, dv_key, title=item_title, solver=solver)

        async def _grab(idx: int, e: ContentBankEntry) -> None:
            dv = (_drive_source(e) or {}).get("document_version_id")
            if not dv:
                return
            dv_key = str(dv)
            if dv_key in cache:
                prefetched[idx] = cache[dv_key]
                return
            task = inflight.get(dv_key)
            if task is None:
                task = asyncio.create_task(_grab_dv(dv_key, e.version.title))
                inflight[dv_key] = task
            res = await task
            cache[dv_key] = res
            prefetched[idx] = res

        await asyncio.gather(*(_grab(i, e) for i, e in enumerate(eligible)))

    planned = [
        await _plan(e, maps, dry_run=dry_run, prefetched_text=prefetched[i]) for i, e in enumerate(eligible)
    ]
    plans = [p for p, _ in planned]
    report.reextracted = sum(1 for _, did in planned if did)
    if dry_run:
        report.unchanged = sum(1 for p in plans if p.blocks == list(p.entry.version.blocks))
        report.reassigned = sum(1 for p in plans if p.target_taxonomy_node_id is not None)
        report.dang_items_created = sum(len(p.dangs) for p in plans)
        return report

    for plan in plans:
        entry = plan.entry
        async with tenant_transaction(tenant_id, role=DbRole.APP_RW) as session:
            if plan.target_taxonomy_node_id is not None:
                await set_content_topic(
                    session, entry.item.id, tenant_id=tenant_id, taxonomy_node_id=plan.target_taxonomy_node_id
                )
                report.reassigned += 1
            if plan.blocks == list(entry.version.blocks):
                report.unchanged += 1
            else:
                drafts = blocks_from_json(plan.blocks)
                try:
                    if entry.version.status == "DRAFT" and not entry.version.is_immutable:
                        await set_draft_version_blocks(session, entry.version.id, drafts)
                        report.edited_in_place += 1
                    else:
                        await create_next_version(session, entry.item.id, created_by=created_by, blocks=drafts)
                        report.forked += 1
                except ContentConflictError as exc:
                    report.skipped.append(f"{entry.item.slug}: {exc.code}")
            for dang in plan.dangs:
                exists = await session.scalar(_SLUG_EXISTS, {"t": tenant_id, "s": dang.slug})
                if exists is not None:
                    report.dang_items_existing += 1
                    continue
                body = "\n\n".join(b.text for b in dang.blocks)
                await create_content_item(
                    session,
                    tenant_id=tenant_id,
                    created_by=created_by,
                    content_type="LESSON",
                    slug=dang.slug,
                    title=dang.title,
                    summary_md=(body[:480] + "…") if len(body) > 480 else body,
                    blocks=block_drafts(dang.blocks, fallback_text=dang.title, source=plan.source),
                    curriculum_node_id=entry.item.curriculum_node_id,
                    primary_taxonomy_node_id=dang.taxonomy_node_id,
                    visibility_scope=entry.item.visibility_scope,
                    access_tier=entry.item.access_tier,
                    rights_status=entry.item.rights_status,
                )
                report.dang_items_created += 1
    log.info("content backfill for tenant %s: %s", tenant_id, report)
    return report
