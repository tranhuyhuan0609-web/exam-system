"""Outbox -> Kafka: a relay subscriber that forwards question events to their topic (ADR-011/012).

The relay stays the only reader of the outbox. Each mapped event type gets one consumer named
`kafka.<topic>`; the event is PUBLISHED only after every consumer succeeded, so a failed send is retried
with the relay's backoff and a delivered one is never sent twice by the same consumer (inbox).
"""

from typing import Any, Protocol

from sqlalchemy.ext.asyncio import AsyncSession

from app.contracts.events import EventEnvelopeContract
from app.contracts.question_pipeline import EVENT_TOPICS
from app.modules.outbox.internal.relay import ConsumerRegistry, Handler, default_registry


class EventPublisher(Protocol):
    """What the sink needs from a Kafka producer (app.pipeline KafkaBus satisfies it)."""

    async def publish(self, topic: str, value: dict[str, Any], key: str | None = None) -> None: ...


def _handler(bus: EventPublisher, topic: str) -> Handler:
    async def forward(_session: AsyncSession, envelope: EventEnvelopeContract) -> None:
        # Key = aggregate id: every event of one question stays ordered in one partition.
        await bus.publish(topic, envelope.model_dump(mode="json"), key=str(envelope.aggregate_id))

    return forward


def register_kafka_sinks(bus: EventPublisher, *, registry: ConsumerRegistry | None = None) -> None:
    """Subscribe one forwarding consumer per question event type on `registry` (default: process-wide)."""
    registry = registry or default_registry
    for event_type, topic in EVENT_TOPICS.items():
        registry.subscribe(event_type, f"kafka.{topic}", _handler(bus, topic))
