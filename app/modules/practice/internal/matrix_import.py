"""Phase 2 seam: a picture of a school's exam matrix -> `ParsedMatrixPreview` -> the one matrix assembler.

The pipeline is fixed now so phase 2 only plugs a reader in front of it:

1. `MatrixImageReader.read` (phase 2: a vision model, called with NO database transaction open) turns the picture into
   `ParsedMatrixRow`s: the row label as printed ("Bài 4. Hàm số bậc hai", "Chương 2 - Bài 3"), item type, level, count.
2. `resolve_rows` (pure, here today) matches every label to a lesson of the chosen curriculum version within the
   learner's scope, with a confidence; rows it cannot place are returned as `unresolved_rows` for the learner to fix.
3. The learner confirms; `preview.spec` (source IMAGE_MATRIX_IMPORT, every cell with a `lesson_node_id`) goes to
   `/practice-blueprints/generate` exactly like a hand-made CUSTOM_MATRIX.

Nothing after step 1 changes when the reader arrives: the assembler never sees where a matrix came from.
"""

from __future__ import annotations

import re
import unicodedata
import uuid
from collections.abc import Sequence
from typing import Protocol

from app.contracts.practice_blueprint import (
    MAX_CELL_QUESTIONS,
    ExamMatrixSpec,
    FillPolicy,
    MatrixCellSpec,
    ParsedMatrixPreview,
    ParsedMatrixRow,
)
from app.modules.practice.internal.blueprint import CurriculumNodeLite, ordered_chapters

MIN_CONFIDENCE = 0.6


class MatrixImageReader(Protocol):
    """Reads matrix rows off a picture. Implementations must not hold a DB transaction while they work."""

    async def read(self, image: bytes, *, mime_type: str, curriculum_hint: str) -> Sequence[ParsedMatrixRow]: ...


def _fold(text: str) -> str:
    text = unicodedata.normalize("NFD", text.replace("đ", "d").replace("Đ", "D"))
    text = "".join(ch for ch in text if unicodedata.category(ch) != "Mn")
    return re.sub(r"\s+", " ", re.sub(r"[^0-9a-z]+", " ", text.casefold())).strip()


_LESSON_NO = re.compile(r"\b(?:bai|b)\s*(\d+)\b")
_CHAPTER_NO = re.compile(r"\b(?:chuong|ch|c)\s*(\d+)\b")


def _numbers(code: str) -> tuple[int | None, int | None]:
    """(chapter, lesson) numbers from a seeded code such as `c2.b4`."""
    m = re.fullmatch(r"c(\d+)(?:\.b(\d+))?", code.strip().lower())
    if not m:
        return None, None
    return int(m.group(1)), int(m.group(2)) if m.group(2) else None


def match_lesson(
    label: str, nodes: Sequence[CurriculumNodeLite], scope: Sequence[uuid.UUID] = ()
) -> tuple[uuid.UUID | None, float]:
    """The lesson a printed row label names, and how sure the match is (0 when none).

    A lesson number ("Bài 4") is decisive in the KNTT numbering (lessons are numbered across the whole book); a
    chapter number alone is not a lesson. Otherwise the folded title words decide (share of the title's words found).
    """
    folded = _fold(label)
    allowed = set(scope)
    lessons = [
        (lesson, chapter)
        for chapter in ordered_chapters(nodes)
        for lesson in chapter.lessons
        if not allowed or lesson.id in allowed
    ]
    lesson_no = _LESSON_NO.search(folded)
    chapter_no = _CHAPTER_NO.search(folded)
    if lesson_no:
        wanted = int(lesson_no.group(1))
        hits = [lesson for lesson, _ in lessons if _numbers(lesson.code)[1] == wanted]
        if not hits:
            hits = [lesson for lesson, _ in lessons if re.search(rf"\bbai {wanted}\b", _fold(lesson.title))]
        if chapter_no and len(hits) > 1:
            hits = [h for h in hits if _numbers(h.code)[0] == int(chapter_no.group(1))]
        if len(hits) == 1:
            return hits[0].id, 0.95
    best: tuple[uuid.UUID | None, float] = (None, 0.0)
    label_words = set(folded.split())
    for lesson, _ in lessons:
        title_words = [w for w in _fold(re.sub(r"^Bài\s*\d+\s*[:.\-]?", "", lesson.title)).split() if len(w) > 1]
        if not title_words:
            continue
        score = sum(1 for w in title_words if w in label_words) / len(title_words)
        if score > best[1]:
            best = (lesson.id, round(score * 0.9, 3))
    return best


def resolve_rows(
    *,
    curriculum_version_id: uuid.UUID,
    rows: Sequence[ParsedMatrixRow],
    nodes: Sequence[CurriculumNodeLite],
    scope: Sequence[uuid.UUID] = (),
    cutoff_lesson_id: uuid.UUID | None = None,
    fill_policy: FillPolicy = "STRICT",
) -> ParsedMatrixPreview:
    """Place every row on a lesson; the confident ones become the cells of `spec` (merged per lesson/type/level)."""
    resolved: list[ParsedMatrixRow] = []
    unresolved: list[ParsedMatrixRow] = []
    warnings: list[str] = []
    for row in rows:
        lesson_id, confidence = (
            (row.lesson_node_id, max(row.match_confidence, 1.0 if row.lesson_node_id else 0.0))
            if row.lesson_node_id is not None
            else match_lesson(row.raw_label, nodes, scope)
        )
        placed = row.model_copy(update={"lesson_node_id": lesson_id, "match_confidence": confidence})
        if lesson_id is not None and confidence >= MIN_CONFIDENCE and (not scope or lesson_id in set(scope)):
            resolved.append(placed)
        else:
            unresolved.append(placed.model_copy(update={"lesson_node_id": None}))
            warnings.append(f"Chưa xác định được bài cho dòng: {row.raw_label!r}")

    merged: dict[tuple[uuid.UUID, str, str], int] = {}
    for row in resolved:
        assert row.lesson_node_id is not None
        key = (row.lesson_node_id, row.item_type, row.difficulty_level)
        merged[key] = merged.get(key, 0) + row.count
    for key, count in merged.items():
        if count > MAX_CELL_QUESTIONS:
            merged[key] = MAX_CELL_QUESTIONS
            warnings.append(f"Một ô có {count} câu, giới hạn {MAX_CELL_QUESTIONS} câu mỗi ô")
    spec = None
    if merged:
        spec = ExamMatrixSpec(
            source="IMAGE_MATRIX_IMPORT",
            curriculum_version_id=curriculum_version_id,
            cutoff_lesson_id=cutoff_lesson_id,
            fill_policy=fill_policy,
            cells=tuple(
                MatrixCellSpec(lesson_node_id=lesson, item_type=item_type, difficulty_level=level, count=count)  # type: ignore[arg-type]
                for (lesson, item_type, level), count in merged.items()
            ),
        )
    return ParsedMatrixPreview(
        curriculum_version_id=curriculum_version_id,
        rows=tuple(resolved),
        unresolved_rows=tuple(unresolved),
        warnings=tuple(warnings),
        spec=spec,
    )
