"""A curriculum version and its nodes as a learner reads them (B06), for the student exam builder.

Only a PUBLISHED version is returned: the caller's own tenant's or a SYSTEM_PUBLIC one (RLS decides which rows are
visible at all; the status filter keeps drafts of either out). `None` when there is no such version.
"""

from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.curriculum.internal.models import CurriculumNode, CurriculumVersion
from app.modules.curriculum.internal.service import (
    CurriculumNodeRecord,
    CurriculumVersionRecord,
    _to_node_record,
    _to_version_record,
)


async def get_published_curriculum_with_nodes(
    session: AsyncSession, curriculum_version_id: uuid.UUID
) -> tuple[CurriculumVersionRecord, tuple[CurriculumNodeRecord, ...]] | None:
    version = await session.scalar(
        select(CurriculumVersion).where(
            CurriculumVersion.id == curriculum_version_id,
            CurriculumVersion.status == "PUBLISHED",
        )
    )
    if version is None:
        return None
    nodes = (
        await session.scalars(
            select(CurriculumNode)
            .where(CurriculumNode.curriculum_version_id == version.id)
            .order_by(CurriculumNode.sequence_order.asc(), CurriculumNode.code.asc())
        )
    ).all()
    return _to_version_record(version), tuple(_to_node_record(n) for n in nodes)
