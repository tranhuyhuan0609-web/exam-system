"""C01 hooks for the C02 background audit (Job 1 healer, Job 2 double-blind), so `quality` never reads the bank's
tables itself (guardrail 6: one owner per table).

* `list_audit_candidates`: newly imported questions waiting for a check: DRAFT, UNCHECKED, newest version still a
  draft, oldest first, with what a check needs (stem, options, answer, topic);
* `repair_draft_text`: write a repaired stem / option text into that draft version (never into a frozen version; the
  content hash, which is the identity of the text the question was read from, is kept);
* `set_topic_if_missing`: tag a question that has no topic yet.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.questions.internal.models import Question, QuestionOption, QuestionVersion


@dataclass(frozen=True, slots=True)
class AuditCandidate:
    question_id: uuid.UUID
    version_id: uuid.UUID
    item_type: str
    stem_text: str
    options: tuple[tuple[str, str], ...]
    answer_schema: dict[str, Any]
    taxonomy_node_id: uuid.UUID | None
    has_media: bool


async def list_audit_candidates(
    session: AsyncSession, *, limit: int = 20, exclude: Sequence[uuid.UUID] = ()
) -> list[AuditCandidate]:
    rows = (
        await session.execute(
            text(
                "SELECT q.id AS question_id, v.id AS version_id, q.item_type, v.stem_json, v.options_json, "
                "       a.answer_schema, q.primary_taxonomy_node_id "
                "FROM questions q "
                "JOIN LATERAL (SELECT * FROM question_versions qv WHERE qv.question_id = q.id "
                "              ORDER BY qv.version_no DESC LIMIT 1) v ON true "
                "JOIN question_version_answers a ON a.question_version_id = v.id "
                "WHERE q.publication_status = 'DRAFT' AND q.verification_status = 'UNCHECKED' "
                "  AND NOT v.is_immutable AND NOT (q.id = ANY(:skip)) "
                "ORDER BY q.created_at, q.id LIMIT :n"
            ),
            {"n": limit, "skip": list(exclude)},
        )
    ).all()
    return [
        AuditCandidate(
            question_id=r.question_id,
            version_id=r.version_id,
            item_type=r.item_type,
            stem_text=str((r.stem_json or {}).get("text", "")),
            options=tuple((str(o.get("key")), str(o.get("text", ""))) for o in (r.options_json or ())),
            answer_schema=dict(r.answer_schema or {}),
            taxonomy_node_id=r.primary_taxonomy_node_id,
            has_media=bool((r.stem_json or {}).get("media")),
        )
        for r in rows
    ]


async def repair_draft_text(
    session: AsyncSession,
    *,
    version_id: uuid.UUID,
    stem_text: str,
    options: Sequence[tuple[str, str]],
) -> bool:
    """Write the repaired text into a draft version; False when the version is frozen (nothing is changed then)."""
    version = await session.scalar(select(QuestionVersion).where(QuestionVersion.id == version_id).with_for_update())
    if version is None or version.is_immutable:
        return False
    stem_json = {**(version.stem_json or {}), "text": stem_text}
    by_key = dict(options)
    options_json = [
        {**o, "text": by_key.get(str(o.get("key")), o.get("text", ""))} for o in (version.options_json or ())
    ]
    await session.execute(
        update(QuestionVersion)
        .where(QuestionVersion.id == version_id)
        .values(stem_json=stem_json, options_json=options_json)
    )
    for key, value in options:
        await session.execute(
            update(QuestionOption)
            .where(QuestionOption.question_version_id == version_id, QuestionOption.option_key == key)
            .values(content_json={"text": value})
        )
    return True


async def set_topic_if_missing(session: AsyncSession, *, question_id: uuid.UUID, taxonomy_node_id: uuid.UUID) -> bool:
    result = await session.execute(
        update(Question)
        .where(Question.id == question_id, Question.primary_taxonomy_node_id.is_(None))
        .values(primary_taxonomy_node_id=taxonomy_node_id)
    )
    return bool(result.rowcount)
