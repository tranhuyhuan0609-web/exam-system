"""C07 co-grading without a database: the advisory lease (memory and real Redis) and the pure rubric arithmetic."""

from __future__ import annotations

import asyncio
import uuid
from decimal import Decimal

import pytest

from app.modules.grading.internal.co_grading import MemoryLeaseStore, RedisLeaseStore, lease_key
from app.modules.grading.internal.rubric_manual import CriterionScore, rubric_criteria_max, score_criteria
from app.modules.grading.internal.service import GradingConflictError

A, B = uuid.uuid4(), uuid.uuid4()
KEY = lease_key(uuid.uuid4(), uuid.uuid4(), uuid.uuid4())


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def run(coro):
    return asyncio.run(coro)


# --- lease ---------------------------------------------------------------------------------------------------------


def test_lease_key_is_tenant_scoped():
    attempt, qv = uuid.uuid4(), uuid.uuid4()
    assert lease_key(uuid.uuid4(), attempt, qv) != lease_key(uuid.uuid4(), attempt, qv)


def test_memory_lease_one_holder_renew_release_and_expiry():
    clock = Clock()
    store = MemoryLeaseStore(clock=clock)
    first = run(store.claim(KEY, A, 300))
    assert (first.holder, first.granted) == (A, True)
    clock.now += 100
    other = run(store.claim(KEY, B, 300))
    assert (other.holder, other.granted, other.ttl_seconds) == (A, False, 200)
    assert run(store.release(KEY, B)) is False, "only the holder releases"
    assert run(store.claim(KEY, A, 300)).granted, "the holder renews"
    clock.now += 301
    assert run(store.current(KEY)) is None, "an abandoned lease expires"
    assert run(store.claim(KEY, B, 300)).granted
    assert run(store.release(KEY, B)) is True
    assert run(store.current(KEY)) is None


class BrokenRedis:
    async def eval(self, *args, **kwargs):
        raise ConnectionError("down")

    async def get(self, key):
        raise ConnectionError("down")

    async def ttl(self, key):
        raise ConnectionError("down")


def test_redis_lease_falls_back_to_worker_memory_when_redis_is_down():
    store = RedisLeaseStore("redis://unused", fallback=MemoryLeaseStore(), client=BrokenRedis())
    assert run(store.claim(KEY, A, 60)).granted
    assert run(store.claim(KEY, B, 60)).granted is False
    assert run(store.current(KEY)).holder == A
    assert run(store.release(KEY, A)) is True


def _real_redis_url() -> str | None:
    import redis

    url = "redis://127.0.0.1:6379/0"
    try:
        redis.Redis.from_url(url, socket_connect_timeout=0.3).ping()
    except Exception:
        return None
    return url


REAL_URL = _real_redis_url()


@pytest.mark.skipif(REAL_URL is None, reason="no Redis on 127.0.0.1:6379")
def test_real_redis_lease_is_shared_and_compare_and_delete():
    async def scenario():
        key = lease_key(uuid.uuid4(), uuid.uuid4(), uuid.uuid4())
        worker_1 = RedisLeaseStore(REAL_URL, fallback=MemoryLeaseStore())
        worker_2 = RedisLeaseStore(REAL_URL, fallback=MemoryLeaseStore())
        try:
            assert (await worker_1.claim(key, A, 30)).granted
            held = await worker_2.claim(key, B, 30)
            assert (held.holder, held.granted) == (A, False), "a second API worker sees the same lease"
            assert 0 < held.ttl_seconds <= 30
            assert await worker_2.release(key, B) is False
            assert (await worker_2.current(key)).holder == A
            assert await worker_2.release(key, A) is True, "the holder releases from any worker"
            assert await worker_1.current(key) is None
        finally:
            for w in (worker_1, worker_2):
                await w._redis().delete(key)
                await w._redis().aclose()

    run(scenario())


# --- rubric arithmetic -------------------------------------------------------------------------------------------

RUBRIC = {"criteria": [{"id": "y1", "max_points": "0.25"}, {"id": "y2", "max_points": "0.50"}]}


def _code(fn) -> str:
    with pytest.raises(GradingConflictError) as exc:
        fn()
    return exc.value.code


def test_score_criteria_sums_points_per_idea():
    earned, cells = score_criteria(
        [CriterionScore("y1", Decimal("0.25"), "đúng"), CriterionScore("y2", Decimal("0.25"))],
        item_max=Decimal("1.00"),
        rubric_max=rubric_criteria_max(RUBRIC),
    )
    assert earned == Decimal("0.50")
    assert cells[0] == {"criterion_id": "y1", "points": "0.25", "max_points": "0.25", "comment": "đúng"}


def test_score_criteria_refuses_bad_input():
    rubric = rubric_criteria_max(RUBRIC)
    one = Decimal("1.00")
    assert _code(lambda: score_criteria([], item_max=one, rubric_max=None)) == "RUBRIC_INVALID"
    assert _code(lambda: score_criteria([CriterionScore("zz", Decimal("0.1"))], item_max=one, rubric_max=rubric)) == (
        "RUBRIC_INVALID"
    )
    assert _code(lambda: score_criteria([CriterionScore("y1", Decimal("0.3"))], item_max=one, rubric_max=rubric)) == (
        "RUBRIC_INVALID"
    )
    twice = [CriterionScore("y1", Decimal("0.1")), CriterionScore("y1", Decimal("0.1"))]
    assert _code(lambda: score_criteria(twice, item_max=one, rubric_max=rubric)) == "RUBRIC_INVALID"
    assert _code(lambda: score_criteria([CriterionScore("a", Decimal("-1"))], item_max=one, rubric_max=None)) == (
        "RUBRIC_INVALID"
    )
    assert _code(lambda: score_criteria([CriterionScore("a", Decimal("0.001"))], item_max=one, rubric_max=None)) == (
        "RUBRIC_INVALID"
    )
    over = [CriterionScore("a", Decimal("0.75")), CriterionScore("b", Decimal("0.50"))]
    assert _code(lambda: score_criteria(over, item_max=one, rubric_max=None)) == "SCORE_OUT_OF_RANGE"
    assert _code(lambda: rubric_criteria_max({"criteria": []})) == "RUBRIC_INVALID"
    assert _code(lambda: rubric_criteria_max({"criteria": [{"max_points": "1"}]})) == "RUBRIC_INVALID"
