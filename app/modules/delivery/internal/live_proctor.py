"""Live exam-room view of one paper for the staff who run it (`GET /api/v1/assessments/{id}/live-proctor/stream`).

Who may watch, and which sittings they see (under the caller's tenant RLS, as `ulp_app_rw`):
* a tenant administrator: every sitting of the paper in the tenant;
* the teacher who owns the paper (`owner_membership_id`): every sitting of it;
* a teacher of a class (or group) the paper was assigned to: the sittings of those assignments only;
* anyone else: the paper answers as one that does not exist (404), like every other C05 read.

A snapshot carries no answer and no response content: per sitting only its status, times, how many questions have an
answer saved, the last autosave and whether it ran past its deadline, plus the counts per status. Learners appear by
membership id (names are PII and stay with the roster screens). Only open sittings and those closed in the last
`RECENT_HOURS` are listed, at most `MAX_ATTEMPTS`.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.assignments.public import can_manage_assignment_target

RECENT_HOURS = 6
MAX_ATTEMPTS = 2000


@dataclass(frozen=True, slots=True)
class ProctorScope:
    assessment_id: uuid.UUID
    all_attempts: bool
    assignment_ids: tuple[uuid.UUID, ...] = ()


async def resolve_proctor_scope(
    session: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    assessment_id: uuid.UUID,
    membership_id: uuid.UUID,
    tenant_wide: bool,
) -> ProctorScope | None:
    """The sittings the caller may watch; None when the paper is not theirs to watch (answered as 404)."""
    paper = (
        await session.execute(
            text("SELECT id, owner_membership_id FROM assessments WHERE id = :a"), {"a": assessment_id}
        )
    ).one_or_none()
    if paper is None:
        return None
    if tenant_wide or paper.owner_membership_id == membership_id:
        return ProctorScope(assessment_id, all_attempts=True)
    assignments = (
        await session.execute(
            text(
                "SELECT aa.id, aa.class_id, aa.group_id FROM assessment_assignments aa "
                "JOIN assessment_versions v ON v.id = aa.assessment_version_id AND v.tenant_id = aa.tenant_id "
                "WHERE v.assessment_id = :a AND aa.tenant_id = :t"
            ),
            {"a": assessment_id, "t": tenant_id},
        )
    ).all()
    mine = [
        a.id
        for a in assignments
        if await can_manage_assignment_target(
            session, tenant_id=tenant_id, class_id=a.class_id, group_id=a.group_id, membership_id=membership_id
        )
    ]
    if not mine:
        return None
    return ProctorScope(assessment_id, all_attempts=False, assignment_ids=tuple(mine))


async def live_proctor_snapshot(
    session: AsyncSession, scope: ProctorScope, *, now: datetime | None = None
) -> dict[str, Any]:
    moment = now or datetime.now(UTC)
    rows = (
        await session.execute(
            text(
                "SELECT a.id, a.membership_id, a.assignment_id, a.status, a.started_at, a.deadline_at, "
                "       a.submitted_at, cardinality(a.question_order_ids) AS question_count, "
                "       r.answered, r.last_saved_at "
                "FROM attempts a "
                "JOIN assessment_versions v ON v.id = a.assessment_version_id AND v.tenant_id = a.tenant_id "
                "LEFT JOIN LATERAL (SELECT count(*) AS answered, max(updated_at) AS last_saved_at "
                "                   FROM responses WHERE attempt_id = a.id) r ON TRUE "
                "WHERE v.assessment_id = :p "
                "  AND (CAST(:all AS boolean) OR a.assignment_id = ANY(CAST(:ids AS uuid[]))) "
                "  AND (a.status = 'IN_PROGRESS' "
                "       OR coalesce(a.submitted_at, a.started_at) "
                "          > CAST(:now AS timestamptz) - make_interval(hours => :h)) "
                "ORDER BY a.started_at, a.id LIMIT :n"
            ),
            {
                "p": scope.assessment_id,
                "all": scope.all_attempts,
                "ids": list(scope.assignment_ids),
                "now": moment,
                "h": RECENT_HOURS,
                "n": MAX_ATTEMPTS,
            },
        )
    ).all()
    counts = {"IN_PROGRESS": 0, "SUBMITTED": 0, "AUTO_SUBMITTED": 0, "GRADED": 0, "OVERDUE": 0}
    attempts: list[dict[str, Any]] = []
    for r in rows:
        overdue = r.status == "IN_PROGRESS" and r.deadline_at <= moment
        counts[r.status] = counts.get(r.status, 0) + 1
        counts["OVERDUE"] += overdue
        attempts.append(
            {
                "attempt_id": str(r.id),
                "membership_id": str(r.membership_id),
                "assignment_id": str(r.assignment_id) if r.assignment_id else None,
                "status": r.status,
                "started_at": r.started_at.isoformat(),
                "deadline_at": r.deadline_at.isoformat(),
                "submitted_at": r.submitted_at.isoformat() if r.submitted_at else None,
                "question_count": int(r.question_count or 0),
                "answered_count": int(r.answered or 0),
                "last_saved_at": r.last_saved_at.isoformat() if r.last_saved_at else None,
                "overdue": overdue,
            }
        )
    return {
        "assessment_id": str(scope.assessment_id),
        "scope": "ALL" if scope.all_attempts else "MY_ASSIGNMENTS",
        "counts": counts,
        "attempts": attempts,
        "truncated": len(rows) >= MAX_ATTEMPTS,
    }
