"""Rebuild each harvested Drive exam file as a named paper (dev tool, dry-run by default).

`python -m app.cli ingest-thpt --subjects EXAM25_MATH,... --apply` stores every question of an exam file as its own
bank question (`GDRIVE-<file id>-Q<nnn>`) and keeps the paper's catalogue name in the file's
`source_documents.inferred_metadata_json.exam` (see `app/modules/drive_sync/internal/exam_naming.py`). Once Flow 2 /
Flow 3 have published those questions, this script puts each paper back together, in its original order, as an
assessment named the way the exam sites name them (`Đề thi thử TN THPT 2025 môn Toán – Sở GD&ĐT Hà Tĩnh – Lần 2`):

* SCHOOL_EXAM (school, Sở, cluster, Ministry papers): published inside the tenant (`THPT_MOCK`), cleared for the
  public catalogue by the product owner, so `rights_status = ALLOWED_DERIVATIVE`.
* REVIEW_SET (teacher / channel sets): kept as a DRAFT (`THPT_REVIEW`, `PENDING_REVIEW`) for the editors to rework
  and re-brand before learners see it; never published by this script.
* A `BO_DE` file (many papers in one file) or a paper with too few published questions is skipped and reported.

Points follow THPT 2025+: 0.25 per Part I item, 1.00 per Part II cluster, Part III 0.50 (Toán) or 0.25 (others).
Idempotent: the assessment id is written back into the file's metadata (`exam_assessment_id`) and a re-run skips it.

    python scripts/build_drive_exams.py                      # plan only
    python scripts/build_drive_exams.py --apply --subject EXAM25_MATH
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import uuid
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.modules.drive_sync.internal.exam_naming import slugify as slugify_title  # noqa: E402 (pure, no DB)

PART_POINTS = {"SINGLE_CHOICE": Decimal("0.25"), "CLUSTER_TRUE_FALSE": Decimal("1.00")}
SHORT_POINTS = {"MATH": Decimal("0.50")}
DEFAULT_SHORT_POINTS = Decimal("0.25")
DURATION_MINUTES = {"MATH": 90, "LIT": 120}
DEFAULT_DURATION_MINUTES = 50
FRAMEWORK_CODE = "THPTQG_2025"  # gives the scoring scheme; the structure is the paper's own
SNAPSHOT_FRAMEWORK_CODE = "DRIVE_EXAM"
EXAM_TYPE = {"SCHOOL_EXAM": "THPT_MOCK", "REVIEW_SET": "THPT_REVIEW"}
# School / Sở papers are open to everyone; the internal review sets are a Pro-plan benefit.
ACCESS_TIER = {"SCHOOL_EXAM": "FREE", "REVIEW_SET": "STUDENT_PRO"}
INTERNAL_TITLE_PREFIX = "Đề ôn THPTQG {year} môn {subject} – Đề số "


def internal_title(exam: dict[str, Any], taken_titles: set[str]) -> str:
    """The H2Edu name of an internal review paper: `Đề ôn THPTQG 2026 môn Toán – Đề số 7`, numbered on from the
    tenant's papers of the same subject and year (the source's own name stays in the file's metadata)."""
    prefix = INTERNAL_TITLE_PREFIX.format(year=exam.get("year"), subject=exam.get("subject_label"))
    used = {int(t[len(prefix) :]) for t in taken_titles if t.startswith(prefix) and t[len(prefix) :].isdigit()}
    n = 1
    while n in used:
        n += 1
    title = f"{prefix}{n}"
    taken_titles.add(title)
    return title


def points_for(item_type: str, subject_code: str) -> Decimal | None:
    """THPT 2025+ points of one item, or None for a type a timed paper cannot hold."""
    if item_type == "SHORT_NUMERIC":
        return SHORT_POINTS.get(subject_code, DEFAULT_SHORT_POINTS)
    return PART_POINTS.get(item_type)


@dataclass(frozen=True, slots=True)
class BankQuestion:
    number: int
    version_id: uuid.UUID
    item_type: str
    published: bool


@dataclass(slots=True)
class PaperPlan:
    source_document_id: uuid.UUID
    title: str
    slug: str
    source_class: str
    subject_code: str
    items: list[tuple[uuid.UUID, Decimal]] = field(default_factory=list)
    expected: int = 0
    skipped_reason: str | None = None

    @property
    def publish(self) -> bool:
        return self.source_class == "SCHOOL_EXAM"


def plan_paper(
    *,
    source_document_id: uuid.UUID,
    exam: dict[str, Any],
    subject_code: str,
    questions: list[BankQuestion],
    expected: int,
    min_ratio: float,
    min_questions: int,
) -> PaperPlan:
    """Keep the published questions of one paper in their original order, or say why the paper is not built."""
    plan = PaperPlan(
        source_document_id=source_document_id, title=str(exam["title"]), slug=str(exam["slug"]),
        source_class=str(exam.get("source_class") or "REVIEW_SET"), subject_code=subject_code, expected=expected,
    )  # fmt: skip
    if exam.get("kind") == "BO_DE":
        plan.skipped_reason = "MANY_PAPERS_IN_ONE_FILE"
        return plan
    for q in sorted(questions, key=lambda q: q.number):
        pts = points_for(q.item_type, subject_code)
        if q.published and pts is not None:
            plan.items.append((q.version_id, pts))
    total = max(expected, len(questions))
    if len(plan.items) < min_questions:
        plan.skipped_reason = f"TOO_FEW_PUBLISHED:{len(plan.items)}/{total}"
    elif total and len(plan.items) / total < min_ratio:
        plan.skipped_reason = f"INCOMPLETE:{len(plan.items)}/{total}"
    return plan


def unique_slug(slug: str, taken: set[str]) -> str:
    """`slug`, or `slug-2`, `slug-3`… when another paper of the tenant already has it (same school, other round)."""
    candidate, n = slug, 2
    while candidate in taken:
        candidate, n = f"{slug}-{n}", n + 1
    taken.add(candidate)
    return candidate


async def _papers(tenant_id: uuid.UUID, subject_key: str | None) -> list[dict[str, Any]]:
    from sqlalchemy import text

    from app.platform.tenancy import tenant_transaction

    async with tenant_transaction(tenant_id) as session:
        rows = (
            await session.execute(
                text(
                    "SELECT id, inferred_metadata_json AS meta FROM source_documents "
                    "WHERE tenant_id = :t AND inferred_metadata_json ? 'exam' "
                    "AND (CAST(:k AS text) IS NULL OR inferred_metadata_json->>'subject_key' = :k) ORDER BY created_at"
                ),
                {"t": tenant_id, "k": subject_key},
            )
        ).all()
        out = []
        for r in rows:
            meta = r.meta or {}
            drive_id = str(meta.get("drive_file_id") or "")
            qs = (
                await session.execute(
                    text(
                        "SELECT q.stable_code, q.current_version_id, q.item_type, "
                        "       (q.publication_status = 'PUBLISHED' AND q.verification_status = 'VERIFIED') AS ok "
                        "FROM questions q WHERE q.tenant_id = :t AND q.stable_code LIKE :p "
                        "AND q.current_version_id IS NOT NULL"
                    ),
                    {"t": tenant_id, "p": f"GDRIVE-{drive_id[:12]}-Q%"},
                )
            ).all()
            out.append({"id": r.id, "meta": meta, "questions": qs})
        taken = set(
            (
                await session.execute(
                    text("SELECT slug FROM assessments WHERE tenant_id = :t AND slug IS NOT NULL"), {"t": tenant_id}
                )
            ).scalars()
        )
        titles = set((await session.execute(text("SELECT title FROM assessments WHERE tenant_id = :t"),
                                            {"t": tenant_id})).scalars())  # fmt: skip
    return [{**p, "taken": taken, "titles": titles} for p in out]


def _bank_questions(rows: list[Any]) -> list[BankQuestion]:
    out = []
    for r in rows:
        try:
            number = int(str(r.stable_code).rsplit("-Q", 1)[1])
        except (IndexError, ValueError):
            continue
        out.append(BankQuestion(number, r.current_version_id, r.item_type, bool(r.ok)))
    return out


async def _build(tenant_id: uuid.UUID, actor: uuid.UUID, plan: PaperPlan, slug: str) -> uuid.UUID:
    from sqlalchemy import text

    from app.modules.assembly.public import assemble_from_question_versions, create_assessment, publish_assessment
    from app.platform.tenancy import tenant_transaction

    async with tenant_transaction(tenant_id) as session:
        paper = await create_assessment(
            session, tenant_id=tenant_id, title=plan.title, subject_code=plan.subject_code, grade_band="GRADE_12",
            exam_type_code=EXAM_TYPE.get(plan.source_class, "THPT_REVIEW"),
            access_tier=ACCESS_TIER.get(plan.source_class, "STUDENT_PRO"),
            rights_status="ALLOWED_DERIVATIVE" if plan.publish else "PENDING_REVIEW",
        )  # fmt: skip
        await session.execute(
            text("UPDATE assessments SET slug = :s WHERE id = :id"), {"s": slug, "id": paper.id}
        )
        await assemble_from_question_versions(
            session, paper.id, items=plan.items, framework_code=FRAMEWORK_CODE,
            random_seed=int(uuid.uuid5(uuid.NAMESPACE_URL, slug).hex[:8], 16),
            duration_seconds=DURATION_MINUTES.get(plan.subject_code, DEFAULT_DURATION_MINUTES) * 60,
            snapshot_framework_code=SNAPSHOT_FRAMEWORK_CODE,
        )  # fmt: skip
        if plan.publish:
            await publish_assessment(session, paper.id, published_by=actor, correlation_id=f"drive-exam:{slug}")
        await session.execute(
            text(
                "UPDATE source_documents SET inferred_metadata_json = inferred_metadata_json || "
                "jsonb_build_object('exam_assessment_id', CAST(:a AS text)) WHERE id = :id"
            ),
            {"a": str(paper.id), "id": plan.source_document_id},
        )
    return paper.id


async def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--tenant", default="h2edu-demo")
    parser.add_argument("--subject", help="one exam root, e.g. EXAM25_MATH (default: all)")
    parser.add_argument("--min-ratio", type=float, default=0.8, help="published share of the paper needed (0.8)")
    parser.add_argument("--min-questions", type=int, default=10)
    parser.add_argument("--limit", type=int, help="papers built per run")
    parser.add_argument("--apply", action="store_true", help="write to the database (default: plan only)")
    parser.add_argument("--operator-user-id", type=uuid.UUID)
    parser.add_argument("--json-out")
    args = parser.parse_args(argv)

    from app.cli import _operator_user, _tenant_id_by_slug
    from app.modules.drive_sync.public import ALL_DRIVE_ROOTS

    tenant_id = await _tenant_id_by_slug(args.tenant)
    if tenant_id is None:
        print(f"Error: NO_SUCH_TENANT {args.tenant!r}", file=sys.stderr)
        return 2
    actor = await _operator_user(tenant_id, args.operator_user_id)
    if actor is None and args.apply:
        print("Error: NO_OPERATOR_USER", file=sys.stderr)
        return 2

    report: dict[str, Any] = {"mode": "apply" if args.apply else "plan", "papers": []}
    built = 0
    for paper in await _papers(tenant_id, args.subject):
        meta, exam = paper["meta"], paper["meta"]["exam"]
        entry: dict[str, Any] = {"title": exam["title"], "source_class": exam.get("source_class")}
        if meta.get("exam_assessment_id"):
            report["papers"].append({**entry, "status": "ALREADY_BUILT", "assessment_id": meta["exam_assessment_id"]})
            continue
        spec = ALL_DRIVE_ROOTS.get(str(meta.get("subject_key")))
        plan = plan_paper(
            source_document_id=paper["id"], exam=exam, subject_code=spec.subject_code if spec else "MATH",
            questions=_bank_questions(paper["questions"]), expected=int(meta.get("expected_questions") or 0),
            min_ratio=args.min_ratio, min_questions=args.min_questions,
        )  # fmt: skip
        entry.update(questions=len(plan.items), expected=plan.expected)
        if plan.skipped_reason:
            report["papers"].append({**entry, "status": "SKIPPED", "reason": plan.skipped_reason})
            continue
        if args.limit is not None and built >= args.limit:
            report["papers"].append({**entry, "status": "LIMIT"})
            continue
        if plan.source_class == "REVIEW_SET":
            plan.title = internal_title(exam, paper["titles"])
            plan.slug = slugify_title(plan.title)
            entry["title"], entry["source_title"] = plan.title, exam["title"]
        slug = unique_slug(plan.slug, paper["taken"])
        if not args.apply:
            report["papers"].append({**entry, "status": "PLANNED", "slug": slug, "publish": plan.publish})
            built += 1
            continue
        try:
            assessment_id = await _build(tenant_id, actor, plan, slug)  # type: ignore[arg-type]
        except Exception as exc:  # one paper failing never stops the run
            report["papers"].append({**entry, "status": "ERROR", "reason": f"{type(exc).__name__}: {exc}"[:300]})
            continue
        built += 1
        report["papers"].append(
            {**entry, "status": "PUBLISHED" if plan.publish else "DRAFT", "slug": slug,
             "assessment_id": str(assessment_id)}  # fmt: skip
        )
    statuses: dict[str, int] = {}
    for p in report["papers"]:
        statuses[p["status"]] = statuses.get(p["status"], 0) + 1
    report["summary"] = statuses
    text_out = json.dumps(report, ensure_ascii=False, indent=2, default=str)
    if args.json_out:
        Path(args.json_out).write_text(text_out, encoding="utf-8")
    print(json.dumps(report["summary"], ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
