"""Public answer guard, assembly side: which assessment versions hold one of these question versions.

Run inside `system_job_transaction(SystemJob.PUBLIC_ANSWER_GUARD)` (the job reads the join keys of every tenant's
assessment items, nothing else)."""

from __future__ import annotations

import uuid
from collections.abc import Iterable

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.assembly.internal.models import AssessmentItem


async def assessment_versions_using(session: AsyncSession, question_version_ids: Iterable[uuid.UUID]) -> set[uuid.UUID]:
    ids = list(dict.fromkeys(question_version_ids))
    if not ids:
        return set()
    rows = await session.scalars(
        select(AssessmentItem.assessment_version_id).where(AssessmentItem.question_version_id.in_(ids)).distinct()
    )
    return set(rows)
