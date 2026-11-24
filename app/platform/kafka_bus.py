"""Kafka (Redpanda) access for the question pipeline: an idempotent JSON producer and a consumer loop (aiokafka).

`KafkaBus.publish` satisfies `app.modules.outbox.public.EventPublisher`, so the outbox relay can forward events
without the outbox module importing this one. Messages are the JSON of an `EventEnvelopeContract`.
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Awaitable, Callable
from typing import Any

from aiokafka import AIOKafkaConsumer, AIOKafkaProducer
from aiokafka.admin import AIOKafkaAdminClient, NewTopic
from aiokafka.errors import TopicAlreadyExistsError

from app.config import get_settings
from app.contracts.question_pipeline import QUESTION_TOPICS

log = logging.getLogger(__name__)


def bootstrap_servers() -> str:
    servers = get_settings().kafka_bootstrap_servers.strip()
    if not servers:
        raise RuntimeError("KAFKA_BOOTSTRAP_SERVERS is not set: the question pipeline needs Redpanda/Kafka")
    return servers


async def ensure_topics(partitions: int = 3, servers: str | None = None) -> None:
    """Create the five question topics that do not exist yet (broker auto-creation is off)."""
    admin = AIOKafkaAdminClient(bootstrap_servers=servers or bootstrap_servers())
    await admin.start()
    try:
        existing = set(await admin.list_topics())
        wanted = [
            NewTopic(t, num_partitions=partitions, replication_factor=1) for t in QUESTION_TOPICS if t not in existing
        ]
        if wanted:
            try:
                await admin.create_topics(wanted)
            except TopicAlreadyExistsError:
                pass
    finally:
        await admin.close()


class KafkaBus:
    """Idempotent producer (acks=all): one send is acknowledged by the broker before `publish` returns."""

    def __init__(self, servers: str | None = None) -> None:
        self._servers = servers
        self._producer: AIOKafkaProducer | None = None

    async def start(self) -> KafkaBus:
        if self._producer is None:
            servers = self._servers or bootstrap_servers()
            await ensure_topics(servers=servers)
            producer = AIOKafkaProducer(
                bootstrap_servers=servers,
                value_serializer=lambda v: json.dumps(v, ensure_ascii=False, default=str).encode(),
                key_serializer=lambda k: k.encode() if k else None,
                acks="all",
                enable_idempotence=True,
                request_timeout_ms=5000,
            )
            await producer.start()
            self._producer = producer
        return self

    async def publish(self, topic: str, value: dict[str, Any], key: str | None = None) -> None:
        await self.start()
        assert self._producer is not None
        await asyncio.wait_for(self._producer.send_and_wait(topic, value, key=key), timeout=5.0)

    async def stop(self) -> None:
        if self._producer is not None:
            await self._producer.stop()
            self._producer = None


MessageHandler = Callable[[dict[str, Any]], Awaitable[None]]


async def consume(
    topic: str,
    group: str,
    handler: MessageHandler,
    *,
    stop: asyncio.Event | None = None,
    servers: str | None = None,
) -> None:
    """Handle messages one by one with manual commits (at-least-once).

    The offset is committed only after `handler` returned. A handler that raises is not committed: the loop
    stops with the error, so a failure is never silently skipped (the handler itself routes verdicts such as
    "quarantine" to their topics and returns normally).
    """
    resolved = servers or bootstrap_servers()
    await ensure_topics(servers=resolved)
    consumer = AIOKafkaConsumer(
        topic,
        bootstrap_servers=resolved,
        group_id=group,
        enable_auto_commit=False,
        auto_offset_reset="earliest",
        value_deserializer=lambda b: json.loads(b.decode()),
        max_poll_interval_ms=10 * 60 * 1000,
    )
    await consumer.start()
    log.info("consuming %s as %s", topic, group)
    try:
        while not (stop and stop.is_set()):
            batches = await consumer.getmany(timeout_ms=1000, max_records=10)
            for messages in batches.values():
                for message in messages:
                    await handler(message.value)
                    await consumer.commit()
    finally:
        await consumer.stop()
