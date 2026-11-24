"""Question pipeline over Kafka: topics, the outbox event types that feed them, and the new payloads.

Flow 1 (ingestion) emits `question.draft.ingested`; flow 2 (repair) emits `question.repaired`; flow 3
(gatekeeper) emits `question.version.published`, `question.quarantined` or `question.review.required`.
The two catalog events keep their canonical payloads (app.contracts.event_catalog); the 18-event catalog
itself is unchanged. Only stdlib and pydantic may be imported here (app.contracts is a leaf package).
"""

from __future__ import annotations

from typing import Final
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

TOPIC_INGESTED: Final = "h2edu.questions.ingested.v1"
TOPIC_REPAIRED: Final = "h2edu.questions.repaired.v1"
TOPIC_PUBLISHED: Final = "h2edu.questions.published.v1"
TOPIC_QUARANTINED: Final = "h2edu.questions.quarantined.v1"
TOPIC_REVIEW_DLQ: Final = "h2edu.questions.review_dlq.v1"

QUESTION_TOPICS: Final = (TOPIC_INGESTED, TOPIC_REPAIRED, TOPIC_PUBLISHED, TOPIC_QUARANTINED, TOPIC_REVIEW_DLQ)

EVENT_DRAFT_INGESTED: Final = "question.draft.ingested"
EVENT_REPAIRED: Final = "question.repaired"
EVENT_PUBLISHED: Final = "question.version.published"  # canonical catalog event
EVENT_QUARANTINED: Final = "question.quarantined"
EVENT_REVIEW_REQUIRED: Final = "question.review.required"  # canonical catalog event

EVENT_TOPICS: Final[dict[str, str]] = {
    EVENT_DRAFT_INGESTED: TOPIC_INGESTED,
    EVENT_REPAIRED: TOPIC_REPAIRED,
    EVENT_PUBLISHED: TOPIC_PUBLISHED,
    EVENT_QUARANTINED: TOPIC_QUARANTINED,
    EVENT_REVIEW_REQUIRED: TOPIC_REVIEW_DLQ,
}


class QuestionDraftIngestedPayload(BaseModel):
    """Flow 1: a raw question was stored as DRAFT v1."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    tenant_id: UUID
    question_id: UUID
    version_id: UUID
    stable_code: str = Field(min_length=1, max_length=120)
    source_asset_id: UUID | None = None


class QuestionRepairedPayload(BaseModel):
    """Flow 2: content, figures, topic and item type were normalised; the draft awaits the gatekeeper."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    tenant_id: UUID
    question_id: UUID
    version_id: UUID
    stable_code: str = Field(min_length=1, max_length=120)
    repair_codes: tuple[str, ...] = ()
    independent_expression: str | None = Field(default=None, max_length=500)
    """SymPy expression of an independent solve of the numeric answer; the gatekeeper runs it in the sandbox."""


class QuestionQuarantinedPayload(BaseModel):
    """Flow 3: the question was rejected and will not be published."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    tenant_id: UUID
    question_id: UUID
    version_id: UUID
    stable_code: str = Field(min_length=1, max_length=120)
    reason_codes: tuple[str, ...] = Field(min_length=1)
