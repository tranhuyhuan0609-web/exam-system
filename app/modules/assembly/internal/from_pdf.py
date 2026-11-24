"""C04: a teacher's PDF becomes a published paper (and, with a class, an open assignment) in one transaction.

1. the file (a PDF, a Word file or a photo of the paper) is registered as a bronze asset + document version
   (A01 `submit_import`: magic bytes, size cap, SHA-256);
2. its questions are split (`extract_exam_structure_from_asset`, the reader of the BBox review), then each one is
   solved and tagged by the AI solver and put into the tenant's bank (`solve_many` + `store_prepared`: the file's own
   key wins over the AI, dedup on the content hash);
3. each question is published under the A09 gate. Uploading the paper counts as the teacher's review: a
   QUESTION_VERSION review task is opened and APPROVED by the teacher (audited, reason "teacher PDF upload"), which
   makes the question VERIFIED, then `publish_question_version(require_version_review=True)` freezes it. Rights:
   the teacher claims the paper as their own (OWNED), as an author does in `POST /questions`;
4. a paper holding exactly those questions, in the PDF's order and with its points, is created and published
   (`publish_assessment` writes the grading key to `assessment_answer_keys`);
5. with `class_id` (a class the teacher runs) the paper is assigned to it, which opens the exam room for its students.

A question that cannot go into a paper is left out and counted (no key the solver trusts, a SINGLE_CHOICE without
exactly four options A..D, a CLUSTER_TRUE_FALSE without a..d, a question already rejected by a reviewer).

Three phases, so no database connection is held while the AI works: (1) a short transaction checks the class and
reads the topics; (2) the PDF is read, split and solved with NO transaction open (`SOLVE_CONCURRENCY` questions at a
time); (3) one transaction stores, publishes and assigns everything, or nothing.

The teacher is answered with the paper and the assignment only: no question, no answer, no bank link.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import re
import time
import uuid
from dataclasses import dataclass, replace
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.infrastructure.ai_solver import (
    AiSolver,
    ReadItem,
    answer_schema_for,
    looks_mathematical,
    text_layer_artefacts,
)
from app.modules.assembly.internal.service import (
    AssessmentConflictError,
    AssessmentNotFoundError,
    assemble_from_question_versions,
    create_assessment,
    publish_assessment,
)
from app.modules.assignments.public import RevealPolicy, create_assignment
from app.modules.classes.public import can_manage_class
from app.modules.ingestion.public import IngestionValidationError, submit_import
from app.modules.parsers.public import extract_exam_structure_from_asset, read_docx_formulas
from app.modules.questions.public import (
    OptionInput,
    QuestionConflictError,
    QuestionValidationFailedError,
    RawQuestion,
    create_question,
    find_question_by_content,
    fork_with_file_key,
    get_question,
    get_question_version,
    keyed_options,
    load_taxonomy_hints,
    pictures_for,
    publish_question_version,
    solve_many,
    store_figure_assets,
    store_prepared,
    stored_key_review,
    version_answer_schema,
)
from app.modules.questions.public import (
    PublishGateBlockedError as QuestionPublishBlocked,
)
from app.modules.review.public import ReviewConflictError, create_review_task, decide_review_task
from app.platform.file_magic import FileSignatureError, inspect_uploaded_bytes
from app.platform.tenancy import DbRole, tenant_transaction

FRAMEWORK_CODE = "THPTQG_2025"  # gives the scoring scheme; the paper's structure is the PDF's own
SNAPSHOT_FRAMEWORK_CODE = "TEACHER_PDF"
DURATIONS_MINUTES = (15, 30, 45, 60, 90, 120, 150, 180)
SOLVE_CONCURRENCY = 4
_PAPER_SHAPES = {"SINGLE_CHOICE": ("A", "B", "C", "D"), "CLUSTER_TRUE_FALSE": ("a", "b", "c", "d")}
REVIEW_REASON = "Giáo viên tải đề PDF lên để tạo đề thi: giáo viên xác nhận đề và đáp án (teacher PDF upload)"


def reveal_policy_for(due_at: datetime | None) -> RevealPolicy:
    """A teacher's paper shows the learner the result at once, unless the teacher set a due date: then after it."""
    return RevealPolicy.IMMEDIATE if due_at is None else RevealPolicy.AFTER_DUE


class TeacherPaperError(ValueError):
    """The PDF cannot become a paper; `code` says why (NO_QUESTIONS_FOUND, INVALID_FILE, ...)."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True, slots=True)
class KeyReview:
    """Where one question's key came from. The key itself is never in it: the teacher is not told the answers."""

    position: int  # 1-based, in the paper
    label: str | None  # "Câu 3" of the file
    section_code: str | None
    item_type: str
    source: str  # EXISTING (printed in the file) | AI
    confidence: str  # FILE | AI_CONSENSUS | AI_MAJORITY | AI_SPLIT | AI_SINGLE
    needs_review: bool


@dataclass(frozen=True, slots=True)
class SkippedQuestion:
    label: str | None
    section_code: str | None
    reason: str  # OPTIONS_NOT_FOUND | NO_ANSWER | INVALID_QUESTION:<code> | NOT_PUBLISHABLE | DUPLICATE
    # With `review=true`: the printed question as a picture (a tenant-private FIGURE_CROP asset), so the teacher sees
    # what was left out and can type it in. None when there is no picture (a Word file, a failed crop) or no review.
    image_asset_id: str | None = None


@dataclass(frozen=True, slots=True)
class TeacherPaperResult:
    assessment_id: uuid.UUID
    assessment_version_id: uuid.UUID
    assignment_id: uuid.UUID | None
    class_id: uuid.UUID | None
    title: str
    question_count: int
    skipped_question_count: int
    duration_minutes: int
    key_review: tuple[KeyReview, ...] = ()
    skipped: tuple[SkippedQuestion, ...] = ()
    share_code: str | None = None


async def _publish_for_paper(
    session: AsyncSession, *, tenant_id: uuid.UUID, teacher_id: uuid.UUID, question_id: uuid.UUID,
    version_id: uuid.UUID, correlation_id: str, publish_new_version: bool = False,
) -> uuid.UUID | None:  # fmt: skip
    """The frozen current version to put in the paper, publishing the draft first; None when it cannot be.
    `publish_new_version`: `version_id` is a new draft of an already published question (a key the file corrected)."""
    question = await get_question(session, question_id)
    if question is None or question.tenant_id != tenant_id:
        return None
    if question.publication_status == "PUBLISHED" and question.current_version_id is not None:
        if not publish_new_version:
            return question.current_version_id
    elif question.publication_status != "DRAFT":
        return None
    try:
        task = await create_review_task(
            session, tenant_id=tenant_id, entity_type="QUESTION_VERSION", entity_id=version_id,
            queue_name="teacher-pdf", severity="NORMAL",
        )  # fmt: skip
        await decide_review_task(
            session, task.id, tenant_id=tenant_id, reviewer_id=teacher_id, decision="APPROVE", reason=REVIEW_REASON
        )
        published = await publish_question_version(
            session, version_id, approved_by=teacher_id, correlation_id=correlation_id, require_version_review=True
        )
    except (ReviewConflictError, QuestionConflictError, QuestionValidationFailedError, QuestionPublishBlocked):
        return None
    return published.version.id


UNREADABLE_REASONS = frozenset({"TEXT_UNREADABLE", "OPTIONS_UNREADABLE", "STORED_TEXT_UNREADABLE"})


def text_layer_is_broken(drafts: list[Any]) -> bool:
    """One question shows the marks of a formula that fell apart: the whole file's formulas are then untrusted."""
    return any(text_layer_artefacts("\n".join([d.stem_md, *map(str, d.options_md)])) for d in drafts)


def stored_text_is_unreadable(version: Any) -> bool:
    """A version stored from a broken text layer before the fail-closed rule: a formula with no LaTeX in it."""
    stem = version.stem if isinstance(version.stem, dict) else {}
    texts = [str(stem.get("text") or "")] + [
        str(o.get("text") or "") for o in version.options if isinstance(o, dict)
    ]
    return any(
        text_layer_artefacts(t) or (looks_mathematical(t) and "$" not in t) for t in texts if t.strip()
    )


def _fits_a_paper(raw: RawQuestion) -> bool:
    shape = _PAPER_SHAPES.get(raw.item_type)
    return shape is None or len([o for o in raw.options if str(o).strip()]) == len(shape)


async def create_paper_from_pdf(
    *,
    tenant_id: uuid.UUID,
    teacher_id: uuid.UUID,
    teacher_membership_id: uuid.UUID,
    tenant_wide: bool,
    raw_pdf: bytes,
    filename: str,
    title: str,
    subject_code: str,
    grade_band: str,
    duration_minutes: int,
    solver: AiSolver,
    class_id: uuid.UUID | None = None,
    starts_at: datetime | None = None,
    due_at: datetime | None = None,
    correlation_id: str = "teacher-pdf-paper",
    review: bool = False,
) -> TeacherPaperResult | TeacherPaperDraftResult:
    """See the module docstring. Raises `TeacherPaperError` (422), `AssessmentNotFoundError` (404: a class the
    teacher does not run), the publish gate errors of C04. Opens its own short transactions."""
    if duration_minutes not in DURATIONS_MINUTES:
        raise TeacherPaperError("INVALID_DURATION", f"duration_minutes must be one of {DURATIONS_MINUTES}")
    try:
        verified = inspect_uploaded_bytes(filename=filename, raw_bytes=raw_pdf)
    except FileSignatureError as exc:
        raise TeacherPaperError("INVALID_FILE", f"file validation failed: {exc}") from exc

    # phase 1: the class and the topics (short transaction)
    async with tenant_transaction(tenant_id, role=DbRole.APP_RW) as session:
        if (
            class_id is not None
            and not tenant_wide
            and not await can_manage_class(
                session, tenant_id=tenant_id, class_id=class_id, membership_id=teacher_membership_id
            )
        ):
            raise AssessmentNotFoundError(f"class {class_id} not found in tenant")
        # only the topics of the paper's own subject: a physics question is never tagged with a maths topic
        subject_root = subject_code.strip().upper()
        hints = await load_taxonomy_hints(session, root_path=subject_root if subject_root.isalnum() else None)

    # phase 2: read the PDF and solve its questions, no transaction open
    artifact = await asyncio.to_thread(
        lambda: extract_exam_structure_from_asset(mime_type=verified.mime_type, filename=filename, raw_bytes=raw_pdf)
    )
    drafts = [q for section in artifact.sections for q in section.questions]
    if not drafts:
        raise TeacherPaperError("NO_QUESTIONS_FOUND", "no question could be read from this file (Câu 1, Câu 2, ...)")
    # A MathType paper's text layer loses every exponent, fraction and root: its formulas are stored only as the
    # model read them on the page images, never as that text (fail-closed, `store_prepared(untrusted_text_layer=)`).
    untrusted = text_layer_is_broken(drafts)
    # a PDF's questions are shown to the model as pictures too, and their figures are cut out to be shown to students
    pictures = (
        await asyncio.to_thread(pictures_for, raw_pdf, drafts)
        if verified.mime_type == "application/pdf"
        else [(None, ())] * len(drafts)
    )
    raws = [
        RawQuestion(
            item_type=d.item_type,
            stem_text=d.stem_md,
            options=d.options_md,
            source_answer=d.paired_answer,
            points=d.points,
            source_label=d.original_question_label,
            image_png=image,
            figure_pngs=figures,
            source_solution=d.solution_md,
        )
        for d, (image, figures) in zip(drafts, pictures, strict=True)
    ]
    fits = [_fits_a_paper(r) for r in raws]
    # a question this school already holds (same text, and its figure when this copy has one) is not solved again:
    # a short read, so that re-uploading a paper costs no AI call for what is already known
    known: dict[int, tuple[Any, Any]] = {}
    async with tenant_transaction(tenant_id, role=DbRole.APP_RW) as session:
        for index, (raw, ok) in enumerate(zip(raws, fits, strict=True)):
            if not ok or raw.item_type not in ("SINGLE_CHOICE", "CLUSTER_TRUE_FALSE", "SHORT_NUMERIC", "ESSAY"):
                continue
            found = await find_question_by_content(
                session,
                tenant_id=tenant_id,
                stem_text=raw.stem_text.strip(),
                options=tuple(OptionInput(key=k, text=t) for k, t in keyed_options(raw.item_type.upper(), raw.options)),
                needs_media=bool(raw.figure_pngs),
            )
            if found is not None and found[0].publication_status == "PUBLISHED":
                known[index] = found
    to_solve = [index for index, ok in enumerate(fits) if ok and index not in known]
    # read the pictured questions in batches (or a Word file's equations) before solving: fewer AI calls
    readings = await _readings_beforehand(
        solver=solver, mime_type=verified.mime_type, raw_bytes=raw_pdf, drafts=drafts, raws=raws,
        indexes=to_solve, untrusted=untrusted,
    )
    for index, (reading, provider) in readings.items():
        raws[index] = replace(raws[index], reading=reading, reading_provider=provider)
    solved_by_index = dict(
        zip(
            to_solve,
            await solve_many(solver, [raws[i] for i in to_solve], hints),
            strict=True,
        )
    )
    prepared = [solved_by_index.get(i) for i in range(len(raws))]

    # phase 3: store the questions (and, without `review`, publish and assign them), all or nothing
    paper_code = hashlib.sha256(raw_pdf).hexdigest()[:10].upper()
    async with tenant_transaction(tenant_id, role=DbRole.APP_RW) as session:
        try:
            registered = await submit_import(
                session, tenant_id=tenant_id, raw_stream=raw_pdf, filename=filename, mime_type=verified.mime_type,
                job_type="EXAM_IMPORT", title=title, correlation_id=correlation_id,
            )  # fmt: skip
        except IngestionValidationError as exc:
            raise TeacherPaperError("INVALID_FILE", str(exc)) from exc
        entries: list[DraftEntry] = []
        skipped_items: list[SkippedQuestion] = []
        skipped_pictures: dict[int, bytes] = {}  # index in `skipped_items` -> the printed question, for the review
        raw_of = {id(d): raw for d, raw in zip(drafts, raws, strict=True)}

        def skip(draft: Any, reason: str) -> None:
            if reason in UNREADABLE_REASONS and not solver.has_provider:
                reason = f"{reason}_NO_AI"  # the cause the teacher can act on: no AI key is set
            picture = raw_of[id(draft)].image_png
            if review and picture:
                skipped_pictures[len(skipped_items)] = picture
            skipped_items.append(SkippedQuestion(draft.original_question_label, draft.section_code, reason))

        def enter(draft: Any, question_id: uuid.UUID, version_id: uuid.UUID, publish_new_version: bool) -> None:
            entries.append(
                DraftEntry(
                    position=len(entries) + 1, label=draft.original_question_label, section_code=draft.section_code,
                    item_type=draft.item_type, points=str(draft.points), question_id=question_id,
                    version_id=version_id, publish_new_version=publish_new_version,
                )
            )  # fmt: skip

        for n, (draft, item) in enumerate(zip(drafts, prepared, strict=True), start=1):
            if item is None and (n - 1) not in known:
                skip(draft, "OPTIONS_NOT_FOUND")
                continue
            if item is None:
                if untrusted and stored_text_is_unreadable(known[n - 1][1]):
                    skip(draft, "STORED_TEXT_UNREADABLE")  # the bank holds it as broken text: fix it there first
                    continue
                # the file prints a key that differs from the stored one: the file wins, as a new version
                corrected = await fork_with_file_key(
                    session, question=known[n - 1][0], version=known[n - 1][1], raw=raws[n - 1], created_by=teacher_id
                )
                enter(draft, known[n - 1][0].id, corrected or known[n - 1][1].id, corrected is not None)
                continue
            outcome = await store_prepared(
                session,
                prepared=item,
                tenant_id=tenant_id,
                created_by=teacher_id,
                stable_code=f"PDF-{paper_code}-Q{n:03d}",
                rights_status="OWNED",
                provenance={
                    "document_version_id": str(registered.document_version.id),
                    "page_number": draft.page_number,
                    "label": draft.original_question_label,
                    "bbox": draft.bbox_json,
                },
                untrusted_text_layer=untrusted,
            )
            if outcome.ingested is None:
                skip(draft, outcome.skipped_reason or "NO_ANSWER")
                continue
            if untrusted and not outcome.ingested.created and stored_text_is_unreadable(outcome.ingested.version):
                skip(draft, "STORED_TEXT_UNREADABLE")  # found an identical, older copy stored from the broken text
                continue
            enter(draft, outcome.ingested.question.id, outcome.ingested.version.id, False)
        if not entries:
            raise _no_usable_question(skipped_items, len(drafts), solver.has_provider)

        if review:  # stored as drafts only: the teacher checks them, then confirms (`confirm_paper_draft`)
            for position, picture in skipped_pictures.items():  # what was left out, as the printed question's picture
                # one picture per call: identical pictures are one asset, so a batch would not say which is whose
                (asset_id,) = await store_figure_assets(
                    session, tenant_id=tenant_id, pngs=[picture], correlation_id=correlation_id
                )
                skipped_items[position] = replace(skipped_items[position], image_asset_id=str(asset_id))
            paper_draft = PaperDraft(
                tenant_id=tenant_id, teacher_id=teacher_id, teacher_membership_id=teacher_membership_id,
                title=title, subject_code=subject_code, grade_band=grade_band, duration_minutes=duration_minutes,
                class_id=class_id, starts_at=starts_at, due_at=due_at, paper_code=paper_code,
                entries=tuple(entries), skipped=tuple(skipped_items),
                expires_at=int(time.time()) + DRAFT_TTL_SECONDS,
            )  # fmt: skip
            return TeacherPaperDraftResult(
                token=sign_draft(paper_draft),
                draft=paper_draft,
                questions=tuple(await draft_views(session, paper_draft)),
            )
        return await _finish_paper(
            session, tenant_id=tenant_id, teacher_id=teacher_id,
            teacher_membership_id=teacher_membership_id, tenant_wide=tenant_wide,
            entries=entries, skipped=skipped_items,
            title=title, subject_code=subject_code, grade_band=grade_band, duration_minutes=duration_minutes,
            class_id=class_id, starts_at=starts_at, due_at=due_at, paper_code=paper_code,
            correlation_id=correlation_id, has_provider=solver.has_provider,
        )  # fmt: skip


def _no_usable_question(skipped: list[SkippedQuestion], total: int, has_provider: bool) -> TeacherPaperError:
    if skipped and all(s.reason.removesuffix("_NO_AI") in UNREADABLE_REASONS for s in skipped):
        return TeacherPaperError(
            "TEXT_UNREADABLE",
            "the formulas of this file cannot be read from its text and no AI read the page images"
            + ("" if has_provider else " (no AI key is configured)"),
        )
    return TeacherPaperError("NO_USABLE_QUESTION", f"none of the {total} questions has a key that could be confirmed")


async def _finish_paper(
    session: AsyncSession, *, tenant_id: uuid.UUID, teacher_id: uuid.UUID,
    teacher_membership_id: uuid.UUID, tenant_wide: bool, entries: list[DraftEntry],
    skipped: list[SkippedQuestion], title: str, subject_code: str, grade_band: str, duration_minutes: int,
    class_id: uuid.UUID | None, starts_at: datetime | None, due_at: datetime | None, paper_code: str,
    correlation_id: str, has_provider: bool,
) -> TeacherPaperResult:  # fmt: skip
    """Publish each stored question under the teacher's review decision, then the paper, then assign it."""
    items: list[tuple[uuid.UUID, Decimal]] = []
    reviews: list[KeyReview] = []
    skipped = list(skipped)
    for entry in entries:
        version_id = await _publish_for_paper(
            session, tenant_id=tenant_id, teacher_id=teacher_id, question_id=entry.question_id,
            version_id=entry.version_id, correlation_id=correlation_id,
            publish_new_version=entry.publish_new_version,
        )  # fmt: skip
        if version_id is None or any(v == version_id for v, _ in items):
            reason = "NOT_PUBLISHABLE" if version_id is None else "DUPLICATE"
            skipped.append(SkippedQuestion(entry.label, entry.section_code, reason))
            continue
        items.append((version_id, Decimal(entry.points)))
        info = await stored_key_review(session, version_id)
        reviews.append(
            KeyReview(
                position=len(items), label=entry.label, section_code=entry.section_code, item_type=entry.item_type,
                source=info["source"], confidence=info["confidence"], needs_review=info["needs_review"],
            )
        )  # fmt: skip
    if not items:
        raise _no_usable_question(skipped, len(entries) + len(skipped), has_provider)

    visibility_scope = "TENANT_PRIVATE" if tenant_wide else "TEACHER_PRIVATE"
    paper = await create_assessment(
        session, tenant_id=tenant_id, title=title, subject_code=subject_code, grade_band=grade_band,
        exam_type_code="TEACHER_PDF", rights_status="OWNED",
        visibility_scope=visibility_scope, owner_membership_id=teacher_membership_id,
    )  # fmt: skip
    try:
        await assemble_from_question_versions(
            session, paper.id, items=items, framework_code=FRAMEWORK_CODE,
            random_seed=int(paper_code[:8], 16), duration_seconds=duration_minutes * 60,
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
        skipped_question_count=len(skipped),
        key_review=tuple(reviews),
        skipped=tuple(skipped),
        duration_minutes=duration_minutes,
        share_code=paper.share_code,
    )


# --- reading the page before solving (Bước 2), the formulas of a Word file (Bước 5) --------------------------------


_LABEL_NUMBER = re.compile(r"(\d{1,3})")


def _file_settles(raw: RawQuestion) -> bool:
    """The file prints both a key that fits the question and a worked solution: a reading of the page is enough,
    no solve call is needed for it (the reading's own answer is still compared with the printed key)."""
    item_type = raw.item_type.upper()
    key = answer_schema_for(item_type, raw.source_answer, options=keyed_options(item_type, raw.options))
    return key is not None and bool((raw.source_solution or "").strip())


async def _readings_beforehand(
    *, solver: AiSolver, mime_type: str, raw_bytes: bytes, drafts: list[Any], raws: list[RawQuestion],
    indexes: list[int], untrusted: bool,
) -> dict[int, tuple[dict[str, Any], str]]:  # fmt: skip
    """index -> (reading, who read it) for the questions to solve, made before solving them:

    * a Word file: its equations, read by pandoc (`read_docx_formulas`), no AI at all;
    * a PDF: the pictures of the questions whose key and solution the file prints, `READ_BATCH` per AI call, instead
      of one call each. The questions without a printed key are still solved one by one (they need the solution)."""
    out: dict[int, tuple[dict[str, Any], str]] = {}
    if mime_type in WORD_MIME_TYPES:
        formulas = await asyncio.to_thread(read_docx_formulas, raw_bytes)
        for index in indexes:
            draft = drafts[index]
            number = _LABEL_NUMBER.search(str(draft.original_question_label or ""))
            if number is None:
                continue
            found = formulas.get((str(draft.section_code or ""), int(number.group(1)))) or formulas.get(
                ("", int(number.group(1)))
            )
            if found is not None:
                reading = {"stem_latex": found.stem_latex, "options_latex": list(found.options_latex), "answer": None}
                out[index] = (reading, "pandoc:docx")
        return out
    batch = [
        ReadItem(index=i, item_type=raws[i].item_type.upper(), stem_text=raws[i].stem_text,
                 option_count=len(raws[i].options), image_png=raws[i].image_png)
        for i in indexes
        if raws[i].image_png and _file_settles(raws[i])
    ]  # fmt: skip
    if batch and (untrusted or len(batch) > 1):
        out.update(await solver.read_many(batch))
    return out


# --- the teacher's review before publishing (Bước 4) ---------------------------------------------------------------

DRAFT_TTL_SECONDS = 24 * 3600
WORD_MIME_TYPES = frozenset({"application/vnd.openxmlformats-officedocument.wordprocessingml.document"})


@dataclass(frozen=True, slots=True)
class DraftEntry:
    """One stored question of a paper being reviewed: its version goes into the paper on confirmation."""

    position: int
    label: str | None
    section_code: str | None
    item_type: str
    points: str
    question_id: uuid.UUID
    version_id: uuid.UUID
    publish_new_version: bool = False


@dataclass(frozen=True, slots=True)
class PaperDraft:
    """What the teacher confirms. It travels signed (`sign_draft`): no table holds it, the questions themselves are
    DRAFT rows of the bank, and the signature binds it to the tenant and the teacher who uploaded the paper."""

    tenant_id: uuid.UUID
    teacher_id: uuid.UUID
    teacher_membership_id: uuid.UUID
    title: str
    subject_code: str
    grade_band: str
    duration_minutes: int
    class_id: uuid.UUID | None
    starts_at: datetime | None
    due_at: datetime | None
    paper_code: str
    entries: tuple[DraftEntry, ...]
    skipped: tuple[SkippedQuestion, ...]
    expires_at: int


@dataclass(frozen=True, slots=True)
class DraftQuestionView:
    """A question as the teacher reviews it, key included: the only screen that shows a key (the teacher's own
    paper, before it is published). Learners never get it."""

    position: int
    label: str | None
    section_code: str | None
    item_type: str
    points: str
    stem_text: str
    options: tuple[str, ...]
    answer: dict[str, Any]
    figure_asset_ids: tuple[str, ...]
    source: str
    confidence: str
    needs_review: bool


@dataclass(frozen=True, slots=True)
class TeacherPaperDraftResult:
    token: str
    draft: PaperDraft
    questions: tuple[DraftQuestionView, ...]


def _draft_payload(draft: PaperDraft) -> dict[str, Any]:
    def when(value: datetime | None) -> str | None:
        return None if value is None else value.isoformat()

    return {
        "t": str(draft.tenant_id), "u": str(draft.teacher_id), "m": str(draft.teacher_membership_id),
        "title": draft.title, "subject": draft.subject_code, "grade": draft.grade_band,
        "minutes": draft.duration_minutes, "class": None if draft.class_id is None else str(draft.class_id),
        "starts": when(draft.starts_at), "due": when(draft.due_at), "code": draft.paper_code,
        "entries": [
            [e.position, e.label, e.section_code, e.item_type, e.points, str(e.question_id), str(e.version_id),
             e.publish_new_version]
            for e in draft.entries
        ],
        "skipped": [[s.label, s.section_code, s.reason, s.image_asset_id] for s in draft.skipped],
        "exp": draft.expires_at,
    }  # fmt: skip


def _signature(body: str) -> str:
    key = get_settings().secret_key.encode("utf-8")
    return base64.urlsafe_b64encode(hmac.new(key, b"paper-draft:" + body.encode("ascii"), hashlib.sha256).digest())[
        :43
    ].decode("ascii")


def sign_draft(draft: PaperDraft) -> str:
    raw = json.dumps(_draft_payload(draft), separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    body = base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")
    return f"{body}.{_signature(body)}"


def open_draft(token: str, *, tenant_id: uuid.UUID, teacher_id: uuid.UUID) -> PaperDraft:
    """The draft the token carries, when it is intact, not expired, and the caller's own; else `TeacherPaperError`."""
    body, _, signature = (token or "").partition(".")
    if not body or not hmac.compare_digest(signature, _signature(body)):
        raise TeacherPaperError("DRAFT_INVALID", "the paper draft was altered or does not exist")
    data = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)).decode("utf-8"))
    if data["t"] != str(tenant_id) or data["u"] != str(teacher_id):
        raise TeacherPaperError("DRAFT_INVALID", "this paper draft belongs to another teacher")
    if int(data["exp"]) < int(time.time()):
        raise TeacherPaperError("DRAFT_EXPIRED", "the paper draft expired: upload the file again")

    def when(value: str | None) -> datetime | None:
        return None if value is None else datetime.fromisoformat(value)

    return PaperDraft(
        tenant_id=tenant_id, teacher_id=teacher_id, teacher_membership_id=uuid.UUID(data["m"]),
        title=data["title"], subject_code=data["subject"], grade_band=data["grade"],
        duration_minutes=int(data["minutes"]), class_id=None if data["class"] is None else uuid.UUID(data["class"]),
        starts_at=when(data["starts"]), due_at=when(data["due"]), paper_code=data["code"],
        entries=tuple(
            DraftEntry(int(p), label, section, item_type, points, uuid.UUID(q), uuid.UUID(v), bool(new))
            for p, label, section, item_type, points, q, v, new in data["entries"]
        ),
        skipped=tuple(SkippedQuestion(*item[:3], *item[3:4]) for item in data["skipped"]),  # older tokens: 3 fields
        expires_at=int(data["exp"]),
    )  # fmt: skip


def _media_ids(stem: Any) -> tuple[str, ...]:
    media = stem.get("media") if isinstance(stem, dict) else None
    return tuple(str(m["asset_id"]) for m in media or () if isinstance(m, dict) and m.get("asset_id"))


async def draft_views(session: AsyncSession, draft: PaperDraft) -> list[DraftQuestionView]:
    views = []
    for entry in draft.entries:
        version = await get_question_version(session, entry.version_id)
        if version is None:
            raise TeacherPaperError("DRAFT_INVALID", f"question {entry.position} of the draft no longer exists")
        info = await stored_key_review(session, entry.version_id)
        views.append(
            DraftQuestionView(
                position=entry.position, label=entry.label, section_code=entry.section_code,
                item_type=entry.item_type, points=entry.points,
                stem_text=str((version.stem or {}).get("text") or ""),
                options=tuple(str(o.get("text") or "") for o in version.options if isinstance(o, dict)),
                answer=await version_answer_schema(session, entry.version_id),
                figure_asset_ids=_media_ids(version.stem), source=info["source"], confidence=info["confidence"],
                needs_review=info["needs_review"],
            )
        )  # fmt: skip
    return views


async def get_paper_draft(*, token: str, tenant_id: uuid.UUID, teacher_id: uuid.UUID) -> TeacherPaperDraftResult:
    draft = open_draft(token, tenant_id=tenant_id, teacher_id=teacher_id)
    async with tenant_transaction(tenant_id, role=DbRole.APP_RW) as session:
        return TeacherPaperDraftResult(token=token, draft=draft, questions=tuple(await draft_views(session, draft)))


async def edit_draft_question(
    *, token: str, tenant_id: uuid.UUID, teacher_id: uuid.UUID, position: int, stem_text: str,
    options: list[str], answer: Any,
) -> TeacherPaperDraftResult:  # fmt: skip
    """The teacher corrects one question (a formula the reading got wrong, a key): a new draft question replaces it
    in the paper (the first draft stays in the bank, unused). Validated like any question (`create_question`)."""
    draft = open_draft(token, tenant_id=tenant_id, teacher_id=teacher_id)
    entry = next((e for e in draft.entries if e.position == position), None)
    if entry is None:
        raise TeacherPaperError("DRAFT_QUESTION_NOT_FOUND", f"the draft has no question {position}")
    item_type = entry.item_type.upper()
    keys = "abcd" if item_type == "CLUSTER_TRUE_FALSE" else "ABCDEFGH"
    keyed = tuple((keys[i], text.strip()) for i, text in enumerate(options) if text.strip())
    schema = answer_schema_for(item_type, answer, options=keyed, max_points=float(entry.points))
    if schema is None:
        raise TeacherPaperError("INVALID_ANSWER", f"{answer!r} is not an answer of a {item_type} question")
    async with tenant_transaction(tenant_id, role=DbRole.APP_RW) as session:
        old = await get_question_version(session, entry.version_id)
        media = list((old.stem or {}).get("media") or []) if old is not None else []
        try:
            question, version = await create_question(
                session, tenant_id=tenant_id, created_by=teacher_id,
                stable_code=f"PDF-{draft.paper_code}-Q{position:03d}-E{time.time_ns() % 10**12}",
                item_type=item_type, stem_text=stem_text.strip(), answer_schema=schema,
                options=tuple(OptionInput(key=k, text=t) for k, t in keyed),
                rationale={"answer_source": "TEACHER", "key_confidence": "TEACHER", "needs_review": False,
                           "edited_from_version_id": str(entry.version_id)},
                rights_status="OWNED", asset_ids=[uuid.UUID(i) for i in _media_ids(old.stem if old else {})],
                stem_media=media,
            )  # fmt: skip
        except (QuestionValidationFailedError, QuestionConflictError, ValueError) as exc:
            raise TeacherPaperError("INVALID_QUESTION", str(exc)) from exc
        changed = replace(entry, question_id=question.id, version_id=version.id, publish_new_version=False)
        new_draft = replace(
            draft,
            entries=tuple(changed if e.position == position else e for e in draft.entries),
            expires_at=int(time.time()) + DRAFT_TTL_SECONDS,
        )
        return TeacherPaperDraftResult(
            token=sign_draft(new_draft), draft=new_draft, questions=tuple(await draft_views(session, new_draft))
        )


async def confirm_paper_draft(
    *, token: str, tenant_id: uuid.UUID, teacher_id: uuid.UUID, tenant_wide: bool, correlation_id: str,
    has_provider: bool = True,
) -> TeacherPaperResult:  # fmt: skip
    """The teacher confirms the reviewed paper: its questions are published, the paper too, and it is assigned."""
    draft = open_draft(token, tenant_id=tenant_id, teacher_id=teacher_id)
    async with tenant_transaction(tenant_id, role=DbRole.APP_RW) as session:
        if (
            draft.class_id is not None
            and not tenant_wide
            and not await can_manage_class(
                session, tenant_id=tenant_id, class_id=draft.class_id, membership_id=draft.teacher_membership_id
            )
        ):
            raise AssessmentNotFoundError(f"class {draft.class_id} not found in tenant")
        return await _finish_paper(
            session, tenant_id=tenant_id, teacher_id=teacher_id,
            teacher_membership_id=draft.teacher_membership_id, tenant_wide=tenant_wide,
            entries=list(draft.entries),
            skipped=list(draft.skipped), title=draft.title, subject_code=draft.subject_code,
            grade_band=draft.grade_band, duration_minutes=draft.duration_minutes, class_id=draft.class_id,
            starts_at=draft.starts_at, due_at=draft.due_at, paper_code=draft.paper_code,
            correlation_id=correlation_id, has_provider=has_provider,
        )  # fmt: skip
