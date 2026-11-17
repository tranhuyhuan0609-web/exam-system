"""C02 background audit of newly imported questions: Job 1 (font / LaTeX / topic healer, no AI) then Job 2
(double-blind check of the key by a second, independent solve).

Ported from the V1 `app/ai/background_audit_jobs.py` onto V11.3 modules. It reads and writes the bank only through
`questions.public` (guardrail 6) and queues reviews through `review.public`.

Job 1, free (no token), in one short transaction per tenant, on DRAFT / UNCHECKED questions whose newest version is
still a draft:
* text typed in a legacy TCVN3 font is turned back into Unicode (`parsers.public.repair_tcvn3_text`), broken OCR
  formulas (``$0_{max}$`` for ω, ``$Im^2$`` for 1 m²) are fixed, LaTeX damaged by JSON escaping is repaired
  (`app.domain.latex.repair_latex`); the repaired text is written into the draft version;
* a question with no topic is tagged by a keyword match of its stem against the tenant's topics.

Job 2, AI, three phases (no transaction while the model works): read the candidates and their keys; solve each
stem again WITHOUT its key (`AiSolver.solve`, the SymPy cross-check of a SHORT_NUMERIC included); then
`questions.public.record_automatic_verification`: the same answer -> AUTO_VERIFIED, another answer -> DISPUTED and an
OPEN review task in the `DISPUTED_ANSWER` queue (severity HIGH). VERIFIED stays a human decision (A09): a reviewer
approves the AUTO_VERIFIED ones. A check that could not run leaves the question UNCHECKED; after `MAX_CHECK_TRIES`
passes it is skipped for the life of the worker.
"""

from __future__ import annotations

import asyncio
import logging
import re
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from app.domain.latex import repair_latex
from app.infrastructure.ai_solver import AiSolver, SolveRequest, TaxonomyHint, keyword_topic
from app.platform.tenancy import DbRole, active_tenant_ids, tenant_transaction

if TYPE_CHECKING:
    from app.infrastructure.ai_solver import SolveResult
    from app.modules.questions.public import AuditCandidate

logger = logging.getLogger(__name__)

KEYED_TYPES = frozenset({"SINGLE_CHOICE", "CLUSTER_TRUE_FALSE", "SHORT_NUMERIC"})
DISPUTE_QUEUE = "DISPUTED_ANSWER"
BATCH_SIZE = 20
SOLVE_CONCURRENCY = 4
MAX_CHECK_TRIES = 3

_OCR_FIXES: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\$[0O]_\{max\}\$"), r"$\\omega_{max}$"),
    (re.compile(r"\$[0O]_\{min\}\$"), r"$\\omega_{min}$"),
    (re.compile(r"\$Im\^\{?2\}?\$"), r"$1\\text{ m}^2$"),
    (re.compile(r"\$Im\$"), r"$1\\text{ m}$"),
)


def heal_text(value: str) -> str:
    """Job 1 on one text: TCVN3 -> Unicode, known OCR formula breaks, LaTeX repair. Idempotent."""
    from app.modules.parsers.public import repair_tcvn3_text

    if not value:
        return value
    healed = repair_tcvn3_text(value)
    for pattern, replacement in _OCR_FIXES:
        healed = pattern.sub(replacement, healed)
    return repair_latex(healed) or healed


@dataclass
class AuditPassStats:
    healed: int = 0
    tagged: int = 0
    checked: int = 0
    auto_verified: int = 0
    disputed: int = 0
    unverified: int = 0


@dataclass
class AuditState:
    """What the worker keeps between passes: how many times a question's check could not run."""

    check_tries: dict[uuid.UUID, int] = field(default_factory=dict)

    def given_up(self) -> list[uuid.UUID]:
        return [q for q, n in self.check_tries.items() if n >= MAX_CHECK_TRIES]


async def run_job1_healer(tenant_id: uuid.UUID, *, batch_size: int = BATCH_SIZE) -> AuditPassStats:
    from app.modules.questions.public import (
        list_audit_candidates,
        load_taxonomy_hints,
        repair_draft_text,
        set_topic_if_missing,
    )

    stats = AuditPassStats()
    async with tenant_transaction(tenant_id, role=DbRole.APP_RW) as session:
        candidates = await list_audit_candidates(session, limit=batch_size)
        hints: Sequence[TaxonomyHint] = ()
        if any(c.taxonomy_node_id is None for c in candidates):
            hints = await load_taxonomy_hints(session)
        for c in candidates:
            stem = heal_text(c.stem_text)
            options = tuple((k, heal_text(t)) for k, t in c.options)
            if (stem != c.stem_text or options != c.options) and await repair_draft_text(
                session, version_id=c.version_id, stem_text=stem, options=options
            ):
                stats.healed += 1
            if c.taxonomy_node_id is None and (topic := keyword_topic(stem, hints)) is not None:
                stats.tagged += await set_topic_if_missing(
                    session, question_id=c.question_id, taxonomy_node_id=topic.id
                )
    return stats


async def run_job2_double_blind(
    tenant_id: uuid.UUID, solver: AiSolver, *, state: AuditState | None = None, batch_size: int = BATCH_SIZE
) -> AuditPassStats:
    from app.modules.generation.public import same_answer
    from app.modules.questions.public import list_audit_candidates, record_automatic_verification
    from app.modules.review.public import ReviewConflictError, create_review_task

    memory = state if state is not None else AuditState()
    stats = AuditPassStats()
    # phase 1: the candidates and their keys (short transaction)
    async with tenant_transaction(tenant_id, role=DbRole.APP_RW) as session:
        candidates = [
            c
            for c in await list_audit_candidates(session, limit=batch_size, exclude=memory.given_up())
            if c.item_type in KEYED_TYPES and c.answer_schema
        ]
    if not candidates:
        return stats

    # phase 2: an independent solve of every stem, its key never shown (no transaction)
    gate = asyncio.Semaphore(SOLVE_CONCURRENCY)

    async def solve(c: AuditCandidate) -> SolveResult:
        async with gate:
            return await solver.solve(SolveRequest(stem_text=c.stem_text, item_type=c.item_type, options=c.options))

    results = await asyncio.gather(*(solve(c) for c in candidates))

    # phase 3: record the outcome, queue the disputes (short transaction)
    async with tenant_transaction(tenant_id, role=DbRole.APP_RW) as session:
        for c, result in zip(candidates, results, strict=True):
            stats.checked += 1
            matches = same_answer(c.item_type, c.answer_schema, result.answer_schema)
            if matches is None:
                memory.check_tries[c.question_id] = memory.check_tries.get(c.question_id, 0) + 1
                stats.unverified += 1
                continue
            memory.check_tries.pop(c.question_id, None)
            status = await record_automatic_verification(session, c.version_id, matches)
            if status == "AUTO_VERIFIED":
                stats.auto_verified += 1
            elif status == "DISPUTED":
                stats.disputed += 1
                try:
                    await create_review_task(
                        session, tenant_id=tenant_id, entity_type="QUESTION_VERSION", entity_id=c.version_id,
                        queue_name=DISPUTE_QUEUE, severity="HIGH",
                    )  # fmt: skip
                except ReviewConflictError:
                    pass  # the version already waits for a reviewer
    return stats


async def run_audit_jobs_once(
    solver: AiSolver,
    *,
    state: AuditState | None = None,
    tenant_ids: Sequence[uuid.UUID] | None = None,
    batch_size: int = BATCH_SIZE,
) -> AuditPassStats:
    """Job 1 then Job 2 for every ACTIVE tenant. Job 2 is skipped when no AI provider is configured."""
    total = AuditPassStats()
    for tenant_id in tenant_ids if tenant_ids is not None else await active_tenant_ids():
        one = await run_job1_healer(tenant_id, batch_size=batch_size)
        total.healed += one.healed
        total.tagged += one.tagged
        if solver.has_provider:
            two = await run_job2_double_blind(tenant_id, solver, state=state, batch_size=batch_size)
            total.checked += two.checked
            total.auto_verified += two.auto_verified
            total.disputed += two.disputed
            total.unverified += two.unverified
    return total
