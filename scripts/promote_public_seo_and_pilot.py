"""Controlled data promotion for the SEO pages and the teacher pilot.

Run: ``python scripts/promote_public_seo_and_pilot.py``.

It DRY-RUNS unless ``--apply`` is given (and ``--apply`` needs ``--audit-reason``, ``--operator-user-id`` and
``--json-out``: who decided, why, who signs the publications, and the list of every question touched). Two modes:

``--seed-system-public``
    Copies the questions that are H2Edu's own into the system tenant as SYSTEM_PUBLIC + PUBLISHED + FREE, so that
    `/api/v1/questions/published` and `/api/v1/content/published` serve real data to a visitor, then builds and
    publishes the offline study lessons of the topics they cover (`generate_k12_study_lessons --publish-owned`).
    A source is a PUBLISHED, OWNED, VERIFIED, FREE question of ``--source-tenant`` whose code starts with a
    ``--seed-prefix`` (default ``DEMO-``): ``OWNED`` alone is not enough, a PDF a teacher uploads is marked OWNED
    because the uploader says so. ``PDF-``, ``SIM-``, ``CRW-`` and ``LEG-`` (self-declared or third-party origin)
    are refused. Questions with a picture or a stimulus are left out: their files are the source tenant's.

``--promote-pilot-bank --limit N``
    Publishes up to N of the crawled DRAFT questions (``--source-prefix``, default ``CRW-``) of the pilot tenant
    INSIDE that tenant: they stay TENANT_PRIVATE, so no visitor or search engine ever sees them, but the 15 pilot
    teachers can build matrix papers from them. Only a question that passes the minimum quality bar is a candidate
    (`quality_problem`); the N are shared equally between the main subjects and spread over their topics
    (`select_stratified`). A question whose rights are still PENDING_REVIEW is promoted only when the operator says
    so with ``--clear-pending-rights ALLOWED_DERIVATIVE``: that is a rights decision about third-party material, it
    is never implied. Each promotion goes the official way: a review decision (APPROVE, carrying the audit reason)
    makes the question VERIFIED, then `publish_question_version` freezes it.

The report (`--json-out`) has the counts before and after and, for an apply, every question that changed with the
rights it had before.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import re
import sys
import uuid
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import AsyncSession  # noqa: E402

from app.modules.questions.public import (  # noqa: E402
    OptionInput,
    create_question,
    publish_question_version,
)
from app.modules.review.public import create_review_task, decide_review_task  # noqa: E402
from app.platform.models import SYSTEM_PUBLIC_TENANT_ID  # noqa: E402
from app.platform.tenancy import DbRole, tenant_transaction  # noqa: E402
from scripts import generate_k12_study_lessons as lessons  # noqa: E402

DEFAULT_PILOT_TENANT = "h2edu-demo"
CORRELATION = "promote-public-seo-and-pilot"
MIN_AUDIT_REASON, MAX_AUDIT_REASON = 10, 500
SUBJECTS = {"TOAN": "Toán", "VAT_LI": "Vật lí", "HOA_HOC": "Hóa học", "SINH_HOC": "Sinh học", "TIENG_ANH": "Tiếng Anh"}
CLEARABLE_RIGHTS = ("ALLOWED_DERIVATIVE",)
PUBLISHABLE_RIGHTS = frozenset({"OWNED", "LICENSED", "ALLOWED_DERIVATIVE"})
# Codes whose OWNED is a self-declaration (a teacher's upload, a generated variant) or whose origin is a third party.
FORBIDDEN_SEED_PREFIXES = ("PDF-", "SIM-", "CRW-", "LEG-")
SEEDABLE_TYPES = frozenset({"SINGLE_CHOICE", "CLUSTER_TRUE_FALSE", "SHORT_NUMERIC", "ESSAY"})
PILOT_TYPES = frozenset({"SINGLE_CHOICE", "CLUSTER_TRUE_FALSE", "SHORT_NUMERIC"})  # the ones an exam grades itself

_FIGURE_RE = re.compile(r"(như hình|hình vẽ|hình bên|hình sau|đồ thị|bảng biến thiên|sơ đồ)", re.IGNORECASE)
_LEFTOVER_RE = re.compile(r"(<[a-z/][^>]*>|\[\[FIG|&nbsp;|&[a-z]+;)", re.IGNORECASE)
_NUMBER_RE = re.compile(r"-?\d+(?:[.,]\d+)?")


# --- pure: which subject, which question is good enough, which N ---------------------------------------------------


def subject_family(root: str | None, subjects: Sequence[str] = tuple(SUBJECTS)) -> str | None:
    """The subject of a taxonomy root (`TOAN_12`, `ON_THI_THPT_VAT_LI`), when it is a THPT one (grade 10-12 or the
    THPT exam review) of `subjects`; None for primary / lower secondary, the grade-10 entrance exam, other subjects."""
    if not root:
        return None
    for subject in subjects:
        grades = re.fullmatch(rf"{subject}_(?:10|11|12)", root)
        review = re.fullmatch(rf"ON_THI_THPT_{subject}(?:_[A-Z_]+)?", root)
        if grades or review:
            return subject
    return None


# H2Edu's own taxonomy roots (the seeded frameworks), for the counts only: the pilot bank reads the crawler's roots
_OWN_ROOTS = {
    "MATH": "TOAN", "PHYSICS": "VAT_LI", "CHEMISTRY": "HOA_HOC", "BIOLOGY": "SINH_HOC",
    "ENGLISH": "TIENG_ANH",
}  # fmt: skip


def subject_label(root: str | None) -> str:
    """The subject's name for a report, whichever kind of root the question hangs under."""
    key = subject_family(root) or _OWN_ROOTS.get(root or "")
    return SUBJECTS.get(key or "", "other / no topic")


def root_pattern(subjects: Sequence[str]) -> str:
    """The same rule as `subject_family`, as a PostgreSQL regular expression (to read only the roots that matter)."""
    names = "|".join(subjects)
    return rf"^(({names})_(10|11|12)|ON_THI_THPT_({names})(_[A-Z_]+)?)$"


@dataclass(frozen=True, slots=True)
class Candidate:
    question_id: uuid.UUID
    version_id: uuid.UUID
    stable_code: str
    item_type: str
    stem: str
    options: tuple[tuple[str, str], ...]
    answer: dict[str, Any]
    solution: str
    needs_review: bool
    numeric_check: str | None
    rights: str
    verification: str
    topic_id: uuid.UUID | None
    subject: str | None


def quality_problem(c: Candidate, *, clear_pending_to: str | None = None) -> str | None:
    """Why a crawled question is not a candidate for the pilot bank, or None. The minimum bar: a clean stem, the
    options (or the statements, or the number) its type needs and a key that fits them, a worked solution, no flag
    from the machine that read it, and rights that are cleared (or that the operator clears on purpose)."""
    if c.item_type not in PILOT_TYPES:
        return "UNSUPPORTED_TYPE"
    stem = c.stem.strip()
    if len(stem) < 15:
        return "STEM_TOO_SHORT"
    if _LEFTOVER_RE.search(stem):
        return "STEM_LEFTOVERS"
    if stem.count("$") % 2:
        return "STEM_BAD_MATH"
    if _FIGURE_RE.search(stem):
        return "NEEDS_FIGURE"  # it refers to a picture the question does not have
    keys = [k for k, _ in c.options]
    texts = [t.strip().casefold() for _, t in c.options]
    if c.item_type == "SINGLE_CHOICE":
        if sorted(keys) != ["A", "B", "C", "D"] or not all(texts) or len(set(texts)) != 4:
            return "OPTIONS_INVALID"
        if str(c.answer.get("correct_option") or "").upper() not in keys:
            return "KEY_INVALID"
    elif c.item_type == "CLUSTER_TRUE_FALSE":
        statements = c.answer.get("statements")
        if sorted(keys) != ["a", "b", "c", "d"] or not all(texts):
            return "OPTIONS_INVALID"
        if not isinstance(statements, dict) or sorted(statements) != ["a", "b", "c", "d"]:
            return "KEY_INVALID"
        if not all(isinstance(v, bool) for v in statements.values()):
            return "KEY_INVALID"
    elif c.options or not _NUMBER_RE.fullmatch(str(c.answer.get("value") or "").strip()):
        return "KEY_INVALID"
    if len(c.solution.strip()) < 20:
        return "NO_SOLUTION"
    if c.needs_review:
        return "NEEDS_REVIEW_FLAG"
    if (c.numeric_check or "").upper() == "MISMATCH":
        return "NUMERIC_MISMATCH"
    if c.verification == "DISPUTED":
        return "DISPUTED"
    if c.rights not in PUBLISHABLE_RIGHTS and not (c.rights == "PENDING_REVIEW" and clear_pending_to):
        return "RIGHTS_NOT_CLEARED"
    return None


def _order_key(c: Candidate) -> str:
    return hashlib.sha256(str(c.question_id).encode()).hexdigest()  # a fixed, arbitrary order: the same run, the same N


def _round_robin(items: Sequence[Candidate]) -> list[Candidate]:
    """One question of each topic in turn (a small topic is represented as soon as a big one), in a fixed order."""
    topics: dict[uuid.UUID | None, list[Candidate]] = {}
    for c in sorted(items, key=_order_key):
        topics.setdefault(c.topic_id, []).append(c)
    queues = [topics[k] for k in sorted(topics, key=lambda t: str(t))]
    out: list[Candidate] = []
    for turn in range(max((len(q) for q in queues), default=0)):
        out += [q[turn] for q in queues if turn < len(q)]
    return out


def quotas(limit: int, available: dict[str, int]) -> dict[str, int]:
    """`limit` shared equally; a subject with less than its share gives the rest to the others, the remainder one by
    one in the order given. Never more than a subject has, never more than `limit` in all."""
    left, share = {s: n for s, n in available.items() if n > 0}, {s: 0 for s in available}
    remaining = limit
    while left and remaining > 0:
        each = remaining // len(left)
        if each == 0:
            for s in list(left)[:remaining]:
                share[s] += 1
            break
        small = {s: n for s, n in left.items() if n <= each}
        if not small:
            for s in left:
                share[s] += each
            remaining -= each * len(left)
            left = {s: n - each for s, n in left.items()}
            continue
        for s, n in small.items():
            share[s] += n
            remaining -= n
            del left[s]
    return share


def select_stratified(eligible: Sequence[Candidate], limit: int, subjects: Sequence[str]) -> list[Candidate]:
    """At most `limit` of `eligible`, shared equally between `subjects` (see `quotas`), and inside a subject spread
    over its topics (see `_round_robin`). Deterministic."""
    ordered = {s: _round_robin([c for c in eligible if c.subject == s]) for s in subjects}
    share = quotas(limit, {s: len(v) for s, v in ordered.items()})
    return [c for s in subjects for c in ordered[s][: share[s]]]


def dedupe(cands: Sequence[Candidate]) -> tuple[list[Candidate], int]:
    """The same stem and options twice: the first (in a fixed order) stays."""
    seen: set[str] = set()
    kept: list[Candidate] = []
    for c in sorted(cands, key=_order_key):
        digest = hashlib.sha256(
            json.dumps([" ".join(c.stem.split()).casefold(), [t.strip().casefold() for _, t in c.options]]).encode()
        ).hexdigest()
        if digest not in seen:
            seen.add(digest)
            kept.append(c)
    return kept, len(cands) - len(kept)


# --- reading -------------------------------------------------------------------------------------------------------

CANDIDATES_SQL = """
SELECT q.id, v.id, q.stable_code, q.item_type, q.rights_status, q.verification_status, q.primary_taxonomy_node_id,
       subltree(n.code_path, 0, 1)::text, v.stem_json, v.options_json, a.answer_schema, a.rationale_json
FROM questions q
JOIN question_versions v ON v.question_id = q.id
     AND v.version_no = (SELECT max(version_no) FROM question_versions WHERE question_id = q.id)
JOIN question_version_answers a ON a.question_version_id = v.id
JOIN taxonomy_nodes n ON n.id = q.primary_taxonomy_node_id
WHERE q.tenant_id = :tenant AND q.visibility_scope = 'TENANT_PRIVATE' AND q.publication_status = 'DRAFT'
  AND v.is_immutable IS FALSE AND q.stable_code LIKE ANY (CAST(:prefixes AS text[]))
  AND subltree(n.code_path, 0, 1)::text ~ :roots
"""


def _options(raw: Any) -> tuple[tuple[str, str], ...]:
    items = [o for o in (raw if isinstance(raw, list) else []) if isinstance(o, dict)]
    return tuple((str(o.get("key") or ""), str(o.get("text") or "")) for o in items)


async def load_candidates(
    session: AsyncSession, tenant: uuid.UUID, prefixes: Sequence[str], subjects: Sequence[str]
) -> list[Candidate]:
    rows = (
        await session.execute(
            text(CANDIDATES_SQL),
            {"tenant": tenant, "prefixes": [f"{p}%" for p in prefixes], "roots": root_pattern(subjects)},
        )
    ).all()
    out = []
    for qid, vid, code, item_type, rights, verification, topic, root, stem, options, answer, rationale in rows:
        rationale = rationale if isinstance(rationale, dict) else {}
        out.append(
            Candidate(
                question_id=qid, version_id=vid, stable_code=code, item_type=item_type,
                stem=str((stem or {}).get("text") or ""), options=_options(options),
                answer=answer if isinstance(answer, dict) else {}, solution=str(rationale.get("solution_steps") or ""),
                needs_review=bool(rationale.get("needs_review")), numeric_check=rationale.get("numeric_check"),
                rights=rights, verification=verification, topic_id=topic, subject=subject_family(root, subjects),
            )
        )  # fmt: skip
    return out


async def snapshot(tenants: dict[str, uuid.UUID], subjects: Sequence[str]) -> dict[str, Any]:
    """The counts the operator wants before and after: what a visitor sees, and what the pilot teachers have."""
    system, pilot = tenants["system"], tenants["pilot"]

    async def scalar(session: AsyncSession, sql: str, **params: Any) -> int:
        return int((await session.execute(text(sql), params)).scalar_one())

    async with tenant_transaction(system) as session:
        out: dict[str, Any] = {
            "system_public_questions_published": await scalar(
                session,
                "SELECT count(*) FROM questions WHERE tenant_id = :t AND visibility_scope = 'SYSTEM_PUBLIC' "
                "AND publication_status = 'PUBLISHED'", t=system,
            ),
            "system_public_questions_published_free": await scalar(
                session,
                "SELECT count(*) FROM questions WHERE tenant_id = :t AND visibility_scope = 'SYSTEM_PUBLIC' "
                "AND publication_status = 'PUBLISHED' AND access_tier = 'FREE'", t=system,
            ),
            "system_public_lessons_published": await scalar(
                session,
                "SELECT count(*) FROM content_items WHERE tenant_id = :t AND visibility_scope = 'SYSTEM_PUBLIC' "
                "AND publication_status = 'PUBLISHED' AND content_type = 'LESSON' AND access_tier = 'FREE'", t=system,
            ),
        }  # fmt: skip
    async with tenant_transaction(pilot) as session:
        out["pilot_questions_published"] = await scalar(
            session, "SELECT count(*) FROM questions WHERE tenant_id = :t AND publication_status = 'PUBLISHED'", t=pilot
        )
        out["pilot_questions_draft"] = await scalar(
            session, "SELECT count(*) FROM questions WHERE tenant_id = :t AND publication_status = 'DRAFT'", t=pilot
        )
        by_subject: Counter[str] = Counter()
        rows = await session.execute(
            text(
                "SELECT subltree(n.code_path, 0, 1)::text, count(*) FROM questions q "
                "LEFT JOIN taxonomy_nodes n ON n.id = q.primary_taxonomy_node_id "
                "WHERE q.tenant_id = :t AND q.publication_status = 'PUBLISHED' GROUP BY 1"
            ),
            {"t": pilot},
        )
        for root, n in rows.all():
            by_subject[subject_label(root)] += n
        out["pilot_questions_published_by_subject"] = dict(by_subject.most_common())
    return out


# --- writing -------------------------------------------------------------------------------------------------------


async def approve_and_publish(
    session: AsyncSession, *, tenant: uuid.UUID, version_id: uuid.UUID, operator: uuid.UUID, audit_reason: str,
    queue: str,
) -> None:  # fmt: skip
    """The official way: a review decision carrying the audit reason (it is what makes the question VERIFIED), then
    the publish, which checks the gate again and freezes the version."""
    task = await create_review_task(
        session, tenant_id=tenant, entity_type="QUESTION_VERSION", entity_id=version_id, queue_name=queue
    )
    await decide_review_task(
        session, task.id, tenant_id=tenant, reviewer_id=operator, decision="APPROVE", reason=audit_reason
    )
    await publish_question_version(
        session, version_id, approved_by=operator, correlation_id=CORRELATION, require_version_review=True
    )


def _why(exc: Exception) -> str:
    code = getattr(exc, "code", None) or (",".join(getattr(exc, "codes", ()) or ()) or None)
    return f"{type(exc).__name__}{f':{code}' if code else ''} {str(exc)[:160]}".strip()


async def promote_pilot_bank(
    args: argparse.Namespace, tenant: uuid.UUID, operator: uuid.UUID | None
) -> dict[str, Any]:  # fmt: skip
    subjects = tuple(args.subjects)
    async with tenant_transaction(tenant) as session:
        pool = await load_candidates(session, tenant, args.source_prefix, subjects)
    reasons: Counter[str] = Counter()
    eligible: list[Candidate] = []
    for c in pool:
        problem = quality_problem(c, clear_pending_to=args.clear_pending_rights)
        if problem:
            reasons[problem] += 1
        else:
            eligible.append(c)
    eligible, duplicates = dedupe(eligible)
    if duplicates:
        reasons["DUPLICATE_IN_POOL"] += duplicates
    chosen = select_stratified(eligible, args.limit, subjects)
    report: dict[str, Any] = {
        "scanned": len(pool),
        "eligible": len(eligible),
        "rejected": dict(reasons.most_common()),
        "eligible_by_subject": {SUBJECTS[s]: sum(1 for c in eligible if c.subject == s) for s in subjects},
        "selected": len(chosen),
        "selected_by_subject": {SUBJECTS[s]: sum(1 for c in chosen if c.subject == s) for s in subjects},
        "selected_topics": len({c.topic_id for c in chosen}),
        "rights_to_clear": sum(1 for c in chosen if c.rights == "PENDING_REVIEW"),
        "clear_pending_rights": args.clear_pending_rights,
        "sample": [c.stable_code for c in chosen[:5]],
    }
    if not args.apply:
        return report
    assert operator is not None
    promoted: list[dict[str, Any]] = []
    failed: Counter[str] = Counter()
    for start in range(0, len(chosen), args.batch_size):
        async with tenant_transaction(tenant, role=DbRole.APP_RW) as session:
            for c in chosen[start : start + args.batch_size]:
                try:
                    async with session.begin_nested():
                        if c.rights == "PENDING_REVIEW":  # the operator's rights decision (see the module docstring)
                            moved = await session.execute(
                                text(
                                    "UPDATE questions SET rights_status = :r WHERE id = :q AND tenant_id = :t "
                                    "AND publication_status = 'DRAFT' AND rights_status = 'PENDING_REVIEW'"
                                ),
                                {"r": args.clear_pending_rights, "q": c.question_id, "t": tenant},
                            )
                            if moved.rowcount != 1:
                                raise LookupError("the question changed under the script")
                        await approve_and_publish(
                            session, tenant=tenant, version_id=c.version_id, operator=operator,
                            audit_reason=args.audit_reason, queue="pilot-bank-promotion",
                        )  # fmt: skip
                    promoted.append(
                        {"question_id": str(c.question_id), "stable_code": c.stable_code, "subject": c.subject,
                         "previous_rights": c.rights, "previous_verification": c.verification}
                    )  # fmt: skip
                except Exception as exc:  # noqa: BLE001 - one question that cannot go stays a DRAFT
                    failed[_why(exc)] += 1
        print(f"pilot bank: {len(promoted)}/{len(chosen)} promoted", file=sys.stderr)
    report.update(promoted=len(promoted), failed=dict(failed.most_common()), promoted_questions=promoted)
    return report


SEED_SQL = """
SELECT q.id, q.stable_code, q.item_type, q.difficulty_level, q.exam_framework_tags, q.primary_taxonomy_node_id,
       q.curriculum_node_id, v.stem_json, v.options_json, v.stimulus_id, a.answer_schema, a.rationale_json
FROM questions q
JOIN question_versions v ON v.id = q.current_version_id
JOIN question_version_answers a ON a.question_version_id = v.id
WHERE q.tenant_id = :tenant AND q.publication_status = 'PUBLISHED' AND q.rights_status = 'OWNED'
  AND q.verification_status = 'VERIFIED' AND q.access_tier = 'FREE'
  AND q.stable_code LIKE ANY (CAST(:prefixes AS text[]))
ORDER BY q.stable_code
"""


async def seed_system_public(
    args: argparse.Namespace, source_tenant: uuid.UUID, operator: uuid.UUID | None
) -> dict[str, Any]:  # fmt: skip
    system = {"t": SYSTEM_PUBLIC_TENANT_ID}
    async with tenant_transaction(source_tenant) as session:
        params = {"tenant": source_tenant, "prefixes": [f"{p}%" for p in args.seed_prefix]}
        rows = (await session.execute(text(SEED_SQL), params)).all()
    async with tenant_transaction(SYSTEM_PUBLIC_TENANT_ID) as session:
        codes = text("SELECT stable_code FROM questions WHERE tenant_id = :t")
        have = set((await session.execute(codes, system)).scalars())
        topics = text("SELECT id FROM taxonomy_nodes WHERE tenant_id = :t")
        visible_topics = set((await session.execute(topics, system)).scalars())
        nodes = text("SELECT id FROM curriculum_nodes WHERE tenant_id = :t")
        visible_curriculum = set((await session.execute(nodes, system)).scalars())
    skipped: Counter[str] = Counter()
    todo = []
    for row in rows:
        qid, code, item_type, difficulty, tags, topic, curriculum, stem, options, stimulus_id, answer, rationale = row
        target = f"SYS-{code}"
        if target in have:
            skipped["ALREADY_THERE"] += 1
        elif len(target) > 100:
            skipped["CODE_TOO_LONG"] += 1
        elif item_type not in SEEDABLE_TYPES:
            skipped["UNSUPPORTED_TYPE"] += 1
        elif stimulus_id is not None or (stem or {}).get("media"):
            skipped["HAS_PICTURE_OR_STIMULUS"] += 1  # the files are the source tenant's: a visitor could not load them
        elif not str((stem or {}).get("text") or "").strip():
            skipped["EMPTY_STEM"] += 1
        else:
            todo.append(
                (qid, code, target, item_type, difficulty, tags, topic if topic in visible_topics else None,
                 curriculum if curriculum in visible_curriculum else None, stem, options, answer, rationale)
            )  # fmt: skip
    report: dict[str, Any] = {
        "sources": len(rows), "to_create": len(todo), "skipped": dict(skipped.most_common()),
        "seed_prefixes": list(args.seed_prefix), "sample": [t[1] for t in todo[:5]],
    }  # fmt: skip
    if args.apply:
        assert operator is not None
        created: list[dict[str, Any]] = []
        failed: Counter[str] = Counter()
        async with tenant_transaction(SYSTEM_PUBLIC_TENANT_ID, role=DbRole.APP_RW) as session:
            for item in todo:
                qid, _code, target, item_type, difficulty, tags, topic, curriculum, stem, options, answer, rationale = (
                    item
                )
                try:
                    async with session.begin_nested():
                        question, version = await create_question(
                            session, tenant_id=SYSTEM_PUBLIC_TENANT_ID, created_by=operator, stable_code=target,
                            item_type=item_type, stem_text=str(stem["text"]), answer_schema=answer,
                            options=tuple(OptionInput(key=k, text=t) for k, t in _options(options)),
                            difficulty_level=difficulty, rationale=rationale if isinstance(rationale, dict) else {},
                            primary_taxonomy_node_id=topic, curriculum_node_id=curriculum,
                            exam_framework_tags=tuple(tags or ()), visibility_scope="SYSTEM_PUBLIC",
                            access_tier="FREE", rights_status="OWNED",
                        )  # fmt: skip
                        await approve_and_publish(
                            session, tenant=SYSTEM_PUBLIC_TENANT_ID, version_id=version.id, operator=operator,
                            audit_reason=args.audit_reason, queue="system-public-seed",
                        )  # fmt: skip
                    created.append(
                        {"source_question_id": str(qid), "stable_code": target, "question_id": str(question.id)}
                    )
                except Exception as exc:  # noqa: BLE001
                    failed[_why(exc)] += 1
        report.update(created=len(created), failed=dict(failed.most_common()), created_questions=created)
    # the lessons of the topics those questions cover: published only when every source is OWNED, VERIFIED and FREE
    if not args.skip_lessons:
        argv = ["--offline", "--min-questions", str(args.min_topic_questions)]
        if args.apply:
            argv += ["--publish-owned", "--audit-reason", args.audit_reason, "--publisher-user-id", str(operator)]
        else:
            argv += ["--dry-run"]
        report["lessons"] = await lessons.generate(lessons.build_parser().parse_args(argv))
    return report


# --- the run -------------------------------------------------------------------------------------------------------


def normalize(args: argparse.Namespace) -> argparse.Namespace:
    """The defaults of the repeatable options (argparse would add a given value to a default list, not replace it)."""
    args.seed_prefix = args.seed_prefix or ["DEMO-"]
    args.source_prefix = args.source_prefix or ["CRW-"]
    return args


def check_args(args: argparse.Namespace) -> str | None:
    """The reason the options cannot be run, or None."""
    normalize(args)
    if not (args.seed_system_public or args.promote_pilot_bank):
        return "choose a mode: --seed-system-public and / or --promote-pilot-bank"
    if args.apply and args.dry_run:
        return "--apply and --dry-run exclude each other (a dry run is what happens without --apply)"
    if args.limit < 1 or args.batch_size < 1 or args.min_topic_questions < 1:
        return "--limit, --batch-size and --min-topic-questions must be >= 1"
    unknown = [s for s in args.subjects if s not in SUBJECTS]
    if unknown:
        return f"unknown subject(s) {unknown}: choose from {sorted(SUBJECTS)}"
    for prefix in args.seed_prefix:
        if prefix.upper().startswith(FORBIDDEN_SEED_PREFIXES):
            return (
                f"--seed-prefix {prefix!r} is refused: a question with that code is marked OWNED by whoever uploaded "
                "it, or comes from a third party; only material H2Edu wrote itself goes to SYSTEM_PUBLIC"
            )
    if args.clear_pending_rights and args.clear_pending_rights not in CLEARABLE_RIGHTS:
        return f"--clear-pending-rights must be one of {CLEARABLE_RIGHTS}"
    if not args.apply:
        return None
    reason = (args.audit_reason or "").strip()
    if not MIN_AUDIT_REASON <= len(reason) <= MAX_AUDIT_REASON:
        return f"--apply needs --audit-reason ({MIN_AUDIT_REASON}-{MAX_AUDIT_REASON} characters): who decided, and why"
    if args.operator_user_id is None:
        return "--apply needs --operator-user-id: the existing user who signs the reviews and the publications"
    if not args.json_out:
        return "--apply needs --json-out: the report lists every question that was changed"
    return None


async def run(args: argparse.Namespace) -> dict[str, Any]:
    report: dict[str, Any] = {
        "mode": "APPLY" if args.apply else "DRY RUN", "started_at": datetime.now(UTC).isoformat(),
        "audit_reason": (args.audit_reason or "").strip() or None,
    }  # fmt: skip
    if problem := check_args(args):
        report["error"] = problem
        return report
    async with tenant_transaction(SYSTEM_PUBLIC_TENANT_ID) as session:  # the owner: read-only look-ups
        pilot = await session.scalar(text("SELECT id FROM tenants WHERE slug = :s"), {"s": args.pilot_tenant})
        source_slug = args.source_tenant or args.pilot_tenant
        source = await session.scalar(text("SELECT id FROM tenants WHERE slug = :s"), {"s": source_slug})
        found_user = (
            None
            if args.operator_user_id is None
            else await session.scalar(text("SELECT 1 FROM users WHERE id = :u"), {"u": args.operator_user_id})
        )
        operator_ok = args.operator_user_id is None or found_user is not None
    if pilot is None or source is None:
        report["error"] = f"tenant {args.pilot_tenant if pilot is None else args.source_tenant!r} does not exist"
        return report
    if SYSTEM_PUBLIC_TENANT_ID in (pilot, source):
        report["error"] = "the pilot and source tenants cannot be the system tenant: the pilot bank stays private"
        return report
    if not operator_ok:
        report["error"] = f"--operator-user-id {args.operator_user_id} is not a user"
        return report
    subjects = tuple(args.subjects)
    tenants = {"system": SYSTEM_PUBLIC_TENANT_ID, "pilot": pilot}
    report["before"] = await snapshot(tenants, subjects)
    if args.seed_system_public:
        report["seed_system_public"] = await seed_system_public(args, source, args.operator_user_id)
    if args.promote_pilot_bank:
        report["promote_pilot_bank"] = await promote_pilot_bank(args, pilot, args.operator_user_id)
    if args.apply:
        report["after"] = await snapshot(tenants, subjects)
    report["finished_at"] = datetime.now(UTC).isoformat()
    return json.loads(json.dumps(report, default=str, ensure_ascii=False))


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="Controlled promotion of data for the SEO pages and the teacher pilot (dry run unless --apply)."
    )
    p.add_argument(
        "--seed-system-public", action="store_true", help="copy H2Edu's own questions to SYSTEM_PUBLIC, + lessons"
    )
    p.add_argument(
        "--promote-pilot-bank", action="store_true", help="publish crawled DRAFT questions in the pilot tenant"
    )
    p.add_argument(
        "--apply", action="store_true", help="write for real (needs --audit-reason, --operator-user-id, --json-out)"
    )
    p.add_argument("--dry-run", action="store_true", help="the default; only counts, nothing is written")
    p.add_argument("--audit-reason", help="who decided and why: recorded on every review decision")
    p.add_argument("--operator-user-id", type=uuid.UUID, help="the existing user who signs reviews and publications")
    p.add_argument("--json-out", help="write the report here (required with --apply)")
    p.add_argument("--pilot-tenant", default=DEFAULT_PILOT_TENANT, help=f"slug (default {DEFAULT_PILOT_TENANT})")
    p.add_argument("--source-tenant", help="slug of the tenant H2Edu's own questions are read from (default: pilot)")
    p.add_argument("--seed-prefix", action="append", help="a code prefix of H2Edu-written questions (default DEMO-)")
    p.add_argument("--source-prefix", action="append", help="a code prefix of the crawled drafts (default CRW-)")
    p.add_argument("--limit", type=int, default=3000, help="pilot bank: at most this many promotions in this run")
    p.add_argument("--subjects", nargs="+", default=list(SUBJECTS), help=f"pilot subjects, from {sorted(SUBJECTS)}")
    p.add_argument(
        "--clear-pending-rights", choices=CLEARABLE_RIGHTS, default=None,
        help="the operator's decision that crawled PENDING_REVIEW questions may be used inside the pilot tenant; "
        "without it they are not promoted",
    )  # fmt: skip
    p.add_argument("--batch-size", type=int, default=100, help="questions per transaction")
    p.add_argument("--min-topic-questions", type=int, default=3, help="published questions a topic needs for a lesson")
    p.add_argument("--skip-lessons", action="store_true", help="--seed-system-public: do not build the lessons")
    return p


def main(argv: list[str] | None = None) -> int:
    args = normalize(build_parser().parse_args(argv))
    if problem := check_args(args):
        print(problem, file=sys.stderr)
        return 2
    report = asyncio.run(run(args))
    payload = json.dumps(report, indent=2, ensure_ascii=False)
    if args.json_out:
        Path(args.json_out).write_text(payload, encoding="utf-8")
    printable = {k: v for k, v in report.items()}
    for section in ("seed_system_public", "promote_pilot_bank"):
        for heavy in ("promoted_questions", "created_questions"):
            if isinstance(printable.get(section), dict):
                printable[section] = {k: v for k, v in printable[section].items() if k != heavy}
    print(json.dumps(printable, indent=2, ensure_ascii=False))
    return 1 if "error" in report else 0


if __name__ == "__main__":
    raise SystemExit(main())
