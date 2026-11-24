"""Student custom practice / exam builder contracts (D03 + C04): one matrix shape for every source.

`ExamMatrixSpec` is the single input of the matrix assembler, whatever produced it:

* `RANDOM_BY_TOPIC`: the server compiles counts + a difficulty mix into cells;
* `CUSTOM_MATRIX`: the learner fills the cells by hand on the trimmed curriculum tree;
* `IMAGE_MATRIX_IMPORT` (phase 2): a vision model reads a school's matrix table into `ParsedMatrixPreview`, the
  learner confirms it, and its resolved `spec` goes through the very same assembler.

Only stdlib, pydantic and `app.contracts.*` may be imported here (contracts-are-leaf).
"""

from __future__ import annotations

from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.contracts.blueprints import CognitiveLevel
from app.contracts.delivery import SanitizedQuestionContract

StudentExamKind = Literal["LESSON_DRILL", "MIDTERM_PREP", "FINAL_PREP"]
MatrixSource = Literal["RANDOM_BY_TOPIC", "CUSTOM_MATRIX", "IMAGE_MATRIX_IMPORT"]
FillPolicy = Literal["STRICT", "RELAXED"]
PracticeDeliveryMode = Literal["PRACTICE", "TIMED"]
# Auto-gradable types only: an ESSAY cannot be graded in practice, so a learner-built paper never holds one.
StudentItemType = Literal["SINGLE_CHOICE", "CLUSTER_TRUE_FALSE", "SHORT_NUMERIC"]

MAX_CELL_QUESTIONS = 50
MAX_PAPER_QUESTIONS = 100
MAX_MATRIX_CELLS = 120


class MatrixCellSpec(BaseModel):
    """One cell: `count` questions of `item_type` at `difficulty_level` from a lesson (optionally one skill of it).

    A cell names its lesson by id, or (image import, before resolution) by the text read off the picture in
    `lesson_match`. `skill_node_id` narrows the cell to one "dạng" (taxonomy SKILL) of the lesson.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    lesson_node_id: UUID | None = None
    skill_node_id: UUID | None = None
    lesson_match: str | None = Field(default=None, min_length=1, max_length=255)
    item_type: StudentItemType
    difficulty_level: CognitiveLevel
    count: int = Field(ge=1, le=MAX_CELL_QUESTIONS)

    @model_validator(mode="after")
    def _names_a_lesson(self) -> MatrixCellSpec:
        if self.lesson_node_id is None and self.lesson_match is None:
            raise ValueError("a cell names its lesson: lesson_node_id or lesson_match")
        if self.skill_node_id is not None and self.lesson_node_id is None:
            raise ValueError("a skill cell needs its lesson_node_id")
        return self

    @property
    def is_resolved(self) -> bool:
        return self.lesson_node_id is not None


class ExamMatrixSpec(BaseModel):
    """A whole paper as cells, on one curriculum version, within the lessons up to `cutoff_lesson_id`."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    source: MatrixSource
    curriculum_version_id: UUID
    cutoff_lesson_id: UUID | None = None
    cells: tuple[MatrixCellSpec, ...] = Field(min_length=1, max_length=MAX_MATRIX_CELLS)
    fill_policy: FillPolicy = "STRICT"

    @model_validator(mode="after")
    def _bounded(self) -> ExamMatrixSpec:
        if self.total_questions > MAX_PAPER_QUESTIONS:
            raise ValueError(f"a paper holds at most {MAX_PAPER_QUESTIONS} questions")
        return self

    @property
    def total_questions(self) -> int:
        return sum(c.count for c in self.cells)

    @property
    def is_resolved(self) -> bool:
        return all(c.is_resolved for c in self.cells)


class DifficultyMix(BaseModel):
    """Relative weights of the four cognitive levels; the default is balanced."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    NB: int = Field(default=1, ge=0, le=100)
    TH: int = Field(default=1, ge=0, le=100)
    VD: int = Field(default=1, ge=0, le=100)
    VDC: int = Field(default=1, ge=0, le=100)

    @model_validator(mode="after")
    def _not_empty(self) -> DifficultyMix:
        if self.NB + self.TH + self.VD + self.VDC <= 0:
            raise ValueError("at least one difficulty level needs a positive weight")
        return self


class RandomByTopicOptions(BaseModel):
    """Counts per item type (a GDPT 2018 preset or custom), a difficulty mix, and the lessons/skills to cover."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    single_choice_count: int = Field(default=0, ge=0, le=MAX_PAPER_QUESTIONS)
    true_false_count: int = Field(default=0, ge=0, le=MAX_PAPER_QUESTIONS)
    short_numeric_count: int = Field(default=0, ge=0, le=MAX_PAPER_QUESTIONS)
    difficulty_mix: DifficultyMix = DifficultyMix()
    # Empty: every lesson of the scope. Skills narrow further (only questions of those skills).
    lesson_node_ids: tuple[UUID, ...] = ()
    skill_node_ids: tuple[UUID, ...] = ()

    @model_validator(mode="after")
    def _bounded(self) -> RandomByTopicOptions:
        total = self.total_questions
        if total < 1 or total > MAX_PAPER_QUESTIONS:
            raise ValueError(f"a paper holds 1..{MAX_PAPER_QUESTIONS} questions")
        return self

    @property
    def total_questions(self) -> int:
        return self.single_choice_count + self.true_false_count + self.short_numeric_count

    def counts_by_type(self) -> dict[str, int]:
        return {
            "SINGLE_CHOICE": self.single_choice_count,
            "CLUSTER_TRUE_FALSE": self.true_false_count,
            "SHORT_NUMERIC": self.short_numeric_count,
        }


class StudentPracticeBlueprintRequest(BaseModel):
    """What the learner asks for on /luyen-de: the kind, the scope, how the structure is chosen, and how to sit it."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    exam_kind: StudentExamKind
    source: MatrixSource
    curriculum_version_id: UUID
    # LESSON_DRILL: the chosen lessons. MIDTERM_PREP / FINAL_PREP: everything up to the cutoff (None: whole version).
    lesson_node_ids: tuple[UUID, ...] = ()
    cutoff_lesson_id: UUID | None = None
    random: RandomByTopicOptions | None = None
    matrix: ExamMatrixSpec | None = None
    fill_policy: FillPolicy | None = None
    delivery: PracticeDeliveryMode = "PRACTICE"
    duration_minutes: int | None = Field(default=None, ge=5, le=240)
    seed: int | None = Field(default=None, ge=0, le=2**31 - 1)
    title: str | None = Field(default=None, min_length=1, max_length=200)

    @model_validator(mode="after")
    def _consistent(self) -> StudentPracticeBlueprintRequest:
        if self.exam_kind == "LESSON_DRILL" and not self.lesson_node_ids:
            raise ValueError("LESSON_DRILL needs at least one lesson")
        if self.exam_kind == "LESSON_DRILL" and self.cutoff_lesson_id is not None:
            raise ValueError("LESSON_DRILL picks lessons; the cutoff belongs to MIDTERM_PREP / FINAL_PREP")
        if self.source == "RANDOM_BY_TOPIC":
            if self.random is None or self.matrix is not None:
                raise ValueError("RANDOM_BY_TOPIC takes `random` and no `matrix`")
        else:
            if self.matrix is None or self.random is not None:
                raise ValueError(f"{self.source} takes `matrix` and no `random`")
            if self.matrix.source != self.source:
                raise ValueError("matrix.source must match the request source")
            if self.matrix.curriculum_version_id != self.curriculum_version_id:
                raise ValueError("matrix.curriculum_version_id must match the request")
            if not self.matrix.is_resolved:
                raise ValueError("every matrix cell must name a lesson_node_id before generating")
        if self.delivery == "PRACTICE" and self.duration_minutes is not None:
            raise ValueError("duration_minutes applies to TIMED delivery only")
        return self

    @property
    def effective_fill_policy(self) -> FillPolicy:
        """Explicit choice first; otherwise random papers may substitute, hand-made matrices must be exact."""
        if self.fill_policy is not None:
            return self.fill_policy
        if self.matrix is not None:
            return self.matrix.fill_policy
        return "RELAXED"


class CellShortageContract(BaseModel):
    """A cell the pool cannot fill exactly."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    cell_key: str
    lesson_node_id: UUID | None
    skill_node_id: UUID | None
    item_type: str
    difficulty_level: str
    required: int
    selected: int
    available: int


class CellSubstitutionContract(BaseModel):
    """A question taken outside its cell under the RELAXED policy, and why."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    cell_key: str
    question_version_id: UUID
    reason: Literal["NEIGHBOUR_DIFFICULTY", "OTHER_SKILL_SAME_LESSON", "OTHER_LESSON_IN_SCOPE"]


class ParsedMatrixRow(BaseModel):
    """One row read off a matrix picture, with how sure the reader is about the lesson it matched."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    raw_label: str = Field(min_length=1, max_length=500)
    lesson_node_id: UUID | None = None
    match_confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    item_type: StudentItemType
    difficulty_level: CognitiveLevel
    count: int = Field(ge=1, le=MAX_CELL_QUESTIONS)


class ParsedMatrixPreview(BaseModel):
    """Phase 2: what the vision step understood, for the learner to confirm before `spec` is assembled."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    source: Literal["IMAGE_MATRIX_IMPORT"] = "IMAGE_MATRIX_IMPORT"
    curriculum_version_id: UUID
    rows: tuple[ParsedMatrixRow, ...] = ()
    unresolved_rows: tuple[ParsedMatrixRow, ...] = ()
    warnings: tuple[str, ...] = ()
    spec: ExamMatrixSpec | None = None


class PracticePaperItemMeta(BaseModel):
    """What the learner may know about where a question of their paper came from (never its answer)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    question_version_id: UUID
    cell_key: str
    difficulty_level: str
    lesson_node_id: UUID | None = None
    skill_node_id: UUID | None = None
    substitution_reason: str | None = None


class PracticePaperContract(BaseModel):
    """A learner-built practice paper: answer-free questions (allowlisted like an exam paper) plus the build report."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    practice_session_id: UUID
    status: str
    immediate_feedback: bool
    exam_kind: StudentExamKind
    source: MatrixSource
    title: str
    seed: int
    questions: tuple[SanitizedQuestionContract, ...]
    items: tuple[PracticePaperItemMeta, ...]
    shortfalls: tuple[CellShortageContract, ...] = ()
    warnings: tuple[str, ...] = ()
