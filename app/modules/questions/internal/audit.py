"""C01 hooks for the C02 background audit (Job 1 healer, Job 2 double-blind) and Flow 2 AI repair.

So `quality` never reads the bank's tables itself (guardrail 6: one owner per table).

* `list_audit_candidates`: newly imported questions waiting for a check: DRAFT, UNCHECKED, newest version still a
  draft, oldest first, with what a check needs (stem, options, answer, topic);
* `repair_draft_text`: write a repaired stem / option text into that draft version (never into a frozen version; the
  content hash, which is the identity of the text the question was read from, is kept);
* `set_topic_if_missing`: tag a question that has no topic yet;
* `fetch_draft_repair_context`, `query_golden_exemplars`, `apply_repaired_draft`, `archive_damaged_draft`: Flow 2 hooks.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy import delete, insert, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.dedup.public import compute_question_hashes
from app.modules.questions.internal.models import (
    ITEM_TYPES,
    Question,
    QuestionAsset,
    QuestionOption,
    QuestionVersion,
    QuestionVersionAnswer,
)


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


@dataclass(frozen=True, slots=True)
class DraftRepairContext:
    """Full mutable snapshot of a question & its latest version for Flow 2 AI audit/repair."""

    question_id: uuid.UUID
    version_id: uuid.UUID
    tenant_id: uuid.UUID
    stable_code: str
    item_type: str
    difficulty_level: str
    publication_status: str
    verification_status: str
    primary_taxonomy_node_id: uuid.UUID | None
    curriculum_node_id: uuid.UUID | None
    exam_framework_tags: tuple[str, ...]
    stem_json: dict[str, Any]
    options_json: tuple[dict[str, Any], ...]
    answer_schema: dict[str, Any]
    rationale_json: dict[str, Any]
    is_immutable: bool


@dataclass(frozen=True, slots=True)
class GoldenExemplarRecord:
    """A verified PUBLISHED question used as a few-shot exemplar for Flow 2."""

    question_id: uuid.UUID
    item_type: str
    primary_taxonomy_node_id: uuid.UUID | None
    exam_framework_tags: tuple[str, ...]
    difficulty_level: str
    stem_json: dict[str, Any]
    options_json: tuple[dict[str, Any], ...]
    answer_schema: dict[str, Any]
    rationale_json: dict[str, Any]


async def fetch_draft_repair_context(
    session: AsyncSession,
    *,
    question_id: uuid.UUID,
    version_id: uuid.UUID | None = None,
) -> DraftRepairContext | None:
    """Load the latest (or requested) version of `question_id` under tenant RLS."""
    q = await session.scalar(select(Question).where(Question.id == question_id))
    if q is None:
        return None
    if version_id is not None:
        v = await session.scalar(
            select(QuestionVersion).where(QuestionVersion.id == version_id, QuestionVersion.question_id == q.id)
        )
    else:
        v = await session.scalar(
            select(QuestionVersion)
            .where(QuestionVersion.question_id == q.id)
            .order_by(QuestionVersion.version_no.desc())
            .limit(1)
        )
    if v is None:
        return None
    ans = await session.scalar(
        select(QuestionVersionAnswer).where(QuestionVersionAnswer.question_version_id == v.id)
    )
    return DraftRepairContext(
        question_id=q.id,
        version_id=v.id,
        tenant_id=q.tenant_id,
        stable_code=q.stable_code,
        item_type=q.item_type,
        difficulty_level=q.difficulty_level,
        publication_status=q.publication_status,
        verification_status=q.verification_status,
        primary_taxonomy_node_id=q.primary_taxonomy_node_id,
        curriculum_node_id=q.curriculum_node_id,
        exam_framework_tags=tuple(q.exam_framework_tags or ()),
        stem_json=dict(v.stem_json or {}),
        options_json=tuple(dict(o) for o in (v.options_json or ())),
        answer_schema=dict(ans.answer_schema or {}) if ans is not None else {},
        rationale_json=dict(ans.rationale_json or {}) if ans is not None else {},
        is_immutable=bool(v.is_immutable),
    )


async def query_golden_exemplars(
    session: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    item_type: str | None = None,
    taxonomy_node_ids: Sequence[uuid.UUID] = (),
    exclude_question_id: uuid.UUID | None = None,
    limit: int = 5,
) -> list[GoldenExemplarRecord]:
    """Fetch 3-5 VERIFIED + PUBLISHED questions for Golden Few-Shot prompting."""
    safe_limit = max(1, min(limit, 10))
    collected: list[GoldenExemplarRecord] = []
    seen: set[uuid.UUID] = set()
    if exclude_question_id is not None:
        seen.add(exclude_question_id)

    async def _run_query(
        *,
        filter_taxonomy: Sequence[uuid.UUID] = (),
        filter_item_type: str | None = None,
        remaining: int = safe_limit,
    ) -> None:
        if remaining <= 0:
            return
        stmt = (
            select(
                Question.id,
                Question.item_type,
                Question.primary_taxonomy_node_id,
                Question.exam_framework_tags,
                Question.difficulty_level,
                QuestionVersion.stem_json,
                QuestionVersion.options_json,
                QuestionVersionAnswer.answer_schema,
                QuestionVersionAnswer.rationale_json,
            )
            .join(QuestionVersion, QuestionVersion.id == Question.current_version_id)
            .join(QuestionVersionAnswer, QuestionVersionAnswer.question_version_id == QuestionVersion.id)
            .where(
                Question.tenant_id == tenant_id,
                Question.publication_status == "PUBLISHED",
                Question.verification_status == "VERIFIED",
            )
        )
        if filter_taxonomy:
            stmt = stmt.where(Question.primary_taxonomy_node_id.in_(list(filter_taxonomy)))
        if filter_item_type is not None:
            stmt = stmt.where(Question.item_type == filter_item_type)
        if seen:
            stmt = stmt.where(~Question.id.in_(list(seen)))
        stmt = stmt.order_by(Question.created_at.desc(), Question.id).limit(remaining)
        for row in (await session.execute(stmt)).all():
            seen.add(row.id)
            collected.append(
                GoldenExemplarRecord(
                    question_id=row.id,
                    item_type=row.item_type,
                    primary_taxonomy_node_id=row.primary_taxonomy_node_id,
                    exam_framework_tags=tuple(row.exam_framework_tags or ()),
                    difficulty_level=row.difficulty_level,
                    stem_json=dict(row.stem_json or {}),
                    options_json=tuple(dict(o) for o in (row.options_json or ())),
                    answer_schema=dict(row.answer_schema or {}),
                    rationale_json=dict(row.rationale_json or {}),
                )
            )

    # Priority 1: Exact taxonomy node(s) + exact item_type
    if taxonomy_node_ids and item_type:
        await _run_query(filter_taxonomy=taxonomy_node_ids, filter_item_type=item_type, remaining=safe_limit)
    # Priority 2: Exact taxonomy node(s), any item_type
    if taxonomy_node_ids and len(collected) < safe_limit:
        await _run_query(filter_taxonomy=taxonomy_node_ids, remaining=safe_limit - len(collected))
    # Priority 3: Same tenant + same item_type
    if item_type and len(collected) < safe_limit:
        await _run_query(filter_item_type=item_type, remaining=safe_limit - len(collected))
    # Priority 4: Any VERIFIED + PUBLISHED in the tenant
    if len(collected) < safe_limit:
        await _run_query(remaining=safe_limit - len(collected))
    return collected


async def apply_repaired_draft(
    session: AsyncSession,
    *,
    question_id: uuid.UUID,
    version_id: uuid.UUID,
    item_type: str | None = None,
    primary_taxonomy_node_id: uuid.UUID | None = None,
    exam_framework_tags: Sequence[str] | None = None,
    difficulty_level: str | None = None,
    stem_json: Mapping[str, Any] | None = None,
    options: Sequence[tuple[str, str]] | None = None,
    answer_schema: Mapping[str, Any] | None = None,
    rationale_json: Mapping[str, Any] | None = None,
    asset_ids: Sequence[uuid.UUID] | None = None,
    change_reason: str | None = None,
) -> bool:
    """Persist Flow 2 AI repairs onto a mutable DRAFT question/version. Returns False if immutable or missing."""
    question = await session.scalar(
        select(Question).where(Question.id == question_id).with_for_update().execution_options(populate_existing=True)
    )
    version = await session.scalar(
        select(QuestionVersion)
        .where(QuestionVersion.id == version_id, QuestionVersion.question_id == question_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if question is None or version is None or version.is_immutable or question.publication_status != "DRAFT":
        return False

    q_updates: dict[str, Any] = {}
    if item_type is not None and item_type in ITEM_TYPES and item_type != question.item_type:
        q_updates["item_type"] = item_type
    if primary_taxonomy_node_id is not None and primary_taxonomy_node_id != question.primary_taxonomy_node_id:
        q_updates["primary_taxonomy_node_id"] = primary_taxonomy_node_id
    if exam_framework_tags is not None:
        cleaned_tags = list(dict.fromkeys(str(t).strip() for t in exam_framework_tags if str(t).strip()))
        if cleaned_tags:
            q_updates["exam_framework_tags"] = cleaned_tags
    if difficulty_level is not None and difficulty_level != question.difficulty_level:
        q_updates["difficulty_level"] = difficulty_level
    if q_updates:
        await session.execute(update(Question).where(Question.id == question_id).values(**q_updates))

    new_stem_json = dict(stem_json) if stem_json is not None else dict(version.stem_json or {})
    if options is not None:
        new_options_json = [{"key": str(k), "text": str(v)} for k, v in options]
    else:
        new_options_json = [dict(o) for o in (version.options_json or ())]
    new_stem_text = str(new_stem_json.get("text", ""))
    hashes = compute_question_hashes(new_stem_text, [str(o.get("text", "")) for o in new_options_json])

    v_updates: dict[str, Any] = {
        "stem_json": new_stem_json,
        "options_json": new_options_json,
        "content_hash": hashes.content_hash,
        "structural_hash": hashes.structural_hash,
    }
    if change_reason is not None:
        v_updates["change_reason"] = change_reason[:500]
    await session.execute(update(QuestionVersion).where(QuestionVersion.id == version_id).values(**v_updates))

    if options is not None:
        await session.execute(delete(QuestionOption).where(QuestionOption.question_version_id == version_id))
        for order, (opt_key, opt_val) in enumerate(options, start=1):
            await session.execute(
                insert(QuestionOption).values(
                    tenant_id=question.tenant_id,
                    question_version_id=version_id,
                    option_key=str(opt_key),
                    content_json={"text": str(opt_val)},
                    sequence_order=order,
                )
            )

    if answer_schema is not None or rationale_json is not None:
        ans = await session.scalar(
            select(QuestionVersionAnswer)
            .where(QuestionVersionAnswer.question_version_id == version_id)
            .with_for_update()
        )
        if ans is not None and not ans.is_immutable:
            a_updates: dict[str, Any] = {}
            if answer_schema is not None:
                a_updates["answer_schema"] = dict(answer_schema)
            if rationale_json is not None:
                a_updates["rationale_json"] = dict(rationale_json)
            if a_updates:
                await session.execute(
                    update(QuestionVersionAnswer)
                    .where(QuestionVersionAnswer.question_version_id == version_id)
                    .values(**a_updates)
                )

    if asset_ids is not None:
        await session.execute(delete(QuestionAsset).where(QuestionAsset.question_version_id == version_id))
        for asset_id in dict.fromkeys(asset_ids):
            await session.execute(
                insert(QuestionAsset).values(
                    question_version_id=version_id,
                    asset_id=asset_id,
                    tenant_id=question.tenant_id,
                )
            )
    return True


async def archive_damaged_draft(
    session: AsyncSession,
    *,
    question_id: uuid.UUID,
    version_id: uuid.UUID,
    reason: str,
    rationale_patch: Mapping[str, Any] | None = None,
) -> bool:
    """Archive an unrepairable DRAFT question (never touches PUBLISHED questions)."""
    question = await session.scalar(
        select(Question).where(Question.id == question_id).with_for_update().execution_options(populate_existing=True)
    )
    if question is None or question.publication_status != "DRAFT":
        return False
    await session.execute(
        update(Question).where(Question.id == question_id).values(publication_status="ARCHIVED")
    )
    version = await session.scalar(
        select(QuestionVersion).where(QuestionVersion.id == version_id).with_for_update()
    )
    if version is not None and not version.is_immutable:
        await session.execute(
            update(QuestionVersion)
            .where(QuestionVersion.id == version_id)
            .values(change_reason=f"ARCHIVED:{reason}"[:500])
        )
    ans = await session.scalar(
        select(QuestionVersionAnswer).where(QuestionVersionAnswer.question_version_id == version_id).with_for_update()
    )
    if ans is not None and not ans.is_immutable:
        merged_rationale = {
            **dict(ans.rationale_json or {}),
            "archive_reason": reason,
            **dict(rationale_patch or {}),
        }
        await session.execute(
            update(QuestionVersionAnswer)
            .where(QuestionVersionAnswer.question_version_id == version_id)
            .values(rationale_json=merged_rationale)
        )
    return True
