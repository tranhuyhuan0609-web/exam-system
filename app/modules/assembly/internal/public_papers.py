"""Public practice papers (SEO Phase 1): the system tenant's PUBLISHED, SYSTEM_PUBLIC, FREE papers, read by a visitor
by slug or id, and the command that assembles them from the public question bank.

A visitor reads a paper's identity, its matrix (sections, item types, points) and its questions' stems and options:
never an answer, a key or a rationale (the answer key lives in `assessment_answer_keys`, which is not read here).
The answer of each question is shown, or hidden, on the question's own page by its guard (an assignment open now).

`publish_public_papers` assembles practice papers from the public bank, one book (canonical taxonomy node) at a time,
with the teacher-matrix mode of `assemble_assessment` (N questions of the book's subtree), then publishes them the
official way (`publish_assessment`: frozen version, answer key, publication log, outbox event).
"""

from __future__ import annotations

import re
import unicodedata
import uuid
import zlib
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.assembly.internal.models import Assessment, AssessmentVersion
from app.modules.assembly.internal.service import (
    AssemblyShortageFailed,
    TopicCount,
    assemble_assessment,
    create_assessment,
    publish_assessment,
)
from app.platform.models import SYSTEM_PUBLIC_TENANT_ID

PUBLIC_EXAM_TYPE = "PRACTICE_PUBLIC"
FRAMEWORK = "THPTQG_2025"


def slugify(value: str, max_len: int = 150) -> str:
    """ASCII URL slug of a Vietnamese title (`Đề trắc nghiệm Toán 10` -> `de-trac-nghiem-toan-10`)."""
    raw = unicodedata.normalize("NFD", value.replace("đ", "d").replace("Đ", "D"))
    ascii_only = "".join(ch for ch in raw if unicodedata.category(ch) != "Mn")
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_only.lower()).strip("-")
    return slug[:max_len].rstrip("-")


def _public() -> list[Any]:
    return [
        Assessment.tenant_id == SYSTEM_PUBLIC_TENANT_ID,
        Assessment.visibility_scope == "SYSTEM_PUBLIC",
        Assessment.publication_status == "PUBLISHED",
        Assessment.access_tier == "FREE",
        Assessment.current_version_id.is_not(None),
        Assessment.slug.is_not(None),
    ]


@dataclass(frozen=True, slots=True)
class PublicPaperEntry:
    id: uuid.UUID
    slug: str
    title: str
    subject_code: str
    grade_band: str
    exam_type_code: str
    question_count: int
    duration_seconds: int
    total_points: Decimal
    created_at: datetime


@dataclass(frozen=True, slots=True)
class PublicPaperItem:
    sequence_order: int
    section_code: str
    points: Decimal
    question_id: uuid.UUID
    item_type: str
    difficulty_level: str
    stem: dict[str, Any]
    options: list[dict[str, Any]]


@dataclass(frozen=True, slots=True)
class PublicPaper:
    entry: PublicPaperEntry
    items: tuple[PublicPaperItem, ...]

    def sections(self) -> list[dict[str, Any]]:
        """The paper's matrix: per section, its item type, question count and points."""
        out: dict[str, dict[str, Any]] = {}
        for item in self.items:
            row = out.setdefault(
                item.section_code,
                {"section_code": item.section_code, "item_type": item.item_type, "question_count": 0,
                 "points": Decimal("0")},
            )  # fmt: skip
            row["question_count"] += 1
            row["points"] += item.points
        return list(out.values())


async def _entries(session: AsyncSession, conditions: list[Any], limit: int) -> list[PublicPaperEntry]:
    rows = (
        await session.execute(
            select(Assessment, AssessmentVersion)
            .join(AssessmentVersion, AssessmentVersion.id == Assessment.current_version_id)
            .where(*conditions)
            .order_by(Assessment.id)
            .limit(limit)
        )
    ).all()
    counts = {}
    if rows:
        counted = await session.execute(
            text("SELECT assessment_version_id, count(*) FROM assessment_items "
                 "WHERE assessment_version_id = ANY(CAST(:v AS uuid[])) GROUP BY 1"),
            {"v": [str(v.id) for _, v in rows]},
        )  # fmt: skip
        counts = {r[0]: int(r[1]) for r in counted.all()}
    return [
        PublicPaperEntry(
            a.id, a.slug or "", a.title, a.subject_code, a.grade_band, a.exam_type_code, counts.get(v.id, 0),
            int(v.duration_seconds), Decimal(v.total_points), a.created_at,
        )  # fmt: skip
        for a, v in rows
    ]


async def list_public_assessments(
    session: AsyncSession, *, after_id: uuid.UUID | None, limit: int, subject_code: str | None = None
) -> tuple[list[PublicPaperEntry], bool]:
    """(entries, has_more): the public papers by ascending id after `after_id`. Run in the system tenant."""
    conditions = _public()
    if after_id is not None:
        conditions.append(Assessment.id > after_id)
    if subject_code:
        conditions.append(Assessment.subject_code == subject_code.strip().upper())
    entries = await _entries(session, conditions, limit + 1)
    return entries[:limit], len(entries) > limit


async def get_public_assessment(session: AsyncSession, slug_or_id: str) -> PublicPaper | None:
    """A public paper by slug (or by id), with its questions' stems and options (no answer). None otherwise."""
    conditions = _public()
    try:
        conditions.append(Assessment.id == uuid.UUID(slug_or_id))
    except ValueError:
        conditions.append(Assessment.slug == slug_or_id.strip().lower())
    found = await _entries(session, conditions, 1)
    if not found:
        return None
    entry = found[0]
    rows = (
        await session.execute(
            text(
                "SELECT i.sequence_order, i.section_code, i.points, q.id, q.item_type, q.difficulty_level, "
                "       v.stem_json, v.options_json "
                "FROM assessments a JOIN assessment_items i ON i.assessment_version_id = a.current_version_id "
                "JOIN question_versions v ON v.id = i.question_version_id JOIN questions q ON q.id = v.question_id "
                "WHERE a.id = :a ORDER BY i.sequence_order"
            ),
            {"a": entry.id},
        )
    ).all()
    items = tuple(
        PublicPaperItem(
            int(r[0]), r[1], Decimal(r[2]), r[3], r[4], r[5], dict(r[6] or {}), [dict(o) for o in (r[7] or [])]
        )
        for r in rows
    )
    return PublicPaper(entry, items)


# --- assembling the public practice papers ----------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class BookPool:
    code: str  # the canonical book taxonomy code, e.g. "toan-10"
    node_id: uuid.UUID
    name: str
    subject_code: str
    grade: int
    available: int  # public, publishable SINGLE_CHOICE questions in the book's subtree


@dataclass(slots=True)
class PublicPapersReport:
    planned: list[dict[str, Any]] = field(default_factory=list)
    published: list[dict[str, Any]] = field(default_factory=list)
    skipped: list[dict[str, Any]] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {"planned": self.planned, "published": self.published, "skipped": self.skipped}


_BOOK_POOLS_SQL = """
SELECT b.code, b.id, coalesce(bv.name, b.code), upper(s.code), count(q.id)
FROM taxonomy_nodes b
JOIN taxonomy_nodes s ON s.id = b.parent_id AND s.node_type = 'SUBJECT'
LEFT JOIN taxonomy_node_versions bv ON bv.taxonomy_node_id = b.id AND bv.version_no = b.current_version_no
LEFT JOIN taxonomy_nodes qn ON qn.code_path <@ b.code_path
LEFT JOIN questions q ON q.primary_taxonomy_node_id = qn.id AND q.tenant_id = :t
     AND q.publication_status = 'PUBLISHED' AND q.verification_status = 'VERIFIED' AND q.item_type = 'SINGLE_CHOICE'
     AND q.visibility_scope = 'SYSTEM_PUBLIC' AND q.access_tier = 'FREE'
WHERE b.tenant_id = :t AND b.code ~ '^[a-z-]+-[0-9]+$'
GROUP BY 1, 2, 3, 4
HAVING count(q.id) > 0
ORDER BY 1
"""


async def book_pools(session: AsyncSession) -> list[BookPool]:
    """Every canonical book (`k12.<subject>.<book>`) with public single-choice questions. Run in the system tenant."""
    rows = (await session.execute(text(_BOOK_POOLS_SQL), {"t": SYSTEM_PUBLIC_TENANT_ID})).all()
    subjects = {"MATH": "MATH", "PHYSICS": "PHYSICS", "CHEMISTRY": "CHEMISTRY", "BIOLOGY": "BIOLOGY"}
    out = []
    for code, node_id, name, subject, available in rows:
        subject_code = subjects.get(subject.removeprefix("K12."), subject.removeprefix("K12."))
        out.append(BookPool(code, node_id, name, subject_code, int(code.rsplit("-", 1)[1]), int(available)))
    return out


def paper_title(book: BookPool, number: int) -> str:
    return f"Đề trắc nghiệm {book.name} – Đề số {number}"


async def publish_public_papers(
    session: AsyncSession,
    *,
    published_by: uuid.UUID,
    questions_per_paper: int = 20,
    papers_per_book: int = 2,
    duration_seconds: int = 1800,
    dry_run: bool = True,
) -> PublicPapersReport:
    """Assemble and publish up to `papers_per_book` practice papers of `questions_per_paper` single-choice questions
    per book that has enough public questions. Idempotent by slug: a paper already there is skipped. Each paper
    is its own savepoint (a shortage or a refused publish leaves nothing behind). Run in the system tenant."""
    report = PublicPapersReport()
    for book in await book_pools(session):
        papers = min(papers_per_book, book.available // questions_per_paper)
        if papers == 0:
            report.skipped.append({"book": book.code, "reason": "NOT_ENOUGH_QUESTIONS", "available": book.available})
            continue
        for number in range(1, papers + 1):
            title = paper_title(book, number)
            slug = slugify(title)
            plan = {"book": book.code, "slug": slug, "title": title, "questions": questions_per_paper}
            exists = await session.scalar(
                select(Assessment.id).where(Assessment.tenant_id == SYSTEM_PUBLIC_TENANT_ID, Assessment.slug == slug)
            )
            if exists is not None:
                report.skipped.append({**plan, "reason": "ALREADY_THERE"})
                continue
            report.planned.append(plan)
            if dry_run:
                continue
            try:
                async with session.begin_nested():
                    paper = await create_assessment(
                        session, tenant_id=SYSTEM_PUBLIC_TENANT_ID, title=title, subject_code=book.subject_code,
                        grade_band=f"GRADE_{book.grade}", exam_type_code=PUBLIC_EXAM_TYPE,
                        visibility_scope="SYSTEM_PUBLIC", access_tier="FREE", rights_status="ALLOWED_DERIVATIVE",
                    )  # fmt: skip
                    await session.execute(update(Assessment).where(Assessment.id == paper.id).values(slug=slug))
                    await assemble_assessment(
                        session, paper.id, framework_code=FRAMEWORK, random_seed=zlib.crc32(slug.encode()) & 0x7FFFFFFF,
                        subject_code=book.subject_code,
                        taxonomy_counts=[TopicCount(book.node_id, questions_per_paper, item_types=("SINGLE_CHOICE",))],
                        total_points=Decimal("10"), duration_seconds=duration_seconds,
                    )  # fmt: skip
                    await publish_assessment(session, paper.id, published_by=published_by)
            except AssemblyShortageFailed as exc:
                report.skipped.append({**plan, "reason": "SHORTAGE", "detail": str(exc)[:200]})
                continue
            report.published.append({**plan, "assessment_id": str(paper.id)})
    return report
