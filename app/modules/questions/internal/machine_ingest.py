"""C01 intake of questions found by a machine (A02 crawler, A03 Drive sync, a teacher's PDF in C04).

One path for all of them: the raw question (type, stem, option texts, the key the source printed, if any) is solved
by `app.infrastructure.ai_solver` (answer, worked solution, difficulty, topic), and stored through `ingest_question`
(a DRAFT, deduplicated on the content hash). A question the solver could not give an answer to is not stored: the
reason is returned, so the caller reports it instead of storing a question without a key.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.infrastructure.ai_solver import (
    AiSolver,
    SolveRequest,
    SolveResult,
    TaxonomyHint,
    answer_schema_for,
    clean_transcription,
    digits_agree,
    looks_mathematical,
    text_layer_artefacts,
)
from app.modules.questions.internal.figures import media_for, store_figure_assets
from app.modules.questions.internal.service import (
    IngestedQuestion,
    OptionInput,
    QuestionConflictError,
    QuestionRecord,
    QuestionValidationFailedError,
    QuestionVersionRecord,
    _answer,
    create_next_version,
    ingest_question,
)
from app.modules.taxonomy.public import list_taxonomy_hints

MACHINE_ITEM_TYPES = frozenset({"SINGLE_CHOICE", "CLUSTER_TRUE_FALSE", "SHORT_NUMERIC", "ESSAY"})
_CHOICE_KEYS = "ABCDEFGH"


@dataclass(frozen=True, slots=True)
class RawQuestion:
    item_type: str
    stem_text: str
    options: Sequence[str] = ()
    source_answer: Any = None
    points: float = 1.0
    source_label: str | None = None  # "Câu 3", a URL fragment: only for reports
    image_png: bytes | None = None  # the question as printed (page region): the solver reads it as well as the text
    figure_pngs: tuple[bytes, ...] = ()  # its figures, cut from the file: stored with the question and shown with it
    source_solution: str | None = None  # the worked solution the source printed (a site's "Lời giải"), if any
    # a reading made beforehand (`AiSolver.read_many`, or the formulas of a Word file): see `SolveRequest.reading`
    reading: Mapping[str, Any] | None = None
    reading_provider: str | None = None


@dataclass(frozen=True, slots=True)
class MachineIngestOutcome:
    raw: RawQuestion
    solve: SolveResult | None
    ingested: IngestedQuestion | None
    skipped_reason: str | None

    @property
    def stored(self) -> bool:
        return self.ingested is not None


def keyed_options(item_type: str, options: Sequence[str]) -> tuple[tuple[str, str], ...]:
    """A..H for a SINGLE_CHOICE, a..d for a CLUSTER_TRUE_FALSE, nothing for the other types."""
    texts = [str(o).strip() for o in options if str(o).strip()]
    if item_type == "SINGLE_CHOICE":
        return tuple(zip(_CHOICE_KEYS, texts[: len(_CHOICE_KEYS)], strict=False))
    if item_type == "CLUSTER_TRUE_FALSE":
        return tuple(zip("abcd", texts[:4], strict=False))
    return ()


async def load_taxonomy_hints(session: AsyncSession, *, root_path: str | None = None) -> tuple[TaxonomyHint, ...]:
    """The topics visible to the tenant, in the shape the solver takes."""
    return tuple(
        TaxonomyHint(id=h.id, code=h.code, name=h.name, aliases=h.aliases)
        for h in await list_taxonomy_hints(session, root_path=root_path)
    )


def default_numeric_checker() -> Any:
    """`quality.public.verify_numeric_answer` (the SymPy sandbox), imported late: quality imports this module."""
    from app.modules.quality.public import verify_numeric_answer

    return verify_numeric_answer


@dataclass(frozen=True, slots=True)
class PreparedQuestion:
    """A raw question after the solver (no database touched): ready to store, or the reason it cannot be."""

    raw: RawQuestion
    item_type: str
    options: tuple[tuple[str, str], ...]
    solve: SolveResult | None
    skipped_reason: str | None


DEFAULT_SOLVE_CONCURRENCY = 4


async def solve_raw(solver: AiSolver, raw: RawQuestion, taxonomy_hints: Sequence[TaxonomyHint]) -> PreparedQuestion:
    """Validate the shape of a raw question and solve it. Pure of the database: call it outside any transaction."""
    item_type = raw.item_type.upper()
    options = keyed_options(item_type, raw.options)
    stem = raw.stem_text.strip()
    reason: str | None = None
    if item_type not in MACHINE_ITEM_TYPES:
        reason = f"UNSUPPORTED_ITEM_TYPE:{item_type}"
    elif not stem:
        reason = "EMPTY_STEM"
    elif item_type == "SINGLE_CHOICE" and len(options) < 2:
        reason = "SINGLE_CHOICE_NEEDS_TWO_OPTIONS"
    elif item_type == "CLUSTER_TRUE_FALSE" and len(options) != 4:
        reason = "CLUSTER_TRUE_FALSE_NEEDS_FOUR_STATEMENTS"
    if reason is not None:
        return PreparedQuestion(raw, item_type, options, None, reason)
    result = await solver.solve(
        SolveRequest(
            stem_text=stem,
            item_type=item_type,
            options=options,
            existing_answer=raw.source_answer,
            taxonomy_nodes=taxonomy_hints,
            max_points=raw.points,
            images=[img for img in (raw.image_png, *raw.figure_pngs) if img],
            source_solution=raw.source_solution,
            reading=raw.reading,
            reading_provider=raw.reading_provider,
        )
    )
    return PreparedQuestion(
        raw, item_type, options, result, result.unresolved_reason if result.answer_schema is None else None
    )


async def solve_many(
    solver: AiSolver,
    raws: Sequence[RawQuestion],
    taxonomy_hints: Sequence[TaxonomyHint],
    *,
    concurrency: int = DEFAULT_SOLVE_CONCURRENCY,
) -> list[PreparedQuestion]:
    """`solve_raw` over many questions, at most `concurrency` at a time, in order. Outside any transaction."""
    gate = asyncio.Semaphore(max(1, concurrency))

    async def one(raw: RawQuestion) -> PreparedQuestion:
        async with gate:
            return await solve_raw(solver, raw, taxonomy_hints)

    return list(await asyncio.gather(*(one(r) for r in raws)))


def unreadable_text_layer(
    stem: str, options: Sequence[str], result: SolveResult, *, untrusted: bool = False
) -> str | None:
    """`TEXT_UNREADABLE` / `OPTIONS_UNREADABLE` when the text layer cannot be stored and the model did not read the
    page for it, else None. A question without any formula is fine as text, whatever the file."""

    def needs_reading(text: str) -> bool:
        return text_layer_artefacts(text) or (untrusted and looks_mathematical(text))

    if needs_reading(stem) and not result.stem_latex:
        return "TEXT_UNREADABLE"
    if any(needs_reading(o) for o in options) and len(result.options_latex) != len(options):
        return "OPTIONS_UNREADABLE"
    return None


async def store_prepared(
    session: AsyncSession,
    *,
    prepared: PreparedQuestion,
    tenant_id: uuid.UUID,
    created_by: uuid.UUID,
    stable_code: str,
    rights_status: str = "PENDING_REVIEW",
    exam_framework_tags: Sequence[str] = ("SGK_KNTT",),
    provenance: dict[str, Any] | None = None,
    untrusted_text_layer: bool = False,
) -> MachineIngestOutcome:
    """Store a solved question as a DRAFT of the tenant's bank (or find the identical one): the short DB step.

    Fail-closed on a broken text layer: a question whose text shows the marks of a formula that fell apart, or that
    holds a formula in a file the caller found broken (`untrusted_text_layer`), is stored only with the model's
    reading of the page; without it the outcome is `TEXT_UNREADABLE` / `OPTIONS_UNREADABLE` and nothing is stored."""
    result = prepared.solve
    if prepared.skipped_reason is not None or result is None or result.answer_schema is None:
        return MachineIngestOutcome(prepared.raw, result, None, prepared.skipped_reason or "NO_ANSWER")
    source_stem = prepared.raw.stem_text.strip()
    source_options = [t for _, t in prepared.options]
    if unreadable := unreadable_text_layer(source_stem, source_options, result, untrusted=untrusted_text_layer):
        return MachineIngestOutcome(prepared.raw, result, None, unreadable)
    # What is stored is the model's reading of the printed question when it is complete (formulas as LaTeX), else the
    # text layer; the identity (dedup hash) stays that of the text layer, so the same file read again is the same
    # question.
    stem = result.stem_latex or clean_transcription(source_stem)  # no `[[FIG_..]]` tags: figures are media
    option_texts = (
        list(result.options_latex)
        if len(result.options_latex) == len(source_options)
        else [clean_transcription(t) for t in source_options]
    )
    options = tuple(OptionInput(key=k, text=t) for (k, _), t in zip(prepared.options, option_texts, strict=True))
    # post-check of the model's reading: the digits of the text layer survive a broken layout, so a reading that
    # gains or loses a digit is kept but sent to a human (needs_review), never trusted silently
    misread: list[str] = []
    if result.stem_latex and not digits_agree(source_stem, result.stem_latex):
        misread.append("TRANSCRIPTION_DIGITS_DIFFER:STEM")
    if len(result.options_latex) == len(source_options) and any(
        not digits_agree(src, read) for src, read in zip(source_options, result.options_latex, strict=True)
    ):
        misread.append("TRANSCRIPTION_DIGITS_DIFFER:OPTIONS")
    figure_ids = (
        await store_figure_assets(session, tenant_id=tenant_id, pngs=prepared.raw.figure_pngs)
        if prepared.raw.figure_pngs
        else []
    )
    rationale: dict[str, Any] = {
        "solution_steps": result.solution_steps or prepared.raw.source_solution,
        "answer_source": result.answer_source,
        "topic_source": result.topic_source,
        "ai_solved": result.answer_source == "AI",
        "solver_provider": result.provider,
        "numeric_check": result.numeric_check,
        "warnings": list(result.warnings) + misread,
        "read_from_image": bool(result.stem_latex),
        "key_confidence": result.key_confidence,
        "key_votes": list(result.key_votes),
        "needs_review": result.needs_review or bool(misread),
        "figure_count": len(figure_ids),
        **({"source_text": source_stem} if stem != source_stem else {}),
        **({"provenance": provenance} if provenance else {}),
    }
    try:
        ingested = await ingest_question(
            session,
            tenant_id=tenant_id,
            created_by=created_by,
            stable_code=stable_code,
            item_type=prepared.item_type,
            stem_text=stem,
            answer_schema=result.answer_schema,
            options=options,
            difficulty_level=result.difficulty_level,
            rationale=rationale,
            primary_taxonomy_node_id=result.taxonomy_node_id,
            exam_framework_tags=exam_framework_tags,
            rights_status=rights_status,
            figure_asset_ids=figure_ids,
            stem_media=media_for(figure_ids),
            source_stem_text=source_stem,
            source_option_texts=source_options,
        )
    except QuestionValidationFailedError as exc:
        return MachineIngestOutcome(prepared.raw, result, None, f"INVALID_QUESTION:{exc.code}")
    return MachineIngestOutcome(prepared.raw, result, ingested, None)


async def solve_and_ingest(
    session: AsyncSession,
    *,
    solver: AiSolver,
    tenant_id: uuid.UUID,
    created_by: uuid.UUID,
    stable_code: str,
    raw: RawQuestion,
    taxonomy_hints: Sequence[TaxonomyHint],
    rights_status: str = "PENDING_REVIEW",
    exam_framework_tags: Sequence[str] = ("SGK_KNTT",),
    provenance: dict[str, Any] | None = None,
) -> MachineIngestOutcome:
    """Solve then store, in one call (a script or test with no transaction to protect; routes use the two steps)."""
    prepared = await solve_raw(solver, raw, taxonomy_hints)
    return await store_prepared(
        session, prepared=prepared, tenant_id=tenant_id, created_by=created_by, stable_code=stable_code,
        rights_status=rights_status, exam_framework_tags=exam_framework_tags, provenance=provenance,
    )  # fmt: skip


async def fork_with_file_key(
    session: AsyncSession,
    *,
    question: QuestionRecord,
    version: QuestionVersionRecord,
    raw: RawQuestion,
    created_by: uuid.UUID,
) -> uuid.UUID | None:
    """A question the bank already holds, met again in a file that prints its key: when the file's key differs from
    the stored one, fork the next version (a draft) carrying the file's key and return its id; None when the keys
    agree, the file has no usable key, or the question cannot be forked. The frozen version stays for the papers
    that already use it. The file's key wins over a key the AI once gave: the teacher's file is the authority."""
    item_type = raw.item_type.upper()
    if item_type not in ("SINGLE_CHOICE", "CLUSTER_TRUE_FALSE", "SHORT_NUMERIC") or raw.source_answer in (None, ""):
        return None
    file_schema = answer_schema_for(
        item_type, raw.source_answer, options=keyed_options(item_type, raw.options), max_points=raw.points
    )
    if file_schema is None:
        return None
    stored = await _answer(session, version.id)
    if dict(stored.answer_schema) == file_schema:
        return None
    try:
        forked = await create_next_version(
            session,
            question.id,
            created_by=created_by,
            change_reason="Đáp án theo file giáo viên tải lên, khác đáp án đã lưu",
            answer_schema=file_schema,
            rationale={
                **dict(stored.rationale_json or {}),
                "answer_source": "EXISTING",
                "ai_solved": False,
                "previous_key": dict(stored.answer_schema),
            },
        )
    except (QuestionConflictError, QuestionValidationFailedError):
        return None
    return forked.id


async def stored_key_review(session: AsyncSession, version_id: uuid.UUID) -> dict[str, Any]:
    """Where the stored key of a question version came from and whether it still needs a teacher's eyes."""
    rationale = dict((await _answer(session, version_id)).rationale_json or {})
    source = "AI" if rationale.get("ai_solved") else str(rationale.get("answer_source") or "EXISTING")
    confidence = str(rationale.get("key_confidence") or ("FILE" if source == "EXISTING" else "AI_SINGLE"))
    return {"source": source, "confidence": confidence, "needs_review": bool(rationale.get("needs_review"))}
