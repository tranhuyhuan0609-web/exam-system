"""Thin async Kafka JSON producer/consumer wrapper backed by `aiokafka`.

Stays dependency-free from `app.modules` so `.importlinter` keeps infrastructure decoupled.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

log = logging.getLogger(__name__)


async def ensure_topics(
    bootstrap_servers: str,
    topics: Sequence[str],
    *,
    num_partitions: int = 3,
    replication_factor: int = 1,
) -> None:
    """Create missing Kafka topics idempotently when broker auto-creation is disabled."""
    unique = [t.strip() for t in dict.fromkeys(topics) if t and t.strip()]
    if not unique:
        return
    from aiokafka.admin import AIOKafkaAdminClient, NewTopic
    from aiokafka.errors import TopicAlreadyExistsError

    admin = AIOKafkaAdminClient(bootstrap_servers=bootstrap_servers)
    await admin.start()
    try:
        new_topics = [
            NewTopic(name=name, num_partitions=num_partitions, replication_factor=replication_factor)
            for name in unique
        ]
        try:
            await admin.create_topics(new_topics=new_topics, validate_only=False)
        except TopicAlreadyExistsError:
            pass
    finally:
        await admin.close()


@dataclass(frozen=True, slots=True)
class KafkaMessageRecord:
    """One consumed Kafka message decoded from JSON."""

    topic: str
    partition: int
    offset: int
    key: str | None
    payload: dict[str, Any]


def _decode_json_bytes(raw: bytes | None) -> dict[str, Any] | None:
    if not raw:
        return None
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None


class KafkaJsonProducer:
    """Async context-managed Kafka JSON producer using `aiokafka`."""

    def __init__(self, bootstrap_servers: str) -> None:
        self.bootstrap_servers = bootstrap_servers
        self._producer: Any | None = None

    async def start(self) -> None:
        if self._producer is not None:
            return
        from aiokafka import AIOKafkaProducer

        producer = AIOKafkaProducer(
            bootstrap_servers=self.bootstrap_servers,
            value_serializer=lambda v: json.dumps(v, ensure_ascii=False, default=str).encode("utf-8"),
            key_serializer=lambda k: k.encode("utf-8") if isinstance(k, str) else k,
        )
        await producer.start()
        self._producer = producer

    async def stop(self) -> None:
        if self._producer is not None:
            await self._producer.stop()
            self._producer = None

    async def __aenter__(self) -> KafkaJsonProducer:
        await self.start()
        return self

    async def __aexit__(self, *_exc: object) -> None:
        await self.stop()

    async def publish(self, topic: str, payload: Mapping[str, Any], *, key: str | None = None) -> None:
        """Serialize and send a JSON event payload, awaiting broker acknowledgement."""
        if self._producer is None:
            await self.start()
        assert self._producer is not None
        await self._producer.send_and_wait(topic, value=dict(payload), key=key)


class KafkaJsonConsumer:
    """Async Kafka JSON consumer that polls batches and commits offsets after explicit handling."""

    def __init__(
        self,
        *,
        bootstrap_servers: str,
        topic: str,
        group_id: str,
        auto_offset_reset: str = "earliest",
    ) -> None:
        self.bootstrap_servers = bootstrap_servers
        self.topic = topic
        self.group_id = group_id
        self.auto_offset_reset = auto_offset_reset
        self._consumer: Any | None = None

    async def start(self) -> None:
        if self._consumer is not None:
            return
        from aiokafka import AIOKafkaConsumer

        consumer = AIOKafkaConsumer(
            self.topic,
            bootstrap_servers=self.bootstrap_servers,
            group_id=self.group_id,
            enable_auto_commit=False,
            auto_offset_reset=self.auto_offset_reset,
        )
        await consumer.start()
        self._consumer = consumer

    async def stop(self) -> None:
        if self._consumer is not None:
            await self._consumer.stop()
            self._consumer = None

    async def __aenter__(self) -> KafkaJsonConsumer:
        await self.start()
        return self

    async def __aexit__(self, *_exc: object) -> None:
        await self.stop()

    async def poll_and_handle(
        self,
        handler: Callable[[KafkaMessageRecord], Awaitable[None]],
        *,
        timeout_ms: int = 1000,
        max_records: int = 20,
    ) -> int:
        """Fetch up to `max_records`, invoke `handler` per valid JSON object, and commit offsets."""
        if self._consumer is None:
            await self.start()
        assert self._consumer is not None
        batches = await self._consumer.getmany(timeout_ms=timeout_ms, max_records=max_records)
        handled = 0
        for _tp, messages in batches.items():
            for msg in messages:
                payload = _decode_json_bytes(msg.value)
                key = msg.key.decode("utf-8", errors="replace") if isinstance(msg.key, (bytes, bytearray)) else None
                if payload is None:
                    log.warning("Skipping non-JSON Kafka message on %s[%s]@%s", msg.topic, msg.partition, msg.offset)
                    handled += 1
                    continue
                record = KafkaMessageRecord(
                    topic=msg.topic,
                    partition=msg.partition,
                    offset=msg.offset,
                    key=key,
                    payload=payload,
                )
                await handler(record)
                handled += 1
        if handled > 0:
            await self._consumer.commit()
        return handled
