"""Assessment framework and blueprint contracts (module C03).

Only stdlib, pydantic, and ``app.contracts.enums`` may be imported here.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from app.contracts.enums import QuestionItemType

# A section code is an upper-case identifier that fits `assessment_items.section_code VARCHAR(30)`. Known codes:
#   THPTQG 2025+   PART_I_MCQ, PART_II_TF4, PART_III_SHORT, PART_IV_ESSAY
#   languages      LISTENING, READING, WRITING, SPEAKING (one per skill), WRITING_TASK_1 / WRITING_TASK_2 (IELTS),
#                  and finer parts of a vendor format (TOEIC_P1 .. TOEIC_P7) when a paper needs them.
# Which sections a paper has is decided by its framework version, not by this type (GĐ 2A: no hard-coded list).
SectionCode = Annotated[str, StringConstraints(pattern=r"^[A-Z][A-Z0-9_]{1,29}$")]
THPTQG_SECTION_CODES = ("PART_I_MCQ", "PART_II_TF4", "PART_III_SHORT", "PART_IV_ESSAY")
LANGUAGE_SECTION_CODES = ("LISTENING", "READING", "WRITING", "SPEAKING", "WRITING_TASK_1", "WRITING_TASK_2")
CognitiveLevel = Literal["NB", "TH", "VD", "VDC"]


class SectionSpecContract(BaseModel):
    """Specification of a single exam section.

    A THPTQG section has one item type. A language section (IELTS Listening, TOEIC Reading) mixes several: it lists
    them in `allowed_item_types` (which then includes `item_type`, the section's main type)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    section_code: SectionCode
    item_type: QuestionItemType
    question_count: int
    points_per_question: Decimal
    allowed_item_types: tuple[QuestionItemType, ...] = ()

    @model_validator(mode="after")
    def _main_type_is_allowed(self) -> SectionSpecContract:
        if self.allowed_item_types and self.item_type not in self.allowed_item_types:
            raise ValueError(f"item_type {self.item_type} must be one of allowed_item_types")
        return self

    @property
    def item_types(self) -> tuple[QuestionItemType, ...]:
        """Every item type the section may hold."""
        return self.allowed_item_types or (self.item_type,)

    @property
    def section_points(self) -> Decimal:
        return (Decimal(self.question_count) * self.points_per_question).quantize(Decimal("0.01"))


class FrameworkSpecContract(BaseModel):
    """Canonical assessment framework specification (e.g. THPTQG 2025+ Math or Physics)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    framework_code: str = Field(min_length=1)
    subject_code: str = Field(min_length=1)
    duration_seconds: int = Field(gt=0)
    total_questions: int = Field(gt=0)
    total_points: Decimal = Decimal("10.00")
    sections: tuple[SectionSpecContract, ...]


class BlueprintMatrixCell(BaseModel):
    """One cell in a blueprint requirement matrix (topic x cognitive level x item type)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    taxonomy_node_code: str = Field(min_length=1)
    cognitive_level: CognitiveLevel
    item_type: QuestionItemType
    required_count: int = Field(ge=0)


class BlueprintContract(BaseModel):
    """Candidate exam blueprint to be validated against a framework and checked for shortages."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    framework_code: str = "THPTQG_2025"
    subject_code: str
    duration_seconds: int
    total_points: Decimal = Decimal("10.00")
    sections: tuple[SectionSpecContract, ...]
    matrix_cells: tuple[BlueprintMatrixCell, ...] = ()


class BlueprintValidationError(BaseModel):
    """Structured validation error returned by ``validate_blueprint``."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    code: str
    message: str
    field: str | None = None


class ShortageCell(BaseModel):
    """Shortage count for a single matrix cell."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    taxonomy_node_code: str
    cognitive_level: CognitiveLevel
    item_type: QuestionItemType
    required_count: int
    available_count: int
    shortage_count: int


class ShortageReport(BaseModel):
    """Aggregated question bank shortage report for a blueprint."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    total_required: int
    total_available_matched: int
    total_shortage: int
    has_shortage: bool
    shortages: tuple[ShortageCell, ...]
