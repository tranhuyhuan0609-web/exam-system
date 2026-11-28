"""Database service layer for D03 Interactive Practice Engine."""

from __future__ import annotations

import json
import re
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.contracts.events import EventEnvelopeContract
from app.domain.latex import repair_latex
from app.modules.error_notebook.public import record_error_note_attempt
from app.modules.outbox.public import enqueue
from app.modules.practice.internal.engine import (
    MasterySignal,
    PracticeEngineError,
    PracticeItemSpec,
    PracticeMode,
    PracticeResponseRecord,
    PracticeSessionState,
    PracticeSessionStatus,
    aggregate_signal_summary,
    complete_practice_session,
    reveal_next_hint,
    submit_practice_response,
)
from app.modules.practice.internal.models import PracticeResponse, PracticeSession
from app.platform.tenancy import DbRole, tenant_transaction


class PracticeValidationError(ValueError):
    """Raised when practice session inputs are invalid."""


class PracticeNotFoundError(LookupError):
    """Raised when a practice session or question item cannot be found."""


class PracticeDomainError(RuntimeError):
    """Wraps D03 pure-core domain errors with explicit HTTP status codes."""

    def __init__(self, code: str, detail: str, *, status_code: int = 409) -> None:
        super().__init__(detail)
        self.code = code
        self.detail = detail
        self.status_code = status_code


@dataclass(frozen=True, slots=True)
class PracticeResponseView:
    id: uuid.UUID
    tenant_id: uuid.UUID
    practice_session_id: uuid.UUID
    question_version_id: uuid.UUID
    response_id: str
    submitted_answer: str
    is_correct: bool | None
    hints_used: int
    immediate_feedback: bool
    explanation_md: str | None
    answered_at: datetime
    expected_answer: str | None = None  # shown only after answering, and only with immediate feedback


@dataclass(frozen=True, slots=True)
class PracticeSessionView:
    id: uuid.UUID
    tenant_id: uuid.UUID
    membership_id: uuid.UUID
    mode: str
    status: str
    immediate_feedback: bool
    created_at: datetime
    completed_at: datetime | None
    responses: tuple[PracticeResponseView, ...]


@dataclass(frozen=True, slots=True)
class PracticeCompletionView:
    session: PracticeSessionView
    total_answered: int
    correct_count: int
    accuracy: float
    error_note_question_ids: tuple[str, ...]
    resolved_remediation_question_ids: tuple[str, ...]
    mastery_signals: tuple[MasterySignal, ...]
    mastery_summary: dict[str, dict[str, int]]


@dataclass(slots=True)
class _SessionRuntimeContext:
    immediate_feedback: bool
    items: tuple[PracticeItemSpec, ...]
    hints_revealed: dict[str, int]


_SESSION_RUNTIME_CACHE: dict[tuple[str, str], _SessionRuntimeContext] = {}


_CHOICE_LABELS = ("A", "B", "C", "D")


def canonical_true_false(statements: dict[str, Any]) -> str:
    """One text for a CLUSTER_TRUE_FALSE answer, whoever wrote it: `{"a":true,"b":false,...}`, keys sorted."""
    return json.dumps(
        {str(k).strip().lower(): bool(v) for k, v in statements.items()}, sort_keys=True, separators=(",", ":")
    )


def _extract_expected_answer(answer_schema: Any) -> str:
    if isinstance(answer_schema, dict):
        statements = answer_schema.get("statements")
        if isinstance(statements, dict) and statements:
            return canonical_true_false(statements)
        for key in ("expected_answer", "correct_key", "correct_option", "value"):
            val = answer_schema.get(key)
            if val is not None:
                return str(val)
        accepted = answer_schema.get("accepted_values")
        if isinstance(accepted, list) and accepted:
            return str(accepted[0])
        if "sub_items" in answer_schema and isinstance(answer_schema["sub_items"], dict):
            return json.dumps(answer_schema["sub_items"], sort_keys=True)
    if answer_schema is None:
        return ""
    return str(answer_schema)


async def _can_read_answers(session: AsyncSession) -> bool:
    """Role-privilege branch: only the API and grading roles may read `question_version_answers` (H-03)."""
    return bool(
        (
            await session.execute(
                text("SELECT has_table_privilege(current_user, 'public.question_version_answers', 'SELECT')")
            )
        ).scalar_one()
    )


MAX_EXPLANATION_CHARS = 8_000


def _explanation_of(rationale: dict[str, Any]) -> str:
    """The learner-facing explanation: `explanation_md` / `summary_md`, else the solution steps a Drive ingest or a
    solver wrote (`solution_steps`: a text or a list of texts / {text}). Never provenance, votes or solver details."""
    direct = rationale.get("explanation_md") or rationale.get("summary_md")
    if direct:
        return repair_latex(str(direct)) or ""
    steps = rationale.get("solution_steps")
    if isinstance(steps, str):
        lines = [steps]
    elif isinstance(steps, Sequence):
        lines = [s if isinstance(s, str) else str((s or {}).get("text") or "") for s in steps]
    else:
        return ""
    # older Drive ingests stored "\text" as TAB + "ext" (a JSON escape): repair it on the way out
    text_md = "\n".join(line.strip() for line in lines if line and line.strip())[:MAX_EXPLANATION_CHARS]
    return repair_latex(text_md) or ""


async def _system_answers(
    session: AsyncSession, question_version_ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, tuple[Any, Any]]:
    """The keys of SYSTEM_PUBLIC versions drawn into a learner's practice (tier 2 bank).

    `ulp_app_rw` sees only its own tenant's answers (strict RLS), so these are read in a short, separate transaction
    under `ulp_worker_grading`, bound to the caller's tenant: its policy `grading_read_question_answers` admits the
    own tenant or the system tenant, nothing else (H-03; the same role the grading routes use). Only the given ids,
    only system rows; the caller still decides what a learner may see (key and explanation after answering)."""
    if not question_version_ids:
        return {}
    tenant = (await session.execute(text("SELECT current_app_tenant_id()"))).scalar_one()
    async with tenant_transaction(uuid.UUID(str(tenant)), role=DbRole.WORKER_GRADING) as grading:
        rows = (
            await grading.execute(
                text(
                    "SELECT question_version_id, answer_schema, rationale_json FROM question_version_answers "
                    "WHERE question_version_id = ANY(:ids) AND tenant_id = system_public_tenant_id()"
                ),
                {"ids": list(question_version_ids)},
            )
        ).all()
    return {uuid.UUID(str(r.question_version_id)): (r.answer_schema, r.rationale_json) for r in rows}


async def _load_item_specs_from_db(
    session: AsyncSession,
    *,
    question_version_ids: Sequence[uuid.UUID],
) -> tuple[PracticeItemSpec, ...]:
    if not question_version_ids:
        raise PracticeValidationError("at least one question_version_id or item_spec is required")

    unique_ids = list(dict.fromkeys(question_version_ids))
    has_answers = await _can_read_answers(session)

    if has_answers:
        rows = (
            await session.execute(
                text(
                    """
                    SELECT qv.id AS qv_id,
                           q.primary_taxonomy_node_id,
                           q.tenant_id = system_public_tenant_id() AS is_system,
                           qva.answer_schema,
                           qva.rationale_json
                    FROM question_versions qv
                    JOIN questions q ON q.id = qv.question_id AND q.tenant_id = qv.tenant_id
                    LEFT JOIN question_version_answers qva ON qva.question_version_id = qv.id
                    WHERE qv.id = ANY(:qv_ids)
                    """
                ),
                {"qv_ids": unique_ids},
            )
        ).all()
    else:
        rows = (
            await session.execute(
                text(
                    """
                    SELECT qv.id AS qv_id,
                           q.primary_taxonomy_node_id,
                           NULL::jsonb AS answer_schema,
                           NULL::jsonb AS rationale_json
                    FROM question_versions qv
                    JOIN questions q ON q.id = qv.question_id AND q.tenant_id = qv.tenant_id
                    WHERE qv.id = ANY(:qv_ids)
                    """
                ),
                {"qv_ids": unique_ids},
            )
        ).all()

    by_id = {uuid.UUID(str(r.qv_id)): r for r in rows}
    missing = [str(qid) for qid in unique_ids if qid not in by_id]
    if missing:
        raise PracticeNotFoundError(f"question_version(s) not found: {', '.join(missing)}")
    system_ids = [
        qid for qid in unique_ids if has_answers and by_id[qid].is_system and by_id[qid].answer_schema is None
    ]
    system_keys = await _system_answers(session, system_ids)

    specs: list[PracticeItemSpec] = []
    for qid in unique_ids:
        row = by_id[qid]
        answer_schema, rationale_json = system_keys.get(qid, (row.answer_schema, row.rationale_json))
        rationale = rationale_json if isinstance(rationale_json, dict) else {}
        explanation = _explanation_of(rationale)
        raw_hints = rationale.get("hints") or ()
        hints = tuple(str(h) for h in raw_hints if str(h).strip())
        tax_id = str(row.primary_taxonomy_node_id) if row.primary_taxonomy_node_id is not None else "UNSPECIFIED"
        expected = _extract_expected_answer(answer_schema)
        if not expected:
            raise PracticeValidationError(f"no expected answer available in answer_schema for question_version {qid}")
        specs.append(
            PracticeItemSpec(
                question_version_id=str(qid),
                taxonomy_node_id=tax_id,
                expected_answer=expected,
                explanation_md=explanation,
                hints=hints,
            )
        )
    return tuple(specs)


def _response_view(
    row: PracticeResponse,
    *,
    immediate_feedback: bool,
) -> PracticeResponseView:
    payload = row.response_payload if isinstance(row.response_payload, dict) else {}
    return PracticeResponseView(
        id=row.id,
        tenant_id=row.tenant_id,
        practice_session_id=row.practice_session_id,
        question_version_id=row.question_version_id,
        response_id=str(payload.get("response_id") or row.id),
        submitted_answer=str(payload.get("display_answer") or payload.get("submitted_answer") or ""),
        is_correct=row.is_correct if immediate_feedback else None,
        hints_used=row.hints_used,
        immediate_feedback=immediate_feedback,
        explanation_md=payload.get("explanation_md") if immediate_feedback else None,
        answered_at=row.answered_at,
        expected_answer=payload.get("expected_answer") if immediate_feedback else None,
    )


def _plan_item(db_sess: PracticeSession, question_version_id: uuid.UUID) -> dict[str, Any] | None:
    plan = db_sess.item_plan_json if isinstance(db_sess.item_plan_json, dict) else {}
    for item in plan.get("items") or ():
        if isinstance(item, dict) and item.get("question_version_id") == str(question_version_id):
            return item
    return None


def _grading_form(plan_item: dict[str, Any] | None, submitted: str) -> str:
    """The learner's answer in the form the key is written in: a shuffled choice label back to its original key, a
    true/false sheet to its canonical text. Anything that does not parse is graded as typed."""
    if plan_item is None:
        return submitted
    item_type = plan_item.get("item_type")
    if item_type == "SINGLE_CHOICE":
        order = plan_item.get("option_order")
        label = submitted.strip().upper()
        if isinstance(order, list) and len(order) == len(_CHOICE_LABELS) and label in _CHOICE_LABELS:
            return str(order[_CHOICE_LABELS.index(label)])
        return submitted
    if item_type == "CLUSTER_TRUE_FALSE":
        try:
            parsed = json.loads(submitted)
        except ValueError:
            return submitted
        return canonical_true_false(parsed) if isinstance(parsed, dict) else submitted
    return submitted


_LETTER_REF = re.compile(
    r"(?P<lead>\b(?:[Cc]họn|CHỌN|[Đđ]áp án(?: đúng)?(?: là)?|ĐÁP ÁN(?: ĐÚNG)?(?: LÀ)?|[Pp]hương án|PHƯƠNG ÁN)"
    r"\s*[:：]?\s*\(?)(?P<letter>[A-D])(?=\)?(?:[\s.,;:!\]]|$))"
    r"|(?P<line>^[ \t]*)(?P<head>[A-D])(?=[.)][ \t])",
    re.MULTILINE,
)


def relabel_choice_letters(plan_item: dict[str, Any] | None, text_md: str | None) -> str | None:
    """A worked solution names options by their ORIGINAL letters ("Chọn A", "Đáp án: C", a line "B. sai vì ...");
    the practice paper shows the options shuffled. Rewrite those references to the labels the learner saw, all at
    once (A->C and C->A never chain). Only SINGLE_CHOICE with a stored `option_order`; anything else is untouched."""
    if not text_md or plan_item is None or plan_item.get("item_type") != "SINGLE_CHOICE":
        return text_md
    order = plan_item.get("option_order")
    if not isinstance(order, list) or sorted(str(k).upper() for k in order) != list(_CHOICE_LABELS[: len(order)]):
        return text_md
    shown = {str(orig).upper(): _CHOICE_LABELS[i] for i, orig in enumerate(order)}

    def swap(m: re.Match[str]) -> str:
        if m.group("letter") is not None:
            return m.group("lead") + shown.get(m.group("letter"), m.group("letter"))
        return m.group("line") + shown.get(m.group("head"), m.group("head"))

    return _LETTER_REF.sub(swap, text_md)


def _display_form(plan_item: dict[str, Any] | None, expected: str) -> str:
    """The key as the learner saw the question: an original choice key to the label it was shown under."""
    if plan_item is not None and plan_item.get("item_type") == "SINGLE_CHOICE":
        order = plan_item.get("option_order")
        if isinstance(order, list) and expected.strip().upper() in order:
            return _CHOICE_LABELS[order.index(expected.strip().upper())]
    return expected


def _session_view(
    db_session: PracticeSession,
    responses: Sequence[PracticeResponse],
    *,
    immediate_feedback: bool,
) -> PracticeSessionView:
    return PracticeSessionView(
        id=db_session.id,
        tenant_id=db_session.tenant_id,
        membership_id=db_session.membership_id,
        mode=db_session.mode,
        status=db_session.status,
        immediate_feedback=immediate_feedback,
        created_at=db_session.created_at,
        completed_at=db_session.completed_at,
        responses=tuple(_response_view(r, immediate_feedback=immediate_feedback) for r in responses),
    )


def _map_engine_error(exc: PracticeEngineError) -> PracticeDomainError:
    status_code = {
        "SESSION_ALREADY_COMPLETED": 409,
        "RESPONSE_ID_CONFLICT": 409,
        "ITEM_NOT_IN_SESSION": 404,
        "UNKNOWN_QUESTION": 404,
        "NO_MORE_HINTS": 409,
        "SESSION_EXPIRED": 409,
    }.get(exc.code, 422)
    return PracticeDomainError(exc.code, str(exc), status_code=status_code)


async def _load_session_and_context(
    session: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    session_id: uuid.UUID,
    membership_id: uuid.UUID | None = None,
    item_specs: Sequence[PracticeItemSpec] | None = None,
    immediate_feedback: bool | None = None,
) -> tuple[PracticeSession, list[PracticeResponse], _SessionRuntimeContext, PracticeSessionState]:
    db_sess = (
        await session.execute(
            select(PracticeSession).where(
                PracticeSession.tenant_id == tenant_id,
                PracticeSession.id == session_id,
            )
        )
    ).scalar_one_or_none()
    if db_sess is None:
        raise PracticeNotFoundError(f"practice session {session_id} not found")
    if membership_id is not None and db_sess.membership_id != membership_id:
        raise PracticeNotFoundError(f"practice session {session_id} not found for membership")

    db_resps = list(
        (
            await session.execute(
                select(PracticeResponse)
                .where(
                    PracticeResponse.tenant_id == tenant_id,
                    PracticeResponse.practice_session_id == session_id,
                )
                .order_by(PracticeResponse.answered_at.asc(), PracticeResponse.id.asc())
            )
        ).scalars().all()
    )

    cache_key = (str(tenant_id), str(session_id))
    cached = _SESSION_RUNTIME_CACHE.get(cache_key)

    resolved_immediate = (
        immediate_feedback
        if immediate_feedback is not None
        else (
            cached.immediate_feedback
            if cached is not None
            else bool(db_sess.immediate_feedback)
        )
    )

    if item_specs is not None:
        resolved_items = tuple(item_specs)
    elif cached is not None:
        resolved_items = cached.items
    else:
        plan = db_sess.item_plan_json if isinstance(db_sess.item_plan_json, dict) else {}
        planned = [uuid.UUID(i["question_version_id"]) for i in plan.get("items") or () if isinstance(i, dict)]
        qids = list(dict.fromkeys([*planned, *(r.question_version_id for r in db_resps)]))
        resolved_items = await _load_item_specs_from_db(session, question_version_ids=qids) if qids else ()

    hints_map = dict(cached.hints_revealed) if cached is not None else {}
    for resp in db_resps:
        qid_str = str(resp.question_version_id)
        hints_map[qid_str] = max(hints_map.get(qid_str, 0), resp.hints_used)

    ctx = _SessionRuntimeContext(
        immediate_feedback=resolved_immediate,
        items=resolved_items,
        hints_revealed=hints_map,
    )
    _SESSION_RUNTIME_CACHE[cache_key] = ctx

    records = tuple(
        PracticeResponseRecord(
            response_id=str(r.response_payload.get("response_id") or r.id),
            question_version_id=str(r.question_version_id),
            submitted_answer=str(r.response_payload.get("submitted_answer") or ""),
            is_correct=r.is_correct if resolved_immediate else None,
            hints_used=r.hints_used,
            explanation_md=r.response_payload.get("explanation_md") if resolved_immediate else None,
        )
        for r in db_resps
    )
    applied_ids = frozenset(rec.response_id for rec in records)
    graded_pairs = tuple(
        (str(r.response_payload.get("response_id") or r.id), bool(r.is_correct))
        for r in db_resps
    )

    state = PracticeSessionState(
        session_id=str(db_sess.id),
        tenant_id=str(db_sess.tenant_id),
        membership_id=str(db_sess.membership_id),
        mode=PracticeMode(db_sess.mode),
        immediate_feedback=resolved_immediate,
        items=resolved_items,
        status=PracticeSessionStatus(db_sess.status),
        hints_revealed=tuple(sorted(hints_map.items())),
        responses=records,
        applied_response_ids=applied_ids,
        graded=graded_pairs,
    )
    return db_sess, db_resps, ctx, state


async def start_practice_session(
    session: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    membership_id: uuid.UUID,
    mode: str | PracticeMode = PracticeMode.LESSON_EMBED,
    question_version_ids: Sequence[uuid.UUID] = (),
    item_specs: Sequence[PracticeItemSpec] | None = None,
    immediate_feedback: bool = True,
    item_plan: dict[str, Any] | None = None,
) -> PracticeSessionView:
    """Create a `practice_sessions` record (isolated from formal exam `attempts`).

    `item_plan` (a learner-built paper: ordered ids and structure, never an answer) is stored with the session so the
    paper survives a restart or another API worker; the feedback mode is stored either way."""
    try:
        parsed_mode = mode if isinstance(mode, PracticeMode) else PracticeMode(mode.strip().upper())
    except ValueError as exc:
        raise PracticeValidationError(f"unsupported practice mode: {mode}") from exc

    resolved_items = (
        tuple(item_specs)
        if item_specs is not None
        else await _load_item_specs_from_db(session, question_version_ids=question_version_ids)
    )
    if not resolved_items:
        raise PracticeValidationError("practice session requires at least one question item")

    db_sess = PracticeSession(
        tenant_id=tenant_id,
        membership_id=membership_id,
        mode=parsed_mode.value,
        status=PracticeSessionStatus.IN_PROGRESS.value,
        immediate_feedback=immediate_feedback,
        item_plan_json=item_plan,
    )
    session.add(db_sess)
    await session.flush()

    _SESSION_RUNTIME_CACHE[(str(tenant_id), str(db_sess.id))] = _SessionRuntimeContext(
        immediate_feedback=immediate_feedback,
        items=resolved_items,
        hints_revealed={},
    )
    return _session_view(db_sess, (), immediate_feedback=immediate_feedback)


async def get_practice_session(
    session: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    session_id: uuid.UUID,
    membership_id: uuid.UUID | None = None,
) -> PracticeSessionView:
    """Return a practice session and its responses."""
    db_sess, db_resps, ctx, _ = await _load_session_and_context(
        session,
        tenant_id=tenant_id,
        session_id=session_id,
        membership_id=membership_id,
    )
    return _session_view(db_sess, db_resps, immediate_feedback=ctx.immediate_feedback)


async def reveal_practice_hint(
    session: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    session_id: uuid.UUID,
    question_version_id: uuid.UUID,
    membership_id: uuid.UUID | None = None,
    item_specs: Sequence[PracticeItemSpec] | None = None,
) -> tuple[str | None, int]:
    """Reveal the next progressive hint for a question in an active practice session."""
    _, _, ctx, state = await _load_session_and_context(
        session,
        tenant_id=tenant_id,
        session_id=session_id,
        membership_id=membership_id,
        item_specs=item_specs,
    )
    if not any(i.question_version_id == str(question_version_id) for i in state.items):
        loaded = await _load_item_specs_from_db(session, question_version_ids=(question_version_id,))
        merged = tuple(list(state.items) + list(loaded))
        ctx.items = merged
        state = replace(state, items=merged)

    try:
        new_state, hint_text, count = reveal_next_hint(state, question_version_id=str(question_version_id))
    except PracticeEngineError as exc:
        raise _map_engine_error(exc) from exc

    ctx.hints_revealed = dict(new_state.hints_revealed)
    return hint_text, count


async def submit_practice_answer(
    session: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    session_id: uuid.UUID,
    question_version_id: uuid.UUID,
    response_id: str,
    submitted_answer: str,
    membership_id: uuid.UUID | None = None,
    hints_used: int | None = None,
    item_specs: Sequence[PracticeItemSpec] | None = None,
    immediate_feedback: bool | None = None,
) -> PracticeResponseView:
    """Grade and persist one practice response with idempotency via `response_id`."""
    db_sess, db_resps, ctx, state = await _load_session_and_context(
        session,
        tenant_id=tenant_id,
        session_id=session_id,
        membership_id=membership_id,
        item_specs=item_specs,
        immediate_feedback=immediate_feedback,
    )
    if not any(i.question_version_id == str(question_version_id) for i in state.items):
        loaded = await _load_item_specs_from_db(session, question_version_ids=(question_version_id,))
        merged = tuple(list(state.items) + list(loaded))
        ctx.items = merged
        state = replace(state, items=merged)

    if hints_used is not None:
        if isinstance(hints_used, bool) or hints_used < 0:
            raise PracticeValidationError("hints_used must be >= 0")
        updated_hints = dict(state.hints_revealed)
        updated_hints[str(question_version_id)] = max(
            updated_hints.get(str(question_version_id), 0),
            hints_used,
        )
        ctx.hints_revealed = updated_hints
        state = replace(state, hints_revealed=tuple(sorted(updated_hints.items())))

    plan_item = _plan_item(db_sess, question_version_id)
    display_answer = submitted_answer
    submitted_answer = _grading_form(plan_item, submitted_answer)
    try:
        new_state, record = submit_practice_response(
            state,
            response_id=response_id,
            question_version_id=str(question_version_id),
            submitted_answer=submitted_answer,
        )
    except PracticeEngineError as exc:
        raise _map_engine_error(exc) from exc

    # Idempotent replay matches an existing DB row
    if len(new_state.responses) == len(state.responses):
        for existing in db_resps:
            if str(existing.response_payload.get("response_id")) == record.response_id:
                return _response_view(existing, immediate_feedback=ctx.immediate_feedback)

    payload: dict[str, Any] = {
        "response_id": record.response_id,
        "submitted_answer": record.submitted_answer,
        "immediate_feedback": ctx.immediate_feedback,
    }
    if record.explanation_md is not None:
        payload["explanation_md"] = relabel_choice_letters(plan_item, record.explanation_md)
    if display_answer != submitted_answer:
        payload["display_answer"] = display_answer
    if ctx.immediate_feedback:
        spec = next((i for i in state.items if i.question_version_id == str(question_version_id)), None)
        if spec is not None:
            payload["expected_answer"] = _display_form(plan_item, spec.expected_answer)

    server_is_correct = record.is_correct
    if server_is_correct is None:
        eval_state = PracticeSessionState(
            session_id=state.session_id,
            tenant_id=state.tenant_id,
            membership_id=state.membership_id,
            mode=state.mode,
            immediate_feedback=True,
            items=state.items,
            status=PracticeSessionStatus.IN_PROGRESS,
            hints_revealed=state.hints_revealed,
            responses=(),
        )
        _, eval_record = submit_practice_response(
            eval_state,
            response_id=record.response_id,
            question_version_id=str(question_version_id),
            submitted_answer=submitted_answer,
        )
        server_is_correct = bool(eval_record.is_correct)

    db_row = PracticeResponse(
        tenant_id=tenant_id,
        practice_session_id=db_sess.id,
        question_version_id=question_version_id,
        response_payload=payload,
        is_correct=bool(server_is_correct),
        hints_used=record.hints_used,
    )
    session.add(db_row)
    await session.flush()
    return _response_view(db_row, immediate_feedback=ctx.immediate_feedback)


async def complete_session(
    session: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    session_id: uuid.UUID,
    membership_id: uuid.UUID | None = None,
    item_specs: Sequence[PracticeItemSpec] | None = None,
    capture_error_notes: bool = True,
    completed_at: datetime | None = None,
) -> PracticeCompletionView:
    """Finalize `practice_sessions`, emit mastery signals / outbox, and capture wrong items in error_notes."""
    db_sess, db_resps, ctx, state = await _load_session_and_context(
        session,
        tenant_id=tenant_id,
        session_id=session_id,
        membership_id=membership_id,
        item_specs=item_specs,
    )
    try:
        report = complete_practice_session(state)
    except PracticeEngineError as exc:
        raise _map_engine_error(exc) from exc

    now_ts = completed_at or datetime.now(UTC)
    db_sess.status = PracticeSessionStatus.COMPLETED.value
    db_sess.completed_at = now_ts
    await session.flush()

    item_by_qid = {item.question_version_id: item for item in state.items}
    if capture_error_notes:
        for qid_str in report.error_note_question_ids:
            item = item_by_qid.get(qid_str)
            node_uuid: uuid.UUID | None = None
            if item is not None:
                try:
                    node_uuid = uuid.UUID(item.taxonomy_node_id)
                except ValueError:
                    node_uuid = None
            await record_error_note_attempt(
                session,
                tenant_id=tenant_id,
                membership_id=db_sess.membership_id,
                question_version_id=uuid.UUID(qid_str),
                is_correct=False,
                primary_taxonomy_node_id=node_uuid,
                at=now_ts,
            )
        if report.resolved_remediation_question_ids:
            for qid_str in report.resolved_remediation_question_ids:
                item = item_by_qid.get(qid_str)
                node_uuid = None
                if item is not None:
                    try:
                        node_uuid = uuid.UUID(item.taxonomy_node_id)
                    except ValueError:
                        node_uuid = None
                await record_error_note_attempt(
                    session,
                    tenant_id=tenant_id,
                    membership_id=db_sess.membership_id,
                    question_version_id=uuid.UUID(qid_str),
                    is_correct=True,
                    primary_taxonomy_node_id=node_uuid,
                    at=now_ts,
                )

    accuracy_float = float(report.accuracy)
    envelope = EventEnvelopeContract(
        event_type="practice.session_completed",
        tenant_id=tenant_id,
        aggregate_type="practice_session",
        aggregate_id=db_sess.id,
        payload={
            "practice_session_id": str(db_sess.id),
            "membership_id": str(db_sess.membership_id),
            "mode": db_sess.mode,
            "correct_count": report.correct_count,
            "total_answered": report.total_answered,
            "accuracy": accuracy_float,
            "error_note_question_ids": list(report.error_note_question_ids),
            "resolved_remediation_question_ids": list(report.resolved_remediation_question_ids),
            "mastery_signals": [
                {
                    "taxonomy_node_id": sig.taxonomy_node_id,
                    "question_version_id": sig.question_version_id,
                    "is_correct": sig.is_correct,
                    "hints_used": sig.hints_used,
                    "source_kind": sig.source_kind,
                }
                for sig in report.mastery_signals
            ],
        },
    )
    await enqueue(session, envelope)

    mastery_summary = aggregate_signal_summary(report.mastery_signals)
    return PracticeCompletionView(
        session=_session_view(db_sess, db_resps, immediate_feedback=ctx.immediate_feedback),
        total_answered=report.total_answered,
        correct_count=report.correct_count,
        accuracy=accuracy_float,
        error_note_question_ids=report.error_note_question_ids,
        resolved_remediation_question_ids=report.resolved_remediation_question_ids,
        mastery_signals=report.mastery_signals,
        mastery_summary=mastery_summary,
    )
