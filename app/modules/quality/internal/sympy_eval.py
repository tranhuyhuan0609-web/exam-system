"""GATE-08 evidence: replay the stored solver expressions through the isolated SymPy sandbox (H-02).

The ingest keeps the expression of a solve in `question_version_answers.rationale_json`: `numeric_expression` when the
sandbox reproduced the number at ingest (origin MATCHED_AT_INGEST), `numeric_expression_attempted` when it did not
(origin ATTEMPTED: MISMATCH or UNVERIFIED). Counting only the first would measure the rate on the solves that already
passed; the report gives the rate over both and per origin. This module reads them back (read-only, inside the
caller's tenant transaction and its RLS) and re-runs each one through `verify_numeric_answer` against the stored key:
the short-answer value, or the number printed on the correct option.

The rate reported is `matched / checked` where `checked` counts the rows that have a numeric target. A sandbox that
cannot answer (`SANDBOX_*`) counts as checked and not matched: unavailability never raises the rate (fail-closed).
"""

from __future__ import annotations

import asyncio
import sys
import uuid
from collections import Counter
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.quality.internal.answers import canonicalize_numeric_answer
from app.modules.quality.internal.sympy_runner import AnswerCheck, verify_numeric_answer

GATE_08_MIN_RATE = Decimal("0.95")
MATCHED_AT_INGEST = "MATCHED_AT_INGEST"
ATTEMPTED = "ATTEMPTED"

_LOAD_SQL = """
SELECT qv.tenant_id, qv.id AS version_id, q.item_type, qv.options_json,
       qva.answer_schema,
       CASE WHEN jsonb_typeof(qva.rationale_json -> 'numeric_expression') = 'string'
            THEN qva.rationale_json ->> 'numeric_expression'
            ELSE qva.rationale_json ->> 'numeric_expression_attempted' END AS expression,
       CASE WHEN jsonb_typeof(qva.rationale_json -> 'numeric_expression') = 'string'
            THEN 'MATCHED_AT_INGEST' ELSE 'ATTEMPTED' END AS origin
FROM question_version_answers qva
JOIN question_versions qv ON qv.id = qva.question_version_id AND qv.tenant_id = qva.tenant_id
JOIN questions q ON q.id = qv.question_id AND q.tenant_id = qv.tenant_id
WHERE qva.tenant_id = (SELECT current_app_tenant_id())
  AND (jsonb_typeof(qva.rationale_json -> 'numeric_expression') = 'string'
       OR jsonb_typeof(qva.rationale_json -> 'numeric_expression_attempted') = 'string')
ORDER BY qv.created_at, qv.id
LIMIT :lim
"""


@dataclass(frozen=True, slots=True)
class StoredExpression:
    tenant_id: uuid.UUID
    version_id: uuid.UUID
    item_type: str
    expression: str
    target: str | None
    origin: str = MATCHED_AT_INGEST


@dataclass(frozen=True, slots=True)
class ExpressionOutcome:
    version_id: uuid.UUID
    status: str  # MATCH | MISMATCH | ERROR | NO_TARGET
    origin: str = MATCHED_AT_INGEST
    error: str | None = None
    computed: str | None = None
    target: str | None = None


@dataclass(slots=True)
class SympyEvalReport:
    platform: str
    total: int = 0
    checked: int = 0
    matched: int = 0
    mismatched: int = 0
    errors: Counter[str] = field(default_factory=Counter)
    no_target: int = 0
    by_tenant: dict[str, dict[str, int]] = field(default_factory=dict)
    by_origin: dict[str, dict[str, int]] = field(default_factory=dict)
    outcomes: list[ExpressionOutcome] = field(default_factory=list)

    @property
    def rate(self) -> Decimal | None:
        return (Decimal(self.matched) / Decimal(self.checked)).quantize(Decimal("0.0001")) if self.checked else None

    @property
    def sandbox_unavailable(self) -> bool:
        return self.checked > 0 and self.errors.get("SANDBOX_WORKER_UNAVAILABLE", 0) == self.checked

    @property
    def only_matched_at_ingest(self) -> bool:
        """Every checked row was already a match at ingest: the rate cannot show how often a solve fails."""
        return self.checked > 0 and self.by_origin.get(ATTEMPTED, {}).get("checked", 0) == 0

    def meets(self, min_rate: Decimal = GATE_08_MIN_RATE) -> bool:
        return self.rate is not None and self.rate >= min_rate

    def as_dict(self, min_rate: Decimal = GATE_08_MIN_RATE, *, with_outcomes: bool = False) -> dict[str, Any]:
        out: dict[str, Any] = {
            "platform": self.platform,
            "total_stored_expressions": self.total,
            "checked": self.checked,
            "matched": self.matched,
            "mismatched": self.mismatched,
            "errors": dict(sorted(self.errors.items())),
            "no_numeric_target": self.no_target,
            "rate": None if self.rate is None else str(self.rate),
            "min_rate": str(min_rate),
            "meets_gate_08": self.meets(min_rate),
            "sandbox_unavailable": self.sandbox_unavailable,
            "by_origin": {
                origin: {
                    **counts,
                    "rate": str((Decimal(counts["matched"]) / Decimal(counts["checked"])).quantize(Decimal("0.0001")))
                    if counts["checked"]
                    else None,
                }
                for origin, counts in sorted(self.by_origin.items())
            },
            "only_matched_at_ingest": self.only_matched_at_ingest,
            "by_tenant": self.by_tenant,
        }
        if self.only_matched_at_ingest:
            out["warning"] = (
                "every expression checked was already a sandbox match at ingest (no numeric_expression_attempted "
                "rows): the rate shows reproducibility, not the GATE-08 verification rate"
            )
        if with_outcomes:
            out["outcomes"] = [
                {
                    "question_version_id": str(o.version_id),
                    "status": o.status,
                    "origin": o.origin,
                    "error": o.error,
                    "computed": o.computed,
                    "target": o.target,
                }
                for o in self.outcomes
            ]
        return out


def numeric_target(item_type: str, answer_schema: Any, options: Any) -> str | None:
    """The number the stored expression must reproduce (same rule as the publish gate's independent check)."""
    schema = answer_schema if isinstance(answer_schema, dict) else {}
    if item_type == "SHORT_NUMERIC":
        value = schema.get("value")
        return str(value) if value is not None and str(value).strip() else None
    if item_type == "SINGLE_CHOICE":
        correct = schema.get("correct_option")
        for option in options if isinstance(options, list) else ():
            if not isinstance(option, dict) or option.get("key") != correct:
                continue
            option_text = str(option.get("text", ""))
            if canonicalize_numeric_answer(option_text) is not None:
                return option_text
    return None


async def load_stored_expressions(session: AsyncSession, *, limit: int) -> list[StoredExpression]:
    """The current tenant's stored expressions (RLS-bound: the caller's role must be allowed to read answers)."""
    rows = await session.execute(text(_LOAD_SQL), {"lim": limit})
    return [
        StoredExpression(
            tenant_id=row.tenant_id,
            version_id=row.version_id,
            item_type=row.item_type,
            expression=row.expression.strip(),
            target=numeric_target(row.item_type, row.answer_schema, row.options_json),
            origin=row.origin,
        )
        for row in rows
        if row.expression and row.expression.strip()
    ]


Verifier = Callable[[str, str], AnswerCheck]


async def evaluate_stored_expressions(
    items: Iterable[StoredExpression],
    *,
    verifier: Verifier = verify_numeric_answer,
    concurrency: int = 4,
    report: SympyEvalReport | None = None,
) -> SympyEvalReport:
    """Run every item through the sandbox (in worker threads: each call spawns its own isolated process)."""
    report = report or SympyEvalReport(platform=sys.platform)
    gate = asyncio.Semaphore(max(1, concurrency))

    async def one(item: StoredExpression) -> tuple[StoredExpression, ExpressionOutcome]:
        if item.target is None:
            return item, ExpressionOutcome(item.version_id, "NO_TARGET", origin=item.origin)
        async with gate:
            check = await asyncio.to_thread(verifier, item.expression, item.target)
        status = "MATCH" if check.matches else "ERROR" if check.error else "MISMATCH"
        return item, ExpressionOutcome(
            item.version_id,
            status,
            origin=item.origin,
            error=None if check.matches else check.error,
            computed=check.computed,
            target=item.target,
        )

    results: Sequence[tuple[StoredExpression, ExpressionOutcome]] = await asyncio.gather(*(one(i) for i in items))
    for item, outcome in results:
        tenant = report.by_tenant.setdefault(str(item.tenant_id), {"total": 0, "checked": 0, "matched": 0})
        origin = report.by_origin.setdefault(item.origin, {"total": 0, "checked": 0, "matched": 0})
        report.total += 1
        tenant["total"] += 1
        origin["total"] += 1
        report.outcomes.append(outcome)
        if outcome.status == "NO_TARGET":
            report.no_target += 1
            continue
        report.checked += 1
        tenant["checked"] += 1
        origin["checked"] += 1
        if outcome.status == "MATCH":
            report.matched += 1
            tenant["matched"] += 1
            origin["matched"] += 1
        elif outcome.status == "MISMATCH":
            report.mismatched += 1
        else:
            report.errors[outcome.error or "UNKNOWN"] += 1
    return report
