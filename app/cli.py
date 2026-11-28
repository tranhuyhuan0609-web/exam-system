"""Management commands (run as the database owner, the role the migrations use).

    python -m app.cli create-admin --tenant my-school --email admin@example.com --name "Admin"
    python -m app.cli create-admin --tenant my-school --tenant-name "My School" --email admin@example.com

`create-admin` makes a TENANT_ADMIN of a school: the account goes through the F04 privacy module
(`privacy.public.enroll_member`: e-mail only as a blind index and inside the crypto-shredded PII, bcrypt hash), so it
signs in with `POST /api/v1/auth/login` like any other member. The school must exist, or `--tenant-name` creates it.
An e-mail that already has an account gets the membership and keeps its password.

    python -m app.cli run-nightly-harvest [--apply] [--steps drive,crawl,dedup] [--tenant h2edu-demo] [--limit 50]
    python -m app.cli pilot-preflight [--tenant h2edu-demo] [--json-out preflight.json]
    python -m app.cli run-content-gate [--tenant h2edu-demo] [--limit 500] [--apply] [--json-out gate.json]
    python -m app.cli promote-public [--source-tenant h2edu-demo] [--apply --audit-reason "..."] [--clear-for-public X]
    python -m app.cli seed-k12 [--all-k12 | --grades 6-12 --subjects MATH,ENG] [--series kntt,ctst,canh-dieu] [--apply]
    python -m app.cli revive-archived [--tenant h2edu-demo] [--subject HOA_HOC_10,TIENG_ANH_9] [--limit N] [--apply]
    python -m app.cli publish-public-papers [--questions 20] [--per-book 2] [--apply]
    python -m app.cli reindex-search [--tenant system-public] [--apply]

`run-nightly-harvest` runs the drive, crawl and dedup steps into the DRAFT bank (a dry run unless `--apply`); it never
publishes. `pilot-preflight` is the health check before the pilot teachers are invited (exit 0 ok, 1 warnings).
"""

from __future__ import annotations

import argparse
import asyncio
import getpass
import json
import re
import sys
import uuid
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from sqlalchemy import text

from app.config import get_settings
from app.db import engine
from app.domain.k12_other_books_data import BOOK_SERIES
from app.infrastructure.ai_solver import AiSolver
from app.modules.assembly.public import publish_public_papers
from app.modules.crawler.public import process_crawl_queue_once, start_site_crawl
from app.modules.curriculum.public import (
    DEFAULT_K12_GRADES,
    DEFAULT_K12_SUBJECTS,
    seed_k12_catalog,
    seed_other_series,
    select_k12_books,
)
from app.modules.dedup.public import match_question_candidate
from app.modules.drive_sync.public import (
    ALL_DRIVE_ROOTS,
    THPT_EXAM_ROOTS,
    THPT_PRIORITY_ROOTS,
    THPT_TOPIC_ROOTS,
    fetch_and_ingest_folder,
    ingest_thpt_subject,
)
from app.modules.privacy.public import (
    MembershipConflictError,
    TenantConflictError,
    blind_index_pepper,
    create_tenant,
    enroll_member,
    key_service,
)
from app.modules.quality.public import (
    GATE_08_MIN_RATE,
    SympyEvalReport,
    evaluate_stored_expressions,
    load_stored_expressions,
    run_content_gate_batch,
    run_flow2_batch_from_db,
    run_flow2_kafka_once,
    verify_numeric_answer,
)
from app.modules.questions.public import (
    crawler_root_to_book_slug,
    default_numeric_checker,
    revive_archived_questions,
)
from app.modules.search.public import reindex_tenant
from app.modules.taxonomy.public import get_node_by_code
from app.ops.telegram_notify import send_telegram_message
from app.platform.models import SYSTEM_PUBLIC_TENANT_ID
from app.platform.passwords import hash_password, normalize_email, password_problem
from app.platform.tenancy import DbRole, active_tenant_ids, tenant_transaction
from app.public_promotion import run_public_promotion


class _NeedsPassword(Exception):
    """Rolls the enrolment back: a new account without a password."""


ADMIN_ROLES = ("TENANT_ADMIN",)
ADMIN_TIER = "SCHOOL_ENTERPRISE"


async def create_admin(
    *, tenant_slug: str, email: str, name: str, password: str | None, tenant_name: str | None = None
) -> int:
    """Enrol `email` as TENANT_ADMIN of the school `tenant_slug`; returns a process exit code."""
    clean_email = normalize_email(email)
    if "@" not in clean_email:
        print(f"Error: {email!r} is not an e-mail address.", file=sys.stderr)
        return 1
    if password is not None and (problem := password_problem(password)):
        print(f"Error: {problem}", file=sys.stderr)
        return 1
    slug = tenant_slug.strip().lower()

    async with tenant_transaction(SYSTEM_PUBLIC_TENANT_ID) as session:
        tenant_id = (await session.execute(text("SELECT id FROM tenants WHERE slug = :s"), {"s": slug})).scalar()
        if tenant_id is None:
            if not tenant_name:
                print(f"Error: no school {slug!r}; pass --tenant-name to create it.", file=sys.stderr)
                return 1
            try:
                tenant_id = (await create_tenant(session, slug=slug, name=tenant_name)).id
            except TenantConflictError as exc:
                print(f"Error: {exc}", file=sys.stderr)
                return 1
            print(f"School {slug!r} created.")

    settings = get_settings()
    try:
        async with tenant_transaction(tenant_id) as session:
            result = await enroll_member(
                session,
                tenant_id=tenant_id,
                email=clean_email,
                pepper=blind_index_pepper(settings.secret_key, settings.blind_index_pepper),
                keys=key_service(),
                today=datetime.now(UTC).date(),
                display_name=name,
                pseudonym_handle=name,
                roles=ADMIN_ROLES,
                entitlement_tier=ADMIN_TIER,
                password_hash=hash_password(password) if password is not None else None,
            )
            if result.user_created and password is None:  # nobody could sign in to it: undo the whole enrolment
                raise _NeedsPassword
    except _NeedsPassword:
        print("Error: a new account needs a password (--password, or run it in a terminal).", file=sys.stderr)
        return 1
    except MembershipConflictError:
        print(f"Error: {clean_email} is already a member of {slug!r}.", file=sys.stderr)
        return 1
    if result.user_created:
        print(f"Admin {clean_email} created in {slug!r} (TENANT_ADMIN).")
    else:
        print(f"{clean_email} already had an account: made TENANT_ADMIN of {slug!r}, password unchanged.")
    return 0


# --- pilot operations: nightly harvest and pre-flight --------------------------------------------------------------

DEFAULT_PILOT_TENANT = "h2edu-demo"
NIGHTLY_STEPS = ("drive", "crawl", "dedup")
DEFAULT_LIMIT = 50
_SECRET_IN_TEXT = re.compile(r"(?i)\b(key|token|api_key|apikey|access_token|authorization)=([^&\s'\"]+)")


def lite_first(models: str) -> str:
    """`a,b-lite,c` -> `b-lite,a,c`: the Flash-Lite models first, the rest in their configured order."""
    names = [m.strip() for m in models.split(",") if m.strip()]
    return ",".join(sorted(names, key=lambda m: 0 if "lite" in m.lower() else 1))


def _solver() -> AiSolver:
    """The solver the V11.3 jobs share (SymPy sandbox as the numeric cross-check); built only when a step writes."""
    return AiSolver(numeric_checker=verify_numeric_answer)


def _safe_error(exc: BaseException) -> str:
    """One line about a failure, with nothing that looks like a credential (an httpx error carries the URL, and a
    Drive API key travels in it)."""
    settings = get_settings()
    secrets = [*settings.gemini_api_key_list, *settings.groq_api_key_list, settings.openrouter_api_key]
    message = f"{type(exc).__name__}: {exc}"
    for secret in filter(None, secrets):
        message = message.replace(secret, "***")
    return _SECRET_IN_TEXT.sub(lambda m: f"{m.group(1)}=***", message)[:300]


async def _tenant_id_by_slug(slug: str) -> uuid.UUID | None:
    async with tenant_transaction(SYSTEM_PUBLIC_TENANT_ID) as session:
        found = await session.execute(text("SELECT id FROM tenants WHERE slug = :s"), {"s": slug.strip().lower()})
        return found.scalar()


async def _operator_user(tenant_id: uuid.UUID, explicit: uuid.UUID | None) -> uuid.UUID | None:
    """Who the harvest's imports are recorded under: `explicit` when it is a member, else the school's admin."""
    async with tenant_transaction(tenant_id, role=DbRole.APP_RW) as session:
        row = (
            await session.execute(
                text(
                    "SELECT user_id FROM memberships WHERE tenant_id = :t AND status = 'ACTIVE' AND left_at IS NULL "
                    "AND (CAST(:u AS uuid) IS NULL OR user_id = CAST(:u AS uuid)) "
                    "ORDER BY ('TENANT_ADMIN' = ANY(roles)) DESC, created_at, user_id LIMIT 1"
                ),
                {"t": tenant_id, "u": str(explicit) if explicit else None},
            )
        ).scalar()
    return row


@dataclass(slots=True)
class _Harvest:
    tenant_id: uuid.UUID
    apply: bool
    limit: int
    operator_id: uuid.UUID | None
    drive_connection: uuid.UUID | None = None
    drive_folder: str | None = None
    drive_mode: str = "AUTO"


async def _step_drive(ctx: _Harvest) -> dict[str, Any]:
    if not ctx.drive_folder:
        return {"status": "SKIPPED", "reason": "DRIVE_FOLDER_NOT_CONFIGURED (pass --drive-folder)"}
    async with tenant_transaction(ctx.tenant_id, role=DbRole.APP_RW) as session:
        rows = (
            (
                await session.execute(
                    text(
                        "SELECT id FROM source_connections WHERE tenant_id = :t AND status = 'CONNECTED' "
                        "AND (CAST(:c AS uuid) IS NULL OR id = CAST(:c AS uuid)) ORDER BY id"
                    ),
                    {"t": ctx.tenant_id, "c": str(ctx.drive_connection) if ctx.drive_connection else None},
                )
            )
            .scalars()
            .all()
        )
    if not rows:
        return {"status": "SKIPPED", "reason": "NO_CONNECTED_DRIVE_CONNECTION"}
    if len(rows) > 1:
        return {"status": "SKIPPED", "reason": "SEVERAL_DRIVE_CONNECTIONS (pass --drive-connection)"}
    max_files = max(1, min(ctx.limit, 50))
    base = {"connection_id": str(rows[0]), "folder_id": ctx.drive_folder, "max_files": max_files}
    if not ctx.apply:
        return {"status": "DRY_RUN", **base}
    if ctx.operator_id is None:
        return {"status": "SKIPPED", "reason": "NO_OPERATOR_USER", **base}
    result = await fetch_and_ingest_folder(
        tenant_id=ctx.tenant_id, connection_id=rows[0], folder_id=ctx.drive_folder, created_by=ctx.operator_id,
        solver=_solver(), mode=ctx.drive_mode, max_files=max_files,
    )  # fmt: skip
    kinds = Counter(f.kind for f in result.files)
    return {
        "status": "OK", **base, "listed": result.listed, "exam_files": kinds["EXAM"], "documents": kinds["DOCUMENT"],
        "skipped_files": kinds["SKIPPED"], "created_questions": result.created_question_count,
        "duplicate_questions": sum(len(f.duplicate_question_ids) for f in result.files),
        "unresolved_questions": sum(f.unresolved_questions for f in result.files),
    }  # fmt: skip


async def _step_crawl(ctx: _Harvest) -> dict[str, Any]:
    async with tenant_transaction(ctx.tenant_id, role=DbRole.APP_RW) as session:
        sources = (
            await session.execute(
                text(
                    "SELECT s.id, s.name, (SELECT count(*) FROM crawl_urls u WHERE u.source_id = s.id "
                    "AND u.tenant_id = s.tenant_id AND u.status = 'PENDING') AS pending FROM sources s "
                    "WHERE s.tenant_id = :t AND s.source_type = 'WEB_CRAWLER' AND s.policy_status = 'ACTIVE' "
                    "ORDER BY s.id"
                ),
                {"t": ctx.tenant_id},
            )
        ).all()
    if not sources:
        return {"status": "SKIPPED", "reason": "NO_ACTIVE_CRAWLER_SOURCE"}
    listing = [{"source_id": str(s.id), "name": s.name, "pending_urls": int(s.pending)} for s in sources]
    if not ctx.apply:
        return {"status": "DRY_RUN", "sources": listing, "pending_urls": sum(s["pending_urls"] for s in listing)}
    if ctx.operator_id is None:
        return {"status": "SKIPPED", "reason": "NO_OPERATOR_USER", "sources": listing}
    seeded: list[dict[str, Any]] = []
    for src in sources:  # one source failing must not stop the others
        try:
            queued = await start_site_crawl(tenant_id=ctx.tenant_id, source_id=src.id, requested_by=ctx.operator_id)
            seeded.append({"source_id": str(src.id), "seeds_queued": len(queued)})
        except Exception as exc:
            seeded.append({"source_id": str(src.id), "error": _safe_error(exc)})
    stats = await process_crawl_queue_once(ctx.tenant_id, _solver(), requested_by=ctx.operator_id, limit=ctx.limit)
    failed_sources = [s for s in seeded if "error" in s]
    return {
        "status": "PARTIAL" if failed_sources else "OK", "sources": seeded, "listings": stats.listings,
        "details": stats.details, "queued": stats.queued, "questions_created": stats.questions_created,
        "failed": stats.failed, "deferred": stats.deferred,
        "errors": [_safe_error(Exception(e)) for e in stats.errors[:20]],
    }  # fmt: skip


def _stem_and_options(payload: dict[str, Any] | None) -> tuple[str, list[str]]:
    data = payload or {}
    stem = str(data.get("stem_md") or data.get("stem") or data.get("prompt") or "")
    raw = data.get("options_md") or data.get("options") or ()
    options = [
        str(o.get("content_md") or o.get("text") or o.get("label") or "") if isinstance(o, dict) else str(o)
        for o in (raw if isinstance(raw, list) else ())
    ]
    return stem, options


async def _step_dedup(ctx: _Harvest) -> dict[str, Any]:
    """Opens PENDING_REVIEW duplicate clusters for the candidates not yet compared; a person decides them (A08)."""
    count_sql = (
        "SELECT count(*) FROM question_candidates WHERE tenant_id = :t AND duplicate_cluster_id IS NULL "
        "AND candidate_status = 'NEEDS_REVIEW'"
    )
    async with tenant_transaction(ctx.tenant_id, role=DbRole.APP_RW) as session:
        total = int((await session.execute(text(count_sql), {"t": ctx.tenant_id})).scalar_one())
        if not ctx.apply:
            return {"status": "DRY_RUN", "unclustered_candidates": total, "would_scan": min(total, ctx.limit)}
        rows = (
            await session.execute(
                text(
                    "SELECT id, payload_json FROM question_candidates WHERE tenant_id = :t "
                    "AND duplicate_cluster_id IS NULL AND candidate_status = 'NEEDS_REVIEW' "
                    "ORDER BY created_at, id LIMIT :n"
                ),
                {"t": ctx.tenant_id, "n": ctx.limit},
            )
        ).all()
        clusters: set[uuid.UUID] = set()
        matched = skipped = 0
        errors: list[str] = []
        for row in rows:
            stem, options = _stem_and_options(row.payload_json)
            try:
                async with session.begin_nested():
                    result = await match_question_candidate(
                        session, tenant_id=ctx.tenant_id, stem_md=stem, options_md=options, candidate_id=row.id,
                        correlation_id="nightly-harvest",
                    )  # fmt: skip
            except Exception as exc:
                skipped += 1
                errors.append(f"{row.id}: {_safe_error(exc)}")
                continue
            if result.cluster is not None:
                matched += 1
                clusters.add(result.cluster.id)
    return {
        "status": "PARTIAL" if errors else "OK", "unclustered_before": total, "scanned": len(rows),
        "matched": matched, "distinct_clusters": len(clusters), "skipped": skipped, "errors": errors[:20],
    }  # fmt: skip


_STEP_FUNCTIONS = {"drive": _step_drive, "crawl": _step_crawl, "dedup": _step_dedup}


async def run_nightly_harvest(
    *,
    tenant_slug: str,
    steps: Sequence[str] = NIGHTLY_STEPS,
    apply: bool = False,
    limit: int = DEFAULT_LIMIT,
    operator_user_id: uuid.UUID | None = None,
    drive_connection: uuid.UUID | None = None,
    drive_folder: str | None = None,
    drive_mode: str = "AUTO",
) -> dict[str, Any]:
    """Drive -> crawl -> dedup, each in its own try/except. Everything it writes is a DRAFT (the sources are imported as
    drafts and the duplicate clusters wait for a reviewer): it never publishes and never touches the A09 gate."""
    started = datetime.now(UTC)
    report: dict[str, Any] = {
        "mode": "apply" if apply else "dry-run", "tenant": tenant_slug, "limit": limit, "steps": {},
        "policy": "DRAFT_ONLY: no question is published, the A09 gate is untouched", "ok": False,
        "started_at": started.isoformat(),
    }  # fmt: skip
    tenant_id = await _tenant_id_by_slug(tenant_slug)
    if tenant_id is None:
        report["error"] = f"NO_SUCH_TENANT: {tenant_slug!r}"
        return report
    operator = await _operator_user(tenant_id, operator_user_id) if apply else None
    ctx = _Harvest(tenant_id, apply, limit, operator, drive_connection, drive_folder, drive_mode)
    for name in steps:
        try:
            report["steps"][name] = await _STEP_FUNCTIONS[name](ctx)
        except Exception as exc:  # a step's failure is its own entry, the next step still runs
            report["steps"][name] = {"status": "ERROR", "error": _safe_error(exc)}
    report["ok"] = all(s["status"] not in ("ERROR", "PARTIAL") for s in report["steps"].values())
    report["finished_at"] = datetime.now(UTC).isoformat()
    return report


async def _check_redis() -> str | None:
    """None when Redis answers a PING, else a short reason (the URL, which may hold a password, is never shown)."""
    try:
        from redis.asyncio import from_url

        client = from_url(get_settings().redis_url, socket_connect_timeout=2, socket_timeout=2)
        try:
            await client.ping()
        finally:
            await client.aclose()
    except Exception as exc:
        return type(exc).__name__
    return None


def _subject_of(root: str | None) -> str:
    if not root:
        return "no topic"
    return re.sub(r"_(10|11|12)$", "", re.sub(r"^ON_THI_THPT_", "", root))


async def _scalar(session: Any, sql: str, **params: Any) -> int:
    return int((await session.execute(text(sql), params)).scalar_one())


async def pilot_preflight(
    *, tenant_slug: str = DEFAULT_PILOT_TENANT, min_teachers: int = 15, min_published: int = 1
) -> dict[str, Any]:
    """A health check before the pilot teachers are invited. Only counts and names leave it, never a key."""
    settings = get_settings()
    warnings: list[str] = []
    gemini, groq = len(settings.gemini_api_key_list), len(settings.groq_api_key_list)
    openrouter = 1 if settings.openrouter_api_key.strip() else 0
    checks: dict[str, Any] = {"ai_keys": {"gemini": gemini, "groq": groq, "openrouter": openrouter}}
    if gemini == 0:
        warnings.append("GEMINI_API_KEYS: no Gemini key is configured")
    if groq + openrouter == 0:
        warnings.append("AI fallback: neither GROQ_API_KEY nor OPENROUTER_API_KEY is configured")

    reason = await _check_redis()
    checks["redis"] = "ok" if reason is None else f"unreachable ({reason})"
    if reason is not None:
        warnings.append(f"Redis is unreachable ({reason}): the public-paper cache and the broker are down")

    try:
        tenant_id = await _tenant_id_by_slug(tenant_slug)
        checks["postgres"] = "ok"
    except Exception as exc:
        checks["postgres"] = f"unreachable ({type(exc).__name__})"
        warnings.append(f"PostgreSQL is unreachable ({type(exc).__name__})")
        return {"ok": False, "tenant": tenant_slug, "checks": checks, "warnings": warnings}
    if tenant_id is None:
        warnings.append(f"pilot tenant {tenant_slug!r} does not exist")
        return {"ok": False, "tenant": tenant_slug, "checks": checks, "warnings": warnings}

    async with tenant_transaction(tenant_id, role=DbRole.APP_RW) as session:
        teachers = await _scalar(
            session,
            "SELECT count(*) FROM memberships WHERE tenant_id = :t AND status = 'ACTIVE' AND left_at IS NULL "
            "AND 'TEACHER' = ANY(roles)",
            t=tenant_id,
        )
        by_subject: Counter[str] = Counter()
        rows = await session.execute(
            text(
                "SELECT subltree(n.code_path, 0, 1)::text, count(*) FROM questions q "
                "LEFT JOIN taxonomy_nodes n ON n.id = q.primary_taxonomy_node_id "
                "WHERE q.tenant_id = :t AND q.publication_status = 'PUBLISHED' GROUP BY 1"
            ),
            {"t": tenant_id},
        )
        for root, n in rows.all():
            by_subject[_subject_of(root)] += int(n)
    async with tenant_transaction(SYSTEM_PUBLIC_TENANT_ID, role=DbRole.APP_RW) as session:
        system_public = await _scalar(
            session,
            "SELECT count(*) FROM questions WHERE tenant_id = :t AND visibility_scope = 'SYSTEM_PUBLIC' "
            "AND publication_status = 'PUBLISHED'",
            t=SYSTEM_PUBLIC_TENANT_ID,
        )
    published = sum(by_subject.values())
    checks |= {
        "pilot_teachers": teachers, "pilot_published_questions": published,
        "pilot_published_by_subject": dict(by_subject.most_common()), "system_public_questions": system_public,
    }  # fmt: skip
    if teachers < min_teachers:
        warnings.append(f"pilot teachers: {teachers} account(s), expected at least {min_teachers}")
    if published < min_published:
        warnings.append(f"pilot bank: {published} PUBLISHED question(s), expected at least {min_published}")
    if system_public == 0:
        warnings.append("SYSTEM_PUBLIC: no public question is PUBLISHED (the SEO pages are empty)")
    return {"ok": not warnings, "tenant": tenant_slug, "checks": checks, "warnings": warnings}


def _emit(report: dict[str, Any], json_out: str | None) -> None:
    body = json.dumps(report, ensure_ascii=False, indent=2, default=str)
    print(body)
    if json_out:
        Path(json_out).write_text(body + "\n", encoding="utf-8")


def _add_ops_parsers(sub: Any) -> None:
    p = sub.add_parser("run-nightly-harvest", help="Drive -> crawl -> dedup into the DRAFT bank (dry-run by default)")
    p.add_argument("--apply", action="store_true", help="write to the database (default: dry-run, writes nothing)")
    p.add_argument("--dry-run", action="store_true", help="the default; kept for explicitness")
    p.add_argument("--steps", default=",".join(NIGHTLY_STEPS), help="comma list of: " + ", ".join(NIGHTLY_STEPS))
    p.add_argument("--tenant", default=DEFAULT_PILOT_TENANT, help="slug of the school (default: the pilot tenant)")
    p.add_argument("--limit", type=int, default=DEFAULT_LIMIT, help="work items per step (files / URLs / candidates)")
    p.add_argument("--operator-user-id", type=uuid.UUID, help="member the imports are recorded under (default: admin)")
    p.add_argument("--drive-connection", type=uuid.UUID, help="source_connections id (default: the only one)")
    p.add_argument("--drive-folder", help="Drive folder id to ingest (the drive step is skipped without it)")
    p.add_argument("--drive-mode", default="AUTO", help="ingest mode of the Drive step")
    p.add_argument("--json-out", help="also write the JSON summary to this file")
    q = sub.add_parser(
        "pilot-preflight", help="Health check before inviting the pilot teachers (exit 0 ok, 1 warnings)"
    )
    q.add_argument("--tenant", default=DEFAULT_PILOT_TENANT)
    q.add_argument("--min-teachers", type=int, default=15)
    q.add_argument("--min-published", type=int, default=1)
    q.add_argument("--json-out")

    t = sub.add_parser(
        "ingest-thpt", help="Ingest public THPT Drive subjects (Toán/Vật lí 10-12 first) into DRAFT bank + library"
    )
    t.add_argument(
        "--subjects",
        default=",".join(THPT_PRIORITY_ROOTS),
        help="comma list of topic roots: " + ", ".join([*THPT_PRIORITY_ROOTS, *THPT_TOPIC_ROOTS])
        + "; or exam banks (named papers): " + ", ".join(THPT_EXAM_ROOTS) + "; or ALL_EXAMS / ALL_TOPICS",
    )
    t.add_argument("--tenant", default=DEFAULT_PILOT_TENANT)
    t.add_argument("--apply", action="store_true", help="write to the database (default: dry-run)")
    t.add_argument("--max-units", type=int, help="limit planned file units per subject")
    t.add_argument("--max-new-units", type=int, help="limit newly processed (non-already-ingested) units per subject")
    t.add_argument("--max-questions", type=int, help="limit questions extracted per file")
    t.add_argument("--max-depth", type=int, default=6, help="Drive folder recursion depth (default: 6)")
    t.add_argument("--doc-roles", help="optional comma filter: THEORY,QUESTIONS,HYBRID,ANSWER_KEY")
    t.add_argument("--stop-on-429", action="store_true", help="stop a subject early if 2 consecutive files fail all AI")
    t.add_argument(
        "--school-only", action="store_true",
        help="exam banks: ingest only the school / So / Bo papers (skip review sets and the topic roots)",
    )  # fmt: skip
    t.add_argument(
        "--lite-first", action="store_true",
        help="bulk runs: try the cheaper Flash-Lite Gemini models before the others (higher free quota, lower price)",
    )  # fmt: skip
    t.add_argument("--notify-telegram", action="store_true", help="send summary report via Telegram Bot API")
    t.add_argument("--operator-user-id", type=uuid.UUID)
    t.add_argument("--json-out")

    cg = sub.add_parser(
        "run-content-gate",
        help="Content Gatekeeper: check DRAFT OWNED/ALLOWED_DERIVATIVE lessons and auto-publish (dry-run by default)",
    )
    cg.add_argument("--tenant", default=DEFAULT_PILOT_TENANT)
    cg.add_argument("--actor-id", type=uuid.UUID, help="member recorded as approver (default: GATEKEEPER_ACTOR_ID, "
                    "else the school's admin)")  # fmt: skip
    cg.add_argument("--limit", type=int, default=100, help="DRAFT items to evaluate (oldest first)")
    cg.add_argument("--apply", action="store_true", help="publish what passes (default: dry-run, writes nothing)")
    cg.add_argument("--dry-run", action="store_true", help="the default; kept for explicitness")
    cg.add_argument(
        "--visibility-scope", default="auto", choices=("auto", "SYSTEM_PUBLIC", "TENANT_PRIVATE"),
        help="auto: SYSTEM_PUBLIC for the system tenant, TENANT_PRIVATE for a school (RLS shares nothing else)",
    )  # fmt: skip
    cg.add_argument("--access-tier", default="FREE", choices=("FREE", "STUDENT_PRO", "TEACHER_PRO"))
    cg.add_argument("--json-out")

    pp = sub.add_parser(
        "promote-public",
        help="SEO Phase 0: copy clean published lessons (and cleared questions) to system-public (dry-run default)",
    )
    pp.add_argument("--source-tenant", default=DEFAULT_PILOT_TENANT, help="slug of the school the material comes from")
    pp.add_argument("--apply", action="store_true", help="write to the database (default: dry-run, writes nothing)")
    pp.add_argument("--dry-run", action="store_true", help="the default; kept for explicitness")
    pp.add_argument("--limit", type=int, help="sources evaluated per entity (default: all)")
    pp.add_argument("--entities", default="content,questions", help="comma list of: content, questions")
    pp.add_argument(
        "--clear-for-public", action="append", default=[], metavar="PREFIX",
        help="rights decision: promote questions (and non-rewritten ALLOWED_DERIVATIVE lessons) whose stable code, "
        "slug or Drive folder starts with PREFIX (repeatable); nothing is cleared by default",
    )  # fmt: skip
    pp.add_argument("--audit-reason", help="why the cleared material may be public (required with --apply)")
    pp.add_argument("--actor-id", type=uuid.UUID, help="member recorded as approver (default: GATEKEEPER_ACTOR_ID)")
    pp.add_argument("--json-out")

    sk = sub.add_parser(
        "seed-k12",
        help="Seed the SGK curricula into system-public: KNTT (PUBLISHED), CTST / Cánh diều (DRAFT); dry-run default",
    )
    sk.add_argument("--apply", action="store_true", help="write to the database (default: dry-run, rolled back)")
    sk.add_argument("--dry-run", action="store_true", help="the default; kept for explicitness")
    sk.add_argument("--all-k12", action="store_true", help="every subject of grades 1-12 (ignores --grades/--subjects)")
    sk.add_argument("--grades", help="e.g. 6-12 or 10,11,12 (default: 6-12)")
    sk.add_argument("--subjects", help="comma list of subject codes (default: the 12 THCS/THPT subjects)")
    sk.add_argument("--series", default="kntt,ctst,canh-dieu", help="comma list of: " + ", ".join(BOOK_SERIES))
    sk.add_argument("--json-out")

    sl = sub.add_parser(
        "seed-language",
        help="GĐ 2A: language frameworks (EN_THPT, IELTS_ACADEMIC, TOEIC_LR), their packs and the FREE public "
        "vocabulary decks (dry-run default)",
    )
    sl.add_argument("--apply", action="store_true", help="write to the database (default: dry-run, rolled back)")
    sl.add_argument("--dry-run", action="store_true", help="the default; kept for explicitness")
    sl.add_argument("--json-out")

    sh = sub.add_parser(
        "seed-higher-ed",
        help="ĐGNL HSA / V-ACT, ĐGTD TSA and Đại học đại cương: frameworks, scoring, topic trees, standard blueprint "
        "templates and vertical packs (idempotent; dry-run default)",
    )
    sh.add_argument("--apply", action="store_true", help="write to the database (default: dry-run, rolled back)")
    sh.add_argument("--dry-run", action="store_true", help="the default; kept for explicitness")
    sh.add_argument("--json-out")

    es = sub.add_parser(
        "eval-sympy",
        help="GATE-08: replay the stored solver expressions through the isolated SymPy sandbox and report the "
        "verification rate (read-only; Linux rlimits or a Windows Job Object)",
    )
    es.add_argument("--tenant", help="slug of one school (default: every ACTIVE tenant)")
    es.add_argument("--limit", type=int, default=5000, help="stored expressions read per tenant")
    es.add_argument("--concurrency", type=int, default=4, help="sandbox processes at once")
    es.add_argument("--min-rate", type=Decimal, default=GATE_08_MIN_RATE, help="pass mark (default: 0.95)")
    es.add_argument("--show-outcomes", action="store_true", help="list every expression's outcome in the JSON")
    es.add_argument("--json-out")

    ra = sub.add_parser(
        "revive-archived",
        help="ARCHIVED draft questions back to DRAFT for Flow 2 / Flow 3, filed under the canonical tree (dry-run)",
    )
    ra.add_argument("--tenant", default=DEFAULT_PILOT_TENANT)
    ra.add_argument("--subject", help="comma list of crawler roots, e.g. HOA_HOC_10,TIENG_ANH_9 (default: the Phase 1 "
                    "set: Hóa/Sinh 10-11, Tiếng Anh 6-10, Lịch sử 10-12, Địa lí 10, Toán 6-9)")  # fmt: skip
    ra.add_argument("--limit", type=int, help="questions revived per run (default: all candidates)")
    ra.add_argument("--apply", action="store_true", help="write to the database (default: dry-run)")
    ra.add_argument("--dry-run", action="store_true", help="the default; kept for explicitness")
    ra.add_argument("--json-out")

    pp2 = sub.add_parser(
        "publish-public-papers",
        help="Assemble and publish public practice papers per book from the public bank (dry-run default)",
    )
    pp2.add_argument("--questions", type=int, default=20, help="single-choice questions per paper")
    pp2.add_argument("--per-book", type=int, default=2, help="papers per book at most")
    pp2.add_argument("--duration-minutes", type=int, default=30)
    pp2.add_argument("--actor-id", type=uuid.UUID, help="publisher (default: GATEKEEPER_ACTOR_ID)")
    pp2.add_argument("--apply", action="store_true")
    pp2.add_argument("--dry-run", action="store_true")
    pp2.add_argument("--json-out")

    rs = sub.add_parser("reindex-search", help="Bring search_documents in line with a tenant's published items")
    rs.add_argument("--tenant", default="system-public", help="slug of the tenant (default: the system tenant)")
    rs.add_argument("--apply", action="store_true")
    rs.add_argument("--dry-run", action="store_true")
    rs.add_argument("--json-out")

    f2 = sub.add_parser(
        "run-flow2-repair",
        help="Run Flow 2 (AI Audit, Multimodal Repair & Golden Few-Shot Worker) from Kafka or DB DRAFT backlog",
    )
    f2.add_argument("--mode", choices=("kafka", "db"), default="db")
    f2.add_argument("--tenant", default=DEFAULT_PILOT_TENANT)
    f2.add_argument("--limit", type=int, default=20)
    f2.add_argument("--once", action="store_true", help="process one batch and exit (default for --mode db)")
    f2.add_argument("--json-out")


async def _run_content_gate(args: argparse.Namespace) -> int:
    if args.apply and args.dry_run:
        print("Error: --apply and --dry-run exclude each other.", file=sys.stderr)
        return 2
    if args.limit < 1:
        print("Error: --limit must be at least 1.", file=sys.stderr)
        return 2
    tenant_id = await _tenant_id_by_slug(args.tenant)
    if tenant_id is None:
        print(f"Error: NO_SUCH_TENANT: {args.tenant!r}", file=sys.stderr)
        return 2
    configured = get_settings().gatekeeper_actor_id
    explicit = args.actor_id or (uuid.UUID(configured) if configured else None)
    actor = await _operator_user(tenant_id, explicit)
    if actor is None and args.apply:
        print(f"Error: NO_OPERATOR_USER in tenant {args.tenant!r} (actor {explicit})", file=sys.stderr)
        return 2
    report = await run_content_gate_batch(
        tenant_id, actor_id=actor or uuid.UUID(int=0), limit=args.limit, dry_run=not args.apply,
        visibility_scope=None if args.visibility_scope == "auto" else args.visibility_scope,
        access_tier=args.access_tier,
    )  # fmt: skip
    body = {"tenant": args.tenant, "actor_id": None if actor is None else str(actor), **report.as_dict()}
    _emit(body, args.json_out)
    return 0 if report.errors == 0 else 1


async def _run_promote_public(args: argparse.Namespace) -> int:
    if args.apply and args.dry_run:
        print("Error: --apply and --dry-run exclude each other.", file=sys.stderr)
        return 2
    if args.limit is not None and args.limit < 1:
        print("Error: --limit must be at least 1.", file=sys.stderr)
        return 2
    entities = [e.strip() for e in args.entities.split(",") if e.strip()]
    tenant_id = await _tenant_id_by_slug(args.source_tenant)
    if tenant_id is None or tenant_id == SYSTEM_PUBLIC_TENANT_ID:
        print(f"Error: NO_SUCH_SCHOOL: {args.source_tenant!r}", file=sys.stderr)
        return 2
    configured = get_settings().gatekeeper_actor_id
    explicit = args.actor_id or (uuid.UUID(configured) if configured else None)
    actor = await _operator_user(tenant_id, explicit)
    if actor is None and args.apply:
        print(f"Error: NO_OPERATOR_USER in tenant {args.source_tenant!r} (actor {explicit})", file=sys.stderr)
        return 2
    try:
        report = await run_public_promotion(
            tenant_id, actor_id=actor or uuid.UUID(int=0), dry_run=not args.apply, limit=args.limit,
            entities=entities, clear_for_public=args.clear_for_public, audit_reason=args.audit_reason,
        )  # fmt: skip
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2
    body = {"source_tenant": args.source_tenant, "actor_id": None if actor is None else str(actor), **report.as_dict()}
    _emit(body, args.json_out)
    errors = report.content.actions["ERROR"] + report.questions.actions["ERROR"]
    return 0 if errors == 0 else 1


class _DryRunRollback(Exception):
    """Raised at the end of a dry run inside its transaction: everything it wrote is rolled back."""

    def __init__(self, report: dict[str, Any]) -> None:
        super().__init__("dry run")
        self.report = report


def _parse_grades(raw: str | None) -> list[int] | None:
    """`6-12` or `10,11,12` -> the grades; None (no option) -> None."""
    if not raw:
        return None
    grades: set[int] = set()
    for part in raw.split(","):
        part = part.strip()
        if "-" in part:
            low, high = (int(x) for x in part.split("-", 1))
            grades.update(range(low, high + 1))
        elif part:
            grades.add(int(part))
    if not grades or min(grades) < 1 or max(grades) > 12:
        raise ValueError(f"grades must be within 1-12, got {raw!r}")
    return sorted(grades)


async def _run_seed_language(args: argparse.Namespace) -> int:
    if args.apply and args.dry_run:
        print("Error: --apply and --dry-run exclude each other.", file=sys.stderr)
        return 2
    from app.modules.flashcards.public import seed_public_vocab_decks
    from app.modules.frameworks.public import seed_language_frameworks_and_scoring
    from app.modules.vertical_packs.public import seed_language_vertical_packs

    report: dict[str, Any] = {"mode": "apply" if args.apply else "dry-run"}
    try:
        async with tenant_transaction(SYSTEM_PUBLIC_TENANT_ID, role=DbRole.APP_RW) as session:
            frameworks = await seed_language_frameworks_and_scoring(session)
            report["frameworks"] = {f.code: [v.subject_code for v in f.versions] for f in frameworks}
            packs = await seed_language_vertical_packs(session)
            report["packs_registered"] = [p.code for p in packs]
            report["vocabulary_decks"] = await seed_public_vocab_decks(session)
            if not args.apply:
                raise _DryRunRollback(report)
    except _DryRunRollback as dry:
        report = dry.report
    _emit(report, args.json_out)
    return 0


async def seed_higher_ed(session: Any, packs: Sequence[Any] | None = None) -> dict[str, Any]:
    """Idempotently seed the academic packs (`app.domain.packs`: ĐGNL HSA / V-ACT, ĐGTD TSA, Đại học đại cương) in the
    system tenant: topic tree (taxonomy), frameworks + scoring + standard blueprint templates (frameworks), and the
    vertical pack (enabled when first registered; an administrator's later choice is kept). Returns the report."""
    from app.domain.packs import ACADEMIC_PACKS
    from app.modules.frameworks.public import seed_academic_pack_frameworks
    from app.modules.taxonomy.public import create_taxonomy_node, get_node_by_code
    from app.modules.vertical_packs.public import list_vertical_packs, register_vertical_pack

    registered = {p.code for p in await list_vertical_packs(session)}
    report: dict[str, Any] = {}
    for pack in packs or ACADEMIC_PACKS:
        created_nodes = 0
        ids: dict[str, uuid.UUID] = {}
        for node in pack.topics:
            found = await get_node_by_code(session, code=node.code, tenant_id=SYSTEM_PUBLIC_TENANT_ID)
            if found is None:
                record, _version = await create_taxonomy_node(
                    session,
                    tenant_id=SYSTEM_PUBLIC_TENANT_ID,
                    node_type=node.node_type,
                    code=node.code,
                    name=node.name,
                    visibility_scope="SYSTEM_PUBLIC",
                    parent_id=ids.get(node.parent_code) if node.parent_code else None,
                )
                ids[node.code] = record.id
                created_nodes += 1
            else:
                ids[node.code] = found.id
        framework, templates = await seed_academic_pack_frameworks(
            session, pack, template_tenant_id=SYSTEM_PUBLIC_TENANT_ID
        )
        pack_created = pack.code not in registered
        if pack_created:
            await register_vertical_pack(
                session,
                code=pack.code,
                name=pack.name,
                taxonomy_root_prefix=pack.taxonomy_root_prefix,
                assessment_framework_code=pack.framework_code,
                scoring_policy_code=pack.scoring_code,
                is_enabled=True,
                extra_manifest=dict(pack.extra_manifest),
            )
            registered.add(pack.code)
        report[pack.code] = {
            "framework": framework.code,
            "subjects": [v.subject_code for v in framework.versions if v.version_code == pack.version_code],
            "topics": {"total": len(pack.topics), "created": created_nodes},
            "blueprint_templates": {
                "total": len(templates),
                "created": sum(1 for t in templates if t.created),
            },
            "vertical_pack_created": pack_created,
        }
    return report


async def _run_seed_higher_ed(args: argparse.Namespace) -> int:
    if args.apply and args.dry_run:
        print("Error: --apply and --dry-run exclude each other.", file=sys.stderr)
        return 2
    report: dict[str, Any] = {"mode": "apply" if args.apply else "dry-run"}
    try:
        async with tenant_transaction(SYSTEM_PUBLIC_TENANT_ID, role=DbRole.APP_RW) as session:
            report["packs"] = await seed_higher_ed(session)
            if not args.apply:
                raise _DryRunRollback(report)
    except _DryRunRollback as dry:
        report = dry.report
    _emit(report, args.json_out)
    return 0


async def _run_eval_sympy(args: argparse.Namespace) -> int:
    """Exit 0: rate >= --min-rate; 1: below it (or nothing to check); 2: bad input or no usable sandbox."""
    if args.limit < 1 or args.concurrency < 1 or not (Decimal(0) < args.min_rate <= Decimal(1)):
        print("Error: --limit and --concurrency must be >= 1, --min-rate in (0, 1].", file=sys.stderr)
        return 2
    if args.tenant:
        tenant_id = await _tenant_id_by_slug(args.tenant)
        if tenant_id is None:
            print(f"Error: NO_SUCH_TENANT: {args.tenant!r}", file=sys.stderr)
            return 2
        tenant_ids = [tenant_id]
    else:
        tenant_ids = await active_tenant_ids()
    report = SympyEvalReport(platform=sys.platform)
    for tenant_id in tenant_ids:
        try:
            async with tenant_transaction(tenant_id, role=DbRole.APP_RW) as session:
                items = await load_stored_expressions(session, limit=args.limit)
                raise _DryRunRollback({"items": items})  # read-only: never commit
        except _DryRunRollback as done:
            items = done.report["items"]
        await evaluate_stored_expressions(items, concurrency=args.concurrency, report=report)
    out = {"tenants": len(tenant_ids), **report.as_dict(args.min_rate, with_outcomes=args.show_outcomes)}
    _emit(out, args.json_out)
    if report.sandbox_unavailable:
        return 2
    return 0 if report.meets(args.min_rate) else 1


async def _run_seed_k12(args: argparse.Namespace) -> int:
    if args.apply and args.dry_run:
        print("Error: --apply and --dry-run exclude each other.", file=sys.stderr)
        return 2
    try:
        grades = None if args.all_k12 else (_parse_grades(args.grades) or sorted(DEFAULT_K12_GRADES))
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2
    subjects = None if args.all_k12 else (
        [s.strip().upper() for s in args.subjects.split(",") if s.strip()] if args.subjects
        else sorted(DEFAULT_K12_SUBJECTS)
    )  # fmt: skip
    series = [s.strip() for s in args.series.split(",") if s.strip()]
    if bad := [s for s in series if s not in BOOK_SERIES]:
        print(f"Error: unknown --series {bad}; use {', '.join(BOOK_SERIES)}", file=sys.stderr)
        return 2
    report: dict[str, Any] = {
        "mode": "apply" if args.apply else "dry-run",
        "grades": "all" if grades is None else grades,
        "subjects": "all" if subjects is None else subjects,
        "series": series,
    }
    try:
        async with tenant_transaction(SYSTEM_PUBLIC_TENANT_ID, role=DbRole.APP_RW) as session:
            if "kntt" in series:
                kntt = await seed_k12_catalog(session, grades=grades, subject_codes=subjects)
                report["kntt"] = {
                    "books": len(select_k12_books(grades=grades, subject_codes=subjects)),
                    "taxonomy_nodes_created": kntt.taxonomy_nodes_created,
                    "curriculum_versions_created": kntt.curriculum_versions_created,
                    "curriculum_nodes_created": kntt.curriculum_nodes_created,
                    "mappings_created": kntt.mappings_created,
                }
            others = [s for s in series if s != "kntt"]
            if others:
                other = await seed_other_series(session, series=others)
                report["other_series"] = {
                    "status": "DRAFT (editorial check against the printed books before PUBLISHED)",
                    "curriculum_versions_created": other.curriculum_versions_created,
                    "curriculum_nodes_created": other.curriculum_nodes_created,
                    "mappings_created": other.mappings_created,
                    "missing_kntt_books": other.missing_kntt_books,
                    "lesson_mapping": other.summary(),
                    "lessons": [vars_of(m) for m in other.lessons],
                }
            if not args.apply:
                raise _DryRunRollback(report)
    except _DryRunRollback as dry:
        report = dry.report
    _emit(report, args.json_out)
    return 0


def vars_of(record: Any) -> dict[str, Any]:
    return {name: getattr(record, name) for name in record.__dataclass_fields__}


REVIVE_DEFAULT_ROOTS = (
    "HOA_HOC_10", "HOA_HOC_11", "SINH_HOC_10", "SINH_HOC_11", "TIENG_ANH_6", "TIENG_ANH_7", "TIENG_ANH_8",
    "TIENG_ANH_9", "TIENG_ANH_10", "LICH_SU_10", "LICH_SU_11", "LICH_SU_12", "DIA_LI_10", "TOAN_6", "TOAN_7",
    "TOAN_8", "TOAN_9",
)  # fmt: skip


async def _run_revive_archived(args: argparse.Namespace) -> int:
    if args.apply and args.dry_run:
        print("Error: --apply and --dry-run exclude each other.", file=sys.stderr)
        return 2
    if args.limit is not None and args.limit < 1:
        print("Error: --limit must be at least 1.", file=sys.stderr)
        return 2
    tenant_id = await _tenant_id_by_slug(args.tenant)
    if tenant_id is None or tenant_id == SYSTEM_PUBLIC_TENANT_ID:
        print(f"Error: NO_SUCH_SCHOOL: {args.tenant!r}", file=sys.stderr)
        return 2
    roots = [r.strip().upper() for r in args.subject.split(",") if r.strip()] if args.subject else list(
        REVIVE_DEFAULT_ROOTS
    )
    root_to_node: dict[str, uuid.UUID | None] = {}
    async with tenant_transaction(SYSTEM_PUBLIC_TENANT_ID, role=DbRole.APP_RW) as session:
        for root in roots:
            node = await get_node_by_code(
                session, code=crawler_root_to_book_slug(root), tenant_id=SYSTEM_PUBLIC_TENANT_ID
            )
            root_to_node[root] = None if node is None else node.id
    async with tenant_transaction(tenant_id, role=DbRole.APP_RW) as session:
        report = await revive_archived_questions(
            session, tenant_id=tenant_id, root_to_node=root_to_node, limit=args.limit, dry_run=not args.apply
        )
    body = {
        "mode": "apply" if args.apply else "dry-run",
        "tenant": args.tenant,
        "roots_without_canonical_book": [r for r, n in root_to_node.items() if n is None],
        **report.as_dict(),
        "next": "Flow 2 (run-flow2-repair --mode db) then Flow 3 pick the revived drafts up; CRW-/PDF-/SIM-/LEG- "
        "PENDING_REVIEW questions are verified but held for a rights decision",
    }
    _emit(body, args.json_out)
    return 0


async def _run_publish_public_papers(args: argparse.Namespace) -> int:
    if args.apply and args.dry_run:
        print("Error: --apply and --dry-run exclude each other.", file=sys.stderr)
        return 2
    if args.questions < 5 or args.per_book < 1 or args.duration_minutes < 5:
        print("Error: --questions >= 5, --per-book >= 1, --duration-minutes >= 5.", file=sys.stderr)
        return 2
    configured = get_settings().gatekeeper_actor_id
    actor = args.actor_id or (uuid.UUID(configured) if configured else None)
    if actor is None and args.apply:
        print("Error: --actor-id (or GATEKEEPER_ACTOR_ID) is required with --apply", file=sys.stderr)
        return 2
    async with tenant_transaction(SYSTEM_PUBLIC_TENANT_ID, role=DbRole.APP_RW) as session:
        report = await publish_public_papers(
            session, published_by=actor or uuid.UUID(int=0), questions_per_paper=args.questions,
            papers_per_book=args.per_book, duration_seconds=args.duration_minutes * 60, dry_run=not args.apply,
        )  # fmt: skip
    _emit({"mode": "apply" if args.apply else "dry-run", **report.as_dict()}, args.json_out)
    return 0


async def _run_reindex_search(args: argparse.Namespace) -> int:
    if args.apply and args.dry_run:
        print("Error: --apply and --dry-run exclude each other.", file=sys.stderr)
        return 2
    tenant_id = await _tenant_id_by_slug(args.tenant)
    if tenant_id is None:
        print(f"Error: NO_SUCH_TENANT: {args.tenant!r}", file=sys.stderr)
        return 2
    async with tenant_transaction(tenant_id, role=DbRole.APP_RW) as session:
        report = await reindex_tenant(session, tenant_id=tenant_id, dry_run=not args.apply)
    _emit({"mode": "apply" if args.apply else "dry-run", "tenant": args.tenant, **report.as_dict()}, args.json_out)
    return 0


def _run_ops(args: argparse.Namespace) -> int:
    async def run() -> int:
        try:
            if args.command == "run-content-gate":
                return await _run_content_gate(args)
            if args.command == "promote-public":
                return await _run_promote_public(args)
            if args.command == "seed-k12":
                return await _run_seed_k12(args)
            if args.command == "seed-language":
                return await _run_seed_language(args)
            if args.command == "seed-higher-ed":
                return await _run_seed_higher_ed(args)
            if args.command == "eval-sympy":
                return await _run_eval_sympy(args)
            if args.command == "revive-archived":
                return await _run_revive_archived(args)
            if args.command == "publish-public-papers":
                return await _run_publish_public_papers(args)
            if args.command == "reindex-search":
                return await _run_reindex_search(args)
            if args.command == "run-flow2-repair":
                solver = AiSolver(numeric_checker=default_numeric_checker())
                if args.mode == "kafka":
                    outcomes = await run_flow2_kafka_once(solver=solver, max_records=args.limit)
                else:
                    tenant_id = await _tenant_id_by_slug(args.tenant)
                    if tenant_id is None:
                        print(f"Error: NO_SUCH_TENANT: {args.tenant!r}", file=sys.stderr)
                        return 2
                    outcomes = await run_flow2_batch_from_db(tenant_id=tenant_id, limit=args.limit, solver=solver)
                report = {
                    "mode": args.mode,
                    "processed": len(outcomes),
                    "repaired": sum(1 for o in outcomes if o.status == "REPAIRED"),
                    "archived": sum(1 for o in outcomes if o.status == "ARCHIVED"),
                    "skipped": sum(1 for o in outcomes if o.status == "SKIPPED"),
                    "outcomes": [
                        {
                            "question_id": str(o.question_id),
                            "status": o.status,
                            "item_type": o.item_type,
                            "primary_taxonomy_node_id": str(o.primary_taxonomy_node_id)
                            if o.primary_taxonomy_node_id
                            else None,
                            "repaired_fields": list(o.repaired_fields),
                            "archive_reason": o.archive_reason,
                        }
                        for o in outcomes
                    ],
                }
                _emit(report, args.json_out)
                return 0
            if args.command == "ingest-thpt":
                tenant_id = await _tenant_id_by_slug(args.tenant)
                if tenant_id is None:
                    print(f"Error: NO_SUCH_TENANT: {args.tenant!r}", file=sys.stderr)
                    return 2
                subjects = [s.strip().upper() for s in args.subjects.split(",") if s.strip()]
                groups = {"ALL_EXAMS": list(THPT_EXAM_ROOTS), "ALL_TOPICS": [*THPT_PRIORITY_ROOTS, *THPT_TOPIC_ROOTS]}
                subjects = [k for s in subjects for k in groups.get(s, [s])]
                if args.school_only:
                    subjects = [s for s in subjects if s in THPT_EXAM_ROOTS]
                known = set(ALL_DRIVE_ROOTS)
                if bad := [s for s in subjects if s not in known] or not subjects:
                    print(f"Error: invalid --subjects {bad or args.subjects!r}", file=sys.stderr)
                    return 2
                roles = [r.strip().upper() for r in args.doc_roles.split(",") if r.strip()] if args.doc_roles else None
                operator = await _operator_user(tenant_id, args.operator_user_id) if args.apply else uuid.UUID(int=0)
                if operator is None:
                    print(f"Error: NO_OPERATOR_USER in tenant {args.tenant!r}", file=sys.stderr)
                    return 2
                settings = get_settings()
                if args.lite_first:
                    settings = settings.model_copy(update={
                        "gemini_models": lite_first(settings.gemini_models),
                        "gemini_extract_models": lite_first(settings.gemini_extract_models),
                    })  # fmt: skip
                solver = AiSolver(settings, numeric_checker=default_numeric_checker())
                summary: dict[str, Any] = {
                    "mode": "apply" if args.apply else "dry-run",
                    "tenant": args.tenant,
                    "policy": "DRAFT_ONLY: all ingested questions and theory remain DRAFT",
                    "subjects": {},
                }
                for subj in subjects:
                    rep = await ingest_thpt_subject(
                        subject_key=subj,
                        tenant_id=tenant_id,
                        created_by=operator,
                        solver=solver,
                        max_units=args.max_units,
                        max_new_units=args.max_new_units,
                        max_questions_per_file=args.max_questions,
                        max_depth=args.max_depth,
                        dry_run=not args.apply,
                        doc_roles=roles,
                        school_only=args.school_only,
                        stop_on_quota_exhaustion=args.stop_on_429,
                    )
                    summary["subjects"][subj] = {
                        "listed_files": rep.listed_files,
                        "planned_units": rep.planned_units,
                        "skipped_duplicates_or_assets": rep.skipped_duplicates_or_assets,
                        "skipped_already_ingested": rep.skipped_already_ingested,
                        "partial_or_failed_units": rep.partial_or_failed_units,
                        "stopped_reason": rep.stopped_reason,
                        "created_questions": rep.created_questions_total,
                        "content_items": rep.content_items_total,
                        "outcomes": [
                            {
                                "drive_file_id": o.drive_file_id,
                                "name": o.name,
                                "taxonomy_code_path": o.taxonomy_code_path,
                                "difficulty_hint": o.difficulty_hint,
                                "status": o.status,
                                "reason": o.reason,
                                "companion_file_id": o.companion_file_id,
                                "created_questions": o.created_questions,
                                "duplicate_questions": o.duplicate_questions,
                                "unresolved_questions": o.unresolved_questions,
                                "content_item_id": str(o.content_item_id) if o.content_item_id else None,
                            }
                            for o in rep.outcomes
                        ],
                    }
                if args.notify_telegram:
                    cfg = get_settings()
                    lines = [f"<b>H2Edu ingest-thpt ({summary['mode']})</b>"]
                    for subj_k, s_data in summary["subjects"].items():
                        lines.append(
                            f"• <b>{subj_k}</b>: +{s_data['created_questions']} câu, "
                            f"học liệu={s_data['content_items']}, "
                            f"đã xong={s_data['skipped_already_ingested']}/{s_data['planned_units']}, "
                            f"thiếu/lỗi={s_data['partial_or_failed_units']}"
                            + (f" [{s_data['stopped_reason']}]" if s_data["stopped_reason"] else "")
                        )
                    await send_telegram_message(
                        "\n".join(lines),
                        bot_token=cfg.telegram_bot_token,
                        chat_id=cfg.telegram_chat_id,
                        parse_mode="HTML",
                    )
                _emit(summary, args.json_out)
                return 0
            if args.command == "pilot-preflight":
                report = await pilot_preflight(
                    tenant_slug=args.tenant, min_teachers=args.min_teachers, min_published=args.min_published
                )
                _emit(report, args.json_out)
                return 0 if report["ok"] else 1
            steps = [s.strip() for s in args.steps.split(",") if s.strip()]
            if args.apply and args.dry_run:
                print("Error: --apply and --dry-run exclude each other.", file=sys.stderr)
                return 2
            if bad := [s for s in steps if s not in NIGHTLY_STEPS] or not steps:
                print(f"Error: --steps takes {', '.join(NIGHTLY_STEPS)}; got {bad or args.steps!r}.", file=sys.stderr)
                return 2
            if args.limit < 1:
                print("Error: --limit must be at least 1.", file=sys.stderr)
                return 2
            report = await run_nightly_harvest(
                tenant_slug=args.tenant, steps=steps, apply=args.apply, limit=args.limit,
                operator_user_id=args.operator_user_id, drive_connection=args.drive_connection,
                drive_folder=args.drive_folder, drive_mode=args.drive_mode,
            )  # fmt: skip
            _emit(report, args.json_out)
            if "error" in report:
                return 2
            return 0 if report["ok"] else 1
        finally:
            await engine.dispose()

    return asyncio.run(run())


def main(argv: list[str] | None = None) -> int:
    # Windows consoles default to a legacy code page that cannot print Vietnamese.
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
    sys.stderr.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
    parser = argparse.ArgumentParser(prog="python -m app.cli")
    sub = parser.add_subparsers(dest="command", required=True)

    p_admin = sub.add_parser("create-admin", help="Create a TENANT_ADMIN account in a school")
    p_admin.add_argument("--tenant", required=True, help="slug of the school")
    p_admin.add_argument("--tenant-name", help="create the school with this name when it does not exist")
    p_admin.add_argument("--email", required=True)
    p_admin.add_argument("--name", default="Admin")
    p_admin.add_argument("--password", help="prompted if omitted (an existing account keeps its own)")

    _add_ops_parsers(sub)

    args = parser.parse_args(argv)
    if args.command in (
        "run-nightly-harvest", "pilot-preflight", "ingest-thpt", "run-flow2-repair", "run-content-gate",
        "promote-public", "seed-k12", "revive-archived", "publish-public-papers", "reindex-search",
        "seed-language", "seed-higher-ed", "eval-sympy",
    ):  # fmt: skip
        return _run_ops(args)
    password = args.password
    if password is None and sys.stdin.isatty():
        password = getpass.getpass("Password (empty: keep the account's own): ") or None

    async def run() -> int:
        try:
            return await create_admin(
                tenant_slug=args.tenant, email=args.email, name=args.name, password=password,
                tenant_name=args.tenant_name,
            )  # fmt: skip
        finally:
            await engine.dispose()

    return asyncio.run(run())


if __name__ == "__main__":
    raise SystemExit(main())
