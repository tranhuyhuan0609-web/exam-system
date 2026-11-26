"""C05/C07 at 5,000 CCU: the locked paper structure is pre-warmed into the paper cache when a paper is published or
assigned (answer-free, never a DRAFT), and the hybrid 2-phase submit answers at once with an HMAC receipt and a
grading plan, while the grading fast lane (only `attempt.submitted` / `attempt.expired`) scores the deterministic
items right after, ahead of any other outbox backlog.
"""

from __future__ import annotations

import asyncio
import json
import uuid

import pytest

from app import worker
from app.contracts.events import EventEnvelopeContract
from app.modules.delivery.internal.paper_cache import (
    CachedItem,
    MemoryPaperCache,
    VersionStructure,
    cache_key,
    configure_paper_cache,
    warm_version_structure,
)
from app.modules.delivery.public import prewarm_paper, verify_submit_receipt
from app.modules.grading.public import register_grading_consumers
from app.modules.outbox.public import default_registry, enqueue
from app.platform.tenancy import DbRole, tenant_transaction
from tests.test_assembly_delivery_db import (
    ANSWER_WORDS,
    _all,
    _assemble,
    _create_assessment,
    _published_paper,
    _seed,
    _start,
    _student,
    run,
)
from tests.test_assembly_delivery_db import client as client  # noqa: F401  (fixture)
from tests.test_assembly_delivery_db import world as world  # noqa: F401  (fixture)


class CountingCache(MemoryPaperCache):
    def __init__(self) -> None:
        super().__init__()
        self.gets = self.hits = self.sets = 0

    async def get(self, key: str) -> str | None:
        self.gets += 1
        value = await super().get(key)
        self.hits += value is not None
        return value

    async def set(self, key: str, value: str, ttl_seconds: int) -> None:
        self.sets += 1
        await super().set(key, value, ttl_seconds)


@pytest.fixture
def cache():
    counting = CountingCache()
    configure_paper_cache(counting)
    yield counting
    configure_paper_cache(None)


def _keys(value) -> set[str]:
    if isinstance(value, dict):
        return {str(k).lower() for k in value} | {k for v in value.values() for k in _keys(v)}
    if isinstance(value, list):
        return {k for v in value for k in _keys(v)}
    return set()


# --- paper cache ----------------------------------------------------------------------------------------------


def test_publishing_prewarms_an_answer_free_structure_that_serves_every_sitting(client, world, cache):  # noqa: F811
    _seed(world)
    paper = _published_paper(client, world)
    version_id = uuid.UUID(paper["version"]["id"])
    raw = run(cache.get(cache_key(version_id)))
    assert raw is not None, "publishing must pre-warm the locked version"
    stored = json.loads(raw)
    assert len(stored["items"]) == 22
    leaked = _keys(stored) & {*ANSWER_WORDS, "transcript_json", "points"}
    assert not leaked, f"the paper cache must never hold answer data: {leaked}"

    sets_after_publish = cache.sets
    attempt = _start(client, world, paper["assessment"]["id"]).json()["attempt_id"]
    first = client.get(f"/api/v1/attempts/{attempt}/paper", headers=_student(world))
    again = client.get(f"/api/v1/attempts/{attempt}/paper", headers=_student(world))
    assert first.status_code == 200 and first.content == again.content
    assert cache.sets == sets_after_publish, "start and paper reads are served from the pre-warmed entry"
    assert cache.hits >= 3

    # the cached paper is exactly the paper the database gives with no cache at all
    configure_paper_cache(MemoryPaperCache())
    assert client.get(f"/api/v1/attempts/{attempt}/paper", headers=_student(world)).content == first.content


def test_assigning_a_paper_prewarms_it_and_a_failure_never_breaks_the_action(client, world, cache):  # noqa: F811
    _seed(world)
    paper = _published_paper(client, world)
    version_id = uuid.UUID(paper["version"]["id"])
    run(cache.delete(cache_key(version_id)))  # e.g. evicted, or published on another API worker without Redis
    # what POST /api/v1/assignments runs after its transaction committed
    assert run(prewarm_paper(world["a"], version_id)) is True
    assert run(cache.get(cache_key(version_id))) is not None
    assert run(prewarm_paper(world["b"], version_id)) is False, "another tenant cannot see (or warm) the version"
    assert run(prewarm_paper(world["a"], uuid.uuid4())) is False


def test_a_draft_version_is_never_cached(client, world, cache):  # noqa: F811
    _seed(world)
    assessment = _create_assessment(client, world)
    draft = _assemble(client, world, assessment["id"])
    assert draft.status_code == 200, draft.text

    async def warm() -> bool:
        async with tenant_transaction(world["a"], role=DbRole.EXAM_SESSION_RW) as session:
            return await warm_version_structure(session, uuid.UUID(draft.json()["id"]))

    assert run(warm()) is False
    assert cache.sets == 0


def test_objective_only_is_decided_by_the_rubric_item_types():
    def item(item_type: str) -> CachedItem:
        return CachedItem(uuid.uuid4(), "PART_I", 1, None, item_type, {}, None, ())

    mcq = VersionStructure(uuid.uuid4(), (item("SINGLE_CHOICE"), item("CLUSTER_TRUE_FALSE"), item("SHORT_NUMERIC")), {})
    assert mcq.is_objective_only
    assert not VersionStructure(uuid.uuid4(), (item("SINGLE_CHOICE"), item("ESSAY")), {}).is_objective_only
    assert VersionStructure.from_json(mcq.to_json()) == mcq


# --- hybrid 2-phase submit --------------------------------------------------------------------------------------


def test_submit_answers_with_a_signed_receipt_and_the_fast_lane_grades_it(client, world, cache):  # noqa: F811
    register_grading_consumers(default_registry)
    _seed(world)
    paper = _published_paper(client, world)
    attempt = _start(client, world, paper["assessment"]["id"]).json()["attempt_id"]

    # an older event of another lane (e.g. ingestion backlog) must not be claimed by the grading fast lane
    async def backlog() -> uuid.UUID:
        envelope = EventEnvelopeContract(
            event_type="test.backlog",
            tenant_id=world["a"],
            aggregate_type="test",
            aggregate_id=uuid.uuid4(),
            payload={},
        )
        async with tenant_transaction(world["a"], role=DbRole.APP_RW) as session:
            await enqueue(session, envelope)
        return envelope.event_id

    backlog_id = run(backlog())

    url = f"/api/v1/attempts/{attempt}/submit"
    submitted = client.post(url, headers={**_student(world), "Idempotency-Key": "submit-1"})
    assert submitted.status_code == 200, submitted.text
    body = submitted.json()
    assert body["grading"] == {
        "mode": "OBJECTIVE_ONLY",
        "objective_status": "QUEUED",
        "essay_status": "NOT_APPLICABLE",
        "result_url": f"/api/v1/attempts/{attempt}/grade",
    }
    receipt = body["receipt"]
    assert receipt["attempt_id"] == attempt and receipt["status"] == "SUBMITTED"
    assert receipt["submitted_at"].replace("Z", "+00:00")[:19] == body["submitted_at"][:19]
    signature = receipt.pop("signature")
    fields = {**receipt}
    assert verify_submit_receipt(fields, signature)
    assert verify_submit_receipt({**fields, "submitted_at": body["submitted_at"]}, signature), "any ISO spelling"
    assert not verify_submit_receipt({**fields, "response_count": fields["response_count"] + 1}, signature)
    assert not verify_submit_receipt({**fields, "status": "AUTO_SUBMITTED"}, signature)

    replay = client.post(url, headers={**_student(world), "Idempotency-Key": "submit-1"})
    assert replay.json()["replayed"] is True
    assert replay.json()["receipt"]["signature"] == signature, "a replay signs the very same receipt"

    # phase 2: nothing graded yet; one pass of the fast lane grades it and leaves the other lane alone
    assert client.get(f"/api/v1/attempts/{attempt}/grade", headers=_student(world)).status_code != 200
    claimed = asyncio.run(worker.grading_fast_lane_once())
    assert claimed >= 1
    grade = client.get(f"/api/v1/attempts/{attempt}/grade", headers=_student(world))
    assert grade.status_code == 200, grade.text
    assert grade.json()["visible_because"] == "SELF_PRACTICE" and grade.json()["pending_essay_count"] == 0
    assert grade.json()["max_score"] > 0
    rows = run(_all("SELECT event_id, event_type, status FROM outbox_events"))
    status = {r.event_id: r.status for r in rows}
    assert status[backlog_id] == "PENDING"
    assert all(r.status == "PUBLISHED" for r in rows if r.event_type == "attempt.submitted")
