"""Get a school ready for 10–15 pilot teachers: ``python scripts/seed_teacher_pilot.py --accounts-out gv.csv``.

Idempotent: every step looks before it writes, so a second run changes nothing. With ``--dry-run`` every database step
runs inside a transaction that is rolled back at the end (the report shows what WOULD pass a publish gate), and the
accounts are only planned.

Steps, in the ``--target-tenant`` (default ``h2edu-demo``):

1. **curriculum**: the SGK Kết nối tri thức programme (Toán, Vật lí) through
   ``curriculum.public.seed_kntt_math_physics``.
2. **accounts**: ``app.ops.seed_pilot`` (reused as is): one TENANT_ADMIN, ``gv01..gv15@h2edu.vn`` TEACHER accounts, a
   few learners, the sample THPTQG papers and one class per teacher with its invite code. Every account gets its own
   random password, written ONLY to ``--accounts-out`` (an existing account keeps its password).
3. **legacy questions** (V1 ``PG2007``, ``stable_code LIKE 'LEG-%'``) already VERIFIED with cleared rights and still
   DRAFT are published through ``questions.public.publish_question_version`` (the A09 gate and the database trigger
   still apply: a question that does not pass stays DRAFT and is listed in the report).
4. **legacy documents** (V1 ``library_documents``, slug ``leg-doc-*``) already VERIFIED with cleared rights and still
   DRAFT are validated by the B02 Block Studio and published through ``content.public.publish_version``.
5. **crawler review list** (``stable_code LIKE 'CRW-%'``): NOTHING is changed. Crawled third-party questions need a
   human review and a rights decision (A09) before they are published; this step only lists the best candidates
   (valid options and key, a worked solution, no SymPy mismatch, Toán/Lý/Hóa/Sinh/Anh first), at most
   ``--publish-crawler-limit`` of them, in the JSON report for the reviewers.
6. **search index**: ``search_documents`` rows for every PUBLISHED content item and assessment of the system tenant
   and of the target tenant, through ``search.public.upsert_search_document``.

Run it as the database owner (the role migrations use), after ``alembic upgrade head``.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import uuid
from collections import Counter
from collections.abc import Awaitable, Callable
from dataclasses import asdict, is_dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import AsyncSession  # noqa: E402

from app.modules.authoring.public import (  # noqa: E402
    collect_asset_references,
    load_asset_catalog,
    materialize_version_blocks,
    validate_content_version,
)
from app.modules.content.public import (  # noqa: E402
    blocks_from_json,
    get_content_version,
    publish_version,
)
from app.modules.curriculum.public import seed_kntt_math_physics  # noqa: E402
from app.modules.questions.public import publish_question_version  # noqa: E402
from app.modules.search.public import upsert_search_document  # noqa: E402
from app.platform.models import SYSTEM_PUBLIC_TENANT_ID  # noqa: E402
from app.platform.tenancy import DbRole, tenant_transaction  # noqa: E402

DEFAULT_TENANT = "h2edu-demo"
DEFAULT_DOMAIN = "h2edu.vn"
CLEARED_RIGHTS = ("OWNED", "LICENSED", "ALLOWED_DERIVATIVE")
APPROVER_ROLES = ("TENANT_ADMIN", "ADMIN", "PLATFORM_ADMIN", "SUPER_ADMIN")
PRIORITY_SUBJECTS = ("MATH", "PHYSICS", "CHEMISTRY", "BIOLOGY", "ENGLISH")
CORRELATION = "seed-teacher-pilot"


class _DryRun(Exception):
    """Raised at the end of a dry-run transaction so that everything it wrote is rolled back."""


async def _in_tenant(
    tenant_id: uuid.UUID, work: Callable[[AsyncSession], Awaitable[Any]], *, dry_run: bool
) -> Any:
    """Run `work` in one RLS-bound transaction of `tenant_id`; a dry run keeps the result and rolls back."""
    result: Any = None
    try:
        async with tenant_transaction(tenant_id, role=DbRole.APP_RW) as session:
            result = await work(session)
            if dry_run:
                raise _DryRun
    except _DryRun:
        pass
    return result


async def _rows(session: AsyncSession, sql: str, **params: Any) -> list[Any]:
    return list((await session.execute(text(sql), params)).all())


async def resolve_tenant(slug: str) -> uuid.UUID | None:
    async with tenant_transaction(SYSTEM_PUBLIC_TENANT_ID, role=DbRole.APP_RW) as session:
        return await session.scalar(text("SELECT id FROM tenants WHERE slug = :s"), {"s": slug})


async def find_approver(tenant_id: uuid.UUID) -> uuid.UUID | None:
    """A school administrator of the tenant: who the publication log names as the approver."""

    async def work(session: AsyncSession) -> uuid.UUID | None:
        return await session.scalar(
            text(
                "SELECT user_id FROM memberships WHERE tenant_id = :t AND roles && CAST(:r AS varchar[]) "
                "ORDER BY created_at LIMIT 1"
            ),
            {"t": tenant_id, "r": list(APPROVER_ROLES)},
        )

    return await _in_tenant(tenant_id, work, dry_run=False)


# --- 1. curriculum ---------------------------------------------------------------------------------------------------


async def seed_curriculum(*, dry_run: bool) -> dict[str, Any]:
    async def work(session: AsyncSession) -> dict[str, Any]:
        before = await session.scalar(text("SELECT count(*) FROM curriculum_versions"))
        result = await seed_kntt_math_physics(session)
        after = await session.scalar(text("SELECT count(*) FROM curriculum_versions"))
        details = asdict(result) if is_dataclass(result) else {"result": str(result)}
        return {"curriculum_versions_before": before, "curriculum_versions_after": after, **_jsonable(details)}

    return await _in_tenant(SYSTEM_PUBLIC_TENANT_ID, work, dry_run=dry_run)


# --- 2. accounts, classes, sample papers (app.ops.seed_pilot) ------------------------------------------------------


def plan_teacher_accounts(teachers: int, learners: int, domain: str) -> list[dict[str, Any]]:
    from app.ops.seed_pilot import plan_accounts

    return plan_accounts(teachers, learners, domain)


async def seed_accounts(
    *, tenant_slug: str, tenant_name: str, plan: list[dict[str, Any]], out: Path | None, papers: bool, dry_run: bool
) -> dict[str, Any]:
    teachers = [a["email"] for a in plan if "TEACHER" in a["roles"]]
    if dry_run or out is None:
        return {
            "planned": True,
            "teachers": teachers,
            "accounts": len(plan),
            "reason": "dry run" if dry_run else "no --accounts-out: accounts and classes were not created",
        }
    from app.ops.seed_pilot import seed_pilot

    report = await seed_pilot(tenant_slug=tenant_slug, tenant_name=tenant_name, plan=plan, out=out, papers=papers)
    return {"planned": False, "teachers": teachers, **_jsonable(report)}


# --- 3. legacy questions ---------------------------------------------------------------------------------------------

LEGACY_QUESTIONS_SQL = """
SELECT q.id, q.stable_code,
       (SELECT v.id FROM question_versions v WHERE v.question_id = q.id ORDER BY v.version_no DESC LIMIT 1) AS vid
FROM questions q
WHERE q.tenant_id = :t AND q.stable_code LIKE 'LEG-%' AND q.publication_status = 'DRAFT'
  AND q.verification_status = 'VERIFIED' AND q.rights_status = ANY(CAST(:rights AS varchar[]))
ORDER BY q.stable_code
"""


async def promote_legacy_questions(
    tenant_id: uuid.UUID, approver: uuid.UUID | None, *, dry_run: bool
) -> dict[str, Any]:
    async def candidates(session: AsyncSession) -> list[Any]:
        return await _rows(session, LEGACY_QUESTIONS_SQL, t=tenant_id, rights=list(CLEARED_RIGHTS))

    rows = await _in_tenant(tenant_id, candidates, dry_run=False)
    report: dict[str, Any] = {"eligible": len(rows), "published": [], "blocked": []}
    if approver is None:
        report["skipped"] = "no TENANT_ADMIN / ADMIN membership in the tenant to sign the publication"
        return report
    for qid, code, vid in rows:
        if vid is None:
            report["blocked"].append({"stable_code": code, "reason": "NO_VERSION"})
            continue

        async def work(session: AsyncSession, version_id: uuid.UUID = vid) -> Any:
            return await publish_question_version(
                session, version_id, approved_by=approver, correlation_id=CORRELATION, require_version_review=False
            )

        try:
            await _in_tenant(tenant_id, work, dry_run=dry_run)
            report["published"].append({"stable_code": code, "question_id": str(qid)})
        except Exception as exc:  # noqa: BLE001 - one question that does not pass must not stop the others
            report["blocked"].append({"stable_code": code, "reason": _reason(exc)})
    return report


# --- 4. legacy documents ---------------------------------------------------------------------------------------------

LEGACY_DOCUMENTS_SQL = """
SELECT i.id, i.slug,
       (SELECT v.id FROM content_versions v WHERE v.content_item_id = i.id AND v.status = 'DRAFT'
        ORDER BY v.version_no DESC LIMIT 1) AS vid
FROM content_items i
WHERE i.tenant_id = :t AND i.slug LIKE 'leg-doc-%' AND i.publication_status = 'DRAFT'
  AND i.verification_status = 'VERIFIED' AND i.rights_status = ANY(CAST(:rights AS varchar[]))
ORDER BY i.slug
"""


async def _publish_content(session: AsyncSession, version_id: uuid.UUID, *, tenant_id: uuid.UUID, by: uuid.UUID) -> Any:
    """What `POST /content-versions/{id}/publish` does: B02 validation, blocks as rows, then the freeze."""
    existing = await get_content_version(session, version_id)
    if existing is None:
        raise LookupError("content version not found")
    refs = collect_asset_references(blocks_from_json(existing.blocks))
    catalog = await load_asset_catalog(session, refs)

    def validator(state: Any) -> Any:
        return validate_content_version(state, asset_catalog=catalog)

    own = [uuid.UUID(k) for k, entry in catalog.items() if entry.tenant_id == str(tenant_id)]
    if existing.status == "DRAFT" and not existing.is_immutable:
        await materialize_version_blocks(
            session, tenant_id=tenant_id, version_id=existing.id, blocks=blocks_from_json(existing.blocks)
        )
    return await publish_version(
        session, version_id, published_by=by, validator=validator, own_asset_ids=own, correlation_id=CORRELATION
    )


async def promote_legacy_documents(
    tenant_id: uuid.UUID, approver: uuid.UUID | None, *, dry_run: bool
) -> dict[str, Any]:
    async def candidates(session: AsyncSession) -> list[Any]:
        return await _rows(session, LEGACY_DOCUMENTS_SQL, t=tenant_id, rights=list(CLEARED_RIGHTS))

    rows = await _in_tenant(tenant_id, candidates, dry_run=False)
    report: dict[str, Any] = {"eligible": len(rows), "published": [], "blocked": []}
    if approver is None:
        report["skipped"] = "no TENANT_ADMIN / ADMIN membership in the tenant to sign the publication"
        return report
    for item_id, slug, vid in rows:
        if vid is None:
            report["blocked"].append({"slug": slug, "reason": "NO_DRAFT_VERSION"})
            continue

        async def work(session: AsyncSession, version_id: uuid.UUID = vid) -> Any:
            return await _publish_content(session, version_id, tenant_id=tenant_id, by=approver)

        try:
            await _in_tenant(tenant_id, work, dry_run=dry_run)
            report["published"].append({"slug": slug, "content_item_id": str(item_id)})
        except Exception as exc:  # noqa: BLE001
            report["blocked"].append({"slug": slug, "reason": _reason(exc)})
    return report


# --- 5. crawler review list (read only) ------------------------------------------------------------------------------

CRAWLER_SQL = """
SELECT q.id, q.stable_code, q.item_type, subltree(n.code_path, 0, 1)::text AS subject,
       v.options_json, a.answer_schema, a.rationale_json
FROM questions q
JOIN LATERAL (SELECT * FROM question_versions v WHERE v.question_id = q.id ORDER BY v.version_no DESC LIMIT 1) v
  ON TRUE
LEFT JOIN question_version_answers a ON a.question_version_id = v.id
LEFT JOIN taxonomy_nodes n ON n.id = q.primary_taxonomy_node_id
WHERE q.tenant_id = :t AND q.stable_code LIKE 'CRW-%' AND q.publication_status = 'DRAFT'
"""


def crawler_rejection(item_type: str, options: Any, answer: Any, rationale: Any) -> str | None:
    """Why a crawled question is not a good review candidate, or None. Answers are read here, never output."""
    options = options if isinstance(options, list) else []
    answer = answer if isinstance(answer, dict) else None
    rationale = rationale if isinstance(rationale, dict) else {}
    if answer is None:
        return "NO_ANSWER"
    steps = rationale.get("solution_steps")
    if not isinstance(steps, str) or len(steps.strip()) < 20:
        return "NO_SOLUTION_STEPS"
    if str(rationale.get("numeric_check") or "").upper() == "MISMATCH":
        return "SYMPY_MISMATCH"
    if rationale.get("needs_review"):
        return "FLAGGED_NEEDS_REVIEW"
    dicts = [o for o in options if isinstance(o, dict)]
    texts = [str(o.get("text") or o.get("content") or "").strip() for o in dicts]
    keys = {str(o.get("key") or "").upper() for o in dicts}
    if item_type in ("SINGLE_CHOICE", "MULTIPLE_SELECT"):
        if len(texts) < 4 or not all(texts) or len(set(texts)) < len(texts):
            return "INVALID_OPTIONS"
        if item_type == "SINGLE_CHOICE" and str(answer.get("correct_option") or "").upper() not in keys:
            return "KEY_NOT_AN_OPTION"
    elif item_type == "CLUSTER_TRUE_FALSE":
        statements = answer.get("statements")
        if not isinstance(statements, dict) or len(statements) != 4:
            return "INVALID_STATEMENTS"
    elif item_type == "SHORT_NUMERIC":
        if not str(answer.get("value") or "").strip():
            return "NO_NUMERIC_VALUE"
        if str(rationale.get("numeric_check") or "").upper() not in ("", "MATCH"):
            return "SYMPY_NOT_CONFIRMED"
    else:
        return f"UNSUPPORTED_TYPE:{item_type}"
    return None


async def crawler_review_list(tenant_id: uuid.UUID, limit: int) -> dict[str, Any]:
    async def work(session: AsyncSession) -> list[Any]:
        return await _rows(session, CRAWLER_SQL, t=tenant_id)

    rows = await _in_tenant(tenant_id, work, dry_run=True)  # read only: always rolled back
    rejected: Counter[str] = Counter()
    good: list[dict[str, Any]] = []
    for qid, code, item_type, subject, options, answer, rationale in rows:
        reason = crawler_rejection(item_type, options, answer, rationale)
        if reason:
            rejected[reason] += 1
        else:
            good.append({"question_id": str(qid), "stable_code": code, "item_type": item_type, "subject": subject})

    def rank(entry: dict[str, Any]) -> tuple[int, str]:
        subject = (entry["subject"] or "").upper()
        return (PRIORITY_SUBJECTS.index(subject) if subject in PRIORITY_SUBJECTS else len(PRIORITY_SUBJECTS), subject)

    good.sort(key=rank)
    return {
        "scanned": len(rows),
        "good_candidates": len(good),
        "rejected": dict(rejected.most_common()),
        "by_subject": dict(Counter((g["subject"] or "UNKNOWN") for g in good).most_common()),
        "review_list": good[:limit],
        "note": "nothing was changed: these questions need a human review and a rights decision before publishing",
    }


# --- 6. search index -------------------------------------------------------------------------------------------------

CONTENT_TO_INDEX_SQL = """
SELECT i.id, i.visibility_scope, v.title, v.summary_md, v.blocks_json, n.code_path::text
FROM content_items i
JOIN content_versions v ON v.id = i.current_version_id
LEFT JOIN taxonomy_nodes n ON n.id = i.primary_taxonomy_node_id
WHERE i.tenant_id = :t AND i.publication_status = 'PUBLISHED'
"""
ASSESSMENTS_TO_INDEX_SQL = """
SELECT id, visibility_scope, title, subject_code, grade_band, exam_type_code
FROM assessments WHERE tenant_id = :t AND publication_status = 'PUBLISHED'
"""
_SEARCH_SCOPES = ("TENANT_PRIVATE", "SYSTEM_PUBLIC", "SHARED_PARTNER")


def blocks_plain_text(summary: str | None, blocks: Any) -> str:
    parts = [summary or ""]
    for block in blocks if isinstance(blocks, list) else []:
        payload = (block or {}).get("payload_json") if isinstance(block, dict) else None
        source = payload if isinstance(payload, dict) else block if isinstance(block, dict) else {}
        for key in ("title", "markdown", "text", "content", "latex", "solution_md"):
            if isinstance(source.get(key), str):
                parts.append(source[key])
        if isinstance(source.get("steps"), list):
            parts += [s for s in source["steps"] if isinstance(s, str)]
    return "\n".join(p.strip() for p in parts if p and p.strip())[:20000]


async def sync_search(tenant_ids: list[uuid.UUID], *, dry_run: bool) -> dict[str, Any]:
    report: dict[str, Any] = {}
    for tenant_id in tenant_ids:

        async def work(session: AsyncSession, tenant: uuid.UUID = tenant_id) -> dict[str, int]:
            counts = {"content": 0, "assessments": 0, "skipped": 0}
            for item_id, scope, title, summary, blocks, path in await _rows(session, CONTENT_TO_INDEX_SQL, t=tenant):
                if not (title or "").strip() or scope not in _SEARCH_SCOPES:
                    counts["skipped"] += 1
                    continue
                await upsert_search_document(
                    session, tenant_id=tenant, doc_type="CONTENT", entity_id=item_id, title=title,
                    body_plain=blocks_plain_text(summary, blocks), visibility_scope=scope, taxonomy_path=path,
                )  # fmt: skip
                counts["content"] += 1
            assessments = await _rows(session, ASSESSMENTS_TO_INDEX_SQL, t=tenant)
            for aid, scope, title, subject, grade, exam_type in assessments:
                if not (title or "").strip() or scope not in _SEARCH_SCOPES:
                    counts["skipped"] += 1
                    continue
                await upsert_search_document(
                    session, tenant_id=tenant, doc_type="ASSESSMENT", entity_id=aid, title=title,
                    body_plain=f"{title}\n{subject} {grade} {exam_type}", visibility_scope=scope,
                    subject_code=subject, grade_band=grade,
                )  # fmt: skip
                counts["assessments"] += 1
            return counts

        report[str(tenant_id)] = await _in_tenant(tenant_id, work, dry_run=dry_run)
    return report


# --- the run ---------------------------------------------------------------------------------------------------------


def _reason(exc: Exception) -> str:
    codes = getattr(exc, "codes", None)
    code = getattr(exc, "code", None)
    label = type(exc).__name__ + (f":{','.join(codes)}" if codes else f":{code}" if code else "")
    return f"{label} {str(exc)[:200]}".strip()


def _jsonable(value: Any) -> Any:
    return json.loads(json.dumps(value, default=str, ensure_ascii=False))


async def run(args: argparse.Namespace) -> dict[str, Any]:
    started = datetime.now(UTC).isoformat()
    report: dict[str, Any] = {"dry_run": args.dry_run, "target_tenant": args.target_tenant, "started_at": started}
    if not args.skip_curriculum:
        report["curriculum"] = await seed_curriculum(dry_run=args.dry_run)
    plan = plan_teacher_accounts(args.teachers, args.learners, args.domain)
    report["accounts"] = await seed_accounts(
        tenant_slug=args.target_tenant,
        tenant_name=args.tenant_name,
        plan=plan,
        out=None if args.accounts_out is None else Path(args.accounts_out),
        papers=not args.no_papers,
        dry_run=args.dry_run,
    )
    tenant_id = await resolve_tenant(args.target_tenant)
    if tenant_id is None:
        report["error"] = f"tenant {args.target_tenant!r} does not exist (run without --dry-run to create it)"
        return report
    report["tenant_id"] = str(tenant_id)
    approver = await find_approver(tenant_id)
    report["approver_found"] = approver is not None
    report["legacy_questions"] = await promote_legacy_questions(tenant_id, approver, dry_run=args.dry_run)
    report["legacy_documents"] = await promote_legacy_documents(tenant_id, approver, dry_run=args.dry_run)
    report["crawler_review"] = await crawler_review_list(tenant_id, args.publish_crawler_limit)
    tenants = [SYSTEM_PUBLIC_TENANT_ID] + ([tenant_id] if tenant_id != SYSTEM_PUBLIC_TENANT_ID else [])
    report["search_index"] = await sync_search(tenants, dry_run=args.dry_run)
    report["finished_at"] = datetime.now(UTC).isoformat()
    return _jsonable(report)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Accounts, curriculum, published sources and search index for a pilot.")
    p.add_argument("--dry-run", action="store_true", help="roll every database step back; plan the accounts only")
    p.add_argument("--target-tenant", default=DEFAULT_TENANT, help=f"tenant slug (default: {DEFAULT_TENANT})")
    p.add_argument("--tenant-name", default="H2Edu — Pilot giáo viên")
    p.add_argument(
        "--accounts-out",
        help="CSV for the logins (owner-only, contains passwords); without it no account or class is created",
    )
    p.add_argument("--teachers", type=int, default=15)
    p.add_argument("--learners", type=int, default=3)
    p.add_argument("--domain", default=DEFAULT_DOMAIN, help="e-mail domain of gv01..gvNN (default: h2edu.vn)")
    p.add_argument("--no-papers", action="store_true", help="no sample papers, classes or assignments")
    p.add_argument("--skip-curriculum", action="store_true")
    p.add_argument(
        "--publish-crawler-limit",
        type=int,
        default=5000,
        help="at most this many crawled questions in the REVIEW LIST of the report (none is published)",
    )
    p.add_argument("--json-out", help="also write the report to this JSON file")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.publish_crawler_limit < 0 or args.teachers < 0 or args.learners < 0:
        print("limits and counts must be >= 0", file=sys.stderr)
        return 2
    report = asyncio.run(run(args))
    payload = json.dumps(report, indent=2, ensure_ascii=False)
    if args.json_out:
        Path(args.json_out).write_text(payload, encoding="utf-8")
    print(payload)
    return 1 if "error" in report else 0


if __name__ == "__main__":
    raise SystemExit(main())
