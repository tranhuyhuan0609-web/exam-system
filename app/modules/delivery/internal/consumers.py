"""Outbox consumers of C05 delivery.

`rights.takedown.executed` (G02; the event catalog names C05 among its consumers): when the target is a QUESTION,
every cached paper structure holding it is dropped at once (`paper_cache.invalidate_question`), so no new sitting is
built from a cached copy of a taken-down question. The next start reloads the version under RLS: a question that is
no longer readable makes the paper PAPER_UNAVAILABLE.

The module boundary stays one-way: `questions` / `audit` never import delivery, they only announce the event. The
handler reads no table (the cache keeps its own `question -> entries` index, so a SYSTEM_PUBLIC question sitting in
many tenants' papers needs no cross-tenant read) and runs under the least privileged inbox role. A cache that cannot
be reached raises, so the relay retries the event instead of recording it as handled.
"""

from __future__ import annotations

import logging
import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from app.contracts.events import EventEnvelopeContract
from app.modules.delivery.internal.paper_cache import invalidate_question
from app.modules.outbox.public import ConsumerRegistry, default_registry
from app.platform.tenancy import DbRole

logger = logging.getLogger(__name__)

TAKEDOWN_EVENT = "rights.takedown.executed"
PAPER_CACHE_TAKEDOWN_CONSUMER = "delivery.paper_cache_takedown"


async def drop_cached_papers_on_takedown(session: AsyncSession, envelope: EventEnvelopeContract) -> None:
    payload = envelope.payload
    if str(payload.get("target_entity_type", "")).upper() != "QUESTION":
        return
    question_id = uuid.UUID(str(payload["target_entity_id"]))
    dropped = await invalidate_question(question_id)
    logger.info("takedown of question %s: %d cached paper(s) dropped", question_id, dropped)


def register_delivery_consumers(registry: ConsumerRegistry | None = None) -> None:
    """Subscribe the delivery consumers. Safe to call more than once."""
    target = registry if registry is not None else default_registry
    if any(s.consumer_name == PAPER_CACHE_TAKEDOWN_CONSUMER for s in target.subscribers(TAKEDOWN_EVENT)):
        return
    target.subscribe(
        TAKEDOWN_EVENT, PAPER_CACHE_TAKEDOWN_CONSUMER, drop_cached_papers_on_takedown, role=DbRole.WORKER_INGESTION
    )
