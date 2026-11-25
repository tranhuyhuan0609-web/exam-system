"""Public answer guard, assignments side: is any of these assessment versions assigned in a window open now?

Run inside `system_job_transaction(SystemJob.PUBLIC_ANSWER_GUARD)`: the job's SELECT policy only shows assignments
that are open now, of every tenant (the visitor's own tenant would see none of a school's)."""

from __future__ import annotations

import uuid
from collections.abc import Iterable

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.assignments.internal.models import AssessmentAssignment


async def any_open_assignment(session: AsyncSession, assessment_version_ids: Iterable[uuid.UUID]) -> bool:
    """True when one of `assessment_version_ids` is assigned now: `available_from` passed and `due_at` unset or not
    reached yet. The window is checked here as well as by the job's policy (fail closed in both places)."""
    ids = list(dict.fromkeys(assessment_version_ids))
    if not ids:
        return False
    now = func.now()
    found = await session.scalar(
        select(AssessmentAssignment.id)
        .where(
            AssessmentAssignment.assessment_version_id.in_(ids),
            AssessmentAssignment.available_from <= now,
            or_(AssessmentAssignment.due_at.is_(None), AssessmentAssignment.due_at > now),
        )
        .limit(1)
    )
    return found is not None
