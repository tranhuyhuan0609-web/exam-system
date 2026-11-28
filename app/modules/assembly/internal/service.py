"""C04 assembly service: papers, draft assembly and publishing, under the caller's tenant RLS.

* `assemble_assessment` picks the questions for a framework and subject (`internal.selection`: PUBLISHED, VERIFIED,
  rights-cleared, no two of one duplicate cluster, stimulus clusters whole, same seed -> same paper) and stores them as
  a DRAFT version: `is_immutable = false`, `published_at` null. Assembling again replaces that draft. The snapshot
  (`structure_snapshot_json`) holds ids, sections, points and hashes, never an answer.
* `publish_assessment` rechecks every question, writes the grading key to `assessment_answer_keys` (a separate table
  with its own privileges), freezes the version (trigger `IMMUTABLE_VIOLATION` from then on), makes it the paper's
  current version, logs the publication and announces `assessment.published`, all in the caller's transaction.
  A paper is VERIFIED when every question in it is (checked again at publish time); rights are the paper's own claim.

The key payload is self-contained for C07: per item the type, section, position, points and numeric parse policy, plus
the version's scoring scheme. Answers: the key of a question of the tenant is copied (`answer_source = SNAPSHOT`).
A question of the system tenant cannot be read by the API role (strict RLS on `question_version_answers`); its entry
only names the question version (`answer_source = SYSTEM_QUESTION_VERSION`) and the grading worker resolves it.
"""

from __future__ import annotations

import hashlib
import json
import secrets
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import delete, func, insert, or_, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.contracts.core_schemas import AssessmentSnapshotPublicContract
from app.contracts.events import EventEnvelopeContract
from app.modules.assembly.internal.models import (
    VISIBILITY_SCOPES,
    Assessment,
    AssessmentAnswerKey,
    AssessmentItem,
    AssessmentVersion,
)
from app.modules.assembly.internal.selection import (
    AssemblyShortageError,
    PoolQuestion,
    SectionRequirement,
    SelectedItem,
    select_items,
)
from app.modules.outbox.public import enqueue
from app.modules.review.public import PublicationStatus, RightsStatus, VerificationStatus, evaluate_publish_gate

ASSESSMENT_PUBLISHED_EVENT = "assessment.published"
CLEARED = ("OWNED", "LICENSED", "ALLOWED_DERIVATIVE")


class AssessmentNotFoundError(LookupError):
    """The paper or a referenced catalogue row does not exist or is not visible to the tenant (same answer)."""


class AssessmentConflictError(ValueError):
    """A state conflict; `code` is one of ASSESSMENT_TAKEN_DOWN, NO_DRAFT_VERSION, NOT_ASSEMBLED."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


class AssemblyShortageFailed(ValueError):
    """The question pool cannot fill the framework under the rules; the numbers are in `shortage`."""

    def __init__(self, shortage: AssemblyShortageError) -> None:
        self.shortage = shortage
        super().__init__(str(shortage))


class PublishGateBlockedError(ValueError):
    """Publishing is blocked; `codes` and `reasons` say why."""

    def __init__(self, codes: Sequence[str], reasons: Sequence[str]) -> None:
        self.codes = tuple(codes)
        self.reasons = tuple(reasons)
        super().__init__("; ".join(self.reasons))


@dataclass(frozen=True, slots=True)
class AssessmentRecord:
    id: uuid.UUID
    tenant_id: uuid.UUID
    visibility_scope: str
    owner_membership_id: uuid.UUID | None
    share_code: str | None
    title: str
    subject_code: str
    grade_band: str
    exam_type_code: str
    access_tier: str
    current_version_id: uuid.UUID | None
    verification_status: str
    rights_status: str
    publication_status: str
    created_at: datetime


@dataclass(frozen=True, slots=True)
class ShareableAssessmentRecord:
    id: uuid.UUID
    tenant_id: uuid.UUID
    visibility_scope: str
    share_code: str | None
    title: str
    subject_code: str
    grade_band: str
    exam_type_code: str
    access_tier: str
    publication_status: str
    duration_seconds: int
    question_count: int


_SHARE_CODE_ALPHABET = "23456789ABCDEFGHJKMNPQRSTUVWXYZ"


def generate_share_code(length: int = 8) -> str:
    """Short unambiguous uppercase code so learners can open a shared assessment via code or link."""
    return "".join(secrets.choice(_SHARE_CODE_ALPHABET) for _ in range(length))


@dataclass(frozen=True, slots=True)
class AssessmentItemRecord:
    question_version_id: uuid.UUID
    section_code: str
    sequence_order: int
    points: Decimal


@dataclass(frozen=True, slots=True)
class AssessmentVersionRecord:
    """A version with its answer-free snapshot and items."""

    id: uuid.UUID
    tenant_id: uuid.UUID
    assessment_id: uuid.UUID
    version_no: int
    scoring_scheme_id: uuid.UUID
    duration_seconds: int
    total_points: Decimal
    base_seed: int
    is_immutable: bool
    published_at: datetime | None
    structure_snapshot: dict[str, Any]
    items: tuple[AssessmentItemRecord, ...]


@dataclass(frozen=True, slots=True)
class PublishResult:
    assessment: AssessmentRecord
    version: AssessmentVersionRecord
    answer_key_checksum: str
    publication_id: uuid.UUID
    event_id: uuid.UUID


def _assessment(row: Assessment) -> AssessmentRecord:
    return AssessmentRecord(**{f: getattr(row, f) for f in AssessmentRecord.__dataclass_fields__})


def _version(row: AssessmentVersion, items: Sequence[AssessmentItem]) -> AssessmentVersionRecord:
    values = {
        f: getattr(row, f)
        for f in AssessmentVersionRecord.__dataclass_fields__
        if f not in {"structure_snapshot", "items"}
    }
    return AssessmentVersionRecord(
        structure_snapshot=dict(row.structure_snapshot_json),
        items=tuple(
            AssessmentItemRecord(i.question_version_id, i.section_code, i.sequence_order, i.points)
            for i in sorted(items, key=lambda i: i.sequence_order)
        ),
        **values,
    )


async def create_assessment(
    session: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    title: str,
    subject_code: str,
    grade_band: str,
    exam_type_code: str,
    visibility_scope: str = "TENANT_PRIVATE",
    owner_membership_id: uuid.UUID | None = None,
    share_code: str | None = None,
    access_tier: str = "FREE",
    rights_status: str = "PENDING_REVIEW",
) -> AssessmentRecord:
    """Create a paper with no version yet. Status axes start fail-closed (DRAFT, UNCHECKED)."""
    if visibility_scope not in VISIBILITY_SCOPES:
        raise ValueError(f"unsupported visibility_scope: {visibility_scope}")
    if visibility_scope in ("TEACHER_PRIVATE", "LEARNER_PRIVATE") and owner_membership_id is None:
        raise ValueError(f"{visibility_scope} requires owner_membership_id")
    normalized_code = share_code.strip().upper() if share_code and share_code.strip() else generate_share_code()
    row = (
        await session.execute(
            insert(Assessment)
            .values(
                tenant_id=tenant_id,
                visibility_scope=visibility_scope,
                owner_membership_id=owner_membership_id,
                share_code=normalized_code,
                title=title,
                subject_code=subject_code.strip().upper(),
                grade_band=grade_band,
                exam_type_code=exam_type_code,
                access_tier=access_tier,
                rights_status=rights_status,
            )
            .returning(Assessment)
        )
    ).scalar_one()
    return _assessment(row)


async def get_assessment(session: AsyncSession, assessment_id: uuid.UUID) -> AssessmentRecord | None:
    row = await session.scalar(
        select(Assessment).where(Assessment.id == assessment_id).execution_options(populate_existing=True)
    )
    return None if row is None else _assessment(row)


async def list_assessments(
    session: AsyncSession,
    *,
    publication_status: str | None = "PUBLISHED",
    viewer_membership_id: uuid.UUID | None = None,
    limit: int = 100,
) -> tuple[AssessmentRecord, ...]:
    """Papers the caller may list: tenant/system public papers plus private papers owned by `viewer_membership_id`."""
    stmt = select(Assessment)
    if publication_status is not None:
        stmt = stmt.where(Assessment.publication_status == publication_status)
    public_filter = Assessment.visibility_scope.in_(("SYSTEM_PUBLIC", "TENANT_PRIVATE"))
    if viewer_membership_id is not None:
        stmt = stmt.where(or_(public_filter, Assessment.owner_membership_id == viewer_membership_id))
    else:
        stmt = stmt.where(public_filter)
    rows = (
        await session.scalars(
            stmt.order_by(Assessment.created_at.desc(), Assessment.id.desc())
            .limit(limit)
            .execution_options(populate_existing=True)
        )
    ).all()
    return tuple(_assessment(r) for r in rows)


async def lookup_shareable_assessment(
    session: AsyncSession, *, code: str
) -> ShareableAssessmentRecord | None:
    """Resolve a published, rights-cleared assessment by its `share_code` or UUID link (never leaks drafts)."""
    raw = code.strip()
    if not raw:
        return None
    try:
        as_uuid = uuid.UUID(raw)
    except ValueError:
        as_uuid = None
    where_clause = (
        Assessment.id == as_uuid if as_uuid is not None else func.upper(Assessment.share_code) == raw.upper()
    )
    row = (
        await session.execute(
            select(
                Assessment.id,
                Assessment.tenant_id,
                Assessment.visibility_scope,
                Assessment.share_code,
                Assessment.title,
                Assessment.subject_code,
                Assessment.grade_band,
                Assessment.exam_type_code,
                Assessment.access_tier,
                Assessment.publication_status,
                AssessmentVersion.duration_seconds,
                AssessmentVersion.structure_snapshot_json,
            )
            .join(AssessmentVersion, AssessmentVersion.id == Assessment.current_version_id)
            .where(
                where_clause,
                Assessment.publication_status == "PUBLISHED",
                Assessment.rights_status.in_(CLEARED),
                Assessment.current_version_id.is_not(None),
            )
            .limit(1)
        )
    ).one_or_none()
    if row is None:
        return None
    items = (row.structure_snapshot_json or {}).get("items") or []
    return ShareableAssessmentRecord(
        id=row.id,
        tenant_id=row.tenant_id,
        visibility_scope=row.visibility_scope,
        share_code=row.share_code,
        title=row.title,
        subject_code=row.subject_code,
        grade_band=row.grade_band,
        exam_type_code=row.exam_type_code,
        access_tier=row.access_tier,
        publication_status=row.publication_status,
        duration_seconds=int(row.duration_seconds),
        question_count=len(items),
    )


async def _locked_assessment(session: AsyncSession, assessment_id: uuid.UUID) -> Assessment:
    row = await session.scalar(
        select(Assessment)
        .where(Assessment.id == assessment_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if row is None:
        raise AssessmentNotFoundError("assessment not found")
    if row.publication_status == "TAKEN_DOWN" or row.rights_status == "TAKEDOWN":
        raise AssessmentConflictError("ASSESSMENT_TAKEN_DOWN", "the assessment was taken down")
    return row


# A SINGLE_CHOICE question is delivered with its options shuffled among A..D, so it needs exactly those four; a
# CLUSTER_TRUE_FALSE needs the statements a..d. The authoring core accepts looser shapes, the paper cannot use them.
_POOL_SQL = """
SELECT q.id AS question_id, v.id AS question_version_id, q.item_type, v.content_hash, v.stimulus_id,
       q.duplicate_cluster_id
FROM questions q
JOIN question_versions v ON v.id = q.current_version_id
WHERE q.publication_status = 'PUBLISHED'
  AND q.verification_status = 'VERIFIED'
  AND q.rights_status IN ('OWNED', 'LICENSED', 'ALLOWED_DERIVATIVE')
  AND v.is_immutable IS TRUE
  AND q.item_type = ANY(:item_types)
  AND (cardinality(CAST(:difficulties AS varchar[])) = 0 OR q.difficulty_level = ANY(CAST(:difficulties AS varchar[])))
  AND (
        q.item_type NOT IN ('SINGLE_CHOICE', 'CLUSTER_TRUE_FALSE')
        OR (SELECT array_agg(o.option_key::text ORDER BY o.option_key) FROM question_options o
            WHERE o.question_version_id = v.id)
           = CASE WHEN q.item_type = 'SINGLE_CHOICE' THEN ARRAY['A', 'B', 'C', 'D'] ELSE ARRAY['a', 'b', 'c', 'd'] END
      )
  AND EXISTS (
        SELECT 1 FROM taxonomy_nodes qn
        JOIN taxonomy_nodes sn
          ON sn.node_type = 'SUBJECT' AND upper(sn.code) IN (:subject, 'K12.' || :subject)
         AND qn.code_path <@ sn.code_path  -- a school's subject node, or the canonical k12.<subject>
        WHERE qn.id = q.primary_taxonomy_node_id
  )
  AND (
        cardinality(CAST(:taxonomy_ids AS uuid[])) = 0
        OR EXISTS (
            SELECT 1 FROM taxonomy_nodes qn
            JOIN taxonomy_nodes an ON an.id = ANY(CAST(:taxonomy_ids AS uuid[])) AND qn.code_path <@ an.code_path
            WHERE qn.id = q.primary_taxonomy_node_id
        )
  )
"""


async def _framework_version(session: AsyncSession, framework_code: str, subject_code: str) -> Any:
    row = (
        await session.execute(
            text(
                "SELECT f.code AS framework_code, fv.subject_code, fv.duration_seconds, fv.section_specs_json "
                "FROM framework_versions fv JOIN assessment_frameworks f ON f.id = fv.framework_id "
                "WHERE f.code = :f AND fv.subject_code = :s ORDER BY fv.version_code DESC LIMIT 1"
            ),
            {"f": framework_code.strip().upper(), "s": subject_code},
        )
    ).one_or_none()
    if row is None:
        raise AssessmentNotFoundError(f"framework {framework_code} has no specification for subject {subject_code}")
    return row


async def _scoring_scheme_id(session: AsyncSession, framework_code: str) -> uuid.UUID:
    scheme_id = await session.scalar(
        text("SELECT id FROM scoring_scheme_versions WHERE rules_json->>'framework_code' = :f ORDER BY code LIMIT 1"),
        {"f": framework_code.strip().upper()},
    )
    if scheme_id is None:
        raise AssessmentNotFoundError(f"framework {framework_code} has no scoring scheme")
    return scheme_id


async def _load_version(session: AsyncSession, version_id: uuid.UUID) -> AssessmentVersionRecord:
    row = await session.scalar(
        select(AssessmentVersion).where(AssessmentVersion.id == version_id).execution_options(populate_existing=True)
    )
    if row is None:
        raise AssessmentNotFoundError("assessment version not found")
    items = (
        await session.scalars(
            select(AssessmentItem)
            .where(AssessmentItem.assessment_version_id == version_id)
            .execution_options(populate_existing=True)
        )
    ).all()
    return _version(row, items)


async def _latest_version(session: AsyncSession, assessment_id: uuid.UUID) -> AssessmentVersion | None:
    return await session.scalar(
        select(AssessmentVersion)
        .where(AssessmentVersion.assessment_id == assessment_id)
        .order_by(AssessmentVersion.version_no.desc())
        .limit(1)
        .execution_options(populate_existing=True)
    )


async def assemble_assessment(
    session: AsyncSession,
    assessment_id: uuid.UUID,
    *,
    framework_code: str,
    random_seed: int,
    subject_code: str | None = None,
    taxonomy_node_ids: Sequence[uuid.UUID] = (),
    taxonomy_counts: Sequence[TopicCount] = (),
    total_points: Decimal | None = None,
    duration_seconds: int | None = None,
) -> AssessmentVersionRecord:
    """Assemble the paper into a DRAFT version (replacing the previous draft); same seed, same paper.

    Without `taxonomy_counts` the framework's sections are filled (item types, counts, points). With them the
    teacher's matrix is filled instead: N questions of each topic (its whole subtree), optionally of one difficulty
    and of some item types, `total_points` (10 by default) shared equally; the framework still gives the scoring
    scheme and the default duration. The pool rules are the same (published, verified, cleared, frozen, no duplicate
    cluster twice, stimulus clusters whole).
    """
    assessment = await _locked_assessment(session, assessment_id)
    subject = (subject_code or assessment.subject_code).strip().upper()
    framework = await _framework_version(session, framework_code, subject)
    scheme_id = await _scoring_scheme_id(session, framework.framework_code)
    duration = duration_seconds or framework.duration_seconds
    if taxonomy_counts:
        chosen = await _select_by_topics(session, subject, taxonomy_counts, random_seed, total_points)
        return await _store_draft_version(
            session, assessment, framework_code=framework.framework_code, subject=subject, scheme_id=scheme_id,
            duration_seconds=duration, random_seed=random_seed, chosen=chosen,
        )  # fmt: skip
    spec = framework.section_specs_json
    sections = [
        SectionRequirement(
            section_code=s["section_code"],
            item_type=s["item_type"],
            question_count=int(s["question_count"]),
            points_per_question=Decimal(s["points_per_question"]),
        )
        for s in spec["sections"]
    ]
    pool_rows = (
        await session.execute(
            text(_POOL_SQL),
            {
                "item_types": sorted({s.item_type for s in sections}),
                "subject": subject,
                "taxonomy_ids": [str(t) for t in taxonomy_node_ids],
                "difficulties": [],
            },
        )
    ).all()
    pool = [
        PoolQuestion(
            question_id=r.question_id,
            question_version_id=r.question_version_id,
            item_type=r.item_type,
            content_hash=r.content_hash,
            stimulus_id=r.stimulus_id,
            duplicate_cluster_id=r.duplicate_cluster_id,
        )
        for r in pool_rows
    ]
    try:
        chosen = select_items(pool, sections, random_seed)
    except AssemblyShortageError as exc:
        raise AssemblyShortageFailed(exc) from exc

    total = sum((i.points for i in chosen), Decimal("0")).quantize(Decimal("0.01"))
    expected_points = Decimal(spec["total_points"]).quantize(Decimal("0.01"))
    if total != expected_points:
        raise AssessmentConflictError(
            "FRAMEWORK_POINTS_MISMATCH",
            f"sections add up to {total} points, the framework says {expected_points}",
        )
    return await _store_draft_version(
        session, assessment, framework_code=framework.framework_code, subject=subject, scheme_id=scheme_id,
        duration_seconds=duration, random_seed=random_seed, chosen=chosen,
    )  # fmt: skip


async def _store_draft_version(
    session: AsyncSession,
    assessment: Assessment,
    *,
    framework_code: str,
    subject: str,
    scheme_id: uuid.UUID,
    duration_seconds: int,
    random_seed: int,
    chosen: Sequence[SelectedItem],
) -> AssessmentVersionRecord:
    """Write `chosen` as the paper's DRAFT version (replacing the draft there is), with its answer-free snapshot."""
    assessment_id = assessment.id
    total_points = sum((i.points for i in chosen), Decimal("0")).quantize(Decimal("0.01"))
    latest = await _latest_version(session, assessment_id)
    if latest is not None and not latest.is_immutable:
        version_id, version_no = latest.id, latest.version_no
        await session.execute(delete(AssessmentItem).where(AssessmentItem.assessment_version_id == version_id))
    else:
        version_id = (await session.execute(text("SELECT uuid_generate_v7()"))).scalar_one()
        version_no = 1 if latest is None else latest.version_no + 1

    snapshot = AssessmentSnapshotPublicContract.model_validate(
        {
            "assessment_version_id": version_id,
            "framework_code": framework_code,
            "subject_code": subject,
            "duration_seconds": duration_seconds,
            "total_points": total_points,
            "items": [
                {
                    "question_version_id": i.question_version_id,
                    "stimulus_id": i.stimulus_id,
                    "section_code": i.section_code,
                    "sequence_order": i.sequence_order,
                    "points": i.points,
                    "content_hash": i.content_hash,
                }
                for i in chosen
            ],
        }
    ).model_dump(mode="json")

    if latest is not None and not latest.is_immutable:
        await session.execute(
            update(AssessmentVersion)
            .where(AssessmentVersion.id == version_id)
            .values(
                scoring_scheme_id=scheme_id,
                duration_seconds=duration_seconds,
                total_points=total_points,
                base_seed=random_seed,
                structure_snapshot_json=snapshot,
            )
        )
    else:
        await session.execute(
            insert(AssessmentVersion).values(
                id=version_id,
                tenant_id=assessment.tenant_id,
                assessment_id=assessment.id,
                version_no=version_no,
                scoring_scheme_id=scheme_id,
                duration_seconds=duration_seconds,
                total_points=total_points,
                base_seed=random_seed,
                structure_snapshot_json=snapshot,
                is_immutable=False,
                published_at=None,
            )
        )
    for item in chosen:
        await session.execute(
            insert(AssessmentItem).values(
                tenant_id=assessment.tenant_id,
                assessment_version_id=version_id,
                question_version_id=item.question_version_id,
                section_code=item.section_code,
                sequence_order=item.sequence_order,
                points=item.points,
            )
        )
    return await _load_version(session, version_id)


# --- the teacher's matrix (topics x counts) and explicit papers -------------------------------------------------------

DEFAULT_MATRIX_ITEM_TYPES = ("SINGLE_CHOICE", "CLUSTER_TRUE_FALSE", "SHORT_NUMERIC")
MATRIX_ITEM_TYPES = frozenset({*DEFAULT_MATRIX_ITEM_TYPES, "ESSAY"})
MAX_MATRIX_QUESTIONS = 200
# The paper's parts are the THPTQG ones whatever built it: the grader reports per part, the snapshot checks it.
SECTION_OF_ITEM_TYPE = {
    "SINGLE_CHOICE": "PART_I_MCQ",
    "CLUSTER_TRUE_FALSE": "PART_II_TF4",
    "SHORT_NUMERIC": "PART_III_SHORT",
    "ESSAY": "PART_IV_ESSAY",
}


@dataclass(frozen=True, slots=True)
class TopicCount:
    """One line of a teacher's matrix: `question_count` questions of a topic (and of its subtree)."""

    taxonomy_node_id: uuid.UUID
    question_count: int
    difficulty_level: str | None = None
    item_types: tuple[str, ...] = DEFAULT_MATRIX_ITEM_TYPES


def _equal_points(total: Decimal, count: int) -> list[Decimal]:
    """`total` shared over `count` items to the cent, the remainder on the last ones (10 over 3: 3.33 3.33 3.34)."""
    base = (total / count).quantize(Decimal("0.01"), rounding="ROUND_DOWN")
    out = [base] * count
    remainder = int(((total - base * count) * 100).to_integral_value())
    for i in range(remainder):
        out[count - 1 - i] += Decimal("0.01")
    return out


async def _select_by_topics(
    session: AsyncSession,
    subject: str,
    counts: Sequence[TopicCount],
    random_seed: int,
    total_points: Decimal | None,
) -> tuple[SelectedItem, ...]:
    total_questions = sum(c.question_count for c in counts)
    if not counts or total_questions <= 0 or total_questions > MAX_MATRIX_QUESTIONS:
        raise AssessmentConflictError("INVALID_MATRIX", f"a matrix holds 1..{MAX_MATRIX_QUESTIONS} questions")
    pool: list[PoolQuestion] = []
    sections: list[SectionRequirement] = []
    real_type: dict[uuid.UUID, str] = {}
    points = _equal_points(total_points if total_points is not None else Decimal("10"), total_questions)
    for index, line in enumerate(counts):
        types = [t for t in line.item_types if t in MATRIX_ITEM_TYPES]
        if line.question_count <= 0 or not types:
            raise AssessmentConflictError("INVALID_MATRIX", f"matrix line {index + 1} asks for nothing")
        # every line is its own section; the selector keys sections by `item_type`, so the line key goes there
        key = f"TOPIC_{index + 1}"
        rows = (
            await session.execute(
                text(_POOL_SQL),
                {
                    "item_types": sorted(types),
                    "subject": subject,
                    "taxonomy_ids": [str(line.taxonomy_node_id)],
                    "difficulties": [line.difficulty_level] if line.difficulty_level else [],
                },
            )
        ).all()
        real_type.update({r.question_version_id: r.item_type for r in rows})
        pool += [
            PoolQuestion(
                question_id=r.question_id,
                question_version_id=r.question_version_id,
                item_type=key,
                content_hash=r.content_hash,
                stimulus_id=r.stimulus_id,
                duplicate_cluster_id=r.duplicate_cluster_id,
            )
            for r in rows
        ]
        sections.append(
            SectionRequirement(section_code=key, item_type=key, question_count=line.question_count,
                               points_per_question=Decimal("0"))
        )  # fmt: skip
    try:
        chosen = select_items(pool, sections, random_seed)
    except AssemblyShortageError as exc:
        raise AssemblyShortageFailed(exc) from exc
    return tuple(
        replace(
            item,
            points=points[i],
            item_type=real_type[item.question_version_id],
            section_code=SECTION_OF_ITEM_TYPE[real_type[item.question_version_id]],
        )
        for i, item in enumerate(chosen)
    )


async def assemble_from_question_versions(
    session: AsyncSession,
    assessment_id: uuid.UUID,
    *,
    items: Sequence[tuple[uuid.UUID, Decimal]],
    framework_code: str,
    random_seed: int,
    duration_seconds: int,
    snapshot_framework_code: str | None = None,
) -> AssessmentVersionRecord:
    """A DRAFT version holding exactly `items` ((question version, points), in order): a teacher's own paper.

    Every version must be the frozen current version of a published, verified, cleared question of the tenant; the
    publish step checks it again. The framework only gives the scoring scheme.
    """
    assessment = await _locked_assessment(session, assessment_id)
    if not items:
        raise AssessmentConflictError("EMPTY_PAPER", "a paper needs at least one question")
    scheme_id = await _scoring_scheme_id(session, framework_code)
    ids = [i[0] for i in items]
    rows = {
        r.id: r
        for r in (
            await session.execute(
                text(
                    "SELECT v.id, v.question_id, v.content_hash, v.stimulus_id, q.item_type "
                    "FROM question_versions v JOIN questions q ON q.id = v.question_id "
                    "WHERE v.id = ANY(:ids) AND q.current_version_id = v.id "
                    # the tenant's own questions, or the shared SYSTEM_PUBLIC bank (as `_POOL_SQL` draws); publish
                    # re-checks each and keys a system item as SYSTEM_QUESTION_VERSION (graded by C07)
                    "AND (v.tenant_id = :t OR (v.tenant_id = system_public_tenant_id() "
                    "     AND q.visibility_scope = 'SYSTEM_PUBLIC' AND q.publication_status = 'PUBLISHED'))"
                ),
                {"ids": ids, "t": assessment.tenant_id},
            )
        ).all()
    }
    missing = [str(i) for i in ids if i not in rows]
    if missing:
        raise PublishGateBlockedError(["PUBLISH_QUESTION_NOT_PUBLISHED"], [f"not a published question: {missing[:3]}"])
    chosen = tuple(
        SelectedItem(
            question_id=rows[vid].question_id,
            question_version_id=vid,
            section_code=SECTION_OF_ITEM_TYPE.get(rows[vid].item_type, "PART_IV_ESSAY"),
            item_type=rows[vid].item_type,
            stimulus_id=rows[vid].stimulus_id,
            points=pts.quantize(Decimal("0.01")),
            content_hash=rows[vid].content_hash,
            sequence_order=n,
        )
        for n, (vid, pts) in enumerate(items, start=1)
    )
    return await _store_draft_version(
        session, assessment, framework_code=snapshot_framework_code or framework_code,
        subject=assessment.subject_code, scheme_id=scheme_id, duration_seconds=duration_seconds,
        random_seed=random_seed, chosen=chosen,
    )  # fmt: skip


@dataclass(frozen=True, slots=True)
class PoolTopicCount:
    taxonomy_node_id: uuid.UUID
    code_path: str
    item_type: str
    difficulty_level: str
    available: int


async def pool_summary(session: AsyncSession, *, subject_code: str) -> tuple[PoolTopicCount, ...]:
    """How many drawable questions each topic holds, per item type and difficulty (what a matrix can ask for)."""
    rows = await session.execute(
        text(
            "SELECT q.primary_taxonomy_node_id AS node, CAST(qn.code_path AS text) AS code_path, q.item_type, "
            "       q.difficulty_level, count(*) AS n "
            "FROM questions q JOIN question_versions v ON v.id = q.current_version_id "
            "JOIN taxonomy_nodes qn ON qn.id = q.primary_taxonomy_node_id "
            "JOIN taxonomy_nodes sn ON sn.node_type = 'SUBJECT' AND upper(sn.code) IN (:subject, 'K12.' || :subject) "
            "  AND qn.code_path <@ sn.code_path "
            "WHERE q.publication_status = 'PUBLISHED' AND q.verification_status = 'VERIFIED' "
            "  AND q.rights_status IN ('OWNED', 'LICENSED', 'ALLOWED_DERIVATIVE') AND v.is_immutable IS TRUE "
            "GROUP BY 1, 2, 3, 4 ORDER BY 2, 3, 4"
        ),
        {"subject": subject_code.strip().upper()},
    )
    return tuple(
        PoolTopicCount(
            taxonomy_node_id=r.node, code_path=r.code_path, item_type=r.item_type,
            difficulty_level=r.difficulty_level, available=int(r.n),
        )  # fmt: skip
        for r in rows
    )


def _checksum(payload: dict[str, Any]) -> str:
    canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


async def publish_assessment(
    session: AsyncSession,
    assessment_id: uuid.UUID,
    *,
    published_by: uuid.UUID,
    correlation_id: str | None = None,
) -> PublishResult:
    """Freeze the draft version, store its answer key apart and publish the paper (see the module docstring)."""
    assessment = await _locked_assessment(session, assessment_id)
    draft = await _latest_version(session, assessment_id)
    if draft is None or draft.is_immutable:
        raise AssessmentConflictError(
            "NO_DRAFT_VERSION" if draft is None else "NOT_ASSEMBLED",
            "assemble the paper first: there is no draft version to publish",
        )
    items = (
        await session.execute(
            text(
                "SELECT i.question_version_id, i.section_code, i.sequence_order, i.points, "
                "       v.tenant_id AS question_tenant_id, v.question_id, q.item_type, q.current_version_id, "
                "       q.publication_status, q.verification_status, q.rights_status, v.numeric_parse_policy_json "
                "FROM assessment_items i "
                "JOIN question_versions v ON v.id = i.question_version_id "
                "JOIN questions q ON q.id = v.question_id "
                "WHERE i.assessment_version_id = :v ORDER BY i.sequence_order"
            ),
            {"v": draft.id},
        )
    ).all()
    stored_count = await session.scalar(
        text("SELECT count(*) FROM assessment_items WHERE assessment_version_id = :v"), {"v": draft.id}
    )
    if len(items) != stored_count:
        raise PublishGateBlockedError(
            ["PUBLISH_QUESTION_UNAVAILABLE"], ["a question of the paper is no longer visible (taken down?)"]
        )

    codes: list[str] = []
    reasons: list[str] = []
    for item in items:
        if item.publication_status != "PUBLISHED" or item.rights_status not in CLEARED:
            codes.append("PUBLISH_QUESTION_NOT_PUBLISHED")
            reasons.append(f"question {item.question_id} is {item.publication_status}/{item.rights_status}")
        elif item.verification_status != "VERIFIED":
            codes.append("PUBLISH_NOT_VERIFIED")
            reasons.append(f"question {item.question_id} is {item.verification_status}, VERIFIED is required")
        elif item.current_version_id != item.question_version_id:
            codes.append("QUESTION_VERSION_SUPERSEDED")
            reasons.append(f"question {item.question_id} has a newer version: assemble the paper again")
    if codes:
        raise PublishGateBlockedError(tuple(dict.fromkeys(codes)), reasons)

    decision = evaluate_publish_gate(
        verification_status=VerificationStatus.VERIFIED,  # every question was just checked VERIFIED
        rights_status=RightsStatus(assessment.rights_status),
        publication_status=PublicationStatus(assessment.publication_status),
        current_version_id=str(draft.id),
    )
    if not decision.allowed_publish:
        raise PublishGateBlockedError(decision.blocking_codes, decision.reasons)

    own_ids = [i.question_version_id for i in items if i.question_tenant_id == assessment.tenant_id]
    answers = {
        r.question_version_id: r.answer_schema
        for r in (
            await session.execute(
                text(
                    "SELECT question_version_id, answer_schema FROM question_version_answers "
                    "WHERE question_version_id = ANY(:ids)"
                ),
                {"ids": own_ids},
            )
        ).all()
    }
    key_items: dict[str, dict[str, Any]] = {}
    for item in items:
        entry: dict[str, Any] = {
            "item_type": item.item_type,
            "section_code": item.section_code,
            "sequence_order": item.sequence_order,
            "points": str(item.points),
            "numeric_parse_policy": item.numeric_parse_policy_json,
        }
        if item.question_tenant_id == assessment.tenant_id:
            if item.question_version_id not in answers:
                raise PublishGateBlockedError(
                    ["PUBLISH_ANSWER_MISSING"], [f"question version {item.question_version_id} has no answer"]
                )
            entry["answer_source"] = "SNAPSHOT"
            entry["answer_schema"] = answers[item.question_version_id]
        else:
            entry["answer_source"] = "SYSTEM_QUESTION_VERSION"
        key_items[str(item.question_version_id)] = entry
    # Self-contained: C07 grades from this key alone (plus the answers of system questions), so a regrade years
    # later sees exactly what was published, whatever happened to the versions and items meanwhile.
    payload = {
        "assessment_version_id": str(draft.id),
        "scoring_scheme_id": str(draft.scoring_scheme_id),
        "total_points": str(draft.total_points),
        "items": key_items,
    }
    checksum = _checksum(payload)

    await session.execute(
        insert(AssessmentAnswerKey).values(
            assessment_version_id=draft.id,
            key_revision_no=1,
            tenant_id=assessment.tenant_id,
            is_current=True,
            answer_key_payload_json=payload,
            key_checksum_sha256=checksum,
            change_reason="INITIAL_PUBLISH",
            created_by=published_by,
        )
    )
    now = datetime.now(UTC)
    await session.execute(
        update(AssessmentVersion).where(AssessmentVersion.id == draft.id).values(is_immutable=True, published_at=now)
    )
    await session.execute(
        update(Assessment)
        .where(Assessment.id == assessment.id)
        .values(verification_status="VERIFIED", publication_status="PUBLISHED", current_version_id=draft.id)
    )
    publication_id = (
        await session.execute(
            text(
                "INSERT INTO publications (tenant_id, entity_type, entity_id, version_id, published_by) "
                "VALUES (:t, 'ASSESSMENT', :e, :v, :p) RETURNING id"
            ),
            {"t": assessment.tenant_id, "e": assessment.id, "v": draft.id, "p": published_by},
        )
    ).scalar_one()
    envelope = EventEnvelopeContract(
        event_type=ASSESSMENT_PUBLISHED_EVENT,
        tenant_id=assessment.tenant_id,
        aggregate_type="assessment",
        aggregate_id=assessment.id,
        correlation_id=correlation_id,
        payload={
            "tenant_id": str(assessment.tenant_id),
            "assessment_id": str(assessment.id),
            "assessment_version_id": str(draft.id),
            "framework_code": draft.structure_snapshot_json["framework_code"],
        },
    )
    await enqueue(session, envelope)

    fresh = await get_assessment(session, assessment.id)
    version = await _load_version(session, draft.id)
    assert fresh is not None
    return PublishResult(fresh, version, checksum, publication_id, envelope.event_id)
