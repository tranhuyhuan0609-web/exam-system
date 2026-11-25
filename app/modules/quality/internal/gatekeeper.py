"""Flow 3 of the question pipeline: independent verification, classification, the 12 hard rules, publication.

`run_gate` takes one repaired DRAFT version (event `question.repaired`), inside the caller's tenant transaction
(ulp_app_rw: the gate must read the answer), and ends in exactly one of:

* PUBLISHED   every rule passed: the question is VERIFIED / ALLOWED_DERIVATIVE and published (the publish itself
              writes `question.version.published` to the outbox). A PENDING_REVIEW question of crawled or
              self-declared origin (CRW-, PDF-, SIM-, LEG-) is VERIFIED only and goes to REVIEW with
              RIGHTS_PENDING_REVIEW: the gate never grants such rights;
* REVIEW      a teacher must look (answer conflict, unavailable sandbox, fixable defect): `question.review.required`;
* QUARANTINED the question is discarded (duplicate of a published one, pure drawing task): `question.quarantined`;
* SKIPPED     nothing to do (unknown version, already published or frozen).

Fail-closed: anything that cannot be proven (sandbox down, no independent check of a computed answer) is REVIEW,
never PUBLISHED. The caller commits; the outbox rows go with the decision.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.contracts.event_catalog import QuestionReviewRequiredPayload
from app.contracts.events import EventEnvelopeContract
from app.contracts.question_pipeline import (
    EVENT_QUARANTINED,
    EVENT_REVIEW_REQUIRED,
    QuestionQuarantinedPayload,
)
from app.modules.outbox.public import enqueue
from app.modules.quality.internal.answers import canonicalize_numeric_answer
from app.modules.quality.internal.sympy_runner import AnswerCheck, verify_numeric_answer
from app.modules.questions.public import (
    QUARANTINE,
    Fingerprint,
    GateSnapshot,
    PublishGateBlockedError,
    QuestionConflictError,
    QuestionNotFoundError,
    QuestionValidationFailedError,
    Violation,
    apply_classification,
    check_zero_defect,
    classify_short_answer,
    fingerprint_of_json,
    is_computation,
    load_gate_snapshot,
    load_published_fingerprints,
    mark_verified,
    probe_assets,
    publish_question_version,
    validate_question_version,
)

PUBLISHED = "PUBLISHED"
RIGHTS_PENDING_REVIEW = "RIGHTS_PENDING_REVIEW"  # verified, held for a rights decision
QUARANTINED = "QUARANTINED"
REVIEW_REQUIRED = "REVIEW"
SKIPPED = "SKIPPED"
REVIEW_QUEUE = "question_review_dlq"

Verifier = Callable[[str, str], AnswerCheck]


@dataclass(frozen=True, slots=True)
class GateOutcome:
    verdict: str
    version_id: uuid.UUID
    codes: tuple[str, ...] = ()


def _numeric_target(snapshot: GateSnapshot, value: str | None) -> str | None:
    """The number an independent expression must reproduce: the short answer, or the correct option's number."""
    if value is not None:
        return value
    if snapshot.item_type == "SINGLE_CHOICE":
        correct = snapshot.answer_schema.get("correct_option")
        for option in snapshot.options_json:
            if option.get("key") == correct and canonicalize_numeric_answer(str(option.get("text", ""))) is not None:
                return str(option.get("text", ""))
    return None


def _existing_corroborated_by_ai(snapshot: GateSnapshot, rationale: dict[str, Any]) -> bool:
    """True when a printed source key (`EXISTING`) matches AI independent solve `key_votes` without conflicts."""
    if rationale.get("answer_source") != "EXISTING" or rationale.get("answer_conflict"):
        return False
    warns = {str(w) for w in (rationale.get("warnings") or ())}
    if "NUMERIC_CHECK_MISMATCH" in warns or "AI_DISAGREES_WITH_SOURCE_KEY" in warns:
        return False
    votes = [str(v).strip() for v in (rationale.get("key_votes") or ()) if str(v).strip()]
    if not votes:
        return False
    if snapshot.item_type == "SINGLE_CHOICE":
        target = str(snapshot.answer_schema.get("correct_option") or "").strip().upper()
        return bool(target) and all(v.upper() == target for v in votes)
    if snapshot.item_type == "SHORT_NUMERIC":
        target = canonicalize_numeric_answer(str(snapshot.answer_schema.get("value") or ""))
        return target is not None and all(canonicalize_numeric_answer(v) == target for v in votes)
    return False


async def independent_check(
    snapshot: GateSnapshot,
    *,
    numeric_value: str | None,
    expression: str | None,
    verifier: Verifier,
    promoted_from_essay: bool = False,
) -> tuple[str, ...]:
    """Cross-check the stored answer with an independent solve; returns failure codes (empty: nothing contradicts).

    Fail-closed: a sandbox that cannot answer (`SANDBOX_*`), or a computed answer with no independent evidence at all,
    is a failure code, not a pass.
    """
    codes: list[str] = []
    rationale = snapshot.rationale
    if rationale.get("needs_review"):
        codes.append("KEY_NEEDS_REVIEW")
    if rationale.get("numeric_check") == "MISMATCH":
        codes.append("ANSWER_CONFLICT_AT_INGEST")
    stored = rationale.get("numeric_expression")
    expression = expression or (stored if isinstance(stored, str) else None)
    target = _numeric_target(snapshot, numeric_value)
    if expression and target is not None:
        check = await asyncio.to_thread(verifier, expression, target)
        if check.matches:
            return tuple(codes)
        unavailable = bool(check.error and check.error.startswith("SANDBOX_"))
        codes.append("VERIFICATION_UNAVAILABLE" if unavailable else "ANSWER_CONFLICT")
    elif (
        not promoted_from_essay
        and target is not None
        and snapshot.item_type in ("SHORT_NUMERIC", "SINGLE_CHOICE")
        and is_computation(snapshot.stem_text)
        and rationale.get("numeric_check") != "MATCH"
        and not _existing_corroborated_by_ai(snapshot, rationale)
    ):
        codes.append("NO_INDEPENDENT_VERIFICATION")
    return tuple(codes)


async def _decide(
    session: AsyncSession,
    snapshot: GateSnapshot,
    *,
    verdict: str,
    codes: tuple[str, ...],
    correlation_id: str | None,
    causation_id: uuid.UUID | None,
) -> GateOutcome:
    if verdict == QUARANTINED:
        event_type = EVENT_QUARANTINED
        payload: Any = QuestionQuarantinedPayload(
            tenant_id=snapshot.tenant_id,
            question_id=snapshot.question_id,
            version_id=snapshot.version_id,
            stable_code=snapshot.stable_code,
            reason_codes=codes,
        )
    else:
        event_type = EVENT_REVIEW_REQUIRED
        payload = QuestionReviewRequiredPayload(
            tenant_id=snapshot.tenant_id,
            entity_id=snapshot.version_id,
            reason_codes=codes,
            severity="HIGH" if any(c.startswith("ANSWER_CONFLICT") for c in codes) else "MEDIUM",
            queue_name=REVIEW_QUEUE,
        )
    await enqueue(
        session,
        EventEnvelopeContract(
            event_type=event_type,
            tenant_id=snapshot.tenant_id,
            aggregate_type="question",
            aggregate_id=snapshot.question_id,
            correlation_id=correlation_id,
            causation_id=causation_id,
            payload=payload.model_dump(mode="json"),
        ),
    )
    return GateOutcome(verdict, snapshot.version_id, codes)


async def run_gate(
    session: AsyncSession,
    *,
    version_id: uuid.UUID,
    approved_by: uuid.UUID,
    published_fingerprints: set[Fingerprint] | None = None,
    independent_expression: str | None = None,
    verifier: Verifier = verify_numeric_answer,
    correlation_id: str | None = None,
    causation_id: uuid.UUID | None = None,
) -> GateOutcome:
    """Judge one repaired draft version; see the module docstring for the four outcomes.

    `published_fingerprints` is the caller's cache of the tenant's published questions (loaded when None); a
    publish adds the new fingerprint to it, so one cache serves a whole consumer run.
    """
    snapshot = await load_gate_snapshot(session, version_id)
    if snapshot is None:
        return GateOutcome(SKIPPED, version_id, ("VERSION_NOT_FOUND",))
    if snapshot.is_immutable or snapshot.publication_status != "DRAFT":
        return GateOutcome(SKIPPED, version_id, ("ALREADY_PUBLISHED_OR_FROZEN",))

    # SHORT_NUMERIC <-> ESSAY and ALSO_ESSAY, decided on the answer the draft carries.
    new = classify_short_answer(
        item_type=snapshot.item_type,
        stem_text=snapshot.stem_text,
        answer_schema=snapshot.answer_schema,
        rationale=snapshot.rationale,
        tags=snapshot.exam_framework_tags,
    )
    prev_item_type = snapshot.item_type
    if await apply_classification(session, snapshot, new):
        snapshot = await load_gate_snapshot(session, version_id) or snapshot
    promoted_from_essay = prev_item_type == "ESSAY" and snapshot.item_type == "SHORT_NUMERIC"
    numeric_value = None if snapshot.answer_schema.get("value") is None else str(snapshot.answer_schema["value"])

    if published_fingerprints is None:
        published_fingerprints = await load_published_fingerprints(
            session, snapshot.tenant_id, exclude_question_id=snapshot.question_id
        )
    probes = await probe_assets(session, snapshot.asset_ids | _media_ids(snapshot))
    violations: tuple[Violation, ...] = check_zero_defect(
        snapshot, asset_probes=probes, published_fingerprints=frozenset(published_fingerprints)
    )
    if violations:
        verdict = QUARANTINED if any(v.disposition == QUARANTINE for v in violations) else REVIEW_REQUIRED
        codes = tuple(dict.fromkeys(v.code for v in violations))
        return await _decide(session, snapshot, verdict=verdict, codes=codes,
                             correlation_id=correlation_id, causation_id=causation_id)  # fmt: skip

    failures = await independent_check(
        snapshot,
        numeric_value=numeric_value,
        expression=independent_expression,
        verifier=verifier,
        promoted_from_essay=promoted_from_essay,
    )
    if failures:
        return await _decide(session, snapshot, verdict=REVIEW_REQUIRED, codes=failures,
                             correlation_id=correlation_id, causation_id=causation_id)  # fmt: skip

    if snapshot.rights_held:
        # every quality check passed, but the rights of a crawled / self-declared question are a person's decision:
        # VERIFIED, rights left PENDING_REVIEW, not published, and a review task says why
        report = await validate_question_version(session, snapshot.version_id)
        if not report.valid:
            return await _decide(session, snapshot, verdict=REVIEW_REQUIRED, codes=(f"INVALID:{report.code}",),
                                 correlation_id=correlation_id, causation_id=causation_id)  # fmt: skip
        await mark_verified(session, snapshot.question_id, clear_rights=False)
        return await _decide(session, snapshot, verdict=REVIEW_REQUIRED, codes=(RIGHTS_PENDING_REVIEW,),
                             correlation_id=correlation_id, causation_id=causation_id)  # fmt: skip

    try:
        report = await validate_question_version(session, snapshot.version_id)
        if not report.valid:
            raise QuestionValidationFailedError(report.code or "INVALID", report.message or "invalid")
        async with session.begin_nested():  # a blocked publish must not leave the question VERIFIED
            await mark_verified(session, snapshot.question_id)
            await publish_question_version(
                session,
                snapshot.version_id,
                approved_by=approved_by,
                correlation_id=correlation_id,
                require_version_review=False,
            )
    except QuestionValidationFailedError as exc:
        return await _decide(session, snapshot, verdict=REVIEW_REQUIRED, codes=(f"INVALID:{exc.code}",),
                             correlation_id=correlation_id, causation_id=causation_id)  # fmt: skip
    except PublishGateBlockedError as exc:
        return await _decide(session, snapshot, verdict=REVIEW_REQUIRED, codes=tuple(exc.codes) or ("PUBLISH_BLOCKED",),
                             correlation_id=correlation_id, causation_id=causation_id)  # fmt: skip
    except (QuestionConflictError, QuestionNotFoundError) as exc:
        return GateOutcome(SKIPPED, snapshot.version_id, (type(exc).__name__,))
    published_fingerprints.add(fingerprint_of_json(snapshot.stem_json, snapshot.options_json))
    return GateOutcome(PUBLISHED, snapshot.version_id)


def _media_ids(snapshot: GateSnapshot) -> frozenset[uuid.UUID]:
    ids: set[uuid.UUID] = set()
    for media in snapshot.stem_json.get("media") or ():
        try:
            ids.add(uuid.UUID(str(media.get("asset_id"))))
        except (ValueError, AttributeError):
            continue
    return frozenset(ids)
