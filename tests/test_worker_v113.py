"""The background worker: the V11.3 loops (expiry, outbox relay, essay grading, question audit, crawl queue)."""

import asyncio

from app import worker
from app.modules.outbox.public import ConsumerRegistry, RelayStats
from app.platform.tenancy import DbRole

V113_LOOPS = [
    "v113_expiry_loop",
    "grading_fast_lane_loop",  # hybrid 2-phase submit: attempt.submitted / attempt.expired only
    "outbox_relay_loop",
    "v113_essay_loop",
    "v113_audit_loop",
    "v113_crawl_loop",
]


def names(loops) -> list[str]:
    return [loop.__name__ for loop in loops]


def test_the_worker_runs_exactly_the_v113_loops():
    assert names(worker.select_loops()) == V113_LOOPS


def test_expiry_sweeps_in_batches_until_one_comes_back_short(monkeypatch):
    answers, calls = [2, 2, 1], []

    async def fake(batch_size: int) -> int:
        calls.append(batch_size)
        return answers.pop(0)

    monkeypatch.setattr(worker, "expire_overdue_attempts", fake)
    assert asyncio.run(worker.v113_expire_attempts_once(batch=2)) == 5
    assert calls == [2, 2, 2]


def test_the_relay_stays_idle_without_consumers_so_events_are_not_marked_published(monkeypatch):
    async def must_not_run(batch_size: int) -> RelayStats:
        raise AssertionError("the relay must not run with no consumer: it would publish events nobody handled")

    monkeypatch.setattr(worker, "default_registry", ConsumerRegistry())
    monkeypatch.setattr(worker, "run_outbox_relay", must_not_run)
    assert asyncio.run(worker.outbox_relay_once()) == 0


def test_the_relay_runs_once_a_consumer_is_registered(monkeypatch):
    async def handler(session, envelope) -> None:
        return None

    registry = ConsumerRegistry()
    registry.subscribe("attempt.submitted", "grading.grade_attempt", handler, role=DbRole.WORKER_GRADING)

    async def fake(batch_size: int) -> RelayStats:
        return RelayStats(claimed=3, published=3)

    monkeypatch.setattr(worker, "default_registry", registry)
    monkeypatch.setattr(worker, "run_outbox_relay", fake)
    assert asyncio.run(worker.outbox_relay_once()) == 3


def test_run_once_does_not_raise(monkeypatch):
    """`--once` is what a cron or a smoke test runs: one pass of every loop."""
    monkeypatch.setattr(worker, "default_registry", ConsumerRegistry())  # keep the process-wide registry untouched
    asyncio.run(worker.run(once=True))


def test_run_registers_the_grading_consumer_on_the_registry_the_relay_uses(monkeypatch):
    registry = ConsumerRegistry()
    monkeypatch.setattr(worker, "default_registry", registry)
    asyncio.run(worker.run(once=True))
    for event_type in ("attempt.submitted", "attempt.expired"):
        assert [s.consumer_name for s in registry.subscribers(event_type)] == ["grading.grade_attempt"]
