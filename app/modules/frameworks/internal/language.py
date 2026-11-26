"""GĐ 2A: assessment frameworks of the language verticals (C03), pure data + one idempotent seed.

* EN_THPT       Tiếng Anh THPT (kỳ thi tốt nghiệp từ 2025): 40 câu trắc nghiệm, 50 phút, 0,25 điểm/câu = 10 điểm.
* IELTS_ACADEMIC  Listening (40 câu, 30 phút) and Reading (40 câu, 60 phút): 1 raw mark per question, converted to a
                band with the conversion tables below; Writing: Task 1 + Task 2 (60 phút), scored by rubric traits
                (TA/CC/LR/GRA, 0.0-9.0), Task 2 counting double. Speaking is not delivered online yet (no item type).
* TOEIC_LR      Listening (100 câu, 45 phút) and Reading (100 câu, 75 phút): raw marks only. ETS does not publish
                its raw-to-scaled tables, so no scaled 10-990 score is invented here.

The raw-to-band tables are the conversion commonly published for the Academic module (approximate: the official
cut-offs move slightly from one test to the next). A mock test shows the band as an estimate.
"""

from __future__ import annotations

from decimal import Decimal

from app.contracts.blueprints import FrameworkSpecContract, SectionSpecContract
from app.contracts.enums import QuestionItemType
from app.contracts.scoring import round_ielts_band

T = QuestionItemType

EN_THPT_CODE = "EN_THPT"
EN_THPT_NAME = "Tiếng Anh THPT - Kỳ thi tốt nghiệp THPT 2025+"
IELTS_CODE = "IELTS_ACADEMIC"
IELTS_NAME = "IELTS Academic (Listening, Reading, Writing)"
TOEIC_CODE = "TOEIC_LR"
TOEIC_NAME = "TOEIC Listening & Reading"
LANGUAGE_VERSION_CODE = "2025.1"

# every item type a listening / reading section may hold
_RECEPTIVE = (T.SINGLE_CHOICE, T.MULTIPLE_SELECT, T.FILL_IN_BLANK, T.MATCHING, T.SENTENCE_ORDERING)

EN_THPT_FRAMEWORKS: tuple[FrameworkSpecContract, ...] = (
    FrameworkSpecContract(
        framework_code=EN_THPT_CODE,
        subject_code="ENGLISH",
        duration_seconds=50 * 60,
        total_questions=40,
        total_points=Decimal("10.00"),
        sections=(
            SectionSpecContract(
                section_code="PART_I_MCQ", item_type=T.SINGLE_CHOICE, question_count=40,
                points_per_question=Decimal("0.25"),
            ),
        ),
    ),
)  # fmt: skip

IELTS_FRAMEWORKS: tuple[FrameworkSpecContract, ...] = (
    FrameworkSpecContract(
        framework_code=IELTS_CODE,
        subject_code="LISTENING",
        duration_seconds=30 * 60,
        total_questions=40,
        total_points=Decimal("40.00"),
        sections=(
            SectionSpecContract(
                section_code="LISTENING", item_type=T.FILL_IN_BLANK, question_count=40,
                points_per_question=Decimal("1.00"), allowed_item_types=_RECEPTIVE,
            ),
        ),
    ),
    FrameworkSpecContract(
        framework_code=IELTS_CODE,
        subject_code="READING",
        duration_seconds=60 * 60,
        total_questions=40,
        total_points=Decimal("40.00"),
        sections=(
            SectionSpecContract(
                section_code="READING", item_type=T.SINGLE_CHOICE, question_count=40,
                points_per_question=Decimal("1.00"), allowed_item_types=_RECEPTIVE,
            ),
        ),
    ),
    FrameworkSpecContract(
        framework_code=IELTS_CODE,
        subject_code="WRITING",
        duration_seconds=60 * 60,
        total_questions=2,
        total_points=Decimal("3.00"),
        sections=(
            SectionSpecContract(
                section_code="WRITING_TASK_1", item_type=T.ESSAY, question_count=1, points_per_question=Decimal("1.00")
            ),
            SectionSpecContract(
                section_code="WRITING_TASK_2", item_type=T.ESSAY, question_count=1, points_per_question=Decimal("2.00")
            ),
        ),
    ),
)  # fmt: skip

TOEIC_FRAMEWORKS: tuple[FrameworkSpecContract, ...] = (
    FrameworkSpecContract(
        framework_code=TOEIC_CODE,
        subject_code="LISTENING",
        duration_seconds=45 * 60,
        total_questions=100,
        total_points=Decimal("100.00"),
        sections=(
            SectionSpecContract(
                section_code="LISTENING", item_type=T.SINGLE_CHOICE, question_count=100,
                points_per_question=Decimal("1.00"),
            ),
        ),
    ),
    FrameworkSpecContract(
        framework_code=TOEIC_CODE,
        subject_code="READING",
        duration_seconds=75 * 60,
        total_questions=100,
        total_points=Decimal("100.00"),
        sections=(
            SectionSpecContract(
                section_code="READING", item_type=T.SINGLE_CHOICE, question_count=100,
                points_per_question=Decimal("1.00"), allowed_item_types=(T.SINGLE_CHOICE, T.FILL_IN_BLANK),
            ),
        ),
    ),
)  # fmt: skip

LANGUAGE_FRAMEWORKS: dict[str, tuple[str, tuple[FrameworkSpecContract, ...]]] = {
    EN_THPT_CODE: (EN_THPT_NAME, EN_THPT_FRAMEWORKS),
    IELTS_CODE: (IELTS_NAME, IELTS_FRAMEWORKS),
    TOEIC_CODE: (TOEIC_NAME, TOEIC_FRAMEWORKS),
}

# raw mark (out of 40) -> band: the lowest raw mark of each band
IELTS_LISTENING_BANDS: tuple[tuple[int, Decimal], ...] = tuple(
    (raw, Decimal(band))
    for raw, band in (
        (39, "9.0"), (37, "8.5"), (35, "8.0"), (32, "7.5"), (30, "7.0"), (26, "6.5"), (23, "6.0"), (18, "5.5"),
        (16, "5.0"), (13, "4.5"), (10, "4.0"), (8, "3.5"), (6, "3.0"), (4, "2.5"), (2, "2.0"), (1, "1.0"),
    )
)  # fmt: skip
IELTS_ACADEMIC_READING_BANDS: tuple[tuple[int, Decimal], ...] = tuple(
    (raw, Decimal(band))
    for raw, band in (
        (39, "9.0"), (37, "8.5"), (35, "8.0"), (33, "7.5"), (30, "7.0"), (27, "6.5"), (23, "6.0"), (19, "5.5"),
        (15, "5.0"), (13, "4.5"), (10, "4.0"), (8, "3.5"), (6, "3.0"), (4, "2.5"), (2, "2.0"), (1, "1.0"),
    )
)  # fmt: skip
IELTS_RAW_TABLES = {"LISTENING": IELTS_LISTENING_BANDS, "READING": IELTS_ACADEMIC_READING_BANDS}


def ielts_band_from_raw(module: str, raw: int) -> Decimal:
    """The estimated band of a raw Listening / Reading mark (0..40)."""
    table = IELTS_RAW_TABLES[module.strip().upper()]
    if isinstance(raw, bool) or not isinstance(raw, int) or not 0 <= raw <= 40:
        raise ValueError("raw mark must be an integer 0..40")
    for lowest, band in table:
        if raw >= lowest:
            return band
    return Decimal("0.0")


def ielts_writing_band(task1: Decimal | float | str, task2: Decimal | float | str) -> Decimal:
    """Writing band: Task 2 counts twice as much as Task 1, rounded the IELTS way."""
    return round_ielts_band((Decimal(str(task1)) + 2 * Decimal(str(task2))) / 3)


def ielts_overall_band(listening: Decimal, reading: Decimal, writing: Decimal, speaking: Decimal) -> Decimal:
    """Overall band: the mean of the four skills, rounded the IELTS way."""
    return round_ielts_band((listening + reading + writing + speaking) / 4)


def _table_json(table: tuple[tuple[int, Decimal], ...]) -> list[dict[str, str | int]]:
    return [{"min_raw": raw, "band": str(band)} for raw, band in table]


LANGUAGE_SCORING_RULES: dict[str, dict[str, object]] = {
    "EN_THPT_DEFAULT": {
        "framework_code": EN_THPT_CODE,
        "scale": "0-10",
        "PART_I_MCQ": {"points_per_question": "0.25"},
    },
    "IELTS_ACADEMIC_BANDS": {
        "framework_code": IELTS_CODE,
        "scale": "band 0.0-9.0 (step 0.5)",
        "estimate": True,  # the published conversion; official cut-offs vary slightly by test
        "listening_raw_to_band": _table_json(IELTS_LISTENING_BANDS),
        "reading_raw_to_band": _table_json(IELTS_ACADEMIC_READING_BANDS),
        "writing": {"traits": ["TA", "CC", "LR", "GRA"], "task_weights": {"WRITING_TASK_1": 1, "WRITING_TASK_2": 2}},
        "rounding": "nearest 0.5, .25 and .75 round up",
    },
    "TOEIC_LR_RAW": {
        "framework_code": TOEIC_CODE,
        "scale": "raw 0-100 per section",
        "scaled_score": None,  # ETS raw-to-scaled tables are not public: no 10-990 score is computed
    },
}
