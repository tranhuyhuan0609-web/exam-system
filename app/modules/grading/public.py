"""Public entry point of the grading module (C07)."""

from __future__ import annotations

from app.modules.grading.internal.consumer import (
    GRADED_ON_EVENTS,
    GRADING_CONSUMER_NAME,
    grade_closed_attempt,
    register_grading_consumers,
)
from app.modules.grading.internal.essay_ai import (
    MAX_AI_TRIES as ESSAY_MAX_AI_TRIES,
)
from app.modules.grading.internal.essay_ai import (
    grade_pending_essays_once,
    round_points,
)
from app.modules.grading.internal.scoring import (
    TF4_SCORING_MAP,
    AnswerKey,
    AssessmentGradeResult,
    ClusterTrueFalseAnswerKey,
    ClusterTrueFalseResponse,
    GradingItemInput,
    ItemGradeResult,
    NumericParseResult,
    ShortNumericAnswerKey,
    ShortNumericResponse,
    SingleChoiceAnswerKey,
    SingleChoiceResponse,
    StudentResponse,
    grade_assessment,
    grade_item,
    parse_short_numeric_vn,
)
from app.modules.grading.internal.service import (
    AppealRecord,
    GradeRecord,
    GradingConflictError,
    GradingNotFoundError,
    answer_key_for,
    file_appeal,
    get_grade,
    grade_attempt,
    release_grade,
    resolve_appeal,
    student_response_for,
)

__all__ = [
    "ESSAY_MAX_AI_TRIES",
    "grade_pending_essays_once",
    "round_points",
    "GRADED_ON_EVENTS",
    "GRADING_CONSUMER_NAME",
    "TF4_SCORING_MAP",
    "AnswerKey",
    "AppealRecord",
    "GradeRecord",
    "GradingConflictError",
    "GradingNotFoundError",
    "answer_key_for",
    "file_appeal",
    "get_grade",
    "grade_closed_attempt",
    "grade_attempt",
    "register_grading_consumers",
    "release_grade",
    "resolve_appeal",
    "student_response_for",
    "AssessmentGradeResult",
    "ClusterTrueFalseAnswerKey",
    "ClusterTrueFalseResponse",
    "GradingItemInput",
    "ItemGradeResult",
    "NumericParseResult",
    "ShortNumericAnswerKey",
    "ShortNumericResponse",
    "SingleChoiceAnswerKey",
    "SingleChoiceResponse",
    "StudentResponse",
    "grade_assessment",
    "grade_item",
    "parse_short_numeric_vn",
]
