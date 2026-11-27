"""C07 co-grading: a teacher scores one essay item of an attempt by rubric criteria (Gradescope-style, point per idea).

* **What is scored.** Only an item graded by rubric (status REQUIRES_RUBRIC_GRADING, REQUIRES_MANUAL_GRADING,
  RUBRIC_AI or RUBRIC_MANUAL): a teacher grades a pending essay, corrects the AI's grade or a colleague's.
  Deterministic items (Part I/II/III) are never touched here: their score comes from the answer key.
* **Criteria.** Each scored criterion is ``{criterion_id, points, comment?}``. With a ``rubric_version_id`` the
  criteria come from ``rubric_versions.criteria_json`` (``{"criteria": [{"id", "label", "max_points"}]}``): an unknown
  id, a duplicate or points above a criterion's maximum are refused. The item's earned points are the sum, which must
  not exceed the item's ``max_points``; scores are kept to 0.01.
* **No lost update (the guard).** The caller states ``expected_revision_no``, the revision it read. Under
  ``SELECT ... FOR UPDATE`` of the attempt's current grade, a different current revision is ``GRADE_REVISION_CONFLICT``
  (409): the second of two teachers who read the same revision cannot silently overwrite the first; they reload and
  see the colleague's score. The advisory lease (`internal/co_grading.py`) only warns earlier.
* **Write.** Revision + 1 with ``grade_reason = MANUAL_OVERRIDE`` (the chapter-4 CHECK is unchanged); the item becomes
  ``status = RUBRIC_MANUAL`` with the criteria breakdown, the grader and the feedback; every other item is copied as
  is; ``grading_details`` rows are written for the new revision; the change is audited (``RUBRIC_GRADE_ITEM``) and
  ``attempt.graded`` is announced, all in the caller's transaction (role ``ulp_worker_grading``).
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy import insert, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.contracts.events import EventEnvelopeContract
from app.modules.audit.public import append_audit_event
from app.modules.grading.internal.models import Grade, GradingDetail
from app.modules.grading.internal.service import (
    ATTEMPT_GRADED_EVENT,
    GradeRecord,
    GradingConflictError,
    GradingNotFoundError,
    _grade,
)
from app.modules.outbox.public import enqueue

RUBRIC_MANUAL = "RUBRIC_MANUAL"
RUBRIC_GRADE_ACTION = "RUBRIC_GRADE_ITEM"
MANUAL_GRADE_REASON = "MANUAL_OVERRIDE"
RUBRIC_STATUSES = frozenset({"REQUIRES_RUBRIC_GRADING", "REQUIRES_MANUAL_GRADING", "RUBRIC_AI", RUBRIC_MANUAL})
_TWO = Decimal("0.01")


@dataclass(frozen=True, slots=True)
class CriterionScore:
    criterion_id: str
    points: Decimal
    comment: str | None = None


def _decimal(value: Any, what: str) -> Decimal:
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise GradingConflictError("RUBRIC_INVALID", f"{what} is not a number") from exc
    if not number.is_finite():
        raise GradingConflictError("RUBRIC_INVALID", f"{what} is not a number")
    return number


def rubric_criteria_max(criteria_json: Mapping[str, Any]) -> dict[str, Decimal]:
    """`{criterion id: max points}` of a stored rubric (pure)."""
    criteria = criteria_json.get("criteria") if isinstance(criteria_json, Mapping) else None
    if not isinstance(criteria, list) or not criteria:
        raise GradingConflictError("RUBRIC_INVALID", "the rubric has no criteria")
    out: dict[str, Decimal] = {}
    for c in criteria:
        if not isinstance(c, Mapping) or not str(c.get("id") or "").strip():
            raise GradingConflictError("RUBRIC_INVALID", "every rubric criterion needs an id")
        out[str(c["id"]).strip()] = _decimal(c.get("max_points"), f"max_points of criterion {c['id']}")
    return out


def score_criteria(
    scores: Sequence[CriterionScore], *, item_max: Decimal, rubric_max: Mapping[str, Decimal] | None
) -> tuple[Decimal, list[dict[str, Any]]]:
    """The item's earned points and the stored breakdown of its criteria (pure; raises RUBRIC_INVALID)."""
    if not scores:
        raise GradingConflictError("RUBRIC_INVALID", "at least one criterion score is required")
    seen: set[str] = set()
    breakdown: list[dict[str, Any]] = []
    for s in scores:
        cid = s.criterion_id.strip()
        if not cid or cid in seen:
            raise GradingConflictError("RUBRIC_INVALID", f"criterion '{cid}' is empty or scored twice")
        seen.add(cid)
        points = _decimal(s.points, f"points of criterion {cid}")
        if points < 0 or points != points.quantize(_TWO):
            raise GradingConflictError("RUBRIC_INVALID", f"points of criterion {cid} must be >= 0 with 2 decimals")
        cell: dict[str, Any] = {"criterion_id": cid, "points": str(points.quantize(_TWO))}
        if rubric_max is not None:
            if cid not in rubric_max:
                raise GradingConflictError("RUBRIC_INVALID", f"criterion '{cid}' is not in the rubric")
            if points > rubric_max[cid]:
                raise GradingConflictError("RUBRIC_INVALID", f"criterion {cid} is worth at most {rubric_max[cid]}")
            cell["max_points"] = str(rubric_max[cid].quantize(_TWO))
        if s.comment:
            cell["comment"] = s.comment
        breakdown.append(cell)
    earned = sum((Decimal(c["points"]) for c in breakdown), Decimal("0")).quantize(_TWO)
    if earned > item_max:
        raise GradingConflictError(
            "SCORE_OUT_OF_RANGE", f"the criteria add up to {earned}, the item is worth {item_max}"
        )
    return earned, breakdown


def _section_breakdown(details: Sequence[Mapping[str, Any]]) -> dict[str, dict[str, str]]:
    breakdown: dict[str, dict[str, str]] = {}
    for d in details:
        cell = breakdown.setdefault(d["section_code"], {"earned": "0.00", "max": "0.00", "items": "0"})
        cell["earned"] = str((Decimal(cell["earned"]) + Decimal(str(d["earned_points"]))).quantize(_TWO))
        cell["max"] = str((Decimal(cell["max"]) + Decimal(str(d["max_points"]))).quantize(_TWO))
        cell["items"] = str(int(cell["items"]) + 1)
    return breakdown


async def current_grade_of_attempt(session: AsyncSession, attempt_id: uuid.UUID) -> GradeRecord | None:
    row = await session.scalar(
        select(Grade)
        .where(Grade.attempt_id == attempt_id, Grade.is_current.is_(True))
        .execution_options(populate_existing=True)
    )
    return None if row is None else _grade(row)


async def grade_item_by_rubric(
    session: AsyncSession,
    attempt_id: uuid.UUID,
    question_version_id: uuid.UUID,
    *,
    expected_revision_no: int,
    scores: Sequence[CriterionScore],
    actor_id: uuid.UUID,
    correlation_id: str,
    rubric_version_id: uuid.UUID | None = None,
    feedback: str | None = None,
    now: datetime | None = None,
) -> GradeRecord:
    """Score one rubric item of the attempt's current grade (compare-and-swap on `expected_revision_no`)."""
    moment = now or datetime.now(UTC)
    current = await session.scalar(
        select(Grade)
        .where(Grade.attempt_id == attempt_id, Grade.is_current.is_(True))
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if current is None:
        # READ COMMITTED: when a concurrent grader committed while we waited on the row lock, the row we waited for is
        # no longer current and the new one is invisible to that statement; a new statement sees it -> conflict.
        newer = await session.scalar(
            select(Grade.revision_no).where(Grade.attempt_id == attempt_id, Grade.is_current.is_(True))
        )
        if newer is None:
            raise GradingNotFoundError("the attempt has no grade")
        raise GradingConflictError(
            "GRADE_REVISION_CONFLICT", f"the grade moved to revision {newer} meanwhile: reload and grade again"
        )
    if current.revision_no != expected_revision_no:
        raise GradingConflictError(
            "GRADE_REVISION_CONFLICT",
            f"the grade is at revision {current.revision_no}, not {expected_revision_no}: reload and grade again",
        )
    qv = str(question_version_id)
    target = next((d for d in current.item_details_json if d.get("question_version_id") == qv), None)
    if target is None:
        raise GradingConflictError("QUESTION_NOT_ON_PAPER", "the question is not on this attempt's paper")
    if target.get("status") not in RUBRIC_STATUSES:
        raise GradingConflictError("ITEM_NOT_RUBRIC_GRADED", "only an item graded by rubric can be scored by hand")

    rubric_max: dict[str, Decimal] | None = None
    if rubric_version_id is not None:
        criteria_json = await session.scalar(
            text("SELECT criteria_json FROM rubric_versions WHERE id = :r"), {"r": rubric_version_id}
        )
        if criteria_json is None:
            raise GradingNotFoundError("rubric not found")
        rubric_max = rubric_criteria_max(criteria_json)
    item_max = Decimal(str(target["max_points"]))
    earned, criteria = score_criteria(scores, item_max=item_max, rubric_max=rubric_max)

    details: list[dict[str, Any]] = []
    for d in current.item_details_json:
        if d is not target:
            details.append(dict(d))
            continue
        details.append(
            {
                **{k: v for k, v in d.items() if k not in ("rubric_feedback", "graded_by_ai")},
                "earned_points": str(earned),
                "is_correct": earned >= item_max,
                "status": RUBRIC_MANUAL,
                "rubric_criteria": criteria,
                **({"rubric_version_id": str(rubric_version_id)} if rubric_version_id else {}),
                **({"rubric_feedback": feedback} if feedback else {}),
                "graded_by_ai": False,
                "graded_by": str(actor_id),
                "previous_earned_points": str(d.get("earned_points")),
            }
        )
    total = sum((Decimal(str(d["earned_points"])) for d in details), Decimal("0")).quantize(_TWO)
    revision = (
        await session.scalar(text("SELECT max(revision_no) FROM grades WHERE attempt_id = :a"), {"a": attempt_id})
    ) + 1
    await session.execute(update(Grade).where(Grade.id == current.id).values(is_current=False))
    grade = (
        await session.execute(
            insert(Grade)
            .values(
                tenant_id=current.tenant_id,
                attempt_id=attempt_id,
                revision_no=revision,
                is_current=True,
                grade_reason=MANUAL_GRADE_REASON,
                scoring_scheme_id=current.scoring_scheme_id,
                total_score=total,
                section_breakdown_json=_section_breakdown(details),
                item_details_json=details,
                graded_by=actor_id,
                graded_at=moment,
            )
            .returning(Grade)
        )
    ).scalar_one()
    for d in details:
        await session.execute(
            insert(GradingDetail).values(
                tenant_id=current.tenant_id,
                grade_id=grade.id,
                question_version_id=uuid.UUID(d["question_version_id"]),
                earned_points=Decimal(str(d["earned_points"])).quantize(_TWO),
                max_points=Decimal(str(d["max_points"])).quantize(_TWO),
                is_correct=bool(d["is_correct"]),
                sub_item_breakdown_json=d,
            )
        )
    await append_audit_event(
        session,
        tenant_id=current.tenant_id,
        actor_id=actor_id,
        action=RUBRIC_GRADE_ACTION,
        target_type="grades",
        target_id=grade.id,
        reason=f"rubric score of question version {qv}",
        before={
            "grade_id": str(current.id),
            "revision_no": current.revision_no,
            "item_points": target["earned_points"],
        },
        after={"grade_id": str(grade.id), "revision_no": revision, "item_points": str(earned)},
        correlation_id=correlation_id,
        occurred_at=moment,
    )
    await enqueue(
        session,
        EventEnvelopeContract(
            event_type=ATTEMPT_GRADED_EVENT,
            tenant_id=current.tenant_id,
            aggregate_type="attempt",
            aggregate_id=attempt_id,
            correlation_id=correlation_id,
            payload={
                "tenant_id": str(current.tenant_id),
                "attempt_id": str(attempt_id),
                "grade_id": str(grade.id),
                "revision_no": revision,
                "total_score": str(total),
                "wrong_question_version_ids": [d["question_version_id"] for d in details if not d["is_correct"]],
            },
        ),
    )
    return _grade(grade)
