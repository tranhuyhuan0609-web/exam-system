"""A legal takedown of a question drops every cached paper holding it (C05 consumer of G02's
`rights.takedown.executed`), without `questions` / `audit` importing `delivery`, and the next sitting of such a paper
is refused (PAPER_UNAVAILABLE) instead of being built from a cached copy."""

from __future__ import annotations

import asyncio
import uuid

import pytest

from app.contracts.events import EventEnvelopeContract
from app.modules.audit.public import create_takedown_case, execute_takedown_case
from app.modules.delivery.internal.paper_cache import (
    MemoryPaperCache,
    RedisPaperCache,
    VersionStructure,
    cache_key,
    configure_paper_cache,
    get_paper_cache,
)
from app.modules.delivery.public import register_delivery_consumers
from app.modules.outbox.public import ConsumerRegistry, run_outbox_relay
from app.platform.tenancy import DbRole, tenant_transaction
from tests.test_assembly_delivery_db import _membership, _published_paper, _seed, _start, run
from tests.test_assembly_delivery_db import client as client  # noqa: F401  (fixture)
from tests.test_assembly_delivery_db import world as world  # noqa: F401  (fixture)


@pytest.fixture
def cache():
    memory = MemoryPaperCache()
    configure_paper_cache(memory)
    yield memory
    configure_paper_cache(None)


def test_memory_reverse_index_drops_only_the_entries_holding_the_question():
    async def scenario():
        c = MemoryPaperCache()
        q1, q2, q3 = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
        await c.set("paper-a", "{}", 60)
        await c.index_questions("paper-a", frozenset({q1, q2}), 60)
        await c.set("paper-b", "{}", 60)
        await c.index_questions("paper-b", frozenset({q2, q3}), 60)
        assert await c.invalidate_question(q1) == 1
        assert await c.get("paper-a") is None and await c.get("paper-b") == "{}"
        assert await c.invalidate_question(q2) == 2  # paper-a already gone, paper-b dropped now
        assert await c.get("paper-b") is None
        assert await c.invalidate_question(uuid.uuid4()) == 0

    asyncio.run(scenario())


def test_redis_reverse_index_is_shared_and_an_outage_makes_the_consumer_retry():
    redis_asyncio = pytest.importorskip("redis.asyncio")
    from app.config import get_settings

    url = get_settings().redis_url

    async def scenario():
        client = redis_asyncio.Redis.from_url(url, socket_connect_timeout=0.5, decode_responses=True)
        try:
            await client.ping()
        except Exception:  # noqa: BLE001
            pytest.skip("Redis not reachable")
        api_worker = RedisPaperCache(url, fallback=MemoryPaperCache(), client=client)
        relay_worker = RedisPaperCache(url, fallback=MemoryPaperCache(), client=client)
        qid, key = uuid.uuid4(), f"ulp:paper:test:{uuid.uuid4()}"
        await api_worker.set(key, "{}", 60)
        await api_worker.index_questions(key, frozenset({qid}), 60)
        assert await relay_worker.invalidate_question(qid) == 1  # another process drops it
        assert await client.get(key) is None
        await client.aclose()

    asyncio.run(scenario())

    class Down:
        async def smembers(self, _key):
            raise ConnectionError("redis down")

    broken = RedisPaperCache("redis://unused", fallback=MemoryPaperCache(), client=Down())
    with pytest.raises(ConnectionError):  # never reported as handled: the relay retries the event
        asyncio.run(broken.invalidate_question(uuid.uuid4()))


def _envelope(tenant: uuid.UUID, target_type: str, target_id: uuid.UUID) -> EventEnvelopeContract:
    return EventEnvelopeContract(
        event_type="rights.takedown.executed",
        tenant_id=tenant,
        aggregate_type="takedown_case",
        aggregate_id=uuid.uuid4(),
        payload={"target_entity_type": target_type, "target_entity_id": str(target_id)},
    )


def test_a_takedown_of_a_question_drops_its_cached_papers_and_blocks_new_sittings(client, world, cache):  # noqa: F811
    _seed(world)
    paper = _published_paper(client, world)
    version_id = uuid.UUID(paper["version"]["id"])
    cached = run(cache.get(cache_key(version_id)))
    assert cached is not None, "publishing pre-warms the paper"
    question_id = next(iter(VersionStructure.from_json(cached).question_ids))

    async def take_down() -> None:
        await _membership(world["a"], world["author_a"])  # the executor is a registered member of the tenant
        async with tenant_transaction(world["a"], role=DbRole.APP_RW) as session:
            case = await create_takedown_case(
                session,
                tenant_id=world["a"],
                actor_id=world["author_a"],
                complainant_name="Nhà xuất bản X",
                target_entity_type="QUESTION",
                target_entity_id=question_id,
                legal_reason="Yêu cầu gỡ bỏ do vi phạm bản quyền đề thi gốc",
                correlation_id="takedown-test",
            )
            await execute_takedown_case(
                session, case.id, executor_id=world["author_a"], correlation_id="takedown-test"
            )

    run(take_down())
    assert run(cache.get(cache_key(version_id))) is not None, "nothing changes before the event is delivered"

    registry = ConsumerRegistry()
    register_delivery_consumers(registry)
    register_delivery_consumers(registry)  # idempotent
    stats = asyncio.run(run_outbox_relay(100, registry=registry))
    assert stats.deliveries >= 1 and not stats.handler_errors
    assert run(cache.get(cache_key(version_id))) is None, "the paper holding the question left the cache"

    refused = _start(client, world, paper["assessment"]["id"])
    assert refused.status_code == 409 and refused.json()["reason"] == "PAPER_UNAVAILABLE", refused.text
    assert run(cache.get(cache_key(version_id))) is None, "an incomplete paper is never cached again"


def test_a_takedown_of_something_else_leaves_the_cache_alone(world, cache):  # noqa: F811
    from app.modules.delivery.internal.consumers import drop_cached_papers_on_takedown

    run(cache.set("paper-x", "{}", 60))
    qid = uuid.uuid4()
    run(cache.index_questions("paper-x", frozenset({qid}), 60))
    run(drop_cached_papers_on_takedown(None, _envelope(world["a"], "CONTENT_ITEM", qid)))  # type: ignore[arg-type]
    assert run(get_paper_cache().get("paper-x")) == "{}"
    run(drop_cached_papers_on_takedown(None, _envelope(world["a"], "QUESTION", qid)))  # type: ignore[arg-type]
    assert run(get_paper_cache().get("paper-x")) is None
