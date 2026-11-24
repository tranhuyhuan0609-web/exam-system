"""Kafka consumer for Flow 2 of the question pipeline: the draft repairer (`h2edu.questions.ingested.v1`).

    python -m app.question_repairer

Consumes `question.draft.ingested` from `h2edu.questions.ingested.v1`, runs `run_repair` inside a tenant
transaction (`ulp_app_rw`) using the tenant's verified PUBLISHED Golden Corpus exemplars, and writes
`question.repaired` to the outbox (which the relay forwards to `h2edu.questions.repaired.v1` for Flow 3).
"""

from __future__ import annotations

import asyncio
import logging
import sys
from typing import Any

from app.contracts.events import EventEnvelopeContract
from app.contracts.question_pipeline import TOPIC_INGESTED, QuestionDraftIngestedPayload
from app.modules.quality.public import RepairOutcome, run_repair
from app.platform.kafka_bus import consume
from app.platform.tenancy import DbRole, tenant_transaction

log = logging.getLogger("app.question_repairer")
REPAIRER_GROUP = "h2edu-repairer"


class QuestionRepairer:
    """Handles `question.draft.ingested` messages and emits `question.repaired`."""

    async def handle(self, message: dict[str, Any]) -> RepairOutcome:
        envelope = EventEnvelopeContract.model_validate(message)
        payload = QuestionDraftIngestedPayload.model_validate(envelope.payload)
        async with tenant_transaction(envelope.tenant_id, role=DbRole.APP_RW) as session:
            outcome = await run_repair(
                session,
                version_id=payload.version_id,
                correlation_id=envelope.correlation_id,
                causation_id=envelope.event_id,
            )
        log.info(
            "repair %s (%s): %s codes=%s exemplars=%s",
            outcome.version_id,
            payload.stable_code,
            outcome.verdict,
            ",".join(outcome.repair_codes),
            ",".join(outcome.exemplar_codes),
        )
        return outcome


async def run_repairer() -> None:
    repairer = QuestionRepairer()

    async def handler(message: dict[str, Any]) -> None:
        await repairer.handle(message)

    await consume(TOPIC_INGESTED, REPAIRER_GROUP, handler)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    asyncio.run(run_repairer())


if __name__ == "__main__":
    main()
