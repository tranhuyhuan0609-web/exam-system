"""C01 bulk import: the questions read from an Excel / Word / text template (A05 `parse_bulk_import_file`) go into the
tenant's bank, with no AI call.

* `preview_bulk_import` (read only): every question of the file with its errors, the V11.3 authoring rules on top of
  the file's own (`validate_question_draft`: four options a..d for a true / false cluster, a plain number of at most
  4 characters for a short answer, ...), and whether the bank (or an earlier line of the file) already holds it, by
  the A08 content hash;
* `confirm_bulk_import`: the questions the author kept (possibly corrected in the preview) are checked again, never
  trusted, and stored as DRAFTs through `ingest_question` (dedup on the content hash: an existing question is
  reported, not copied). With `submit_for_review` each new version also gets an OPEN review task in the
  `bulk-import` queue, ready for A09.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.dedup.public import compute_question_hashes
from app.modules.parsers.public import ParsedImportQuestion
from app.modules.questions.internal.authoring import (
    DifficultyLevel,
    QuestionAuthoringError,
    QuestionDraft,
    QuestionItemType,
    QuestionOptionDraft,
    validate_question_draft,
)
from app.modules.questions.internal.service import (
    DEFAULT_MAX_NUMERIC_CHARS,
    OptionInput,
    QuestionConflictError,
    QuestionNotFoundError,
    QuestionValidationFailedError,
    find_question_by_content,
    ingest_question,
)
from app.modules.review.public import ReviewConflictError, create_review_task

IMPORT_RIGHTS = frozenset({"OWNED", "LICENSED", "ALLOWED_DERIVATIVE", "PENDING_REVIEW"})
REVIEW_QUEUE = "bulk-import"
DIFFICULTIES = ("NB", "TH", "VD", "VDC")


@dataclass(frozen=True, slots=True)
class BulkImportItem:
    """A question as the preview shows it and the confirmation sends it back (`answer_schema` is the C01 one)."""

    label: str
    item_type: str
    stem_text: str
    options: tuple[tuple[str, str], ...]
    answer_schema: Mapping[str, Any] | None
    difficulty_level: str
    explanation: str = ""


@dataclass(frozen=True, slots=True)
class BulkImportPreviewItem:
    index: int
    item: BulkImportItem
    content_hash: str
    errors: tuple[str, ...]
    warnings: tuple[str, ...]
    duplicate_question_id: uuid.UUID | None  # the bank already holds this question
    duplicate_of_index: int | None  # an earlier question of the same file

    @property
    def importable(self) -> bool:
        return not self.errors and self.duplicate_question_id is None and self.duplicate_of_index is None


@dataclass(frozen=True, slots=True)
class BulkImportResult:
    created_question_ids: tuple[uuid.UUID, ...]
    duplicate_question_ids: tuple[uuid.UUID, ...]
    rejected: tuple[tuple[str, str], ...]  # (label, reason)
    review_task_ids: tuple[uuid.UUID, ...] = field(default_factory=tuple)


def item_from_parsed(parsed: ParsedImportQuestion, default_difficulty: str) -> BulkImportItem:
    return BulkImportItem(
        label=parsed.label,
        item_type=parsed.item_type,
        stem_text=parsed.stem_text,
        options=tuple(parsed.keyed_options()),
        answer_schema=parsed.answer_schema(),
        difficulty_level=parsed.difficulty_level or default_difficulty,
        explanation=parsed.explanation,
    )


def authoring_problem(item: BulkImportItem) -> str | None:
    """The V11.3 rule the question breaks (as the bank would refuse it), or None."""
    if item.answer_schema is None:
        return "Câu hỏi chưa có đáp án hợp lệ."
    if item.difficulty_level not in DIFFICULTIES:
        return f"Mức độ {item.difficulty_level!r} không hợp lệ (NB, TH, VD, VDC)."
    try:
        validate_question_draft(
            QuestionDraft(
                item_type=QuestionItemType(item.item_type),
                difficulty_level=DifficultyLevel(item.difficulty_level),
                stem_text=item.stem_text,
                options=tuple(QuestionOptionDraft(label=k, content_text=t) for k, t in item.options),
                answer_schema=dict(item.answer_schema),
                max_short_numeric_chars=DEFAULT_MAX_NUMERIC_CHARS,
            )
        )
    except (QuestionAuthoringError, ValueError) as exc:
        return f"{getattr(exc, 'code', 'INVALID_QUESTION')}: {exc}"
    return None


def _hash(item: BulkImportItem) -> str:
    return compute_question_hashes(item.stem_text.strip(), [t for _, t in item.options]).content_hash


async def preview_bulk_import(
    session: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    parsed: Sequence[ParsedImportQuestion],
    default_difficulty: str = "TH",
) -> list[BulkImportPreviewItem]:
    """Every question with its problems and duplicates. Reads only (a short transaction is enough)."""
    out: list[BulkImportPreviewItem] = []
    seen: dict[str, int] = {}
    for index, question in enumerate(parsed):
        item = item_from_parsed(question, default_difficulty)
        errors = list(question.errors)
        if not errors and (problem := authoring_problem(item)):
            errors.append(problem)
        content_hash = _hash(item)
        duplicate_id = None
        earlier = seen.get(content_hash)
        if not errors and earlier is None:
            found = await find_question_by_content(
                session,
                tenant_id=tenant_id,
                stem_text=item.stem_text.strip(),
                options=tuple(OptionInput(key=k, text=t) for k, t in item.options),
            )
            duplicate_id = None if found is None else found[0].id
        seen.setdefault(content_hash, index)
        out.append(
            BulkImportPreviewItem(
                index=index,
                item=item,
                content_hash=content_hash,
                errors=tuple(errors),
                warnings=tuple(question.warnings),
                duplicate_question_id=duplicate_id,
                duplicate_of_index=earlier,
            )
        )
    return out


async def confirm_bulk_import(
    session: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    created_by: uuid.UUID,
    items: Sequence[BulkImportItem],
    rights_status: str = "PENDING_REVIEW",
    taxonomy_node_id: uuid.UUID | None = None,
    exam_framework_tags: Sequence[str] = ("SGK_KNTT",),
    submit_for_review: bool = False,
) -> BulkImportResult:
    """Store the kept questions as DRAFTs of the tenant's bank (all in the caller's transaction)."""
    if rights_status not in IMPORT_RIGHTS:
        raise QuestionValidationFailedError("INVALID_RIGHTS_STATUS", f"rights_status must be one of {IMPORT_RIGHTS}")
    created: list[uuid.UUID] = []
    duplicates: list[uuid.UUID] = []
    rejected: list[tuple[str, str]] = []
    tasks: list[uuid.UUID] = []
    for item in items:
        if problem := authoring_problem(item):
            rejected.append((item.label, problem))
            continue
        assert item.answer_schema is not None
        rationale: dict[str, Any] = {"answer_source": "IMPORT_FILE", "ai_solved": False}
        if item.explanation.strip():
            rationale["solution_steps"] = item.explanation.strip()
        try:
            ingested = await ingest_question(
                session,
                tenant_id=tenant_id,
                created_by=created_by,
                stable_code=f"IMP-{_hash(item)[:16].upper()}",
                item_type=item.item_type,
                stem_text=item.stem_text.strip(),
                answer_schema=item.answer_schema,
                options=tuple(OptionInput(key=k, text=t) for k, t in item.options),
                difficulty_level=item.difficulty_level,
                rationale=rationale,
                primary_taxonomy_node_id=taxonomy_node_id,
                exam_framework_tags=exam_framework_tags,
                rights_status=rights_status,
            )
        except QuestionValidationFailedError as exc:
            rejected.append((item.label, f"{exc.code}: {exc}"))
            continue
        except QuestionNotFoundError:  # the topic is not visible to the tenant: the whole batch is wrong
            raise
        except QuestionConflictError as exc:
            rejected.append((item.label, f"{exc.code}: {exc}"))
            continue
        if not ingested.created:
            duplicates.append(ingested.question.id)
            continue
        created.append(ingested.question.id)
        if submit_for_review:
            try:
                task = await create_review_task(
                    session,
                    tenant_id=tenant_id,
                    entity_type="QUESTION_VERSION",
                    entity_id=ingested.version.id,
                    queue_name=REVIEW_QUEUE,
                )
            except ReviewConflictError:
                continue
            tasks.append(task.id)
    return BulkImportResult(
        created_question_ids=tuple(created),
        duplicate_question_ids=tuple(dict.fromkeys(duplicates)),
        rejected=tuple(rejected),
        review_task_ids=tuple(tasks),
    )
