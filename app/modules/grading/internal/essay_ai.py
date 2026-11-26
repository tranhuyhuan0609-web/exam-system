"""C07 essay grading by AI: the ESSAY items an INITIAL grade left at 0 (`REQUIRES_RUBRIC_GRADING`) are scored by the
model against their rubric, and the result is written as a new grade revision (`RUBRIC_AI`).

Ported from the V1 `app/application/essay_grading.py` + `AIProvider.grade_essays`, onto C07 revisions. Three phases
per grade, so no database connection is held while the AI works:

1. `load_essay_work` (a short `ulp_worker_grading` transaction of the grade's tenant): for each pending item its
   rubric (`answer_schema.rubric` of the paper's grading key), the learner's text (`response_payload.essay_text`, or
   `text_value`) and its points; then `attach_question_texts` (a short `ulp_app_rw` transaction, the bank's role):
   the question and its worked solution;
2. `score_essays` (no transaction): one AI call per attempt (`AiSolver.ask_json`), points rounded to 0.25 and kept
   within 0..max; a blank answer gets 0 with no AI call;
3. `apply_rubric_grades` (a short transaction): when the grade read in phase 1 is still the current one (a teacher's
   override in between wins), revision + 1 with reason RUBRIC_AI: the essay items get their points, feedback and the
   reference solution, the totals are recomputed, `attempt.graded` is announced. The teacher still corrects it with
   MANUAL_OVERRIDE.

An item the AI could not score after `MAX_AI_TRIES` runs of the worker becomes `REQUIRES_MANUAL_GRADING` (0 points,
left to the teacher) so it is not sent again and again.
"""

from __future__ import annotations

import json
import logging
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any

from sqlalchemy import insert, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.contracts.events import EventEnvelopeContract
from app.contracts.scoring import IELTS_BAND_MAX, round_ielts_band
from app.infrastructure.ai_solver import AiProviderError, AiSolver
from app.modules.grading.internal.models import Grade, GradingDetail
from app.modules.grading.internal.service import ATTEMPT_GRADED_EVENT
from app.modules.outbox.public import enqueue
from app.platform.tenancy import DbRole, active_tenant_ids, tenant_transaction

logger = logging.getLogger(__name__)

REQUIRES_RUBRIC = "REQUIRES_RUBRIC_GRADING"
RUBRIC_GRADED = "RUBRIC_AI"
MANUAL_GRADING = "REQUIRES_MANUAL_GRADING"
GRADE_REASON = "RUBRIC_AI"
QUARTER = Decimal("0.25")
_TWO = Decimal("0.01")
MAX_AI_TRIES = 3
MAX_ESSAY_CHARS = 12_000
BATCH_SIZE = 10

PROMPT = """Bạn là giáo viên chấm bài tự luận theo đáp án và thang điểm. Với MỖI bài dưới đây (JSON), chấm bài làm của
học sinh theo "rubric" (đáp án / thang điểm), điểm tối đa "max_points":
- Cho điểm từng ý đúng theo thang điểm; bài làm trống hoặc lạc đề: 0 điểm. Làm tròn tới 0,25.
- "feedback": nhận xét ngắn cho học sinh (đúng ở đâu, sai ở đâu, cần sửa gì), tiếng Việt.
- "reference_solution": lời giải mẫu ngắn gọn (dùng "solution" nếu đã có).
- Công thức viết LaTeX trong $...$.
Trả về DUY NHẤT JSON: {{"grades": [{{"item": <số thứ tự bài>, "points": <số>, "feedback": "...",
"reference_solution": "..."}}, ...]}}
Các bài: {items}"""


@dataclass(frozen=True, slots=True)
class PendingEssayGrade:
    tenant_id: uuid.UUID
    grade_id: uuid.UUID
    attempt_id: uuid.UUID


@dataclass(frozen=True, slots=True)
class EssayItem:
    question_version_id: str
    stem_text: str
    rubric: str
    solution: str | None
    student_answer: str
    max_points: Decimal
    # IELTS Writing (GĐ 2A): {"scale": "IELTS_BAND", "task": "TASK_1" | "TASK_2", "traits": ["TA", ...]}
    rubric_traits: Mapping[str, Any] | None = None


@dataclass(frozen=True, slots=True)
class EssayWork:
    grade_id: uuid.UUID
    attempt_id: uuid.UUID
    items: tuple[EssayItem, ...]


@dataclass(frozen=True, slots=True)
class EssayScore:
    question_version_id: str
    points: Decimal
    feedback: str
    reference_solution: str | None
    status: str = RUBRIC_GRADED  # or REQUIRES_MANUAL_GRADING
    # extra fields of the grading detail: band, trait_bands, corrections, band_tips, word_count (IELTS Writing)
    extra: Mapping[str, Any] = field(default_factory=dict)


def round_points(value: Any, maximum: Decimal) -> Decimal:
    """To the nearest 0.25 (half up), within 0..maximum."""
    try:
        raw = Decimal(str(value).replace(",", "."))
    except (InvalidOperation, ValueError):
        raw = Decimal("0")
    points = (raw / QUARTER).quantize(Decimal(1), ROUND_HALF_UP) * QUARTER
    return min(maximum, max(Decimal("0"), points)).quantize(_TWO)


async def find_pending_rubric_grades(session: AsyncSession, *, limit: int = BATCH_SIZE) -> list[PendingEssayGrade]:
    """Current grades of the transaction's tenant with an ESSAY item still waiting for its rubric grading."""
    rows = (
        await session.execute(
            text(
                "SELECT tenant_id, id, attempt_id FROM grades "
                "WHERE is_current AND item_details_json @> CAST(:probe AS jsonb) "
                "ORDER BY graded_at LIMIT :n"
            ),
            {"probe": json.dumps([{"status": REQUIRES_RUBRIC}]), "n": limit},
        )
    ).all()
    return [PendingEssayGrade(r.tenant_id, r.id, r.attempt_id) for r in rows]


def _essay_text(payload: Mapping[str, Any] | None) -> str:
    payload = payload or {}
    for key in ("essay_text", "text_value", "text"):
        value = payload.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()[:MAX_ESSAY_CHARS]
    return ""


async def load_essay_work(session: AsyncSession, grade_id: uuid.UUID) -> EssayWork | None:
    """Phase 1 (see the module docstring); None when the grade is no longer current or has nothing pending."""
    grade = await session.scalar(select(Grade).where(Grade.id == grade_id))
    if grade is None or not grade.is_current:
        return None
    pending = [d for d in grade.item_details_json if d.get("status") == REQUIRES_RUBRIC]
    if not pending:
        return None
    ids = [uuid.UUID(d["question_version_id"]) for d in pending]
    version_id = await session.scalar(
        text("SELECT assessment_version_id FROM attempts WHERE id = :a"), {"a": grade.attempt_id}
    )
    key = await session.scalar(
        text(
            "SELECT answer_key_payload_json FROM assessment_answer_keys WHERE assessment_version_id = :v AND is_current"
        ),
        {"v": version_id},
    )
    key_items = dict((key or {}).get("items") or {})
    responses = {
        str(r.question_version_id): r.response_payload
        for r in (
            await session.execute(
                text(
                    "SELECT question_version_id, response_payload FROM responses "
                    "WHERE attempt_id = :a AND question_version_id = ANY(:ids)"
                ),
                {"a": grade.attempt_id, "ids": ids},
            )
        ).all()
    }
    items: list[EssayItem] = []
    for detail, qv in zip(pending, ids, strict=True):
        schema = (key_items.get(str(qv)) or {}).get("answer_schema") or {}
        items.append(
            EssayItem(
                question_version_id=str(qv),
                stem_text="",  # filled by `attach_question_texts` (the bank is read by the API role, not the grader)
                rubric=str(schema.get("rubric") or ""),
                solution=None,
                rubric_traits=_traits_of(schema),
                student_answer=_essay_text(responses.get(str(qv))),
                max_points=Decimal(str(detail["max_points"])),
            )
        )
    return EssayWork(grade_id=grade.id, attempt_id=grade.attempt_id, items=tuple(items))


async def attach_question_texts(session: AsyncSession, work: EssayWork) -> EssayWork:
    """Phase 1b, in a short `ulp_app_rw` transaction: the stems, the worked solutions and (for a question whose answer
    is not in the paper's key) the rubric. `ulp_worker_grading` may not read `questions`, which the version policy
    looks at, so these come from the bank's own role."""
    ids = [uuid.UUID(i.question_version_id) for i in work.items]
    stems = {
        str(r.id): str((r.stem_json or {}).get("text", ""))
        for r in (
            await session.execute(
                text("SELECT id, stem_json FROM question_versions WHERE id = ANY(:ids)"), {"ids": ids}
            )
        ).all()
    }
    answers = {
        str(r.question_version_id): (r.answer_schema or {}, r.rationale_json or {})
        for r in (
            await session.execute(
                text(
                    "SELECT question_version_id, answer_schema, rationale_json FROM question_version_answers "
                    "WHERE question_version_id = ANY(:ids)"
                ),
                {"ids": ids},
            )
        ).all()
    }
    items = []
    for item in work.items:
        schema, rationale = answers.get(item.question_version_id, ({}, {}))
        steps = rationale.get("solution_steps")
        items.append(
            replace(
                item,
                stem_text=stems.get(item.question_version_id, ""),
                rubric=item.rubric or str(schema.get("rubric") or ""),
                rubric_traits=item.rubric_traits or _traits_of(schema),
                solution=str(steps) if isinstance(steps, str) and steps.strip() else None,
            )
        )
    return replace(work, items=tuple(items))


async def score_essays(solver: AiSolver, work: EssayWork) -> list[EssayScore]:
    """Phase 2 (no transaction): blank answers get 0 at once, the others are scored in one AI call.
    Raises `AiProviderError` when the model gave no usable grade, so the caller retries later."""
    scores: dict[str, EssayScore] = {}
    to_ask: list[EssayItem] = []
    by_traits: list[EssayItem] = []
    for item in work.items:
        if item.student_answer and item.rubric_traits:
            by_traits.append(item)
            continue
        if not item.student_answer:
            scores[item.question_version_id] = EssayScore(
                item.question_version_id, Decimal("0.00"), "Học sinh không làm bài.", item.solution
            )
        else:
            to_ask.append(item)
    if to_ask:
        payload = [
            {
                "item": n,
                "de_bai": item.stem_text,
                "rubric": item.rubric,
                "solution": item.solution,
                "bai_lam_cua_hoc_sinh": item.student_answer,
                "max_points": float(item.max_points),
            }
            for n, item in enumerate(to_ask, start=1)
        ]
        parsed, _provider = await solver.ask_json(PROMPT.format(items=json.dumps(payload, ensure_ascii=False)))
        by_number: dict[int, Mapping[str, Any]] = {}
        for g in parsed.get("grades") or []:
            try:
                by_number[int(g["item"])] = g
            except (KeyError, TypeError, ValueError):
                continue
        for n, item in enumerate(to_ask, start=1):
            g = by_number.get(n)
            if g is None or g.get("points") is None:
                raise AiProviderError(f"the model did not grade essay {n} of attempt {work.attempt_id}")
            reference = g.get("reference_solution")
            scores[item.question_version_id] = EssayScore(
                item.question_version_id,
                round_points(g["points"], item.max_points),
                str(g.get("feedback") or "").strip(),
                str(reference).strip() if isinstance(reference, str) and reference.strip() else item.solution,
            )
    if by_traits:
        scores.update(await score_by_traits(solver, by_traits, attempt_id=work.attempt_id))
    return [scores[i.question_version_id] for i in work.items]


def manual_scores(work: EssayWork, reason: str) -> list[EssayScore]:
    """What is written when the AI gave up: 0, left to the teacher (`REQUIRES_MANUAL_GRADING`)."""
    return [
        EssayScore(i.question_version_id, Decimal("0.00"), reason, i.solution, status=MANUAL_GRADING)
        for i in work.items
    ]


async def apply_rubric_grades(
    session: AsyncSession, *, grade_id: uuid.UUID, scores: Sequence[EssayScore], correlation_id: str | None = None
) -> uuid.UUID | None:
    """Phase 3 (see the module docstring): the id of the new revision, or None when the grade moved on meanwhile."""
    current = await session.scalar(
        select(Grade).where(Grade.id == grade_id).with_for_update().execution_options(populate_existing=True)
    )
    if current is None or not current.is_current:
        return None
    by_id = {s.question_version_id: s for s in scores}
    details: list[dict[str, Any]] = []
    changed = False
    for d in current.item_details_json:
        score = by_id.get(d.get("question_version_id")) if d.get("status") == REQUIRES_RUBRIC else None
        if score is None:
            details.append(dict(d))
            continue
        changed = True
        maximum = Decimal(str(d["max_points"]))
        details.append(
            {
                **d,
                "earned_points": str(score.points),
                "is_correct": score.status == RUBRIC_GRADED and score.points >= maximum,
                "status": score.status,
                "rubric_feedback": score.feedback,
                **({"reference_solution": score.reference_solution} if score.reference_solution else {}),
                **dict(score.extra),
                "graded_by_ai": score.status == RUBRIC_GRADED,
            }
        )
    if not changed:
        return None
    breakdown: dict[str, dict[str, str]] = {}
    for d in details:
        cell = breakdown.setdefault(d["section_code"], {"earned": "0.00", "max": "0.00", "items": "0"})
        cell["earned"] = str((Decimal(cell["earned"]) + Decimal(str(d["earned_points"]))).quantize(_TWO))
        cell["max"] = str((Decimal(cell["max"]) + Decimal(str(d["max_points"]))).quantize(_TWO))
        cell["items"] = str(int(cell["items"]) + 1)
    total = sum((Decimal(str(d["earned_points"])) for d in details), Decimal("0")).quantize(_TWO)
    revision = (
        await session.scalar(
            text("SELECT max(revision_no) FROM grades WHERE attempt_id = :a"), {"a": current.attempt_id}
        )
    ) + 1
    await session.execute(update(Grade).where(Grade.id == current.id).values(is_current=False))
    grade = (
        await session.execute(
            insert(Grade)
            .values(
                tenant_id=current.tenant_id,
                attempt_id=current.attempt_id,
                revision_no=revision,
                is_current=True,
                grade_reason=GRADE_REASON,
                scoring_scheme_id=current.scoring_scheme_id,
                total_score=total,
                section_breakdown_json=breakdown,
                item_details_json=details,
                graded_by=None,
                graded_at=datetime.now(UTC),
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
    await enqueue(
        session,
        EventEnvelopeContract(
            event_type=ATTEMPT_GRADED_EVENT,
            tenant_id=current.tenant_id,
            aggregate_type="attempt",
            aggregate_id=current.attempt_id,
            correlation_id=correlation_id,
            payload={
                "tenant_id": str(current.tenant_id),
                "attempt_id": str(current.attempt_id),
                "grade_id": str(grade.id),
                "revision_no": revision,
                "total_score": str(total),
                "wrong_question_version_ids": [d["question_version_id"] for d in details if not d["is_correct"]],
            },
        ),
    )
    return grade.id


async def grade_pending_essays_once(
    solver: AiSolver,
    *,
    batch_size: int = BATCH_SIZE,
    failures: dict[uuid.UUID, int] | None = None,
    tenant_ids: Sequence[uuid.UUID] | None = None,
) -> int:
    """One pass over every tenant: score the pending essays of up to `batch_size` grades each (see the module
    docstring). `failures` counts AI failures per grade across passes (the worker keeps it). Returns how many new
    revisions were written. Without an AI provider nothing is done: the essays wait for one (or for the teacher)."""
    if not solver.has_provider:
        return 0
    tries = failures if failures is not None else {}
    written = 0
    for tenant_id in tenant_ids if tenant_ids is not None else await active_tenant_ids(DbRole.WORKER_GRADING):
        async with tenant_transaction(tenant_id, role=DbRole.WORKER_GRADING) as session:
            pending = await find_pending_rubric_grades(session, limit=batch_size)
        for item in pending:
            async with tenant_transaction(tenant_id, role=DbRole.WORKER_GRADING) as session:
                work = await load_essay_work(session, item.grade_id)
            if work is None:
                continue
            async with tenant_transaction(tenant_id, role=DbRole.APP_RW) as session:
                work = await attach_question_texts(session, work)
            try:
                scores = await score_essays(solver, work)  # no transaction open
            except AiProviderError as exc:
                tries[item.grade_id] = tries.get(item.grade_id, 0) + 1
                logger.warning("essay grading of %s failed (%s), try %s", item.grade_id, exc, tries[item.grade_id])
                if tries[item.grade_id] < MAX_AI_TRIES:
                    continue
                scores = manual_scores(work, "AI chưa chấm được bài này: giáo viên chấm tay.")
            async with tenant_transaction(tenant_id, role=DbRole.WORKER_GRADING) as session:
                new_id = await apply_rubric_grades(session, grade_id=item.grade_id, scores=scores)
            tries.pop(item.grade_id, None)
            written += new_id is not None
    return written


# --- IELTS Writing by rubric traits (GĐ 2A) --------------------------------------------------------------------------

IELTS_TRAITS = {
    "TA": "Task Achievement (Task 1) / Task Response (Task 2)",
    "CC": "Coherence and Cohesion",
    "LR": "Lexical Resource",
    "GRA": "Grammatical Range and Accuracy",
}
IELTS_MIN_WORDS = {"TASK_1": 150, "TASK_2": 250}
MAX_CORRECTIONS = 30
MAX_TIPS = 8
_HALF = Decimal("0.5")

TRAITS_PROMPT = """You are a certified IELTS Writing examiner. Grade EACH essay below (JSON) with the public IELTS
Writing band descriptors, one band per criterion in "traits" (0.0-9.0, step 0.5): {trait_names}.
- "task": TASK_1 (report on a chart/process, at least 150 words) or TASK_2 (argument essay, at least 250 words);
  "word_count" is given: an essay under the minimum is penalised in TA as the descriptors say.
- "corrections": the most important sentence-level errors, at most {max_corrections}: {{"original": "...",
  "corrected": "...", "error_type": "GRAMMAR|VOCABULARY|SPELLING|PUNCTUATION|COHESION|TASK", "explanation": "..."}}.
  "explanation" in Vietnamese, the sentences in English.
- "band_tips": up to {max_tips} concrete ways to reach the next band, in Vietnamese.
- "feedback": a short overall comment in Vietnamese.
Return ONLY JSON: {{"essays": [{{"item": <number>, "traits": {{"TA": 6.5, ...}}, "feedback": "...",
"corrections": [...], "band_tips": ["..."]}}, ...]}}
Essays: {items}"""


def _traits_of(schema: Mapping[str, Any]) -> Mapping[str, Any] | None:
    raw = schema.get("rubric_traits")
    return dict(raw) if isinstance(raw, Mapping) and raw.get("scale") == "IELTS_BAND" else None


def trait_names(rubric_traits: Mapping[str, Any]) -> list[str]:
    names = rubric_traits.get("traits") or list(IELTS_TRAITS)
    return [str(n).upper() for n in names if str(n).upper() in IELTS_TRAITS] or list(IELTS_TRAITS)


def half_band(value: Any) -> Decimal | None:
    """A criterion band on the 0.5 grid within 0.0..9.0, or None when the model gave no number."""
    try:
        raw = Decimal(str(value).replace(",", "."))
    except (InvalidOperation, ValueError):
        return None
    if not raw.is_finite():
        return None
    band = (raw / _HALF).quantize(Decimal(1), ROUND_HALF_UP) * _HALF
    return min(IELTS_BAND_MAX, max(Decimal("0"), band)).quantize(Decimal("0.0"))


def band_to_points(band: Decimal, maximum: Decimal) -> Decimal:
    """The item's points for a band: maximum x band / 9, to 0.01 (a Task 2 worth 2.00 at band 6.5 earns 1.44)."""
    return min(maximum, (maximum * band / IELTS_BAND_MAX).quantize(_TWO, ROUND_HALF_UP))


def _short(value: Any, limit: int = 500) -> str:
    return str(value or "").strip()[:limit]


def _corrections(raw: Any) -> list[dict[str, str]]:
    found: list[dict[str, str]] = []
    for c in raw if isinstance(raw, list) else []:
        if isinstance(c, Mapping) and _short(c.get("original")) and _short(c.get("corrected")):
            found.append({k: _short(c.get(k)) for k in ("original", "corrected", "error_type", "explanation")})
        if len(found) >= MAX_CORRECTIONS:
            break
    return found


async def score_by_traits(
    solver: AiSolver, items: Sequence[EssayItem], *, attempt_id: uuid.UUID
) -> dict[str, EssayScore]:
    """One AI call for the IELTS essays of an attempt: a band per criterion, the overall band (their mean rounded the
    IELTS way), the item's points (band / 9 of its maximum), sentence corrections and tips to reach the next band.
    Raises `AiProviderError` when a criterion is missing, so the worker retries (then hands it to the teacher)."""
    payload = []
    for n, item in enumerate(items, start=1):
        traits = item.rubric_traits or {}
        payload.append(
            {
                "item": n,
                "task": str(traits.get("task") or "TASK_2").upper(),
                "question": item.stem_text,
                "rubric": item.rubric,
                "word_count": len(item.student_answer.split()),
                "essay": item.student_answer,
            }
        )
    names = sorted({name for item in items for name in trait_names(item.rubric_traits or {})})
    prompt = TRAITS_PROMPT.format(
        trait_names=", ".join(f"{k} = {IELTS_TRAITS[k]}" for k in names),
        max_corrections=MAX_CORRECTIONS,
        max_tips=MAX_TIPS,
        items=json.dumps(payload, ensure_ascii=False),
    )
    parsed, _provider = await solver.ask_json(prompt)
    by_number: dict[int, Mapping[str, Any]] = {}
    for g in parsed.get("essays") or []:
        try:
            by_number[int(g["item"])] = g
        except (KeyError, TypeError, ValueError):
            continue
    scores: dict[str, EssayScore] = {}
    for n, item in enumerate(items, start=1):
        g = by_number.get(n)
        raw_traits = g.get("traits") if g is not None else None
        if not isinstance(raw_traits, Mapping):
            raise AiProviderError(f"the model did not grade IELTS essay {n} of attempt {attempt_id}")
        bands: dict[str, str] = {}
        for name in trait_names(item.rubric_traits or {}):
            band = half_band(raw_traits.get(name))
            if band is None:
                raise AiProviderError(f"the model gave no {name} band for IELTS essay {n} of attempt {attempt_id}")
            bands[name] = str(band)
        overall = round_ielts_band(sum(Decimal(b) for b in bands.values()) / len(bands))
        task = str((item.rubric_traits or {}).get("task") or "TASK_2").upper()
        tips = [_short(t, 300) for t in (g.get("band_tips") or []) if _short(t)][:MAX_TIPS]
        scores[item.question_version_id] = EssayScore(
            item.question_version_id,
            band_to_points(overall, item.max_points),
            _short(g.get("feedback"), 2000),
            item.solution,
            extra={
                "band": str(overall),
                "trait_bands": bands,
                "corrections": _corrections(g.get("corrections")),
                "band_tips": tips,
                "word_count": len(item.student_answer.split()),
                "min_words": IELTS_MIN_WORDS.get(task),
            },
        )
    return scores
