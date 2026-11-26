"""C05 delivery service: start an exam session, serve the paper, submit; under the caller's tenant RLS.

Meant to run as `ulp_exam_session_rw`, a role that cannot read an answer at all (no grant on
`question_version_answers` or `assessment_answer_keys`): the paper is built only from tables that hold none.

* Starting is idempotent per student and paper: a student with an IN_PROGRESS attempt gets that attempt back (F5,
  another device), never a second one. A new attempt gets its own seed, derived from the version's `base_seed`, the
  membership and the attempt number, and `generate_attempt_permutation` fixes the question order and the A..D
  permutation, both stored on the attempt, so every later read, grading and appeals see the same paper.
* `deadline_at = started_at + duration_seconds`, by the server's clock (`now`).
* The paper is served only to the attempt's own membership, while it is IN_PROGRESS and before the deadline.
* Submitting is idempotent on `Idempotency-Key`; an attempt closed after its deadline is AUTO_SUBMITTED.
* Hybrid 2-phase submit: the submit answers at once with an HMAC receipt over what was submitted (attempt, time and a
  digest of every stored response) and says how the grade will arrive. This role cannot read an answer (H-03), so it
  never grades: `attempt.submitted` goes through the outbox to the grading fast lane (`ulp_worker_grading`), which
  scores every deterministic item within about a second; ESSAY items (AI rubric) and IRT/FSRS updates follow on the
  normal lanes. The learner reads the score from `GET /api/v1/attempts/{id}/grade` under the reveal policy.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import insert, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.contracts.delivery import SanitizedExamPaperContract
from app.contracts.events import EventEnvelopeContract
from app.modules.assembly.public import AttemptPermutation, PermutationItemInput, generate_attempt_permutation
from app.modules.assignments.public import AssignmentNotFoundError, check_can_start_assignment
from app.modules.classes.public import ClassroomPolicyError
from app.modules.delivery.internal.models import Attempt
from app.modules.delivery.internal.paper_cache import get_version_structure
from app.modules.delivery.internal.sanitizer import sanitize_exam_paper
from app.modules.outbox.public import enqueue

ATTEMPT_SUBMITTED_EVENT = "attempt.submitted"
ATTEMPT_EXPIRED_EVENT = "attempt.expired"
_TIER_RANK = {"FREE": 0, "STUDENT_PRO": 1, "TEACHER_PRO": 2, "SCHOOL_ENTERPRISE": 3}


class DeliveryNotFoundError(LookupError):
    """The paper or attempt does not exist, is not visible to the tenant or is not the caller's (same answer)."""


class DeliveryForbiddenError(PermissionError):
    """The caller may not sit this paper; `code` is MEMBERSHIP_NOT_ACTIVE, ENTITLEMENT_REQUIRED or
    ATTEMPT_DEADLINE_EXPIRED."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


class DeliveryConflictError(ValueError):
    """A state conflict; `code` is ASSESSMENT_NOT_PUBLISHED, PAPER_UNAVAILABLE, ATTEMPT_ALREADY_SUBMITTED_OR_CLOSED,
    ASSIGNMENT_VERSION_MISMATCH or OPEN_ATTEMPT_OTHER_ASSIGNMENT (a sitting is resumed only by its own assignment)."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True, slots=True)
class AttemptRecord:
    id: uuid.UUID
    tenant_id: uuid.UUID
    assessment_version_id: uuid.UUID
    membership_id: uuid.UUID
    status: str
    started_at: datetime
    deadline_at: datetime
    submitted_at: datetime | None


@dataclass(frozen=True, slots=True)
class AttemptSummary:
    """One of the caller's attempts with the title of its paper, for list screens."""

    id: uuid.UUID
    assessment_id: uuid.UUID
    assessment_title: str
    assessment_version_id: uuid.UUID
    assignment_id: uuid.UUID | None
    status: str
    started_at: datetime
    deadline_at: datetime
    submitted_at: datetime | None


@dataclass(frozen=True, slots=True)
class StartResult:
    attempt: AttemptRecord
    duration_seconds: int
    resumed: bool


RECEIPT_VERSION = "ulp-submit-receipt-v1"
GRADING_MODE_OBJECTIVE_ONLY = "OBJECTIVE_ONLY"  # every item deterministic: the full score comes from the fast lane
GRADING_MODE_HYBRID = "HYBRID"  # deterministic items first, ESSAY items later (AI rubric, then the teacher)


@dataclass(frozen=True, slots=True)
class SubmitReceipt:
    """Proof of what was submitted: the server signs it, the learner keeps it (appeals, a disputed submission)."""

    version: str
    attempt_id: uuid.UUID
    tenant_id: uuid.UUID
    membership_id: uuid.UUID
    assessment_version_id: uuid.UUID
    status: str
    submitted_at: datetime
    response_count: int
    responses_sha256: str
    signature: str  # hex HMAC-SHA256 over the fields above

    def signed_fields(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "attempt_id": str(self.attempt_id),
            "tenant_id": str(self.tenant_id),
            "membership_id": str(self.membership_id),
            "assessment_version_id": str(self.assessment_version_id),
            "status": self.status,
            "submitted_at": self.submitted_at.astimezone(UTC).isoformat(),
            "response_count": self.response_count,
            "responses_sha256": self.responses_sha256,
        }


@dataclass(frozen=True, slots=True)
class SubmitResult:
    attempt: AttemptRecord
    replayed: bool
    receipt: SubmitReceipt | None = None
    grading_mode: str = GRADING_MODE_HYBRID


def _record(row: Attempt) -> AttemptRecord:
    return AttemptRecord(**{f: getattr(row, f) for f in AttemptRecord.__dataclass_fields__})


def derive_attempt_seed(base_seed: int, membership_id: uuid.UUID, attempt_no: int) -> int:
    """A reproducible 62-bit seed of one sitting: the same student's n-th attempt at the same paper version."""
    digest = hashlib.sha256(f"{base_seed}:{membership_id}:{attempt_no}".encode()).digest()
    return int.from_bytes(digest[:8], "big") >> 2


async def _own_attempt(
    session: AsyncSession, attempt_id: uuid.UUID, membership_id: uuid.UUID, *, lock: bool = False
) -> Attempt:
    stmt = select(Attempt).where(Attempt.id == attempt_id).execution_options(populate_existing=True)
    if lock:
        stmt = stmt.with_for_update()
    row = await session.scalar(stmt)
    if row is None or row.membership_id != membership_id:
        raise DeliveryNotFoundError("attempt not found")
    return row


async def _check_assignment_gate(
    session: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    membership_id: uuid.UUID,
    assignment_id: uuid.UUID,
    version_id: uuid.UUID,
    now: datetime,
) -> None:
    """The assignment must exist, hand out this very version, and let this member start a new attempt."""
    pinned = await session.scalar(
        text("SELECT assessment_version_id FROM assessment_assignments WHERE tenant_id = :t AND id = :a"),
        {"t": tenant_id, "a": assignment_id},
    )
    if pinned is None:
        raise DeliveryNotFoundError("assignment not found")
    if pinned != version_id:
        raise DeliveryConflictError(
            "ASSIGNMENT_VERSION_MISMATCH", "the assignment hands out another version of this paper"
        )
    try:
        await check_can_start_assignment(
            session, tenant_id=tenant_id, assignment_id=assignment_id, membership_id=membership_id, now=now
        )
    except AssignmentNotFoundError as exc:
        raise DeliveryNotFoundError("assignment not found") from exc
    except ClassroomPolicyError as exc:
        raise DeliveryForbiddenError(exc.code, str(exc)) from exc


async def start_exam_session(
    session: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    membership_id: uuid.UUID,
    assessment_id: uuid.UUID | None = None,
    share_code: str | None = None,
    assignment_id: uuid.UUID | None = None,
    now: datetime | None = None,
    correlation_id: str | None = None,
) -> StartResult:
    """Start (or resume) the caller's attempt at a published paper (by `assessment_id` or `share_code`).

    With `assignment_id` the attempt is stored against that assignment, which is what the class gradebook reads. A
    new attempt then needs the assignment's window, roster and `max_attempts` gates to pass; resuming an attempt
    already in progress does not (it is the same sitting, not a new one).
    """
    moment = now or datetime.now(UTC)
    if assessment_id is None and not (share_code and share_code.strip()):
        raise DeliveryNotFoundError("assessment not found")
    membership = (
        await session.execute(
            text("SELECT status, entitlement_tier FROM memberships WHERE id = :m"), {"m": membership_id}
        )
    ).one_or_none()
    if membership is None or membership.status != "ACTIVE":
        raise DeliveryForbiddenError("MEMBERSHIP_NOT_ACTIVE", "only an active member can sit a paper")

    if assessment_id is not None:
        paper = (
            await session.execute(
                text(
                    "SELECT id, access_tier, publication_status, rights_status, current_version_id, "
                    "visibility_scope, owner_membership_id "
                    "FROM assessments WHERE id = :a"
                ),
                {"a": assessment_id},
            )
        ).one_or_none()
    else:
        assert share_code is not None
        paper = (
            await session.execute(
                text(
                    "SELECT id, access_tier, publication_status, rights_status, current_version_id, "
                    "visibility_scope, owner_membership_id "
                    "FROM assessments WHERE tenant_id = :t AND upper(share_code) = :code LIMIT 1"
                ),
                {"t": tenant_id, "code": share_code.strip().upper()},
            )
        ).one_or_none()
    if paper is None:
        raise DeliveryNotFoundError("assessment not found")
    if paper.visibility_scope == "LEARNER_PRIVATE" and paper.owner_membership_id != membership_id:
        raise DeliveryNotFoundError("assessment not found")
    if (
        paper.publication_status != "PUBLISHED"
        or paper.current_version_id is None
        or paper.rights_status not in ("OWNED", "LICENSED", "ALLOWED_DERIVATIVE")
    ):
        raise DeliveryConflictError("ASSESSMENT_NOT_PUBLISHED", "the assessment is not published")
    if _TIER_RANK.get(membership.entitlement_tier, 0) < _TIER_RANK[paper.access_tier]:
        raise DeliveryForbiddenError("ENTITLEMENT_REQUIRED", f"a {paper.access_tier} membership is required")

    version = (
        await session.execute(
            text("SELECT id, duration_seconds, base_seed FROM assessment_versions WHERE id = :v"),
            {"v": paper.current_version_id},
        )
    ).one_or_none()
    if version is None:
        raise DeliveryConflictError("PAPER_UNAVAILABLE", "the current version of the assessment is not readable")

    # One sitting at a time per student and paper version: concurrent starts queue here.
    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"),
        {"k": f"attempt-start:{membership_id}:{version.id}"},
    )
    open_attempt = await session.scalar(
        select(Attempt)
        .where(
            Attempt.membership_id == membership_id,
            Attempt.assessment_version_id == version.id,
            Attempt.status == "IN_PROGRESS",
        )
        .order_by(Attempt.started_at.desc())
        .limit(1)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if open_attempt is not None:
        if moment < open_attempt.deadline_at:
            if open_attempt.assignment_id != assignment_id:
                # A sitting belongs to one assignment (or to none, open practice) and is never resumed under
                # another: the answers would count for a gradebook the learner did not ask for, or for none.
                raise DeliveryConflictError(
                    "OPEN_ATTEMPT_OTHER_ASSIGNMENT",
                    "an attempt at this paper is already in progress for "
                    + ("another assignment" if open_attempt.assignment_id else "open practice")
                    + "; submit it or resume it from the attempts list first",
                )
            return StartResult(_record(open_attempt), version.duration_seconds, resumed=True)
        await _close(session, open_attempt, moment, key=None, correlation_id=correlation_id)

    if assignment_id is not None:
        await _check_assignment_gate(
            session,
            tenant_id=tenant_id,
            membership_id=membership_id,
            assignment_id=assignment_id,
            version_id=version.id,
            now=moment,
        )

    attempt_no = (
        await session.scalar(
            text("SELECT count(*) FROM attempts WHERE membership_id = :m AND assessment_version_id = :v"),
            {"m": membership_id, "v": version.id},
        )
        or 0
    ) + 1
    # the locked structure comes from the paper cache (pre-warmed when the paper is assigned or published)
    structure = await get_version_structure(session, version.id)
    if structure is None or not structure.items or not structure.complete:
        raise DeliveryConflictError("PAPER_UNAVAILABLE", "a question of the paper is no longer available")
    items = structure.items
    seed = derive_attempt_seed(version.base_seed, membership_id, attempt_no)
    permutation = generate_attempt_permutation(
        [
            PermutationItemInput(
                question_version_id=i.question_version_id,
                section_code=i.section_code,
                stimulus_id=i.stimulus_id,
                item_type=i.item_type,
                position=i.sequence_order,
            )
            for i in items
        ],
        seed,
    )
    row = (
        await session.execute(
            insert(Attempt)
            .values(
                tenant_id=tenant_id,
                assessment_version_id=version.id,
                assignment_id=assignment_id,
                membership_id=membership_id,
                attempt_seed=seed,
                question_order_ids=list(permutation.ordered_question_ids),
                option_permutations_json={k: list(v) for k, v in permutation.option_permutations.items()},
                started_at=moment,
                deadline_at=moment + timedelta(seconds=version.duration_seconds),
            )
            .returning(Attempt)
        )
    ).scalar_one()
    return StartResult(_record(row), version.duration_seconds, resumed=False)


async def list_attempts(
    session: AsyncSession, *, membership_id: uuid.UUID, status: str | None = None, limit: int = 50
) -> tuple[AttemptSummary, ...]:
    """The caller's own attempts, newest first (never anyone else's)."""
    rows = (
        await session.execute(
            text(
                "SELECT a.id, p.id AS assessment_id, p.title AS assessment_title, a.assessment_version_id, "
                "       a.assignment_id, a.status, a.started_at, a.deadline_at, a.submitted_at "
                "FROM attempts a "
                "JOIN assessment_versions v ON v.id = a.assessment_version_id AND v.tenant_id = a.tenant_id "
                "JOIN assessments p ON p.id = v.assessment_id AND p.tenant_id = v.tenant_id "
                "WHERE a.membership_id = :m AND (CAST(:s AS varchar) IS NULL OR a.status = :s) "
                "ORDER BY a.started_at DESC, a.id DESC LIMIT :n"
            ),
            {"m": membership_id, "s": status, "n": limit},
        )
    ).all()
    return tuple(AttemptSummary(**row._asdict()) for row in rows)


async def get_attempt_paper(
    session: AsyncSession,
    attempt_id: uuid.UUID,
    *,
    membership_id: uuid.UUID,
    now: datetime | None = None,
) -> SanitizedExamPaperContract:
    """The caller's paper, in the stored order and option permutation, with nothing that says an answer."""
    moment = now or datetime.now(UTC)
    attempt = await _own_attempt(session, attempt_id, membership_id)
    if attempt.status != "IN_PROGRESS":
        raise DeliveryConflictError("ATTEMPT_ALREADY_SUBMITTED_OR_CLOSED", f"the attempt is {attempt.status}")
    if moment >= attempt.deadline_at:
        raise DeliveryForbiddenError("ATTEMPT_DEADLINE_EXPIRED", "the deadline of the attempt has passed")

    ids = list(attempt.question_order_ids)
    # answer-free, pre-sanitized structure of the locked version (paper cache); sanitized again below
    structure = await get_version_structure(session, attempt.assessment_version_id)
    if structure is None:
        raise DeliveryConflictError("PAPER_UNAVAILABLE", "the paper of the attempt is no longer readable")
    wanted = set(ids)
    raw_questions = [
        {
            "question_version_id": q.question_version_id,
            "item_type": q.item_type,
            "section_code": q.section_code,
            "stimulus_id": q.stimulus_id,
            "stem_json": q.stem_json,
            "numeric_parse_policy_json": q.numeric_parse_policy_json,
            "options": list(q.options),
        }
        for q in structure.items
        if q.question_version_id in wanted
    ]
    stimuli: Mapping[uuid.UUID, Mapping[str, Any]] = structure.stimuli
    permutation = AttemptPermutation(
        ordered_question_ids=tuple(ids),
        option_permutations={k: tuple(v) for k, v in (attempt.option_permutations_json or {}).items()},
    )
    try:
        return sanitize_exam_paper(
            attempt_id=attempt.id,
            assessment_version_id=attempt.assessment_version_id,
            deadline_at=attempt.deadline_at,
            raw_questions=raw_questions,
            permutation=permutation,
            stimuli_by_id=stimuli,
        )
    except ValueError as exc:  # a question or option the stored order names can no longer be read
        raise DeliveryConflictError("PAPER_UNAVAILABLE", str(exc)) from exc


def _stored_key(attempt_id: uuid.UUID, key: str | None) -> str | None:
    """The stored key is unique across the table, a client key only has to be unique per attempt."""
    return None if key is None else f"{attempt_id}:{key}"


async def _close(
    session: AsyncSession,
    attempt: Attempt,
    moment: datetime,
    *,
    key: str | None,
    correlation_id: str | None,
) -> Attempt:
    """Close an IN_PROGRESS attempt: SUBMITTED in time, AUTO_SUBMITTED after the deadline; announce it."""
    late = moment > attempt.deadline_at
    status = "AUTO_SUBMITTED" if late else "SUBMITTED"
    submitted_at = attempt.deadline_at if late else moment  # a late close counts as the deadline's
    row = (
        await session.execute(
            update(Attempt)
            .where(Attempt.id == attempt.id)
            .values(status=status, submitted_at=submitted_at, submit_idempotency_key=_stored_key(attempt.id, key))
            .returning(Attempt)
            .execution_options(populate_existing=True)
        )
    ).scalar_one()
    if late:
        event_type = ATTEMPT_EXPIRED_EVENT
        payload: dict[str, Any] = {
            "tenant_id": str(attempt.tenant_id),
            "attempt_id": str(attempt.id),
            "deadline_at": attempt.deadline_at.isoformat(),
            "auto_submitted_at": moment.isoformat(),
        }
    else:
        event_type = ATTEMPT_SUBMITTED_EVENT
        payload = {
            "tenant_id": str(attempt.tenant_id),
            "attempt_id": str(attempt.id),
            "membership_id": str(attempt.membership_id),
            "assessment_version_id": str(attempt.assessment_version_id),
            "submitted_at": moment.isoformat(),
        }
    await enqueue(
        session,
        EventEnvelopeContract(
            event_type=event_type,
            tenant_id=attempt.tenant_id,
            aggregate_type="attempt",
            aggregate_id=attempt.id,
            correlation_id=correlation_id,
            payload=payload,
        ),
    )
    return row


def _canonical(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str).encode("utf-8")


def _receipt_key() -> bytes:
    """A key of its own, derived from SECRET_KEY with a fixed label (never the raw session/JWT secret)."""
    from app.config import get_settings

    return hmac.new(get_settings().secret_key.encode("utf-8"), RECEIPT_VERSION.encode(), hashlib.sha256).digest()


def sign_receipt_fields(fields: Mapping[str, Any], *, key: bytes | None = None) -> str:
    return hmac.new(key or _receipt_key(), _canonical(dict(fields)), hashlib.sha256).hexdigest()


def verify_submit_receipt(fields: Mapping[str, Any], signature: str, *, key: bytes | None = None) -> bool:
    """True when `signature` is the server's signature of exactly these receipt fields (constant-time compare).

    `submitted_at` may come back in any ISO 8601 spelling of the same instant ("Z" or "+00:00")."""
    normalized = {**fields}
    raw_time = normalized.get("submitted_at")
    try:
        moment = raw_time if isinstance(raw_time, datetime) else datetime.fromisoformat(str(raw_time))
        if moment.tzinfo is None:
            return False
        normalized["submitted_at"] = moment.astimezone(UTC).isoformat()
    except ValueError:
        return False
    expected = sign_receipt_fields(normalized, key=key)
    return hmac.compare_digest(expected, str(signature).strip().lower())


async def _build_receipt(session: AsyncSession, attempt: Attempt) -> SubmitReceipt:
    """Deterministic: a closed attempt's responses no longer change, so a replay signs the same receipt."""
    rows = (
        await session.execute(
            text(
                "SELECT question_version_id, current_revision_no, response_payload FROM responses "
                "WHERE attempt_id = :a ORDER BY question_version_id"
            ),
            {"a": attempt.id},
        )
    ).all()
    entries = [
        [str(r.question_version_id), r.current_revision_no, hashlib.sha256(_canonical(r.response_payload)).hexdigest()]
        for r in rows
    ]
    digest = hashlib.sha256(_canonical(entries)).hexdigest()
    assert attempt.submitted_at is not None
    unsigned = SubmitReceipt(
        version=RECEIPT_VERSION,
        attempt_id=attempt.id,
        tenant_id=attempt.tenant_id,
        membership_id=attempt.membership_id,
        assessment_version_id=attempt.assessment_version_id,
        status=attempt.status,
        submitted_at=attempt.submitted_at,
        response_count=len(rows),
        responses_sha256=digest,
        signature="",
    )
    return SubmitReceipt(**{**{f: getattr(unsigned, f) for f in SubmitReceipt.__dataclass_fields__},
                            "signature": sign_receipt_fields(unsigned.signed_fields())})  # fmt: skip


async def _grading_mode(session: AsyncSession, version_id: uuid.UUID) -> str:
    structure = await get_version_structure(session, version_id)
    if structure is not None and structure.is_objective_only:
        return GRADING_MODE_OBJECTIVE_ONLY
    return GRADING_MODE_HYBRID


async def submit_attempt(
    session: AsyncSession,
    attempt_id: uuid.UUID,
    *,
    membership_id: uuid.UUID,
    idempotency_key: str | None = None,
    now: datetime | None = None,
    correlation_id: str | None = None,
) -> SubmitResult:
    """Submit the caller's attempt; the same Idempotency-Key replays the first answer, another one is a conflict."""
    moment = now or datetime.now(UTC)
    attempt = await _own_attempt(session, attempt_id, membership_id, lock=True)
    if attempt.status != "IN_PROGRESS":
        if idempotency_key is not None and attempt.submit_idempotency_key == _stored_key(attempt.id, idempotency_key):
            return SubmitResult(
                _record(attempt),
                replayed=True,
                receipt=await _build_receipt(session, attempt),
                grading_mode=await _grading_mode(session, attempt.assessment_version_id),
            )
        raise DeliveryConflictError("ATTEMPT_ALREADY_SUBMITTED_OR_CLOSED", f"the attempt is already {attempt.status}")
    closed = await _close(session, attempt, moment, key=idempotency_key, correlation_id=correlation_id)
    return SubmitResult(
        _record(closed),
        replayed=False,
        receipt=await _build_receipt(session, closed),
        grading_mode=await _grading_mode(session, closed.assessment_version_id),
    )
