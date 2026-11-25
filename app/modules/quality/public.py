"""Public entry point of the quality module."""

from app.modules.quality.internal.answers import (
    DEFAULT_MATH_PROBABILITY_KEYWORDS,
    SubjectLockResult,
    canonicalize_numeric_answer,
    enforce_subject_lock,
)
from app.modules.quality.internal.audit_jobs import (
    AuditPassStats,
    AuditState,
    heal_text,
    run_audit_jobs_once,
    run_job1_healer,
    run_job2_double_blind,
)
from app.modules.quality.internal.content_gate import (
    AUTO_PUBLISH_RIGHTS as CONTENT_GATE_AUTO_PUBLISH_RIGHTS,
)
from app.modules.quality.internal.content_gate import (
    ContentGateBatchReport,
    ContentGateOutcome,
    evaluate_and_publish_content,
    evaluate_content_draft,
    run_content_gate_batch,
)
from app.modules.quality.internal.draft_normalizer import (
    DragDropBuildResult,
    build_drag_drop_payload,
    detect_damage_reason,
    normalize_latex_and_subitems,
    repair_stem_and_options,
)
from app.modules.quality.internal.flow2_repair import (
    RepairOutcome as Flow2RepairOutcome,
)
from app.modules.quality.internal.flow2_repair import (
    parse_ingested_kafka_payload,
    process_ingested_message,
    repair_draft_question,
    run_flow2_batch_from_db,
    run_flow2_kafka_once,
)
from app.modules.quality.internal.gatekeeper import GateOutcome, Verifier, independent_check, run_gate
from app.modules.quality.internal.golden_retriever import GoldenExemplarRetriever
from app.modules.quality.internal.repairer import (
    FLOW2_REPAIR_SYSTEM_PROMPT,
    RepairOutcome,
    clean_option_text,
    clean_stem_text,
    run_repair,
)
from app.modules.quality.internal.sympy_runner import (
    DISALLOWED_CHARACTER,
    DISALLOWED_IDENTIFIER,
    EXPR_LENGTH_EXCEEDED_OR_EMPTY,
    EXPRESSION_NOT_NUMERIC,
    EXPRESSION_NOT_REAL,
    FORBIDDEN_SYNTAX_TOKEN,
    SANDBOX_BAD_OUTPUT,
    SANDBOX_BAD_REQUEST,
    SANDBOX_PARSE_ERROR,
    SANDBOX_RESOURCE_LIMIT,
    SANDBOX_TIMEOUT,
    SANDBOX_WORKER_CRASHED,
    SANDBOX_WORKER_UNAVAILABLE,
    UNPARSEABLE_SOURCE_ANSWER,
    AnswerCheck,
    SandboxResult,
    evaluate_expression,
    verify_numeric_answer,
)
from app.modules.quality.internal.sympy_sandbox_worker import ALLOWED_SYMPY_NAMES
from app.modules.quality.internal.vision_media_gate import VisionMediaGate, crop_image_box_1000

__all__ = [
    "CONTENT_GATE_AUTO_PUBLISH_RIGHTS",
    "ContentGateBatchReport",
    "ContentGateOutcome",
    "evaluate_and_publish_content",
    "evaluate_content_draft",
    "run_content_gate_batch",
    "DragDropBuildResult",
    "FLOW2_REPAIR_SYSTEM_PROMPT",
    "Flow2RepairOutcome",
    "GateOutcome",
    "GoldenExemplarRetriever",
    "RepairOutcome",
    "Verifier",
    "VisionMediaGate",
    "build_drag_drop_payload",
    "clean_option_text",
    "clean_stem_text",
    "crop_image_box_1000",
    "detect_damage_reason",
    "independent_check",
    "normalize_latex_and_subitems",
    "parse_ingested_kafka_payload",
    "process_ingested_message",
    "repair_draft_question",
    "repair_stem_and_options",
    "run_flow2_batch_from_db",
    "run_flow2_kafka_once",
    "run_gate",
    "run_repair",
    "AuditPassStats",
    "AuditState",
    "heal_text",
    "run_audit_jobs_once",
    "run_job1_healer",
    "run_job2_double_blind",
    "ALLOWED_SYMPY_NAMES",
    "DEFAULT_MATH_PROBABILITY_KEYWORDS",
    "DISALLOWED_CHARACTER",
    "DISALLOWED_IDENTIFIER",
    "EXPRESSION_NOT_NUMERIC",
    "EXPRESSION_NOT_REAL",
    "EXPR_LENGTH_EXCEEDED_OR_EMPTY",
    "FORBIDDEN_SYNTAX_TOKEN",
    "SANDBOX_BAD_OUTPUT",
    "SANDBOX_BAD_REQUEST",
    "SANDBOX_PARSE_ERROR",
    "SANDBOX_RESOURCE_LIMIT",
    "SANDBOX_TIMEOUT",
    "SANDBOX_WORKER_CRASHED",
    "SANDBOX_WORKER_UNAVAILABLE",
    "UNPARSEABLE_SOURCE_ANSWER",
    "AnswerCheck",
    "SandboxResult",
    "SubjectLockResult",
    "canonicalize_numeric_answer",
    "enforce_subject_lock",
    "evaluate_expression",
    "verify_numeric_answer",
]
