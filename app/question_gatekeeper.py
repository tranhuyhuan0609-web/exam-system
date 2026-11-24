"""Kafka side of the question pipeline: the gatekeeper consumer (flow 3).

    python -m app.question_gatekeeper --approved-by <user uuid>

The outbox -> Kafka relay needs no process of its own: `app.worker` registers the Kafka sinks on its relay when
KAFKA_BOOTSTRAP_SERVERS is set. The gatekeeper reads `h2edu.questions.repaired.v1` and, per message, opens one
tenant transaction as ulp_app_rw and runs `run_gate`; the offset is committed after that transaction.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys
import uuid
from typing import Any

from app.config import get_settings
from app.contracts.events import EventEnvelopeContract
from app.contracts.question_pipeline import TOPIC_REPAIRED, QuestionRepairedPayload
from app.modules.quality.public import GateOutcome, Verifier, run_gate, verify_numeric_answer
from app.modules.questions.public import load_published_fingerprints
from app.platform.kafka_bus import consume
from app.platform.tenancy import DbRole, tenant_transaction

log = logging.getLogger("app.question_gatekeeper")
GATEKEEPER_GROUP = "h2edu-gatekeeper"


class Gatekeeper:
    """Handles `question.repaired` messages; keeps one cache of published fingerprints per tenant."""

    def __init__(self, approved_by: uuid.UUID, *, verifier: Verifier = verify_numeric_answer) -> None:
        self.approved_by = approved_by
        self.verifier = verifier
        self._fingerprints: dict[uuid.UUID, set] = {}

    async def handle(self, message: dict[str, Any]) -> GateOutcome:
        envelope = EventEnvelopeContract.model_validate(message)
        payload = QuestionRepairedPayload.model_validate(envelope.payload)
        async with tenant_transaction(envelope.tenant_id, role=DbRole.APP_RW) as session:
            cache = self._fingerprints.get(envelope.tenant_id)
            if cache is None:  # a draft is never in the set: one load per tenant serves the whole run
                cache = self._fingerprints[envelope.tenant_id] = await load_published_fingerprints(
                    session, envelope.tenant_id
                )
            outcome = await run_gate(
                session,
                version_id=payload.version_id,
                approved_by=self.approved_by,
                published_fingerprints=cache,
                independent_expression=payload.independent_expression,
                verifier=self.verifier,
                correlation_id=envelope.correlation_id,
                causation_id=envelope.event_id,
            )
        log.info("gate %s: %s %s", outcome.version_id, outcome.verdict, ",".join(outcome.codes))
        return outcome


async def run_gatekeeper(approved_by: uuid.UUID) -> None:
    gatekeeper = Gatekeeper(approved_by)

    async def handler(message: dict[str, Any]) -> None:
        await gatekeeper.handle(message)

    await consume(TOPIC_REPAIRED, GATEKEEPER_GROUP, handler)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    parser = argparse.ArgumentParser(prog="python -m app.question_gatekeeper")
    parser.add_argument(
        "--approved-by", default=get_settings().gatekeeper_actor_id, help="user id recorded as approver"
    )
    args = parser.parse_args()
    if not args.approved_by:
        parser.error("--approved-by (or GATEKEEPER_ACTOR_ID) is required")
    if sys.platform == "win32":  # aiokafka / asyncpg are happiest on the selector loop
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    asyncio.run(run_gatekeeper(uuid.UUID(args.approved_by)))


if __name__ == "__main__":
    main()
