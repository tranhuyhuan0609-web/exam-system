"""Synthesize rich 5-block per-SKILL (`Dạng`) study guides for empty K12 nodes and rewrite Drive guides cleanly.

Two complementary flows (Hybrid strategy):
1. ``--mode fill-empty``: for every active `k12.<subj>.<grade>.cX.bY.dZ` SKILL node that still has no study guide
   in the target tenant, anchor an original (`OWNED`) 5-block `LESSON` on the node's taxonomy breadcrumb and up to 4
   sample bank questions (`Zero Answer Leak`: AI invents new worked examples with step-by-step `solution_md`).
2. ``--mode rewrite-drive``: for Drive-ingested items still marked `PENDING_REVIEW`, synthesize their extracted text
   into unified H2Edu 5-block guides preserving key formulas/methods/examples (`rights_status = ALLOWED_DERIVATIVE`).

Both modes validate every version with B02 `validate_content_version` + KaTeX checks and commit per item (`--apply`).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import re
import socket
import sys
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

_LESSON_SKILL_RE = re.compile(r"^k12\.[^.]+\.[^.]+\.c\d+\.b\d+\.d\d+$")
_DRIVE_OVERVIEW_MARKER = "Tổng quan các dạng bài trong chuyên đề"
_GRADE_LABELS = {
    "toan_10": "Toán 10",
    "toan_11": "Toán 11",
    "toan_12": "Toán 12",
    "vat_li_10": "Vật lí 10",
    "vat_li_11": "Vật lí 11",
    "vat_li_12": "Vật lí 12",
}
_SUBJECT_LABELS = {"math": "Toán", "physics": "Vật lí"}


def _patch_windows_localhost() -> None:
    orig_getaddrinfo = socket.getaddrinfo

    def _ipv4_localhost(host: Any, port: Any, *args: Any, **kwargs: Any) -> Any:
        target = "127.0.0.1" if host == "localhost" else host
        return orig_getaddrinfo(target, port, *args, **kwargs)

    socket.getaddrinfo = _ipv4_localhost


@dataclass(slots=True)
class SynthesisReport:
    applied: bool = False
    mode: str = "fill-empty"
    fill_candidates: int = 0
    fill_created: int = 0
    fill_existing: int = 0
    fill_failed: list[str] = field(default_factory=list)
    rewrite_candidates: int = 0
    rewrite_updated: int = 0
    rewrite_forked: int = 0
    rewrite_failed: list[str] = field(default_factory=list)
    sample_targets: list[str] = field(default_factory=list)


def _extract_stem(stem_json: Any) -> str:
    if isinstance(stem_json, dict):
        return str(stem_json.get("markdown") or stem_json.get("text") or "").strip()
    return ""


def _extract_options(options_json: Any) -> tuple[str, ...]:
    if not isinstance(options_json, list):
        return ()
    out: list[str] = []
    for opt in options_json[:4]:
        if isinstance(opt, dict):
            val = str(opt.get("markdown") or opt.get("text") or "").strip()
            if val:
                out.append(val)
    return tuple(out)


def _validated_drafts(
    parsed: dict[str, Any],
    *,
    fallback_title: str,
    tenant_id: uuid.UUID,
    source_meta: dict[str, Any] | None = None,
) -> tuple[str, str, tuple[Any, ...]] | None:
    from app.modules.authoring.public import validate_content_version, validate_katex_syntax
    from app.modules.content.public import (
        ContentType,
        ContentVersionState,
        synthesis_json_to_blocks,
    )

    built = synthesis_json_to_blocks(
        parsed,
        fallback_title=fallback_title,
        source_meta=source_meta,
        katex_validator=validate_katex_syntax,
    )
    if built is None:
        return None
    title, summary_md, drafts = built
    state = ContentVersionState(
        content_item_id=str(uuid.uuid4()),
        tenant_id=str(tenant_id),
        content_type=ContentType.LESSON,
        version_no=1,
        title=title,
        summary_md=summary_md,
        blocks=drafts,
    )
    report = validate_content_version(state, asset_catalog={})
    if report.valid and not report.issues:
        return title, summary_md, drafts
    bad_orders = {i.block_order for i in report.issues if i.block_order is not None}
    kept = tuple(b for b in drafts if b.block_order not in bad_orders)
    if len(kept) < 2:
        return None
    reindexed = tuple(
        type(b)(block_order=idx, block_type=b.block_type, payload_json=b.payload_json) for idx, b in enumerate(kept)
    )
    re_state = ContentVersionState(
        content_item_id=state.content_item_id,
        tenant_id=state.tenant_id,
        content_type=state.content_type,
        version_no=1,
        title=title,
        summary_md=summary_md,
        blocks=reindexed,
    )
    re_report = validate_content_version(re_state, asset_catalog={})
    if re_report.valid and not re_report.issues:
        return title, summary_md, reindexed
    return None


async def _load_fill_targets(
    tenant_id: uuid.UUID, *, subject: str | None = None, grade: str | None = None
) -> list[Any]:
    from sqlalchemy import text

    from app.modules.content.public import SkillStudyTarget, SynthesisQuestionHint
    from app.platform.models import SYSTEM_PUBLIC_TENANT_ID
    from app.platform.tenancy import DbRole, tenant_transaction

    async with tenant_transaction(tenant_id, role=DbRole.APP_RW) as session:
        skill_rows = (
            await session.execute(
                text(
                    """
                    SELECT
                      tn.id,
                      tn.code,
                      tn.code_path::text AS code_path,
                      tnv.name AS skill_name,
                      tnp_v.name AS lesson_name,
                      tnc_v.name AS chapter_name,
                      (
                        SELECT tm.curriculum_node_id
                        FROM taxonomy_mappings tm
                        WHERE tm.taxonomy_node_id IN (tn.id, tn.parent_id)
                        LIMIT 1
                      ) AS curriculum_node_id
                    FROM taxonomy_nodes tn
                    JOIN taxonomy_node_versions tnv
                      ON tnv.taxonomy_node_id = tn.id AND tnv.version_no = tn.current_version_no
                    LEFT JOIN taxonomy_nodes tnp ON tnp.id = tn.parent_id
                    LEFT JOIN taxonomy_node_versions tnp_v
                      ON tnp_v.taxonomy_node_id = tnp.id AND tnp_v.version_no = tnp.current_version_no
                    LEFT JOIN taxonomy_nodes tnc ON tnc.id = tnp.parent_id
                    LEFT JOIN taxonomy_node_versions tnc_v
                      ON tnc_v.taxonomy_node_id = tnc.id AND tnc_v.version_no = tnc.current_version_no
                    WHERE tn.node_type = 'SKILL'
                      AND tn.is_active IS TRUE
                      AND tn.tenant_id IN (:t, :sys)
                      AND tn.code_path::text LIKE 'k12.%'
                      AND NOT EXISTS (
                        SELECT 1 FROM content_items ci
                        JOIN taxonomy_nodes tn2 ON tn2.id = ci.primary_taxonomy_node_id
                        WHERE ci.tenant_id = :t
                          AND (ci.primary_taxonomy_node_id = tn.id OR tn2.code_path = tn.code_path)
                          AND ci.publication_status NOT IN ('ARCHIVED', 'TAKEN_DOWN')
                      )
                    ORDER BY tn.code_path::text, (tn.tenant_id = :sys) DESC
                    """
                ),
                {"t": tenant_id, "sys": SYSTEM_PUBLIC_TENANT_ID},
            )
        ).all()

        filtered = []
        seen_paths: set[str] = set()
        for row in skill_rows:
            cpath = str(row.code_path)
            if not _LESSON_SKILL_RE.match(cpath) or cpath in seen_paths:
                continue
            seen_paths.add(cpath)
            parts = cpath.split(".")
            subj_code, grade_code = parts[1], parts[2]
            if subject and subj_code != subject:
                continue
            if grade and grade_code != grade:
                continue
            filtered.append((row, subj_code, grade_code))

        if not filtered:
            return []

        skill_ids = [r.id for r, _, _ in filtered]
        q_rows = (
            await session.execute(
                text(
                    """
                    SELECT DISTINCT ON (q.id)
                      q.primary_taxonomy_node_id AS skill_id,
                      q.item_type,
                      COALESCE(q.difficulty_level, 'TH') AS difficulty_level,
                      qv.stem_json,
                      qv.options_json
                    FROM questions q
                    JOIN question_versions qv
                      ON qv.question_id = q.id
                      AND (q.current_version_id IS NULL OR qv.id = q.current_version_id)
                    WHERE q.primary_taxonomy_node_id = ANY(:ids)
                      AND q.tenant_id IN (:t, :sys)
                      AND q.publication_status <> 'TAKEN_DOWN'
                    ORDER BY q.id, qv.version_no DESC
                    """
                ),
                {"ids": skill_ids, "t": tenant_id, "sys": SYSTEM_PUBLIC_TENANT_ID},
            )
        ).all()

    by_skill: dict[uuid.UUID, list[SynthesisQuestionHint]] = {}
    seen_types: dict[uuid.UUID, set[str]] = {}
    for q in q_rows:
        stem = _extract_stem(q.stem_json)
        if len(stem) < 12:
            continue
        bucket = by_skill.setdefault(q.skill_id, [])
        if len(bucket) >= 4:
            continue
        types_set = seen_types.setdefault(q.skill_id, set())
        if len(bucket) >= 2 and q.item_type in types_set:
            continue
        types_set.add(q.item_type)
        bucket.append(
            SynthesisQuestionHint(
                item_type=str(q.item_type),
                difficulty_level=str(q.difficulty_level),
                stem_latex=stem,
                options_latex=_extract_options(q.options_json),
            )
        )

    targets: list[SkillStudyTarget] = []
    for row, subj_code, grade_code in filtered:
        targets.append(
            SkillStudyTarget(
                taxonomy_node_id=row.id,
                code=row.code,
                code_path=row.code_path,
                skill_name=row.skill_name,
                lesson_name=row.lesson_name,
                chapter_name=row.chapter_name,
                grade_label=_GRADE_LABELS.get(grade_code, grade_code),
                subject_label=_SUBJECT_LABELS.get(subj_code, subj_code),
                curriculum_node_id=row.curriculum_node_id,
                sample_questions=tuple(by_skill.get(row.id, [])),
            )
        )
    return targets


async def _load_rewrite_targets(
    tenant_id: uuid.UUID, *, subject: str | None = None, grade: str | None = None, include_rewritten: bool = False
) -> list[Any]:
    from app.config import get_settings
    from app.modules.content.public import DriveRewriteTarget, list_content_bank
    from app.modules.drive_sync.internal.study_dang import rebuild_study_text
    from app.platform.tenancy import DbRole, tenant_transaction

    entries = []
    cursor: str | None = None
    secret = get_settings().secret_key
    async with tenant_transaction(tenant_id, role=DbRole.APP_RW) as session:
        while True:
            page = await list_content_bank(session, tenant_id=tenant_id, cursor_secret=secret, limit=200, cursor=cursor)
            entries.extend(page.items)
            if not page.has_more or page.next_cursor is None:
                break
            cursor = page.next_cursor

    targets: list[DriveRewriteTarget] = []
    for e in entries:
        if e.item.tenant_id != tenant_id:
            continue
        if e.item.publication_status in ("TAKEN_DOWN", "ARCHIVED") or e.item.rights_status == "TAKEDOWN":
            continue
        if not include_rewritten and e.item.rights_status != "PENDING_REVIEW":
            continue
        source_meta: dict[str, Any] | None = None
        for b in e.version.blocks:
            src = (b.get("payload_json") or {}).get("source")
            if isinstance(src, dict) and src.get("drive_file_id"):
                source_meta = dict(src)
                break
        if source_meta is None:
            continue
        cpath = e.taxonomy_code_path or ""
        if subject and f".{subject}." not in cpath:
            continue
        if grade and f".{grade}." not in cpath:
            continue
        source_text = rebuild_study_text(e.version.blocks)
        if len(source_text.strip()) < 220 or _DRIVE_OVERVIEW_MARKER in source_text:
            continue
        targets.append(
            DriveRewriteTarget(
                item_id=e.item.id,
                version_id=e.version.id,
                version_status=str(e.version.status),
                is_immutable=bool(e.version.is_immutable),
                slug=e.item.slug,
                title=e.version.title,
                taxonomy_code_path=e.taxonomy_code_path,
                skill_name=None,
                source_text=source_text,
                source_meta=source_meta,
            )
        )
    return targets


async def _ask_with_retry(solver: Any, prompt: str) -> dict[str, Any] | None:
    from app.infrastructure.ai_solver import AiProviderError

    for attempt in range(3):
        try:
            parsed, _provider = await solver.ask_json(prompt)
            if isinstance(parsed, dict):
                return parsed
        except AiProviderError:
            if attempt < 2:
                await asyncio.sleep(1.5 * (attempt + 1))
    return None


async def synthesize(
    tenant_id: uuid.UUID,
    *,
    operator_user_id: uuid.UUID,
    mode: str = "fill-empty",
    subject: str | None = None,
    grade: str | None = None,
    limit: int | None = None,
    concurrency: int = 6,
    apply: bool = False,
    include_rewritten: bool = False,
    solver: Any | None = None,
) -> SynthesisReport:
    """Run Hybrid per-SKILL AI authoring and/or Drive material synthesis."""
    from sqlalchemy import text

    from app.config import get_settings
    from app.infrastructure.ai_solver import AiSolver
    from app.modules.content.public import (
        ContentConflictError,
        build_drive_rewrite_prompt,
        build_skill_authoring_prompt,
        create_content_item,
        create_next_version,
        set_content_rights_status,
        set_draft_version_blocks,
        skill_study_slug,
    )
    from app.platform.models import SYSTEM_PUBLIC_TENANT_ID
    from app.platform.tenancy import DbRole, tenant_transaction

    report = SynthesisReport(applied=apply, mode=mode)
    want_fill = mode in ("fill-empty", "all")
    want_rewrite = mode in ("rewrite-drive", "all")

    fill_targets = (
        await _load_fill_targets(tenant_id, subject=subject, grade=grade) if want_fill else []
    )
    rewrite_targets = (
        await _load_rewrite_targets(tenant_id, subject=subject, grade=grade, include_rewritten=include_rewritten)
        if want_rewrite
        else []
    )
    if limit is not None and limit > 0:
        fill_targets = fill_targets[:limit]
        rewrite_targets = rewrite_targets[:limit]

    report.fill_candidates = len(fill_targets)
    report.rewrite_candidates = len(rewrite_targets)
    report.sample_targets = [
        *[f"FILL:{t.code_path} ({len(t.sample_questions)}q)" for t in fill_targets[:5]],
        *[f"REWRITE:{t.slug}" for t in rewrite_targets[:5]],
    ]
    if not apply:
        return report

    ai = solver or AiSolver(get_settings())
    if not ai.has_provider:
        raise RuntimeError("No AI provider API key is configured")

    sem = asyncio.Semaphore(max(1, concurrency))
    vis_scope = "SYSTEM_PUBLIC" if tenant_id == SYSTEM_PUBLIC_TENANT_ID else "TENANT_PRIVATE"

    async def _do_fill(idx: int, target: Any) -> None:
        slug = skill_study_slug(target.code_path, target.code)
        async with sem:
            parsed = await _ask_with_retry(ai, build_skill_authoring_prompt(target))
        if parsed is None:
            report.fill_failed.append(f"{slug}: ai_failed")
            return
        validated = _validated_drafts(parsed, fallback_title=target.skill_name, tenant_id=tenant_id)
        if validated is None:
            report.fill_failed.append(f"{slug}: validation_failed")
            return
        title, summary_md, drafts = validated
        try:
            async with tenant_transaction(tenant_id, role=DbRole.APP_RW) as session:
                exists = await session.scalar(
                    text("SELECT id FROM content_items WHERE tenant_id = :t AND slug = :s LIMIT 1"),
                    {"t": tenant_id, "s": slug},
                )
                if exists is not None:
                    report.fill_existing += 1
                    return
                await create_content_item(
                    session,
                    tenant_id=tenant_id,
                    created_by=operator_user_id,
                    content_type="LESSON",
                    slug=slug,
                    title=title,
                    summary_md=summary_md,
                    blocks=drafts,
                    curriculum_node_id=target.curriculum_node_id,
                    primary_taxonomy_node_id=target.taxonomy_node_id,
                    visibility_scope=vis_scope,
                    access_tier="FREE",
                    rights_status="OWNED",
                )
            report.fill_created += 1
        except Exception as exc:  # noqa: BLE001 - isolate per-item failure
            report.fill_failed.append(f"{slug}: {type(exc).__name__}:{str(exc)[:100]}")
        if (idx + 1) % 15 == 0:
            sys.stderr.write(f"[fill] {idx + 1}/{len(fill_targets)} processed...\n")
            sys.stderr.flush()

    async def _do_rewrite(idx: int, target: Any) -> None:
        async with sem:
            parsed = await _ask_with_retry(ai, build_drive_rewrite_prompt(target))
        if parsed is None:
            report.rewrite_failed.append(f"{target.slug}: ai_failed")
            return
        validated = _validated_drafts(
            parsed,
            fallback_title=target.title,
            tenant_id=tenant_id,
            source_meta=dict(target.source_meta),
        )
        if validated is None:
            report.rewrite_failed.append(f"{target.slug}: validation_failed")
            return
        title, summary_md, drafts = validated
        try:
            async with tenant_transaction(tenant_id, role=DbRole.APP_RW) as session:
                if target.version_status == "DRAFT" and not target.is_immutable:
                    await set_draft_version_blocks(
                        session, target.version_id, drafts, title=title, summary_md=summary_md
                    )
                    report.rewrite_updated += 1
                else:
                    await create_next_version(
                        session,
                        target.item_id,
                        created_by=operator_user_id,
                        title=title,
                        summary_md=summary_md,
                        blocks=drafts,
                    )
                    report.rewrite_forked += 1
                await set_content_rights_status(
                    session, target.item_id, tenant_id=tenant_id, rights_status="ALLOWED_DERIVATIVE"
                )
        except ContentConflictError as exc:
            report.rewrite_failed.append(f"{target.slug}: {exc.code}")
        except Exception as exc:  # noqa: BLE001 - isolate per-item failure
            report.rewrite_failed.append(f"{target.slug}: {type(exc).__name__}:{str(exc)[:100]}")
        if (idx + 1) % 15 == 0:
            sys.stderr.write(f"[rewrite] {idx + 1}/{len(rewrite_targets)} processed...\n")
            sys.stderr.flush()

    if fill_targets:
        await asyncio.gather(*(_do_fill(i, t) for i, t in enumerate(fill_targets)))
    if rewrite_targets:
        await asyncio.gather(*(_do_rewrite(i, t) for i, t in enumerate(rewrite_targets)))
    return report


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument(
        "--tenant-id",
        type=uuid.UUID,
        default=uuid.UUID("01a1df80-8c05-71b6-9f25-623e0d1a0148"),
        help="Target tenant UUID (defaults to h2edu-demo)",
    )
    p.add_argument(
        "--operator-user-id",
        type=uuid.UUID,
        default=uuid.UUID("01a1df80-8cec-70cb-9590-b7b1ad435674"),
        help="Operator user UUID recorded on created/forked versions",
    )
    p.add_argument("--mode", choices=("fill-empty", "rewrite-drive", "all"), default="fill-empty")
    p.add_argument("--subject", default=None, help="Filter by subject code (e.g. math, physics)")
    p.add_argument("--grade", default=None, help="Filter by grade code (e.g. toan_11, vat_li_12)")
    p.add_argument("--limit", type=int, default=None, help="Max items per phase")
    p.add_argument("--concurrency", type=int, default=6, help="Concurrent AI requests")
    p.add_argument(
        "--include-rewritten", action="store_true", help="Include Drive items already marked ALLOWED_DERIVATIVE"
    )
    p.add_argument("--apply", action="store_true", help="Call AI and write validated content to DB")
    return p


async def _run(args: argparse.Namespace) -> dict[str, Any]:
    from sqlalchemy import text

    from app.db import SessionLocal

    if args.apply:
        async with SessionLocal() as session:
            user_ok = await session.scalar(
                text("SELECT 1 FROM users WHERE id = :u LIMIT 1"),
                {"u": args.operator_user_id},
            )
            if user_ok is None:
                raise ValueError(f"operator user {args.operator_user_id} not found in users")
    report = await synthesize(
        args.tenant_id,
        operator_user_id=args.operator_user_id,
        mode=args.mode,
        subject=args.subject,
        grade=args.grade,
        limit=args.limit,
        concurrency=args.concurrency,
        apply=bool(args.apply),
        include_rewritten=bool(args.include_rewritten),
    )
    return asdict(report)


def main() -> int:
    _patch_windows_localhost()
    args = build_parser().parse_args()
    print(json.dumps(asyncio.run(_run(args)), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
