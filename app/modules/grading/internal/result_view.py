"""C07 result report: the current grade of an attempt, as the learner's result page (`/ket-qua/[attempt_id]`) and the
teacher's class view read it.

Who sees it:
* the learner who sat the attempt, once the grade may be shown: released by the teacher (`released_at`), or allowed
  by the assignment's `reveal_policy` (IMMEDIATE, AFTER_DUE once due, MANUAL_RELEASE once released; never NEVER),
  or at once for a sitting that is not an assignment (self practice);
* a tenant administrator, or the teacher of the class the attempt was assigned to (or who assigned it);
* nobody else: another learner's attempt answers 404, as one that does not exist.

Scores are JSON numbers here (the stored grade keeps exact decimals); each item says its type, status
(GRADED, REQUIRES_RUBRIC_GRADING, REQUIRES_MANUAL_GRADING, RUBRIC_AI), points, the AI rubric feedback and the
reference solution of an essay, and the question's difficulty level.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.grading.internal.models import Grade
from app.modules.grading.internal.service import GradingConflictError, GradingNotFoundError

TENANT_WIDE_ROLES = frozenset({"ADMIN", "PLATFORM_ADMIN", "SUPER_ADMIN", "TENANT_ADMIN"})
TEACHER_ROLES = frozenset({"TEACHER"})


@dataclass(frozen=True, slots=True)
class AttemptGradeView:
    attempt_id: uuid.UUID
    grade_id: uuid.UUID
    revision_no: int
    grade_reason: str
    total_score: float
    max_score: float
    section_breakdown: dict[str, dict[str, Any]]
    items: list[dict[str, Any]]
    graded_at: datetime
    released_at: datetime | None
    visible_because: str  # RELEASED | REVEAL_POLICY | SELF_PRACTICE | STAFF
    pending_essay_count: int


def _number(value: Any) -> float:
    try:
        return float(Decimal(str(value)))
    except Exception:  # noqa: BLE001 - a malformed stored value shows as 0, it never breaks the page
        return 0.0


async def _staff_may_see(
    session: AsyncSession, *, roles: set[str], user_id: uuid.UUID, membership_id: uuid.UUID, assignment_id: Any
) -> bool:
    if roles & TENANT_WIDE_ROLES:
        return True
    if not roles & TEACHER_ROLES or assignment_id is None:
        return False
    from app.modules.classes.public import can_manage_class

    row = (
        await session.execute(
            text("SELECT class_id, assigned_by FROM assessment_assignments WHERE id = :a"), {"a": assignment_id}
        )
    ).one_or_none()
    if row is None:
        return False
    if row.assigned_by == user_id:
        return True
    if row.class_id is None:
        return False
    tenant_id = await session.scalar(text("SELECT current_app_tenant_id()"))
    return await can_manage_class(session, tenant_id=tenant_id, class_id=row.class_id, membership_id=membership_id)


async def _learner_may_see(
    session: AsyncSession, *, grade: Grade, tenant_id: uuid.UUID, membership_id: uuid.UUID, assignment_id: Any
) -> str | None:
    if grade.released_at is not None:
        return "RELEASED"
    if assignment_id is None:
        return "SELF_PRACTICE"
    from app.modules.assignments.public import get_assignment_reveal_status

    status = await get_assignment_reveal_status(
        session,
        tenant_id=tenant_id,
        assignment_id=assignment_id,
        membership_id=membership_id,
        now=datetime.now(UTC),
        learner_submitted=True,
    )
    return "REVEAL_POLICY" if status.can_reveal_answers else None


def _item(detail: Mapping[str, Any], difficulty: str | None) -> dict[str, Any]:
    earned = _number(detail.get("earned_points"))
    return {
        "question_version_id": detail.get("question_version_id"),
        "section_code": detail.get("section_code"),
        "item_type": detail.get("item_type"),
        "status": detail.get("status"),
        "is_correct": detail.get("is_correct"),
        "points": earned,
        "earned_points": earned,
        "max_points": _number(detail.get("max_points")),
        "rubric_feedback": detail.get("rubric_feedback"),
        "reference_solution": detail.get("reference_solution"),
        "graded_by_ai": bool(detail.get("graded_by_ai", False)),
        "difficulty_level": difficulty,
    }


async def get_attempt_grade_view(
    session: AsyncSession,
    attempt_id: uuid.UUID,
    *,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    membership_id: uuid.UUID,
    roles: set[str],
) -> AttemptGradeView:
    """The current grade of the attempt for this caller. Raises `GradingNotFoundError` (no such attempt for the caller,
    or no grade yet) or `GradingConflictError("GRADE_NOT_RELEASED")` (graded, not shown to the learner yet)."""
    attempt = (
        await session.execute(
            text("SELECT id, membership_id, assignment_id, status FROM attempts WHERE id = :a"), {"a": attempt_id}
        )
    ).one_or_none()
    if attempt is None:
        raise GradingNotFoundError("attempt not found")
    is_owner = attempt.membership_id == membership_id
    staff = not is_owner and await _staff_may_see(
        session, roles=roles, user_id=user_id, membership_id=membership_id, assignment_id=attempt.assignment_id
    )
    if not is_owner and not staff:
        raise GradingNotFoundError("attempt not found")
    grade = await session.scalar(select(Grade).where(Grade.attempt_id == attempt_id, Grade.is_current.is_(True)))
    if grade is None:
        raise GradingNotFoundError("the attempt has no grade yet")
    because = "STAFF"
    if not staff:
        reason = await _learner_may_see(
            session, grade=grade, tenant_id=tenant_id, membership_id=membership_id, assignment_id=attempt.assignment_id
        )
        if reason is None:
            raise GradingConflictError("GRADE_NOT_RELEASED", "the teacher has not released this grade yet")
        because = reason

    from app.modules.questions.public import difficulty_levels_of

    details = list(grade.item_details_json or [])
    ids = []
    for d in details:
        try:
            ids.append(uuid.UUID(str(d.get("question_version_id"))))
        except ValueError:
            continue
    levels = await difficulty_levels_of(session, ids)
    items = [_item(d, levels.get(uuid.UUID(str(d["question_version_id"])))) for d in details]
    breakdown = {
        code: {
            **cell,
            "score": _number(cell.get("earned")),
            "max_points": _number(cell.get("max")),
            "item_count": int(cell.get("items", 0) or 0),
        }
        for code, cell in (grade.section_breakdown_json or {}).items()
    }
    return AttemptGradeView(
        attempt_id=grade.attempt_id,
        grade_id=grade.id,
        revision_no=grade.revision_no,
        grade_reason=grade.grade_reason,
        total_score=_number(grade.total_score),
        max_score=sum(c["max_points"] for c in breakdown.values()),
        section_breakdown=breakdown,
        items=items,
        graded_at=grade.graded_at,
        released_at=grade.released_at,
        visible_because=because,
        pending_essay_count=sum(1 for i in items if i["status"] == "REQUIRES_RUBRIC_GRADING"),
    )
