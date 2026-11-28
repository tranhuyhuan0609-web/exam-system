"""Promotion of a school's published questions to the system tenant (SEO Phase 0), and the public answer of a FREE
system question.

A copy lives in the system tenant as `SYS-<source stable_code>` (the convention of the earlier seed) and carries, on
each of its versions, the marker `PROMOTED_FROM <source tenant> <source question> <source version>` in
`question_versions.change_reason`. The marker is what makes a run idempotent: the copy of the same source version is
left alone, a newer source version becomes the copy's next version, and a `SYS-` code that has no marker (a question
the system tenant made itself) is never touched.

This module only stages a copy (the question, a DRAFT version, its options, answer, assets and stimulus, rows and JSON
exactly as the source has them, asset ids mapped to their system copies). The caller approves it (A09) and publishes
it with `publish_question_version`, the official way, in the same transaction.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import func, insert, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.latex import repair_latex
from app.modules.questions.internal.models import (
    Question,
    QuestionAsset,
    QuestionOption,
    QuestionStimulus,
    QuestionVersion,
    QuestionVersionAnswer,
)
from app.platform.models import SYSTEM_PUBLIC_TENANT_ID

PROMOTION_PREFIX = "SYS-"
MARKER = "PROMOTED_FROM"
PROMOTABLE_RIGHTS = ("OWNED", "ALLOWED_DERIVATIVE")
# answer_schema keys a visitor may read (the rubric of an essay and the scoring are not answers)
PUBLIC_ANSWER_KEYS = (
    "correct_option", "statements", "value", "drag_drop_answers",
    "correct_options", "blanks", "pairs", "order",  # GĐ 2A language items
)  # fmt: skip
MAX_SOLUTION_CHARS = 4000

STAGED_NEW = "CREATE"
STAGED_NEXT_VERSION = "UPDATE"
UNCHANGED = "UNCHANGED"
REPUBLISH = "REPUBLISH"
SKIPPED = "SKIPPED"


def promoted_code(source_code: str) -> str:
    return f"{PROMOTION_PREFIX}{source_code}"


def marker_for(source_tenant_id: uuid.UUID, source_question_id: uuid.UUID, source_version_id: uuid.UUID) -> str:
    return f"{MARKER} {source_tenant_id} {source_question_id} {source_version_id}"


def parse_marker(change_reason: str | None) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID] | None:
    parts = (change_reason or "").split()
    if len(parts) != 4 or parts[0] != MARKER:
        return None
    try:
        return uuid.UUID(parts[1]), uuid.UUID(parts[2]), uuid.UUID(parts[3])
    except ValueError:
        return None


def remap_asset_ids(value: Any, asset_map: Mapping[uuid.UUID, uuid.UUID]) -> Any:
    """`value` (JSON) with every source asset id replaced by the id of its system copy (ids are UUID strings, unique,
    so a textual replacement cannot hit anything else)."""
    if not asset_map:
        return value
    raw = json.dumps(value, ensure_ascii=False)
    for old, new in asset_map.items():
        raw = raw.replace(str(old), str(new))
    return json.loads(raw)


@dataclass(frozen=True, slots=True)
class QuestionPromotionSource:
    """Everything a copy needs, read from the source tenant in one transaction."""

    tenant_id: uuid.UUID
    question_id: uuid.UUID
    version_id: uuid.UUID
    stable_code: str
    item_type: str
    difficulty_level: str
    exam_framework_tags: tuple[str, ...]
    primary_taxonomy_node_id: uuid.UUID | None
    curriculum_node_id: uuid.UUID | None
    rights_status: str
    acquisition_status: str
    stem_json: dict[str, Any]
    options_json: list[Any]
    numeric_parse_policy_json: dict[str, Any] | None
    content_hash: str
    structural_hash: str
    options: tuple[dict[str, Any], ...]  # rows: option_key, content_json, sequence_order
    answer_schema: dict[str, Any]
    rationale_json: dict[str, Any]
    asset_ids: tuple[uuid.UUID, ...]
    stimulus: dict[str, Any] | None  # stimulus_type, body_json
    folder_path: str = ""  # provenance (Drive folder) of the source, for the operator's rights clearance

    @property
    def target_code(self) -> str:
        return promoted_code(self.stable_code)


def _eligible() -> list[Any]:
    return [
        Question.publication_status == "PUBLISHED",
        Question.verification_status == "VERIFIED",
        Question.rights_status.in_(PROMOTABLE_RIGHTS),
        Question.access_tier == "FREE",
        Question.current_version_id.is_not(None),
    ]


async def list_question_promotion_sources(
    session: AsyncSession, *, tenant_id: uuid.UUID, after_id: uuid.UUID | None = None, limit: int = 200
) -> list[QuestionPromotionSource]:
    """The tenant's promotable questions (PUBLISHED, VERIFIED, OWNED / ALLOWED_DERIVATIVE, FREE), by id after
    `after_id`, with their current version as it is stored. Run in the source tenant's transaction."""
    conditions = [Question.tenant_id == tenant_id, *_eligible()]
    if after_id is not None:
        conditions.append(Question.id > after_id)
    rows = (
        await session.execute(
            select(Question, QuestionVersion, QuestionVersionAnswer)
            .join(QuestionVersion, QuestionVersion.id == Question.current_version_id)
            .outerjoin(QuestionVersionAnswer, QuestionVersionAnswer.question_version_id == QuestionVersion.id)
            .where(*conditions)
            .order_by(Question.id)
            .limit(limit)
            .execution_options(populate_existing=True)
        )
    ).all()
    version_ids = [v.id for _, v, _ in rows]
    options: dict[uuid.UUID, list[dict[str, Any]]] = {}
    assets: dict[uuid.UUID, list[uuid.UUID]] = {}
    stimuli: dict[uuid.UUID, dict[str, Any]] = {}
    if version_ids:
        for o in await session.scalars(
            select(QuestionOption)
            .where(QuestionOption.question_version_id.in_(version_ids))
            .order_by(QuestionOption.sequence_order)
        ):
            options.setdefault(o.question_version_id, []).append(
                {"option_key": o.option_key, "content_json": o.content_json, "sequence_order": o.sequence_order}
            )
        for a in await session.scalars(select(QuestionAsset).where(QuestionAsset.question_version_id.in_(version_ids))):
            assets.setdefault(a.question_version_id, []).append(a.asset_id)
        stimulus_ids = [v.stimulus_id for _, v, _ in rows if v.stimulus_id is not None]
        if stimulus_ids:
            for s in await session.scalars(select(QuestionStimulus).where(QuestionStimulus.id.in_(stimulus_ids))):
                stimuli[s.id] = {"stimulus_type": s.stimulus_type, "body_json": dict(s.body_json or {})}
    out = []
    for q, v, a in rows:
        rationale = dict(a.rationale_json or {}) if a is not None else {}
        provenance = rationale.get("provenance") if isinstance(rationale.get("provenance"), Mapping) else {}
        out.append(
            QuestionPromotionSource(
                tenant_id=q.tenant_id, question_id=q.id, version_id=v.id, stable_code=q.stable_code,
                item_type=q.item_type, difficulty_level=q.difficulty_level,
                exam_framework_tags=tuple(q.exam_framework_tags or ()),
                primary_taxonomy_node_id=q.primary_taxonomy_node_id, curriculum_node_id=q.curriculum_node_id,
                rights_status=q.rights_status, acquisition_status=q.acquisition_status,
                stem_json=dict(v.stem_json or {}), options_json=list(v.options_json or []),
                numeric_parse_policy_json=None if v.numeric_parse_policy_json is None
                else dict(v.numeric_parse_policy_json),
                content_hash=v.content_hash, structural_hash=v.structural_hash,
                options=tuple(options.get(v.id, ())),
                answer_schema=dict(a.answer_schema or {}) if a is not None else {},
                rationale_json=rationale, asset_ids=tuple(dict.fromkeys(assets.get(v.id, ()))),
                stimulus=stimuli.get(v.stimulus_id) if v.stimulus_id is not None else None,
                folder_path=str(provenance.get("folder_path") or ""),
            )
        )  # fmt: skip
    return out


async def ineligible_source_codes(session: AsyncSession, *, tenant_id: uuid.UUID, codes: Sequence[str]) -> set[str]:
    """Of `codes` (source stable codes), those whose question is no longer promotable (archived, taken down, rights
    pending, paid...) or gone. Run in the source tenant's transaction."""
    wanted = list(dict.fromkeys(codes))
    if not wanted:
        return set()
    still = set(
        await session.scalars(
            select(Question.stable_code).where(
                Question.tenant_id == tenant_id, Question.stable_code.in_(wanted), *_eligible()
            )
        )
    )
    return set(wanted) - still


@dataclass(frozen=True, slots=True)
class PromotedQuestionCopy:
    question_id: uuid.UUID
    stable_code: str
    source_code: str
    publication_status: str
    source_version_id: uuid.UUID


async def list_promoted_question_copies(
    session: AsyncSession, *, source_tenant_id: uuid.UUID
) -> dict[str, PromotedQuestionCopy]:
    """The system tenant's copies made from `source_tenant_id`, by target code (marker of their newest version).
    Run in the system tenant's transaction."""
    newest = (
        select(QuestionVersion.question_id, func.max(QuestionVersion.version_no).label("n"))
        .where(QuestionVersion.tenant_id == SYSTEM_PUBLIC_TENANT_ID)
        .group_by(QuestionVersion.question_id)
        .subquery()
    )
    rows = (
        await session.execute(
            select(Question.id, Question.stable_code, Question.publication_status, QuestionVersion.change_reason)
            .join(newest, newest.c.question_id == Question.id)
            .join(
                QuestionVersion,
                (QuestionVersion.question_id == Question.id) & (QuestionVersion.version_no == newest.c.n),
            )
            .where(
                Question.tenant_id == SYSTEM_PUBLIC_TENANT_ID,
                Question.stable_code.like(f"{PROMOTION_PREFIX}%"),
                QuestionVersion.change_reason.like(f"{MARKER} {source_tenant_id} %"),
            )
        )
    ).all()
    out = {}
    for qid, code, status, reason in rows:
        parsed = parse_marker(reason)
        if parsed is None:
            continue
        out[code] = PromotedQuestionCopy(qid, code, code.removeprefix(PROMOTION_PREFIX), status, parsed[2])
    return out


async def system_question_codes(session: AsyncSession, codes: Sequence[str]) -> set[str]:
    """Which of `codes` already exist in the system tenant (managed or not)."""
    wanted = list(dict.fromkeys(codes))
    if not wanted:
        return set()
    return set(
        await session.scalars(
            select(Question.stable_code).where(
                Question.tenant_id == SYSTEM_PUBLIC_TENANT_ID, Question.stable_code.in_(wanted)
            )
        )
    )


async def _visible(session: AsyncSession, table: str, node_id: uuid.UUID | None) -> bool:
    """The node is the system tenant's own (a school's private node would be invisible to a visitor)."""
    if node_id is None:
        return True
    # table is one of two literals chosen here, never input
    found = await session.scalar(
        text(f"SELECT 1 FROM {table} WHERE id = :id AND tenant_id = :t"), {"id": node_id, "t": SYSTEM_PUBLIC_TENANT_ID}
    )
    return found is not None


@dataclass(frozen=True, slots=True)
class StagedQuestion:
    action: str  # CREATE | UPDATE | UNCHANGED | REPUBLISH | SKIPPED
    question_id: uuid.UUID | None = None
    draft_version_id: uuid.UUID | None = None
    reason: str | None = None
    details: tuple[str, ...] = field(default_factory=tuple)


async def stage_promoted_question(
    session: AsyncSession,
    source: QuestionPromotionSource,
    *,
    created_by: uuid.UUID,
    asset_map: Mapping[uuid.UUID, uuid.UUID],
    dry_run: bool = False,
) -> StagedQuestion:
    """Create or bring up to date the system copy of `source` as a DRAFT version (nothing is published here).

    Run in the system tenant's transaction (as ulp_app_rw). `asset_map` maps every source asset of the version to its
    system copy; with `dry_run` the plan is computed and nothing is written."""
    if not await _visible(session, "taxonomy_nodes", source.primary_taxonomy_node_id):
        return StagedQuestion(SKIPPED, reason="PRIVATE_TAXONOMY_NODE")
    if not await _visible(session, "curriculum_nodes", source.curriculum_node_id):
        return StagedQuestion(SKIPPED, reason="PRIVATE_CURRICULUM_NODE")
    if len(source.target_code) > 100:
        return StagedQuestion(SKIPPED, reason="CODE_TOO_LONG")
    if not dry_run and (missing := [a for a in source.asset_ids if a not in asset_map]):
        return StagedQuestion(SKIPPED, reason="ASSET_NOT_COPIED", details=tuple(str(a) for a in missing))

    existing = await session.scalar(
        select(Question)
        .where(Question.tenant_id == SYSTEM_PUBLIC_TENANT_ID, Question.stable_code == source.target_code)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    version_no = 1
    if existing is not None:
        newest = await session.scalar(
            select(QuestionVersion)
            .where(QuestionVersion.question_id == existing.id)
            .order_by(QuestionVersion.version_no.desc())
            .limit(1)
            .execution_options(populate_existing=True)
        )
        marker = parse_marker(newest.change_reason if newest is not None else None)
        if newest is None or marker is None or marker[0] != source.tenant_id:
            return StagedQuestion(SKIPPED, existing.id, reason="CODE_TAKEN_UNMANAGED")
        if existing.publication_status == "TAKEN_DOWN" or existing.rights_status == "TAKEDOWN":
            return StagedQuestion(SKIPPED, existing.id, reason="COPY_TAKEN_DOWN")
        if marker[2] == source.version_id:
            if not newest.is_immutable:  # staged by an earlier run that did not get to publish it
                return StagedQuestion(STAGED_NEXT_VERSION, existing.id, newest.id)
            if existing.publication_status == "PUBLISHED":
                return StagedQuestion(UNCHANGED, existing.id)
            if not dry_run:
                await session.execute(
                    update(Question)
                    .where(Question.id == existing.id)
                    .values(publication_status="PUBLISHED", current_version_id=newest.id)
                )
            return StagedQuestion(REPUBLISH, existing.id, newest.id)
        if not newest.is_immutable:
            return StagedQuestion(SKIPPED, existing.id, reason="COPY_HAS_FOREIGN_DRAFT")
        version_no = newest.version_no + 1
    if dry_run:
        return StagedQuestion(STAGED_NEW if existing is None else STAGED_NEXT_VERSION, None if existing is None
                              else existing.id)  # fmt: skip

    def mapped(value: Any) -> Any:
        return remap_asset_ids(value, asset_map)

    if existing is None:
        question = (
            await session.execute(
                insert(Question)
                .values(
                    tenant_id=SYSTEM_PUBLIC_TENANT_ID,
                    visibility_scope="SYSTEM_PUBLIC",
                    stable_code=source.target_code,
                    item_type=source.item_type,
                    primary_taxonomy_node_id=source.primary_taxonomy_node_id,
                    curriculum_node_id=source.curriculum_node_id,
                    exam_framework_tags=list(dict.fromkeys(source.exam_framework_tags)),
                    difficulty_level=source.difficulty_level,
                    access_tier="FREE",
                    rights_status=source.rights_status,
                    acquisition_status=source.acquisition_status,
                )  # fmt: skip
                .returning(Question)
            )
        ).scalar_one()
    else:
        question = existing
        await session.execute(
            update(Question)
            .where(Question.id == existing.id)
            .values(
                item_type=source.item_type,
                primary_taxonomy_node_id=source.primary_taxonomy_node_id,
                curriculum_node_id=source.curriculum_node_id,
                exam_framework_tags=list(dict.fromkeys(source.exam_framework_tags)),
                difficulty_level=source.difficulty_level,
                rights_status=source.rights_status,
            )  # fmt: skip
        )
    stimulus_id = None
    if source.stimulus is not None:
        stimulus_id = (
            await session.execute(
                insert(QuestionStimulus)
                .values(
                    tenant_id=SYSTEM_PUBLIC_TENANT_ID,
                    stimulus_type=source.stimulus["stimulus_type"],
                    body_json=mapped(source.stimulus["body_json"]),
                )  # fmt: skip
                .returning(QuestionStimulus.id)
            )
        ).scalar_one()
    values: dict[str, Any] = {
        "tenant_id": SYSTEM_PUBLIC_TENANT_ID,
        "visibility_scope": "SYSTEM_PUBLIC",
        "question_id": question.id,
        "version_no": version_no,
        "stimulus_id": stimulus_id,
        "stem_json": mapped(source.stem_json),
        "options_json": mapped(source.options_json),
        "content_hash": source.content_hash,
        "structural_hash": source.structural_hash,
        "change_reason": marker_for(source.tenant_id, source.question_id, source.version_id),
        "created_by": created_by,
    }
    if source.numeric_parse_policy_json is not None:
        values["numeric_parse_policy_json"] = source.numeric_parse_policy_json
    version_id = (
        await session.execute(insert(QuestionVersion).values(**values).returning(QuestionVersion.id))
    ).scalar_one()
    for option in source.options:
        await session.execute(
            insert(QuestionOption).values(
                tenant_id=SYSTEM_PUBLIC_TENANT_ID,
                question_version_id=version_id,
                option_key=option["option_key"],
                content_json=mapped(option["content_json"]),
                sequence_order=option["sequence_order"],
            )  # fmt: skip
        )
    await session.execute(
        insert(QuestionVersionAnswer).values(
            question_version_id=version_id,
            tenant_id=SYSTEM_PUBLIC_TENANT_ID,
            answer_schema=mapped(source.answer_schema),
            rationale_json=mapped(source.rationale_json),
        )  # fmt: skip
    )
    for asset_id in source.asset_ids:
        await session.execute(
            insert(QuestionAsset).values(
                question_version_id=version_id, asset_id=asset_map[asset_id], tenant_id=SYSTEM_PUBLIC_TENANT_ID
            )
        )
    return StagedQuestion(STAGED_NEW if existing is None else STAGED_NEXT_VERSION, question.id, version_id)


async def archive_promoted_question(session: AsyncSession, question_id: uuid.UUID) -> bool:
    """Withdraw a system copy whose source is no longer promotable (it stays in the bank, ARCHIVED, out of sight)."""
    moved = await session.scalar(
        update(Question)
        .where(
            Question.id == question_id,
            Question.tenant_id == SYSTEM_PUBLIC_TENANT_ID,
            Question.publication_status == "PUBLISHED",
        )
        .values(publication_status="ARCHIVED")
        .returning(Question.id)
    )
    return moved is not None


# --- the public answer of a FREE system question --------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class PublicAnswer:
    correct_answer: dict[str, Any] | None
    solution_summary: str | None


def _solution_text(steps: Any) -> str | None:
    if isinstance(steps, str):
        lines = [steps]
    elif isinstance(steps, Sequence):
        lines = [s if isinstance(s, str) else str((s or {}).get("text") or "") for s in steps]
    else:
        return None
    body = "\n".join(line.strip() for line in lines if line and line.strip())
    # older Drive ingests stored "\text" as TAB + "ext" (a JSON escape): repair it on the way out
    return repair_latex(body[:MAX_SOLUTION_CHARS]) or None


def public_answer_of(answer_schema: Mapping[str, Any], rationale_json: Mapping[str, Any]) -> PublicAnswer | None:
    """What a visitor may read of an answer: the key (whitelisted fields only) and the solution steps. Never the
    rationale's provenance, votes, warnings or solver details."""
    key = {k: answer_schema[k] for k in PUBLIC_ANSWER_KEYS if k in answer_schema}
    # harvested questions keep `solution_steps`; authored ones (scripts/authoring_import.py) keep `explanation_md`
    solution = _solution_text(rationale_json.get("solution_steps") or rationale_json.get("explanation_md"))
    if not key and not solution:
        return None
    return PublicAnswer(correct_answer=key or None, solution_summary=solution)


async def get_public_answer(session: AsyncSession, version_id: uuid.UUID) -> PublicAnswer | None:
    """The public answer of a system version (run in the system tenant: answers are a strict tenant table)."""
    row = await session.scalar(
        select(QuestionVersionAnswer).where(
            QuestionVersionAnswer.question_version_id == version_id,
            QuestionVersionAnswer.tenant_id == SYSTEM_PUBLIC_TENANT_ID,
        )
    )
    if row is None:
        return None
    return public_answer_of(dict(row.answer_schema or {}), dict(row.rationale_json or {}))


async def get_public_answers(session: AsyncSession, version_ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, PublicAnswer]:
    """`get_public_answer` for several system versions in one query (a lesson's practice list): {version id: answer},
    a version without a public answer is absent."""
    ids = list(dict.fromkeys(version_ids))
    if not ids:
        return {}
    rows = await session.scalars(
        select(QuestionVersionAnswer).where(
            QuestionVersionAnswer.question_version_id.in_(ids),
            QuestionVersionAnswer.tenant_id == SYSTEM_PUBLIC_TENANT_ID,
        )
    )
    found: dict[uuid.UUID, PublicAnswer] = {}
    for row in rows:
        answer = public_answer_of(dict(row.answer_schema or {}), dict(row.rationale_json or {}))
        if answer is not None:
            found[row.question_version_id] = answer
    return found


async def guard_question_version_ids(session: AsyncSession, *, stable_code: str) -> set[uuid.UUID]:
    """Every version, in any tenant, of the questions that ARE this public question for the answer guard: the code
    itself and the school code it was promoted from (`SYS-` removed). Run under the `public_answer_guard` job."""
    codes = list(dict.fromkeys((stable_code, stable_code.removeprefix(PROMOTION_PREFIX))))
    rows = await session.scalars(
        select(QuestionVersion.id)
        .join(Question, Question.id == QuestionVersion.question_id)
        .where(Question.stable_code.in_(codes))
    )
    return set(rows)
