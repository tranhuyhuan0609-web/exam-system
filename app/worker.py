"""Background worker (V11.3): everything runs as the narrow roles of the modules it calls, never as a superuser.

Loops, all always on:

* the attempt-expiry sweep: overdue IN_PROGRESS attempts become AUTO_SUBMITTED and announce ``attempt.expired``;
* the outbox relay: delivers pending events to their registered consumers; the grading consumer (C07) grades every
  attempt that is submitted or auto-submitted, so a grade exists without a teacher asking for it;
* essay grading: ESSAY items an initial grade left at 0 are scored by the AI against their rubric (RUBRIC_AI revisions);
* the question audit: Job 1 (font / LaTeX / topic healer, free) then Job 2 (independent second solve of new questions);
* the site-crawl queue: the listing and question pages of the crawler sources that were started.

The AI and the network always run with no database transaction open.

    python -m app.worker          # run forever
    python -m app.worker --once   # one pass of each loop, then exit
"""

import argparse
import asyncio
import logging
import sys
from collections.abc import Awaitable, Callable

from app.config import get_settings
from app.infrastructure.ai_solver import AiSolver
from app.modules.crawler.public import process_crawl_queue_once
from app.modules.delivery.public import register_delivery_consumers
from app.modules.grading.public import GRADED_ON_EVENTS, grade_pending_essays_once, register_grading_consumers
from app.modules.outbox.public import default_registry, register_kafka_sinks, run_outbox_relay
from app.modules.quality.public import AuditState, run_audit_jobs_once, verify_numeric_answer
from app.modules.search.public import register_search_consumers
from app.ops.attempt_expiry import expire_overdue_attempts
from app.platform.kafka_bus import KafkaBus

log = logging.getLogger("app.worker")

V113_EXPIRY_SECONDS = 60  # attempts: the deadline is exact, a minute of delay is enough
OUTBOX_RELAY_SECONDS = 2
OUTBOX_BATCH = 100
# Grading fast lane (hybrid 2-phase submit): only attempt.submitted / attempt.expired, polled often, small batches, so
# the deterministic score of a submitted attempt is there about a second later even with an ingestion backlog.
GRADING_LANE_SECONDS = 0.25
GRADING_LANE_BATCH = 25
V113_ESSAY_SECONDS = 15  # AI essay grading of V11.3 grades (RUBRIC_AI revisions)
V113_AUDIT_SECONDS = 60  # Job 1 healer + Job 2 double-blind on newly imported questions
V113_CRAWL_SECONDS = 10  # site crawls: a few queued pages per tenant per pass (each domain keeps its own interval)
V113_CRAWL_BATCH = 5


async def v113_expire_attempts_once(batch: int = 500) -> int:
    """Auto-submit every overdue attempt of the V11.3 tables (one transaction per batch); returns how many."""
    total = 0
    while True:
        done = await expire_overdue_attempts(batch_size=batch)
        total += done
        if done < batch:
            return total


async def v113_expiry_loop() -> None:
    while True:
        try:
            if closed := await v113_expire_attempts_once():
                log.info("Auto-submitted %s expired V11.3 attempt(s)", closed)
        except Exception:  # never let a DB hiccup stop the loop
            log.exception("V11.3 attempt expiry failed")
        await asyncio.sleep(V113_EXPIRY_SECONDS)


_essay_failures: dict = {}
_audit_state = AuditState()


def v113_solver() -> AiSolver:
    """The shared AI solver of the V11.3 jobs (SymPy sandbox as the numeric cross-check)."""
    return AiSolver(numeric_checker=verify_numeric_answer)


async def v113_essay_grading_once() -> int:
    """Score the pending ESSAY items of every tenant (AI outside any transaction); returns the revisions written."""
    return await grade_pending_essays_once(v113_solver(), failures=_essay_failures)


async def v113_essay_loop() -> None:
    while True:
        try:
            if written := await v113_essay_grading_once():
                log.info("AI graded the essays of %s V11.3 grade(s)", written)
        except Exception:
            log.exception("V11.3 essay grading failed")
        await asyncio.sleep(V113_ESSAY_SECONDS)


async def v113_audit_once() -> None:
    """Job 1 (font / LaTeX / topic, free) then Job 2 (double-blind key check, AI) on new questions of every tenant."""
    stats = await run_audit_jobs_once(v113_solver(), state=_audit_state)
    if stats.healed or stats.tagged or stats.checked:
        log.info("Question audit: %s", stats)


async def v113_audit_loop() -> None:
    while True:
        try:
            await v113_audit_once()
        except Exception:
            log.exception("V11.3 question audit failed")
        await asyncio.sleep(V113_AUDIT_SECONDS)


async def v113_crawl_once() -> int:
    """One pass of every tenant's site-crawl queue (listings queue their links, question pages become DRAFTs)."""
    from app.platform.tenancy import active_tenant_ids

    done = 0
    for tenant_id in await active_tenant_ids():
        stats = await process_crawl_queue_once(tenant_id, v113_solver(), limit=V113_CRAWL_BATCH)
        done += stats.listings + stats.details
        if stats.failed:
            log.warning("Crawl queue of tenant %s: %s", tenant_id, stats.errors[:5])
    return done


async def v113_crawl_loop() -> None:
    while True:
        try:
            if fetched := await v113_crawl_once():
                log.info("Crawled %s queued page(s)", fetched)
        except Exception:
            log.exception("V11.3 crawl queue failed")
        await asyncio.sleep(V113_CRAWL_SECONDS)


_warned_no_consumers = False


async def outbox_relay_once(batch: int = OUTBOX_BATCH) -> int:
    """Deliver due outbox events; returns how many were claimed.

    With no consumer registered the relay would mark every event PUBLISHED although nothing handled it, so the
    events are left PENDING (a consumer registered later still receives them) and a warning is logged once.
    """
    global _warned_no_consumers
    if not default_registry.has_subscribers():
        if not _warned_no_consumers:
            log.warning("Outbox relay idle: no consumer is registered, events stay PENDING")
            _warned_no_consumers = True
        return 0
    stats = await run_outbox_relay(batch)
    if stats.failed or stats.handler_errors:
        log.warning("Outbox relay: %s", stats)
    return stats.claimed


async def grading_fast_lane_once(batch: int = GRADING_LANE_BATCH) -> int:
    """One pass of the grading fast lane; returns how many closed attempts were claimed."""
    stats = await run_outbox_relay(batch, event_types=GRADED_ON_EVENTS)
    if stats.failed or stats.handler_errors:
        log.warning("Grading fast lane: %s", stats)
    return stats.claimed


async def grading_fast_lane_loop() -> None:
    while True:
        try:
            claimed = await grading_fast_lane_once()
        except Exception:
            log.exception("Grading fast lane failed")
            claimed = 0
        if claimed < GRADING_LANE_BATCH:
            await asyncio.sleep(GRADING_LANE_SECONDS)


async def outbox_relay_loop() -> None:
    while True:
        try:
            claimed = await outbox_relay_once()
        except Exception:
            log.exception("Outbox relay failed")
            claimed = 0
        if claimed < OUTBOX_BATCH:  # a full batch means more is waiting: go on without sleeping
            await asyncio.sleep(OUTBOX_RELAY_SECONDS)


Loop = Callable[[], Awaitable[None]]


def select_loops() -> list[Loop]:
    """The background loops of the worker."""
    return [
        v113_expiry_loop,
        grading_fast_lane_loop,
        outbox_relay_loop,
        v113_essay_loop,
        v113_audit_loop,
        v113_crawl_loop,
    ]


async def run(once: bool = False) -> None:
    log.info("Worker started")
    register_grading_consumers(default_registry)  # attempt.submitted / attempt.expired -> an automatic grade
    register_search_consumers(default_registry)  # content / question published -> search_documents
    register_delivery_consumers(default_registry)  # rights.takedown.executed (QUESTION) -> drop cached papers
    if get_settings().kafka_bootstrap_servers:  # question events go on to Kafka, ack'd before they are PUBLISHED
        register_kafka_sinks(KafkaBus())
    if once:
        await v113_expire_attempts_once()
        await outbox_relay_once()
        await v113_essay_grading_once()
        await v113_audit_once()
        await v113_crawl_once()
        return
    await asyncio.gather(*(loop() for loop in select_loops()))


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    parser = argparse.ArgumentParser(prog="python -m app.worker")
    parser.add_argument("--once", action="store_true", help="one pass of each loop, then exit")
    args = parser.parse_args()
    get_settings()
    try:
        asyncio.run(run(once=args.once))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
