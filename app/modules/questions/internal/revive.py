"""Revival of ARCHIVED draft questions (SEO Phase 1): back to DRAFT so the pipeline (Flow 2 repair, Flow 3 gate) runs
on them again, filed under the canonical topic tree.

The crawled bank was archived under the crawler's own taxonomy (`HOA_HOC_10.KET_NOI_TRI_THUC`: subject-grade, then
the book series, no chapter or lesson). A revived question is filed under the canonical book node of the same
subject and grade (`hoa-hoc-10` in `k12.chemistry...`), from which Flow 2 refines it to a lesson / Dạng when it can.

Only questions whose newest version is still a mutable draft are revived (a frozen version would need a fork; they
are counted, not touched). Rights are never changed here: a PENDING_REVIEW question of crawled origin stays so, and
the gatekeeper verifies it without publishing it (`GateSnapshot.rights_held`). Verification goes back to UNCHECKED,
which is what Flow 2 picks up; the draft version is marked `REVIVED_FROM_ARCHIVE` for the audit trail.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

REVIVED_MARKER = "REVIVED_FROM_ARCHIVE"

_CANDIDATES = """
SELECT q.id, split_part(tn.code_path::text, '.', 1) AS root, q.rights_status, v.is_immutable, v.id AS version_id
FROM questions q
JOIN taxonomy_nodes tn ON tn.id = q.primary_taxonomy_node_id
JOIN LATERAL (SELECT qv.id, qv.is_immutable FROM question_versions qv WHERE qv.question_id = q.id
              ORDER BY qv.version_no DESC LIMIT 1) v ON true
WHERE q.tenant_id = :t AND q.publication_status = 'ARCHIVED'
  AND split_part(tn.code_path::text, '.', 1) = ANY(CAST(:roots AS text[]))
ORDER BY q.created_at, q.id
"""


@dataclass(slots=True)
class RevivalReport:
    candidates: int = 0
    revived: int = 0
    frozen_skipped: int = 0
    unmapped_skipped: int = 0
    by_root: dict[str, int] = field(default_factory=dict)
    by_rights: dict[str, int] = field(default_factory=dict)

    def as_dict(self) -> dict[str, object]:
        return {
            "candidates": self.candidates,
            "revived": self.revived,
            "frozen_skipped": self.frozen_skipped,
            "unmapped_skipped": self.unmapped_skipped,
            "by_root": dict(sorted(self.by_root.items(), key=lambda kv: -kv[1])),
            "by_rights": self.by_rights,
        }


def crawler_root_to_book_slug(root: str) -> str:
    """`HOA_HOC_10` -> `hoa-hoc-10`, the slug (and taxonomy code) of the canonical book."""
    return root.strip().lower().replace("_", "-")


async def revive_archived_questions(
    session: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    root_to_node: Mapping[str, uuid.UUID | None],
    limit: int | None = None,
    dry_run: bool = True,
) -> RevivalReport:
    """Revive up to `limit` ARCHIVED draft questions of the given crawler roots (`root_to_node`: crawler root label ->
    canonical book node, None when that book is not seeded). Run in the tenant's transaction (ulp_app_rw)."""
    report = RevivalReport()
    roots: Sequence[str] = list(root_to_node)
    rows = (await session.execute(text(_CANDIDATES), {"t": tenant_id, "roots": list(roots)})).all()
    report.candidates = len(rows)
    for question_id, root, rights, frozen, version_id in rows:
        if frozen:
            report.frozen_skipped += 1
            continue
        node = root_to_node.get(root)
        if node is None:
            report.unmapped_skipped += 1
            continue
        if limit is not None and report.revived >= limit:
            continue
        report.revived += 1
        report.by_root[root] = report.by_root.get(root, 0) + 1
        report.by_rights[rights] = report.by_rights.get(rights, 0) + 1
        if dry_run:
            continue
        await session.execute(
            text(
                "UPDATE questions SET publication_status = 'DRAFT', verification_status = 'UNCHECKED', "
                "primary_taxonomy_node_id = :node WHERE id = :q AND tenant_id = :t AND publication_status = 'ARCHIVED'"
            ),
            {"node": node, "q": question_id, "t": tenant_id},
        )
        await session.execute(
            text(
                "UPDATE question_versions SET change_reason = :m WHERE id = :v AND is_immutable IS FALSE "
                "AND (change_reason IS NULL OR change_reason NOT LIKE 'PROMOTED_FROM%')"
            ),
            {"m": REVIVED_MARKER, "v": version_id},
        )
    return report
