"""Public facade of the exam delivery module (C05)."""

from app.modules.delivery.internal.consumers import register_delivery_consumers
from app.modules.delivery.internal.paper_cache import (
    RUBRIC_ITEM_TYPES,
    configure_paper_cache,
    invalidate_question,
    invalidate_version_structure,
    prewarm_paper,
    warm_version_structure,
)
from app.modules.delivery.internal.sanitizer import sanitize_exam_paper
from app.modules.delivery.internal.service import (
    GRADING_MODE_HYBRID,
    GRADING_MODE_OBJECTIVE_ONLY,
    AttemptRecord,
    AttemptSummary,
    DeliveryConflictError,
    DeliveryForbiddenError,
    DeliveryNotFoundError,
    StartResult,
    SubmitReceipt,
    SubmitResult,
    derive_attempt_seed,
    get_attempt_paper,
    list_attempts,
    start_exam_session,
    submit_attempt,
    verify_submit_receipt,
)

__all__ = [
    "GRADING_MODE_HYBRID",
    "GRADING_MODE_OBJECTIVE_ONLY",
    "RUBRIC_ITEM_TYPES",
    "AttemptRecord",
    "AttemptSummary",
    "DeliveryConflictError",
    "DeliveryForbiddenError",
    "DeliveryNotFoundError",
    "StartResult",
    "SubmitReceipt",
    "SubmitResult",
    "configure_paper_cache",
    "derive_attempt_seed",
    "get_attempt_paper",
    "invalidate_question",
    "invalidate_version_structure",
    "list_attempts",
    "prewarm_paper",
    "register_delivery_consumers",
    "sanitize_exam_paper",
    "start_exam_session",
    "submit_attempt",
    "verify_submit_receipt",
    "warm_version_structure",
]
