"""Idempotent seed of the SGK curricula into SYSTEM_PUBLIC.

* `seed_k12_catalog`: the KNTT books of `app/domain/k12_curriculum_data.py` (every subject and grade, or a selection):
  one canonical taxonomy tree `k12.<subject>.<book>.<chapter>.<lesson>` plus a PUBLISHED curriculum version per book;
* `seed_other_series`: Chân trời sáng tạo and Cánh diều (`app/domain/k12_other_books_data.py`, DRAFT data): their own
  curriculum versions (DRAFT: invisible until an editor checks them against the books), whose chapters and lessons are
  mapped (`taxonomy_mappings`) onto the KNTT taxonomy nodes of the same subject and grade, so the three series share
  one topic tree, one set of Dạng and one question bank.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Iterable
from dataclasses import dataclass, field
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.cross_curriculum_mapper import extract_topic_key, map_other_book_to_kntt, match_similarity
from app.domain.k12_curriculum_data import get_master_k12_catalog
from app.domain.k12_other_books_data import BOOK_SERIES, get_other_book_catalog
from app.modules.curriculum.internal.default_dangs import DEFAULT_KNTT_DANGS
from app.modules.curriculum.internal.models import (
    CurriculumNode,
    CurriculumVersion,
    TaxonomyMapping,
)
from app.modules.curriculum.internal.service import (
    create_curriculum_node,
    create_curriculum_version,
    map_curriculum_to_taxonomy,
)
from app.modules.taxonomy.public import (
    TaxonomyNodeRecord,
    create_node_version,
    create_taxonomy_node,
    get_node_by_code,
    list_taxonomy_hints,
    normalize_ltree_label,
)
from app.platform.models import SYSTEM_PUBLIC_TENANT_ID
from app.platform.tenancy import DbRole, tenant_transaction

TARGET_GRADES = frozenset({10, 11, 12})
TARGET_SUBJECT_SLUGS = frozenset(
    {
        "toan-10",
        "vat-li-10",
        "toan-11",
        "vat-li-11",
        "toan-12",
        "vat-li-12",
    }
)
SUBJECT_TITLES = {
    "MATH": "Toán học",
    "PHYSICS": "Vật lí",
    "CHEMISTRY": "Hóa học",
    "BIOLOGY": "Sinh học",
    "ENG": "Tiếng Anh",
    "LIT": "Ngữ văn",
    "HIST": "Lịch sử",
    "GEO": "Địa lí",
    "HIST_GEO": "Lịch sử và Địa lí",
    "CIVIC": "Giáo dục công dân / Giáo dục kinh tế và pháp luật",
    "INFO": "Tin học",
    "SCI": "Khoa học tự nhiên",
    "TECH": "Công nghệ",
}
# The default of `seed-k12`: THCS and THPT (6-12), the subjects the bank and the exams use. At THCS, Khoa học tự
# nhiên (SCI) and Lịch sử và Địa lí (HIST_GEO) are where Vật lí / Hóa / Sinh and Lịch sử / Địa lí live.
DEFAULT_K12_GRADES = frozenset(range(6, 13))
DEFAULT_K12_SUBJECTS = frozenset(
    {"MATH", "PHYSICS", "CHEMISTRY", "BIOLOGY", "ENG", "LIT", "HIST", "GEO", "CIVIC", "INFO", "SCI", "HIST_GEO"}
)


@dataclass(frozen=True, slots=True)
class SeedKnttResult:
    """Counts of newly inserted records from a KNTT seed run."""

    taxonomy_nodes_created: int
    curriculum_versions_created: int
    curriculum_nodes_created: int
    mappings_created: int


async def _ensure_taxonomy_node(
    session: AsyncSession,
    *,
    code: str,
    node_type: str,
    name: str,
    parent: TaxonomyNodeRecord | None,
) -> tuple[TaxonomyNodeRecord, int]:
    existing = await get_node_by_code(session, code=code, tenant_id=SYSTEM_PUBLIC_TENANT_ID)
    if existing is not None:
        return existing, 0
    leaf = normalize_ltree_label(code.rsplit(".", 1)[-1])
    code_path = f"{parent.code_path}.{leaf}" if parent is not None else leaf
    node, _ = await create_taxonomy_node(
        session,
        tenant_id=SYSTEM_PUBLIC_TENANT_ID,
        node_type=node_type,
        code=code,
        name=name,
        visibility_scope="SYSTEM_PUBLIC",
        parent_id=parent.id if parent is not None else None,
        code_path=code_path,
        is_active=True,
    )
    return node, 1


async def _ensure_curriculum_version(
    session: AsyncSession,
    *,
    code: str,
    name: str,
    subject_code: str,
    grade: int,
    version_label: str = "KNTT",
    status: str = "PUBLISHED",
) -> tuple[uuid.UUID, int]:
    existing_id = await session.scalar(
        select(CurriculumVersion.id).where(
            CurriculumVersion.tenant_id == SYSTEM_PUBLIC_TENANT_ID,
            CurriculumVersion.code == code,
        )
    )
    if existing_id is not None:
        return existing_id, 0
    created = await create_curriculum_version(
        session,
        tenant_id=SYSTEM_PUBLIC_TENANT_ID,
        code=code,
        name=name,
        subject_code=subject_code,
        grade_band=f"GRADE_{grade}",
        version_label=version_label,
        visibility_scope="SYSTEM_PUBLIC",
        status=status,
    )
    return created.id, 1


async def _ensure_curriculum_node(
    session: AsyncSession,
    *,
    curriculum_version_id: uuid.UUID,
    node_level: str,
    code: str,
    title: str,
    parent_id: uuid.UUID | None,
    sequence_order: int,
) -> tuple[uuid.UUID, int]:
    existing_id = await session.scalar(
        select(CurriculumNode.id).where(
            CurriculumNode.curriculum_version_id == curriculum_version_id,
            CurriculumNode.code == code,
        )
    )
    if existing_id is not None:
        return existing_id, 0
    created = await create_curriculum_node(
        session,
        tenant_id=SYSTEM_PUBLIC_TENANT_ID,
        curriculum_version_id=curriculum_version_id,
        node_level=node_level,
        code=code,
        title=title,
        parent_id=parent_id,
        sequence_order=sequence_order,
    )
    return created.id, 1


async def _ensure_mapping(
    session: AsyncSession,
    *,
    curriculum_node_id: uuid.UUID,
    taxonomy_node_id: uuid.UUID,
    weight: Decimal = Decimal("1.00"),
) -> int:
    existing_id = await session.scalar(
        select(TaxonomyMapping.id).where(
            TaxonomyMapping.curriculum_node_id == curriculum_node_id,
            TaxonomyMapping.taxonomy_node_id == taxonomy_node_id,
        )
    )
    if existing_id is not None:
        return 0
    await map_curriculum_to_taxonomy(
        session,
        tenant_id=SYSTEM_PUBLIC_TENANT_ID,
        curriculum_node_id=curriculum_node_id,
        taxonomy_node_id=taxonomy_node_id,
        mapping_weight=weight,
    )
    return 1


async def _seed_subject_book(
    session: AsyncSession,
    *,
    grade: int,
    subject: dict,
    subject_root: TaxonomyNodeRecord,
) -> SeedKnttResult:
    slug = subject["slug"]
    subject_code = subject["subject_code"]

    grade_topic, tax_cnt = await _ensure_taxonomy_node(
        session, code=slug, node_type="TOPIC", name=subject["name"], parent=subject_root
    )
    cv_id, cv_cnt = await _ensure_curriculum_version(
        session,
        code=f"kntt-{slug}",
        name=f"{subject['name']} - Kết nối tri thức",
        subject_code=subject_code,
        grade=grade,
    )

    cn_cnt = 0
    map_cnt = 0
    for ch_idx, chapter in enumerate(subject.get("chapters", []), start=1):
        ch_tax_code = f"{slug}.{chapter['id']}"
        ch_tax, added = await _ensure_taxonomy_node(
            session, code=ch_tax_code, node_type="TOPIC", name=chapter["title"], parent=grade_topic
        )
        tax_cnt += added

        ch_cn_id, added = await _ensure_curriculum_node(
            session,
            curriculum_version_id=cv_id,
            node_level="CHAPTER",
            code=chapter["id"],
            title=chapter["title"],
            parent_id=None,
            sequence_order=ch_idx,
        )
        cn_cnt += added
        map_cnt += await _ensure_mapping(session, curriculum_node_id=ch_cn_id, taxonomy_node_id=ch_tax.id)

        for l_idx, lesson in enumerate(chapter.get("lessons", []), start=1):
            l_tax, added = await _ensure_taxonomy_node(
                session,
                code=f"{ch_tax_code}.{lesson['id']}",
                node_type="CONCEPT",
                name=lesson["title"],
                parent=ch_tax,
            )
            tax_cnt += added

            l_cn_id, added = await _ensure_curriculum_node(
                session,
                curriculum_version_id=cv_id,
                node_level="LESSON",
                code=f"{chapter['id']}.{lesson['id']}",
                title=lesson["title"],
                parent_id=ch_cn_id,
                sequence_order=l_idx,
            )
            cn_cnt += added
            map_cnt += await _ensure_mapping(session, curriculum_node_id=l_cn_id, taxonomy_node_id=l_tax.id)

    return SeedKnttResult(
        taxonomy_nodes_created=tax_cnt,
        curriculum_versions_created=cv_cnt,
        curriculum_nodes_created=cn_cnt,
        mappings_created=map_cnt,
    )


async def _subject_root(
    session: AsyncSession, subject_code: str, domain_node: TaxonomyNodeRecord
) -> tuple[TaxonomyNodeRecord, int]:
    return await _ensure_taxonomy_node(
        session,
        code=f"k12.{subject_code.lower()}",
        node_type="SUBJECT",
        name=SUBJECT_TITLES.get(subject_code, subject_code),
        parent=domain_node,
    )


def select_k12_books(
    *,
    grades: Iterable[int] | None = None,
    subject_codes: Iterable[str] | None = None,
    slugs: Iterable[str] | None = None,
) -> list[tuple[int, dict]]:
    """(grade, book) of the KNTT catalog: every book when nothing narrows it."""
    wanted_grades = None if grades is None else set(grades)
    wanted_subjects = None if subject_codes is None else {c.upper() for c in subject_codes}
    wanted_slugs = None if slugs is None else set(slugs)
    out = []
    for grade_entry in get_master_k12_catalog():
        grade = grade_entry.get("grade")
        if wanted_grades is not None and grade not in wanted_grades:
            continue
        for subject in grade_entry.get("subjects", []):
            if wanted_subjects is not None and subject["subject_code"] not in wanted_subjects:
                continue
            if wanted_slugs is not None and subject["slug"] not in wanted_slugs:
                continue
            out.append((grade, subject))
    return out


async def seed_k12_catalog(
    session: AsyncSession,
    *,
    grades: Iterable[int] | None = None,
    subject_codes: Iterable[str] | None = None,
    slugs: Iterable[str] | None = None,
) -> SeedKnttResult:
    """Seed the KNTT books (the canonical taxonomy tree and a PUBLISHED curriculum version per book) into
    SYSTEM_PUBLIC; `grades` / `subject_codes` / `slugs` narrow the catalog (None: everything, grades 1-12)."""
    tax_created = cv_created = cn_created = map_created = 0
    domain_node, added = await _ensure_taxonomy_node(
        session, code="k12", node_type="DOMAIN", name="GDPT 2018 - K12", parent=None
    )
    tax_created += added
    roots: dict[str, TaxonomyNodeRecord] = {}
    for grade, subject in select_k12_books(grades=grades, subject_codes=subject_codes, slugs=slugs):
        code = subject["subject_code"]
        if code not in roots:
            roots[code], added = await _subject_root(session, code, domain_node)
            tax_created += added
        res = await _seed_subject_book(session, grade=grade, subject=subject, subject_root=roots[code])
        tax_created += res.taxonomy_nodes_created
        cv_created += res.curriculum_versions_created
        cn_created += res.curriculum_nodes_created
        map_created += res.mappings_created
    return SeedKnttResult(
        taxonomy_nodes_created=tax_created,
        curriculum_versions_created=cv_created,
        curriculum_nodes_created=cn_created,
        mappings_created=map_created,
    )


async def seed_kntt_math_physics(session: AsyncSession) -> SeedKnttResult:
    """Seed SGK Ket noi tri thuc (KNTT) Math & Physics Grades 10-12 into SYSTEM_PUBLIC."""
    return await seed_k12_catalog(session, grades=TARGET_GRADES, slugs=TARGET_SUBJECT_SLUGS)


# --- the other series: Chân trời sáng tạo, Cánh diều ---------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class LessonMapping:
    series: str
    book_code: str
    node_code: str
    title: str
    kntt_code: str | None
    kntt_title: str | None
    score: float
    level: str  # LESSON | CHAPTER_ONLY | UNMATCHED


@dataclass(slots=True)
class SeedOtherSeriesResult:
    curriculum_versions_created: int = 0
    curriculum_nodes_created: int = 0
    mappings_created: int = 0
    missing_kntt_books: list[str] = field(default_factory=list)
    lessons: list[LessonMapping] = field(default_factory=list)

    def summary(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for m in self.lessons:
            counts[m.level] = counts.get(m.level, 0) + 1
        return counts


def _kntt_candidates(kntt_book: dict) -> tuple[list[dict], list[dict]]:
    """(chapters, lessons) of a KNTT book with the taxonomy codes the seed gave them."""
    slug = kntt_book["slug"]
    chapters, lessons = [], []
    for chapter in kntt_book.get("chapters", []):
        ch_code = f"{slug}.{chapter['id']}"
        chapters.append({"title": chapter["title"], "code": ch_code})
        for lesson in chapter.get("lessons", []):
            lessons.append({"title": lesson["title"], "code": f"{ch_code}.{lesson['id']}"})
    return chapters, lessons


def best_kntt_match(title: str, candidates: list[dict]) -> dict | None:
    """The KNTT chapter / lesson a title of another series maps to: among the candidates of the same topic key, the
    one whose title is the most similar (the mapper alone takes the first of them, so every trigonometry lesson
    would land on the first trigonometry lesson); with no topic-key match, the mapper's similarity fallback."""
    key = extract_topic_key(title)
    same_key = [c for c in candidates if extract_topic_key(c.get("title") or "") == key]
    if same_key:
        return max(same_key, key=lambda c: match_similarity(title, c.get("title") or ""))
    return map_other_book_to_kntt(title, candidates)


def _weight(source: str, target: str) -> Decimal:
    """The mapping weight: the title similarity, at least 0.50 (a topic-key match may share few words)."""
    return Decimal(str(max(round(match_similarity(source, target), 2), 0.5)))


async def seed_other_series(
    session: AsyncSession,
    *,
    series: Iterable[str] = ("ctst", "canh-dieu"),
    slugs: Iterable[str] | None = None,
) -> SeedOtherSeriesResult:
    """Seed the CTST / Cánh diều books as DRAFT curriculum versions mapped onto the KNTT taxonomy of the same book
    (which must be seeded first: a book whose KNTT counterpart is missing is skipped and reported).

    A lesson maps to the KNTT lesson its title matches (`cross_curriculum_mapper`); failing that, to the KNTT chapter
    its own chapter matched (weight 0.50, reported CHAPTER_ONLY); failing both, it is left unmapped (UNMATCHED)."""
    wanted = None if slugs is None else set(slugs)
    kntt_books = {b["slug"]: b for _, b in select_k12_books()}
    result = SeedOtherSeriesResult()
    catalog = get_other_book_catalog()
    for key in series:
        meta = BOOK_SERIES[key]
        for book in catalog.get(key, []):
            if wanted is not None and book["slug"] not in wanted:
                continue
            book_code = f"{meta['code_prefix']}-{book['slug']}"
            kntt_book = kntt_books.get(book["slug"])
            kntt_root = await get_node_by_code(session, code=book["slug"], tenant_id=SYSTEM_PUBLIC_TENANT_ID)
            if kntt_book is None or kntt_root is None:
                result.missing_kntt_books.append(book_code)
                continue
            cv_id, added = await _ensure_curriculum_version(
                session,
                code=book_code,
                name=f"{book['name']} - {meta['name']}",
                subject_code=book["subject_code"],
                grade=book["grade"],
                version_label=meta["label"],
                status="DRAFT",
            )
            result.curriculum_versions_created += added
            kntt_chapters, kntt_lessons = _kntt_candidates(kntt_book)
            for ch_idx, chapter in enumerate(book["chapters"], start=1):
                ch_cn_id, added = await _ensure_curriculum_node(
                    session,
                    curriculum_version_id=cv_id,
                    node_level="CHAPTER",
                    code=chapter["id"],
                    title=chapter["title"],
                    parent_id=None,
                    sequence_order=ch_idx,
                )
                result.curriculum_nodes_created += added
                ch_match = best_kntt_match(chapter["title"], kntt_chapters)
                ch_tax = None
                if ch_match is not None:
                    ch_tax = await get_node_by_code(session, code=ch_match["code"], tenant_id=SYSTEM_PUBLIC_TENANT_ID)
                if ch_tax is not None and ch_match is not None:
                    result.mappings_created += await _ensure_mapping(
                        session,
                        curriculum_node_id=ch_cn_id,
                        taxonomy_node_id=ch_tax.id,
                        weight=_weight(chapter["title"], ch_match["title"]),
                    )
                for l_idx, lesson in enumerate(chapter["lessons"], start=1):
                    node_code = f"{chapter['id']}.{lesson['id']}"
                    l_cn_id, added = await _ensure_curriculum_node(
                        session,
                        curriculum_version_id=cv_id,
                        node_level="LESSON",
                        code=node_code,
                        title=lesson["title"],
                        parent_id=ch_cn_id,
                        sequence_order=l_idx,
                    )
                    result.curriculum_nodes_created += added
                    match = best_kntt_match(lesson["title"], kntt_lessons)
                    target = None
                    if match is not None:
                        target = await get_node_by_code(session, code=match["code"], tenant_id=SYSTEM_PUBLIC_TENANT_ID)
                    if target is not None and match is not None:
                        weight = _weight(lesson["title"], match["title"])
                        result.mappings_created += await _ensure_mapping(
                            session, curriculum_node_id=l_cn_id, taxonomy_node_id=target.id, weight=weight
                        )
                        result.lessons.append(
                            LessonMapping(
                                key, book_code, node_code, lesson["title"], match["code"], match["title"],
                                float(weight), "LESSON",
                            )
                        )  # fmt: skip
                    elif ch_tax is not None:
                        result.mappings_created += await _ensure_mapping(
                            session, curriculum_node_id=l_cn_id, taxonomy_node_id=ch_tax.id, weight=Decimal("0.50")
                        )
                        result.lessons.append(
                            LessonMapping(key, book_code, node_code, lesson["title"], ch_tax.code, None, 0.5,
                                          "CHAPTER_ONLY")
                        )  # fmt: skip
                    else:
                        result.lessons.append(
                            LessonMapping(key, book_code, node_code, lesson["title"], None, None, 0.0, "UNMATCHED")
                        )
    return result


async def seed_kntt_default_dangs(session: AsyncSession) -> int:
    """Ensure standard `SKILL` (`Dạng`) children exist under KNTT Math & Physics lessons in SYSTEM_PUBLIC."""
    existing = await list_taxonomy_hints(session, root_path="k12", limit=2000)
    by_cp = {n.code_path: n for n in existing if n.code_path}
    created = 0
    for lesson_cp, dangs in DEFAULT_KNTT_DANGS.items():
        parent_view = by_cp.get(lesson_cp)
        if parent_view is None:
            continue
        parent = await get_node_by_code(session, code=parent_view.code, tenant_id=SYSTEM_PUBLIC_TENANT_ID)
        if parent is None:
            continue
        for slug, name in dangs:
            skill_code = f"{parent.code}.{slug}"
            existing_skill = await get_node_by_code(session, code=skill_code, tenant_id=SYSTEM_PUBLIC_TENANT_ID)
            if existing_skill is not None:
                if not existing_skill.is_active:
                    from sqlalchemy import text as _text

                    await session.execute(
                        _text("UPDATE taxonomy_nodes SET is_active = true WHERE id = :id"),
                        {"id": existing_skill.id},
                    )
                    await create_node_version(
                        session,
                        taxonomy_node_id=existing_skill.id,
                        name=name,
                    )
                    created += 1
                continue
            _node, added = await _ensure_taxonomy_node(
                session,
                code=skill_code,
                node_type="SKILL",
                name=name,
                parent=parent,
            )
            created += added
    return created


async def _cli_main() -> None:
    async with tenant_transaction(SYSTEM_PUBLIC_TENANT_ID, role=DbRole.APP_RW) as session:
        result = await seed_kntt_math_physics(session)
        print(
            f"Seeded KNTT Math/Physics (10-12): taxonomy_nodes={result.taxonomy_nodes_created}, "
            f"curriculum_versions={result.curriculum_versions_created}, "
            f"curriculum_nodes={result.curriculum_nodes_created}, mappings={result.mappings_created}"
        )


if __name__ == "__main__":
    asyncio.run(_cli_main())
