"""The background worker runs the V11.3 loops always and the V1 loops only as long as they have work."""

import asyncio

import pytest

from app import worker
from app.modules.outbox.public import ConsumerRegistry, RelayStats
from app.platform.tenancy import DbRole

V113_LOOPS = ["v113_expiry_loop", "outbox_relay_loop", "v113_essay_loop", "v113_audit_loop", "v113_crawl_loop"]


def names(loops) -> list[str]:
    return [loop.__name__ for loop in loops]


def test_the_v113_loops_always_run():
    for enabled, backlog in ((True, False), (False, True), (False, False)):
        loops = names(worker.select_loops(legacy_enabled=enabled, backlog=backlog))
        assert loops[: len(V113_LOOPS)] == V113_LOOPS


def test_all_v1_loops_run_when_the_legacy_flag_is_on():
    loops = names(worker.select_loops(legacy_enabled=True, backlog=False))
    assert loops[len(V113_LOOPS) :] == [
        "ai_jobs_loop",
        "ai_jobs_loop",
        "auto_submit_loop",
        "essay_grading_loop",
        "job1_taxonomy_healer_loop",
        "job2_double_blind_loop",
    ]


def test_with_the_flag_off_v1_only_drains_its_backlog_and_never_audits_the_bank():
    drain = names(worker.select_loops(legacy_enabled=False, backlog=True))
    assert drain[len(V113_LOOPS) :] == ["ai_jobs_loop", "auto_submit_loop", "essay_grading_loop"]
    assert names(worker.select_loops(legacy_enabled=False, backlog=False)) == V113_LOOPS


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


@pytest.mark.parametrize("flag", [True, False])
def test_run_once_does_not_raise_for_either_flag(monkeypatch, flag):
    """`--once` is what a cron or a smoke test runs: one pass of every loop that applies."""
    from app.config import get_settings

    monkeypatch.setattr(get_settings(), "legacy_html_enabled", flag)
    monkeypatch.setattr(worker, "default_registry", ConsumerRegistry())  # keep the process-wide registry untouched
    asyncio.run(worker.run(once=True))


def test_run_registers_the_grading_consumer_on_the_registry_the_relay_uses(monkeypatch):
    registry = ConsumerRegistry()
    monkeypatch.setattr(worker, "default_registry", registry)
    asyncio.run(worker.run(once=True))
    for event_type in ("attempt.submitted", "attempt.expired"):
        assert [s.consumer_name for s in registry.subscribers(event_type)] == ["grading.grade_attempt"]
