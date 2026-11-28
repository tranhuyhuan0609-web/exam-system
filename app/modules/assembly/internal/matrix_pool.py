"""The drawable pool of a learner-built paper, per lesson, skill, item type and difficulty (C04, tenant RLS).

Same eligibility as the teacher's papers (`service._POOL_SQL`): the frozen current version of a PUBLISHED,
VERIFIED, rights-cleared question, and a SINGLE_CHOICE / CLUSTER_TRUE_FALSE only with exactly the options A..D /
a..d the paper renders. On top of it:

* the caller's own tenant, plus the shared SYSTEM_PUBLIC bank (tier 2 "kho luyện tập": FREE and STUDENT_PRO alike,
  practice is how a learner reaches it). A system question's key is read at grading time under
  `ulp_worker_grading` (policy `grading_read_question_answers`: own tenant or system), never under `ulp_app_rw`
  (see `practice.internal.service._system_answers`). A system question whose content the tenant already owns (the
  promoted copy of one of its own questions: same `content_hash`) is left out, so a paper never shows it twice;
* a question belongs to the lesson of `questions.curriculum_node_id` and to the skill ("dạng") of
  `primary_taxonomy_node_id`; questions hung on a chapter or on nothing are not drawn by lesson;
* only the auto-graded item types (no ESSAY).
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.assembly.internal.matrix_selection import SECTION_OF_ITEM_TYPE, MatrixPoolQuestion

LEARNER_ITEM_TYPES = tuple(SECTION_OF_ITEM_TYPE)

_FROM = """
FROM questions q
JOIN question_versions v ON v.id = q.current_version_id
"""
_SKILL_JOIN = """
LEFT JOIN taxonomy_nodes tn ON tn.id = q.primary_taxonomy_node_id
LEFT JOIN taxonomy_node_versions tv ON tv.taxonomy_node_id = tn.id AND tv.version_no = tn.current_version_no
"""
_WHERE_TEMPLATE = """
WHERE (
        q.tenant_id = :tenant
        OR (
            q.tenant_id = system_public_tenant_id()
            AND q.visibility_scope = 'SYSTEM_PUBLIC'
            AND NOT EXISTS (
                SELECT 1 FROM question_versions ov
                -- reached through the version's own question (primary key), not a scan of the tenant's bank
                JOIN questions oq ON oq.id = ov.question_id AND oq.tenant_id = ov.tenant_id
                WHERE ov.tenant_id = :tenant
                  AND oq.current_version_id = ov.id
                  AND oq.publication_status = 'PUBLISHED'
                  AND oq.verification_status = 'VERIFIED'
                  AND ov.content_hash = v.content_hash
            )
        )
      )
  AND q.publication_status = 'PUBLISHED'
  AND q.verification_status = 'VERIFIED'
  AND q.rights_status IN ('OWNED', 'LICENSED', 'ALLOWED_DERIVATIVE')
  AND v.is_immutable IS TRUE
  AND q.item_type = ANY(CAST(:item_types AS varchar[]))
  AND __LESSON_FILTER__
  AND q.difficulty_level IN ('NB', 'TH', 'VD', 'VDC')
  AND (
        q.item_type NOT IN ('SINGLE_CHOICE', 'CLUSTER_TRUE_FALSE')
        OR (SELECT array_agg(o.option_key::text ORDER BY o.option_key) FROM question_options o
            WHERE o.question_version_id = v.id)
           = CASE WHEN q.item_type = 'SINGLE_CHOICE' THEN ARRAY['A', 'B', 'C', 'D'] ELSE ARRAY['a', 'b', 'c', 'd'] END
      )
"""
_WHERE = _WHERE_TEMPLATE.replace("__LESSON_FILTER__", "q.curriculum_node_id = ANY(CAST(:lesson_ids AS uuid[]))")
# every lesson of every book: what a learner can draw per book, for the book picker
_WHERE_ANY_LESSON = _WHERE_TEMPLATE.replace("__LESSON_FILTER__", "cn.node_level = 'LESSON'")


@dataclass(frozen=True, slots=True)
class PoolCellCount:
    lesson_node_id: uuid.UUID
    skill_node_id: uuid.UUID | None
    skill_code: str | None
    skill_title: str | None
    item_type: str
    difficulty_level: str
    available: int


def _params(tenant_id: uuid.UUID, lesson_ids: Sequence[uuid.UUID], item_types: Sequence[str]) -> dict[str, object]:
    types = [t for t in item_types if t in LEARNER_ITEM_TYPES]
    return {"tenant": tenant_id, "lesson_ids": [str(i) for i in lesson_ids], "item_types": types}


async def matrix_availability(
    session: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    lesson_ids: Sequence[uuid.UUID],
    item_types: Sequence[str] = LEARNER_ITEM_TYPES,
) -> tuple[PoolCellCount, ...]:
    """How many questions each (lesson, skill, item type, difficulty) cell can draw from."""
    if not lesson_ids:
        return ()
    rows = await session.execute(
        text(
            "SELECT q.curriculum_node_id AS lesson, q.primary_taxonomy_node_id AS skill, tn.code AS skill_code, "
            "       tv.name AS skill_title, q.item_type, q.difficulty_level, count(*) AS n "
            + _FROM
            + _SKILL_JOIN
            + _WHERE
            + " GROUP BY 1, 2, 3, 4, 5, 6 ORDER BY 1, 3, 5, 6"
        ),
        _params(tenant_id, lesson_ids, item_types),
    )
    return tuple(
        PoolCellCount(
            lesson_node_id=r.lesson,
            skill_node_id=r.skill,
            skill_code=r.skill_code,
            skill_title=r.skill_title,
            item_type=r.item_type,
            difficulty_level=r.difficulty_level,
            available=int(r.n),
        )
        for r in rows
    )


async def availability_by_book(
    session: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    item_types: Sequence[str] = LEARNER_ITEM_TYPES,
) -> dict[uuid.UUID, int]:
    """How many questions each book (curriculum version) can draw from over all its lessons; a book with none is
    absent. Same eligibility as `matrix_availability`, so the picker never promises what a paper cannot draw."""
    rows = await session.execute(
        text(
            "SELECT cn.curriculum_version_id AS book, count(*) AS n "
            + _FROM
            + " JOIN curriculum_nodes cn ON cn.id = q.curriculum_node_id "
            + _WHERE_ANY_LESSON
            + " GROUP BY 1"
        ),
        {"tenant": tenant_id, "item_types": [t for t in item_types if t in LEARNER_ITEM_TYPES]},
    )
    return {r.book: int(r.n) for r in rows}


async def load_matrix_pool(
    session: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    lesson_ids: Sequence[uuid.UUID],
    item_types: Sequence[str] = LEARNER_ITEM_TYPES,
) -> tuple[MatrixPoolQuestion, ...]:
    """Every drawable question of the lessons, with what the matrix selector needs to know about it."""
    if not lesson_ids:
        return ()
    rows = await session.execute(
        text(
            "SELECT q.id AS question_id, v.id AS question_version_id, q.item_type, q.difficulty_level, "
            "       q.curriculum_node_id AS lesson, q.primary_taxonomy_node_id AS skill, v.content_hash, "
            "       v.stimulus_id, q.duplicate_cluster_id " + _FROM + _WHERE
        ),
        _params(tenant_id, lesson_ids, item_types),
    )
    return tuple(
        MatrixPoolQuestion(
            question_id=r.question_id,
            question_version_id=r.question_version_id,
            item_type=r.item_type,
            difficulty_level=r.difficulty_level,
            lesson_node_id=r.lesson,
            skill_node_id=r.skill,
            content_hash=r.content_hash,
            stimulus_id=r.stimulus_id,
            duplicate_cluster_id=r.duplicate_cluster_id,
        )
        for r in rows
    )
