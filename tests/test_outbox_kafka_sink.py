import uuid

import pytest

from app.contracts.events import EventEnvelopeContract
from app.contracts.question_pipeline import EVENT_TOPICS, QUESTION_TOPICS, QuestionDraftIngestedPayload
from app.modules.outbox.public import ConsumerRegistry, register_kafka_sinks


class FakeBus:
    def __init__(self) -> None:
        self.sent: list[tuple[str, dict, str | None]] = []

    async def publish(self, topic, value, key=None):
        self.sent.append((topic, value, key))


def test_every_topic_has_one_event_type():
    assert set(EVENT_TOPICS.values()) == set(QUESTION_TOPICS)


@pytest.mark.anyio
async def test_sink_forwards_event_to_its_topic_keyed_by_aggregate():
    bus, registry = FakeBus(), ConsumerRegistry()
    register_kafka_sinks(bus, registry=registry)
    tenant, question = uuid.uuid4(), uuid.uuid4()
    payload = QuestionDraftIngestedPayload(
        tenant_id=tenant, question_id=question, version_id=uuid.uuid4(), stable_code="Q-1"
    ).model_dump(mode="json")
    envelope = EventEnvelopeContract(
        event_type="question.draft.ingested", tenant_id=tenant, aggregate_type="question",
        aggregate_id=question, payload=payload,
    )  # fmt: skip
    (sub,) = registry.subscribers("question.draft.ingested")
    await sub.handler(None, envelope)  # type: ignore[arg-type]
    topic, value, key = bus.sent[0]
    assert topic == "h2edu.questions.ingested.v1" and key == str(question)
    assert value["payload"]["stable_code"] == "Q-1"
