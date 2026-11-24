"""C04 SIMILAR: a teacher's paper (PDF / Word) becomes a new paper of the same structure, question by question.

Nine steps, never "send the whole paper to the AI and take N questions back":

1. the teacher uploads the original paper;
2. A05 reads it (`extract_exam_structure_from_asset`) and its figures are cut out (`pictures_for`);
3. the paper becomes an ordered list of slots: (slot_no, section_code, item_type, topic, difficulty, points, stem,
   options, source answer, has_figure). Each original is solved once (`solve_many`): its key (the paper's own wins),
   topic and difficulty;
4. the target blueprint is the original's: the same number of questions, sections, types, points, topics and
   difficulties, in the same order;
5. E03 writes similar questions per slot (`generation.public.write_similar`, no transaction open). A slot with a
   figure is not rewritten: its original is kept (its figures stored as tenant assets) and flagged HAS_FIGURE;
6. each new question is checked with no access to its own key: SymPy for SHORT_NUMERIC, an independent solve for
   every keyed type; a different answer flags it DISPUTED;
7. A08 hashes: a new question whose content or structural hash equals an original's or another new question's is
   flagged (the AI copied the paper); a question the V11.3 authoring rules refuse is flagged INVALID;
8. the teacher reviews, edits, or keeps the original of a slot (the UI);
9. `commit_similar_paper` stores the approved questions in the tenant's bank under the teacher's own review decision,
   creates and publishes the paper with the original's points and order, and optionally assigns it to a class.

The draft is stateless: what the teacher approves comes back whole in the commit, and is checked again there.
"""

from __future__ import annotations

import asyncio
import hashlib
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Any

from app.infrastructure.ai_solver import AiSolver, clean_transcription
from app.modules.assembly.internal.from_pdf import (
    DURATIONS_MINUTES,
    FRAMEWORK_CODE,
    TeacherPaperError,
    TeacherPaperResult,
    _publish_for_paper,
    reveal_policy_for,
)
from app.modules.assembly.internal.service import (
    AssessmentConflictError,
    AssessmentNotFoundError,
    assemble_from_question_versions,
    create_assessment,
    publish_assessment,
)
from app.modules.assignments.public import create_assignment
from app.modules.classes.public import can_manage_class
from app.modules.dedup.public import compute_question_hashes
from app.modules.generation.public import (
    SIMILAR_DISPUTED,
    SIMILAR_MAX_VARIATIONS,
    SimilarVariant,
    SourceSlot,
    check_variants,
    write_similar,
)
from app.modules.parsers.public import extract_exam_structure_from_asset
from app.modules.questions.public import (
    DifficultyLevel,
    OptionInput,
    QuestionAuthoringError,
    QuestionDraft,
    QuestionItemType,
    QuestionOptionDraft,
    QuestionValidationFailedError,
    RawQuestion,
    ingest_question,
    keyed_options,
    load_taxonomy_hints,
    media_for,
    pictures_for,
    solve_many,
    store_figure_assets,
    validate_question_draft,
)
from app.platform.file_magic import FileSignatureError, inspect_uploaded_bytes
from app.platform.tenancy import DbRole, tenant_transaction

SNAPSHOT_FRAMEWORK_CODE = "TEACHER_SIMILAR"
SOLVE_CONCURRENCY = 4
ACCEPTED_MIME = frozenset(
    {"application/pdf", "application/vnd.openxmlformats-officedocument.wordprocessingml.document"}
)
HAS_FIGURE = "HAS_FIGURE"
INVALID = "INVALID"
KEPT_ORIGINAL = "KEPT_ORIGINAL"


@dataclass(frozen=True, slots=True)
class SimilarQuestion:
    """A question of the draft (an original or a new one), in the C01 shapes."""

    item_type: str
    stem_text: str
    options: tuple[tuple[str, str], ...]
    answer_schema: dict[str, Any] | None
    solution_steps: str | None
    difficulty_level: str
    taxonomy_node_id: uuid.UUID | None
    content_hash: str
    structural_hash: str


@dataclass(frozen=True, slots=True)
class SimilarCandidate:
    variant_no: int
    question: SimilarQuestion
    verification_flag: str  # VERIFIED | DISPUTED | UNVERIFIED | INVALID
    dispute_reasons: tuple[str, ...]
    checker_answer: dict[str, Any] | None
    numeric_check: str | None


@dataclass(frozen=True, slots=True)
class SimilarSlot:
    slot_no: int
    section_code: str
    item_type: str
    points: Decimal
    has_figure: bool
    figure_asset_ids: tuple[uuid.UUID, ...]
    original: SimilarQuestion
    original_label: str
    candidates: tuple[SimilarCandidate, ...]
    slot_flag: str | None  # HAS_FIGURE (original kept), or None


@dataclass(frozen=True, slots=True)
class SimilarDraft:
    source_filename: str
    subject_code: str
    grade_band: str
    variation_count: int
    slots: tuple[SimilarSlot, ...]
    warnings: tuple[str, ...] = field(default_factory=tuple)


@dataclass(frozen=True, slots=True)
class ApprovedQuestion:
    """One slot of the paper as the teacher approved it (an edited candidate, or the original)."""

    slot_no: int
    item_type: str
    stem_text: str
    options: tuple[tuple[str, str], ...]
    answer_schema: dict[str, Any]
    points: Decimal
    difficulty_level: str = "TH"
    taxonomy_node_id: uuid.UUID | None = None
    solution_steps: str | None = None
    figure_asset_ids: tuple[uuid.UUID, ...] = ()


def _hashes(stem: str, options: Sequence[tuple[str, str]]) -> tuple[str, str]:
    h = compute_question_hashes(stem.strip(), [t for _, t in options])
    return h.content_hash, h.structural_hash


def authoring_problem(
    item_type: str, stem: str, options: Sequence[tuple[str, str]], schema: Any, level: str
) -> str | None:
    if schema is None:
        return "NO_ANSWER"
    try:
        validate_question_draft(
            QuestionDraft(
                item_type=QuestionItemType(item_type),
                difficulty_level=DifficultyLevel(level),
                stem_text=stem,
                options=tuple(QuestionOptionDraft(label=k, content_text=t) for k, t in options),
                answer_schema=dict(schema),
            )
        )
    except QuestionAuthoringError as exc:
        return exc.code
    except ValueError:
        return "INVALID_QUESTION"
    if item_type == "SINGLE_CHOICE" and len(options) != 4:
        return "NOT_FOUR_OPTIONS"
    return None


async def build_similar_draft(
    *,
    tenant_id: uuid.UUID,
    raw_file: bytes,
    filename: str,
    subject_code: str,
    grade_band: str,
    variation_count: int,
    solver: AiSolver,
    numeric_checker: Callable[[str, str], Any] | None = None,
) -> SimilarDraft:
    """Steps 2-7 (see the module docstring): short transactions around the reads and the figure assets, none while
    the AI works. Raises `TeacherPaperError` (422) for a file that is not a paper."""
    if not 1 <= variation_count <= SIMILAR_MAX_VARIATIONS:
        raise TeacherPaperError(
            "INVALID_VARIATION_COUNT", f"variation_count must be within 1..{SIMILAR_MAX_VARIATIONS}"
        )
    try:
        verified = inspect_uploaded_bytes(filename=filename, raw_bytes=raw_file)
    except FileSignatureError as exc:
        raise TeacherPaperError("INVALID_FILE", f"file validation failed: {exc}") from exc
    if verified.mime_type not in ACCEPTED_MIME:
        raise TeacherPaperError("INVALID_FILE", "the original paper must be a PDF or a Word (.docx) file")

    subject_root = subject_code.strip().upper()
    async with tenant_transaction(tenant_id, role=DbRole.APP_RW) as session:
        hints = await load_taxonomy_hints(session, root_path=subject_root if subject_root.isalnum() else None)

    # [2] read the paper and cut its figures (no transaction)
    artifact = await asyncio.to_thread(
        lambda: extract_exam_structure_from_asset(mime_type=verified.mime_type, filename=filename, raw_bytes=raw_file)
    )
    drafts = [q for section in artifact.sections for q in section.questions]
    if not drafts:
        raise TeacherPaperError("NO_QUESTIONS_FOUND", "no question could be read from this file (Câu 1, Câu 2, ...)")
    pictures = (
        await asyncio.to_thread(pictures_for, raw_file, drafts)
        if verified.mime_type == "application/pdf"
        else [(None, ())] * len(drafts)
    )
    raws = [
        RawQuestion(
            item_type=d.item_type, stem_text=d.stem_md, options=d.options_md, source_answer=d.paired_answer,
            points=d.points, source_label=d.original_question_label, image_png=image, figure_pngs=figures,
            source_solution=d.solution_md,
        )
        for d, (image, figures) in zip(drafts, pictures, strict=True)
    ]  # fmt: skip

    # [3] the originals: key, topic, difficulty (no transaction)
    solved = await solve_many(solver, raws, hints, concurrency=SOLVE_CONCURRENCY)
    figure_ids: dict[int, tuple[uuid.UUID, ...]] = {}
    with_figures = [n for n, r in enumerate(raws) if r.figure_pngs]
    if with_figures:  # a short transaction to keep the figures of the slots that are kept as they are
        async with tenant_transaction(tenant_id, role=DbRole.APP_RW) as session:
            for n in with_figures:
                figure_ids[n] = tuple(await store_figure_assets(session, tenant_id=tenant_id, pngs=raws[n].figure_pngs))

    originals: list[SimilarQuestion] = []
    sources: list[SourceSlot] = []
    for n, (draft, prepared) in enumerate(zip(drafts, solved, strict=True)):
        result = prepared.solve
        options = prepared.options or keyed_options(draft.item_type.upper(), draft.options_md)
        stem = (result.stem_latex if result is not None and result.stem_latex else None) or clean_transcription(
            draft.stem_md
        )
        content, structural = _hashes(stem, options)
        originals.append(
            SimilarQuestion(
                item_type=prepared.item_type,
                stem_text=stem,
                options=tuple(options),
                answer_schema=None if result is None else result.answer_schema,
                solution_steps=None if result is None else result.solution_steps,
                difficulty_level="TH" if result is None else result.difficulty_level,
                taxonomy_node_id=None if result is None else result.taxonomy_node_id,
                content_hash=content,
                structural_hash=structural,
            )
        )
        if not raws[n].figure_pngs:
            sources.append(
                SourceSlot(
                    ref=n + 1,
                    item_type=prepared.item_type,
                    stem_text=stem,
                    options=tuple(t for _, t in options),
                    answer=None if result is None or result.solved_answer is None else str(result.solved_answer),
                    max_points=float(draft.points),
                )
            )

    # [5] + [6] write and check the new questions (no transaction)
    variants = await write_similar(solver, sources, variation_count=variation_count, hints=hints)
    variants = await check_variants(solver, variants, numeric_checker=numeric_checker)

    # [7] hashes and the V11.3 rules
    source_hashes = {h for o in originals for h in (o.content_hash, o.structural_hash)}
    seen: dict[str, int] = {}
    by_slot: dict[int, list[SimilarCandidate]] = {}
    for v in sorted(variants, key=lambda x: (x.ref, x.version)):
        candidate = _candidate(v, originals[v.ref - 1], source_hashes, seen)
        by_slot.setdefault(v.ref, []).append(candidate)

    warnings: list[str] = []
    slots: list[SimilarSlot] = []
    for n, (draft, original) in enumerate(zip(drafts, originals, strict=True), start=1):
        has_figure = bool(raws[n - 1].figure_pngs)
        candidates = tuple(by_slot.get(n, ()))
        if (
            not has_figure
            and not candidates
            and original.item_type in ("SINGLE_CHOICE", "CLUSTER_TRUE_FALSE", "SHORT_NUMERIC", "ESSAY")
        ):
            warnings.append(f"NO_SIMILAR_WRITTEN:{draft.original_question_label}")
        slots.append(
            SimilarSlot(
                slot_no=n,
                section_code=draft.section_code,
                item_type=original.item_type,
                points=Decimal(str(draft.points)).quantize(Decimal("0.01")),
                has_figure=has_figure,
                figure_asset_ids=figure_ids.get(n - 1, ()),
                original=original,
                original_label=draft.original_question_label,
                candidates=candidates,
                slot_flag=HAS_FIGURE if has_figure else None,
            )
        )
    return SimilarDraft(
        source_filename=filename,
        subject_code=subject_code,
        grade_band=grade_band,
        variation_count=variation_count,
        slots=tuple(slots),
        warnings=tuple(warnings),
    )


def _candidate(
    v: SimilarVariant, original: SimilarQuestion, source_hashes: set[str], seen: dict[str, int]
) -> SimilarCandidate:
    content, structural = _hashes(v.stem_text, v.options)
    reasons = list(v.dispute_reasons)
    flag = v.verification_flag
    if content in source_hashes or structural in source_hashes:
        reasons.append("COPIES_THE_ORIGINAL")
        flag = SIMILAR_DISPUTED
    elif content in seen:
        reasons.append(f"SAME_AS_SLOT_{seen[content]}")
        flag = SIMILAR_DISPUTED
    seen.setdefault(content, v.ref)
    level = v.difficulty_level or original.difficulty_level
    if problem := authoring_problem(v.item_type, v.stem_text, v.options, v.answer_schema, level):
        reasons.append(f"INVALID:{problem}")
        flag = INVALID
    if v.difficulty_level != original.difficulty_level:
        reasons.append(f"DIFFICULTY_{original.difficulty_level}_TO_{v.difficulty_level}")
    return SimilarCandidate(
        variant_no=v.version,
        question=SimilarQuestion(
            item_type=v.item_type,
            stem_text=v.stem_text,
            options=v.options,
            answer_schema=v.answer_schema,
            solution_steps=v.solution_steps,
            difficulty_level=level,
            # the slot keeps the original's topic unless the writer chose another of the given topics
            taxonomy_node_id=v.taxonomy_node_id or original.taxonomy_node_id,
            content_hash=content,
            structural_hash=structural,
        ),
        verification_flag=flag,
        dispute_reasons=tuple(reasons),
        checker_answer=v.checker_answer,
        numeric_check=v.numeric_check,
    )


async def commit_similar_paper(
    *,
    tenant_id: uuid.UUID,
    teacher_id: uuid.UUID,
    teacher_membership_id: uuid.UUID,
    tenant_wide: bool,
    title: str,
    subject_code: str,
    grade_band: str,
    duration_minutes: int,
    questions: Sequence[ApprovedQuestion],
    class_id: uuid.UUID | None = None,
    starts_at: datetime | None = None,
    due_at: datetime | None = None,
    correlation_id: str = "teacher-similar-paper",
) -> TeacherPaperResult:
    """Steps 8-9: one transaction stores, publishes and assigns everything, or nothing."""
    if duration_minutes not in DURATIONS_MINUTES:
        raise TeacherPaperError("INVALID_DURATION", f"duration_minutes must be one of {DURATIONS_MINUTES}")
    if not questions:
        raise TeacherPaperError("EMPTY_PAPER", "a paper needs at least one question")
    ordered = sorted(questions, key=lambda q: q.slot_no)
    if len({q.slot_no for q in ordered}) != len(ordered):
        raise TeacherPaperError("DUPLICATE_SLOT", "each slot of the paper is sent once")
    for q in ordered:
        if problem := authoring_problem(q.item_type, q.stem_text, q.options, q.answer_schema, q.difficulty_level):
            raise TeacherPaperError("INVALID_QUESTION", f"slot {q.slot_no}: {problem}")
        if q.points <= 0:
            raise TeacherPaperError("INVALID_POINTS", f"slot {q.slot_no}: points must be positive")

    batch = hashlib.sha256("|".join(_hashes(q.stem_text, q.options)[0] for q in ordered).encode()).hexdigest()
    code = batch[:10].upper()
    async with tenant_transaction(tenant_id, role=DbRole.APP_RW) as session:
        if (
            class_id is not None
            and not tenant_wide
            and not await can_manage_class(
                session, tenant_id=tenant_id, class_id=class_id, membership_id=teacher_membership_id
            )
        ):
            raise AssessmentNotFoundError(f"class {class_id} not found in tenant")
        items: list[tuple[uuid.UUID, Decimal]] = []
        for q in ordered:
            rationale: dict[str, Any] = {"answer_source": "TEACHER_APPROVED_SIMILAR", "similar_batch": code}
            if q.solution_steps:
                rationale["solution_steps"] = q.solution_steps
            try:
                ingested = await ingest_question(
                    session,
                    tenant_id=tenant_id,
                    created_by=teacher_id,
                    stable_code=f"SIM-{code}-Q{q.slot_no:03d}",
                    item_type=q.item_type,
                    stem_text=q.stem_text.strip(),
                    answer_schema=q.answer_schema,
                    options=tuple(OptionInput(key=k, text=t) for k, t in q.options),
                    difficulty_level=q.difficulty_level,
                    rationale=rationale,
                    primary_taxonomy_node_id=q.taxonomy_node_id,
                    rights_status="OWNED",
                    figure_asset_ids=q.figure_asset_ids,
                    stem_media=media_for(q.figure_asset_ids),
                )
            except QuestionValidationFailedError as exc:
                raise TeacherPaperError("INVALID_QUESTION", f"slot {q.slot_no}: {exc}") from exc
            version_id = await _publish_for_paper(
                session, tenant_id=tenant_id, teacher_id=teacher_id, question_id=ingested.question.id,
                version_id=ingested.version.id, correlation_id=correlation_id,
            )  # fmt: skip
            if version_id is None:
                raise TeacherPaperError("QUESTION_NOT_PUBLISHABLE", f"slot {q.slot_no} cannot be published")
            if any(v == version_id for v, _ in items):
                raise TeacherPaperError("DUPLICATE_QUESTION", f"slot {q.slot_no} repeats another slot")
            items.append((version_id, q.points))

        visibility_scope = "TENANT_PRIVATE" if tenant_wide else "TEACHER_PRIVATE"
        paper = await create_assessment(
            session, tenant_id=tenant_id, title=title, subject_code=subject_code, grade_band=grade_band,
            exam_type_code=SNAPSHOT_FRAMEWORK_CODE, rights_status="OWNED",
            visibility_scope=visibility_scope, owner_membership_id=teacher_membership_id,
        )  # fmt: skip
        try:
            await assemble_from_question_versions(
                session, paper.id, items=items, framework_code=FRAMEWORK_CODE,
                random_seed=int(code[:8], 16), duration_seconds=duration_minutes * 60,
                snapshot_framework_code=SNAPSHOT_FRAMEWORK_CODE,
            )  # fmt: skip
        except AssessmentConflictError as exc:
            raise TeacherPaperError(exc.code, str(exc)) from exc
        published = await publish_assessment(session, paper.id, published_by=teacher_id, correlation_id=correlation_id)
        assignment_id = None
        if class_id is not None:
            assignment = await create_assignment(
                session, tenant_id=tenant_id, assessment_version_id=published.version.id, assigned_by=teacher_id,
                class_id=class_id, available_from=starts_at, due_at=due_at, max_attempts=1,
                reveal_policy=reveal_policy_for(due_at),
            )  # fmt: skip
            assignment_id = assignment.id
    return TeacherPaperResult(
        assessment_id=paper.id,
        assessment_version_id=published.version.id,
        assignment_id=assignment_id,
        class_id=class_id,
        title=paper.title,
        question_count=len(items),
        skipped_question_count=0,
        duration_minutes=duration_minutes,
        share_code=paper.share_code,
    )
