"""FastAPI /api/v1 routes for C05 delivery: start an exam session, read the paper, submit.

The tenant and the membership come only from the signed JWT. The routes run as `ulp_exam_session_rw`, a database
role with no grant on any answer table: the paper they serve cannot contain a key, whatever a bug might try.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Header, Query, Request, status
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.contracts.delivery import SanitizedExamPaperContract
from app.modules.delivery.internal.live_proctor import live_proctor_snapshot, resolve_proctor_scope
from app.modules.delivery.internal.service import (
    GRADING_MODE_OBJECTIVE_ONLY,
    AttemptRecord,
    DeliveryConflictError,
    DeliveryForbiddenError,
    DeliveryNotFoundError,
    get_attempt_paper,
    list_attempts,
    start_exam_session,
    submit_attempt,
)
from app.platform.auth_context import (
    ActorContext,
    AuthTokenError,
    TenantSpoofingError,
)
from app.platform.errors import PlatformErrorCode
from app.platform.http_auth import OptionalBearer, problem_json, verify_actor
from app.platform.pagination import resolve_correlation_id
from app.platform.sse import SSE_HEADERS, poll_event_stream
from app.platform.tenancy import DbRole, tenant_transaction

router = APIRouter(prefix="/api/v1", tags=["delivery"])

IdempotencyKey = Annotated[str | None, Header(alias="Idempotency-Key", min_length=1, max_length=64)]


class StartRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    assessment_id: uuid.UUID | None = None
    share_code: str | None = Field(default=None, min_length=4, max_length=20)
    # The class assignment this sitting belongs to (its gradebook reads it); omit for open practice.
    assignment_id: uuid.UUID | None = None

    @model_validator(mode="after")
    def _require_target(self) -> StartRequest:
        if self.assessment_id is None and not (self.share_code and self.share_code.strip()):
            raise ValueError("assessment_id or share_code is required")
        return self


class AttemptResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    attempt_id: uuid.UUID
    assessment_version_id: uuid.UUID
    status: str
    started_at: datetime
    deadline_at: datetime
    submitted_at: datetime | None


class StartResponse(AttemptResponse):
    duration_seconds: int
    resumed: bool


class SubmitReceiptResponse(BaseModel):
    """Signed proof of the submission (HMAC-SHA256 over every field but `signature`, canonical JSON)."""

    model_config = ConfigDict(extra="forbid")

    version: str
    attempt_id: uuid.UUID
    tenant_id: uuid.UUID
    membership_id: uuid.UUID
    assessment_version_id: uuid.UUID
    status: str
    submitted_at: str  # exactly the signed string (UTC ISO 8601)
    response_count: int
    responses_sha256: str
    signature: str


class GradingPlanResponse(BaseModel):
    """How the grade arrives after the submit (phase 2): poll `result_url` (the reveal policy decides visibility)."""

    model_config = ConfigDict(extra="forbid")

    mode: str  # OBJECTIVE_ONLY | HYBRID
    objective_status: str  # QUEUED: the grading fast lane scores every deterministic item
    essay_status: str  # QUEUED (AI rubric, then the teacher) | NOT_APPLICABLE
    result_url: str


class SubmitResponse(AttemptResponse):
    replayed: bool
    receipt: SubmitReceiptResponse | None = None
    grading: GradingPlanResponse | None = None


class AttemptSummaryResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    attempt_id: uuid.UUID
    assessment_id: uuid.UUID
    assessment_title: str
    assessment_version_id: uuid.UUID
    assignment_id: uuid.UUID | None
    status: str
    started_at: datetime
    deadline_at: datetime
    submitted_at: datetime | None


def _attempt_values(record: AttemptRecord) -> dict[str, Any]:
    return {
        "attempt_id": record.id,
        "assessment_version_id": record.assessment_version_id,
        "status": record.status,
        "started_at": record.started_at,
        "deadline_at": record.deadline_at,
        "submitted_at": record.submitted_at,
    }


def _problem(
    code: PlatformErrorCode,
    detail: str,
    request: Request,
    correlation_id: str,
    status_override: int | None = None,
    extensions: dict[str, Any] | None = None,
) -> JSONResponse:
    return problem_json(
        code=code,
        detail=detail,
        instance=request.url.path,
        correlation_id=correlation_id,
        status_override=status_override,
        extensions=extensions,
    )


def _authenticate(
    request: Request, credentials: HTTPAuthorizationCredentials | None
) -> tuple[ActorContext | None, str, JSONResponse | None]:
    correlation_id = resolve_correlation_id(request.headers.get("x-correlation-id"))
    try:
        actor = verify_actor(request, credentials)
    except AuthTokenError as exc:
        return None, correlation_id, _problem(PlatformErrorCode.UNAUTHORIZED, str(exc), request, correlation_id)
    except TenantSpoofingError as exc:
        return None, correlation_id, _problem(PlatformErrorCode.FORBIDDEN, str(exc), request, correlation_id)
    return actor, correlation_id, None


def _service_error(exc: Exception, request: Request, correlation_id: str) -> JSONResponse:
    if isinstance(exc, DeliveryNotFoundError):
        return _problem(PlatformErrorCode.NOT_FOUND, str(exc), request, correlation_id)
    if isinstance(exc, DeliveryForbiddenError):
        return _problem(PlatformErrorCode.FORBIDDEN, str(exc), request, correlation_id, extensions={"reason": exc.code})
    if isinstance(exc, DeliveryConflictError):
        return _problem(
            PlatformErrorCode.VALIDATION_ERROR,
            str(exc),
            request,
            correlation_id,
            status_override=status.HTTP_409_CONFLICT,
            extensions={"reason": exc.code},
        )
    return _problem(PlatformErrorCode.VALIDATION_ERROR, str(exc), request, correlation_id)


@router.post("/exam-sessions/start")
async def post_start(body: StartRequest, request: Request, credentials: OptionalBearer = None) -> Any:
    """Start the caller's attempt at a published paper, or return the one already in progress (201 / 200)."""
    actor, correlation_id, err = _authenticate(request, credentials)
    if err is not None:
        return err
    assert actor is not None
    try:
        async with tenant_transaction(
            actor.tenant_id, role=DbRole.EXAM_SESSION_RW, membership_id=actor.membership_id
        ) as session:
            result = await start_exam_session(
                session,
                tenant_id=actor.tenant_id,
                membership_id=actor.membership_id,
                assessment_id=body.assessment_id,
                share_code=body.share_code,
                assignment_id=body.assignment_id,
                correlation_id=correlation_id,
            )
    except (DeliveryNotFoundError, DeliveryForbiddenError, DeliveryConflictError) as exc:
        return _service_error(exc, request, correlation_id)
    payload = StartResponse(
        **_attempt_values(result.attempt), duration_seconds=result.duration_seconds, resumed=result.resumed
    )
    return JSONResponse(
        status_code=status.HTTP_200_OK if result.resumed else status.HTTP_201_CREATED,
        content=jsonable_encoder(payload),
        headers={"X-Correlation-Id": correlation_id},
    )


@router.get("/attempts", response_model=list[AttemptSummaryResponse])
async def get_attempts(
    request: Request,
    status_filter: Annotated[str | None, Query(alias="status")] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    credentials: OptionalBearer = None,
) -> Any:
    """The caller's own attempts, newest first (resume one from here)."""
    actor, correlation_id, err = _authenticate(request, credentials)
    if err is not None:
        return err
    assert actor is not None
    async with tenant_transaction(
        actor.tenant_id, role=DbRole.EXAM_SESSION_RW, membership_id=actor.membership_id
    ) as session:
        items = await list_attempts(session, membership_id=actor.membership_id, status=status_filter, limit=limit)
    return JSONResponse(
        content=jsonable_encoder(
            [
                AttemptSummaryResponse(
                    attempt_id=i.id,
                    assessment_id=i.assessment_id,
                    assessment_title=i.assessment_title,
                    assessment_version_id=i.assessment_version_id,
                    assignment_id=i.assignment_id,
                    status=i.status,
                    started_at=i.started_at,
                    deadline_at=i.deadline_at,
                    submitted_at=i.submitted_at,
                )
                for i in items
            ]
        ),
        headers={"X-Correlation-Id": correlation_id},
    )


@router.get("/attempts/{attempt_id}/paper", response_model=SanitizedExamPaperContract)
async def get_paper(attempt_id: uuid.UUID, request: Request, credentials: OptionalBearer = None) -> Any:
    """The caller's paper in its stored order, answer-free; same bytes on every reload and device."""
    actor, correlation_id, err = _authenticate(request, credentials)
    if err is not None:
        return err
    assert actor is not None
    try:
        async with tenant_transaction(
            actor.tenant_id, role=DbRole.EXAM_SESSION_RW, membership_id=actor.membership_id
        ) as session:
            paper = await get_attempt_paper(session, attempt_id, membership_id=actor.membership_id)
    except (DeliveryNotFoundError, DeliveryForbiddenError, DeliveryConflictError) as exc:
        return _service_error(exc, request, correlation_id)
    return paper


@router.post("/attempts/{attempt_id}/submit", response_model=SubmitResponse)
async def post_submit(
    attempt_id: uuid.UUID,
    request: Request,
    idempotency_key: IdempotencyKey = None,
    credentials: OptionalBearer = None,
) -> Any:
    """Submit the attempt; a repeated `Idempotency-Key` replays the first answer."""
    actor, correlation_id, err = _authenticate(request, credentials)
    if err is not None:
        return err
    assert actor is not None
    try:
        async with tenant_transaction(
            actor.tenant_id, role=DbRole.EXAM_SESSION_RW, membership_id=actor.membership_id
        ) as session:
            result = await submit_attempt(
                session,
                attempt_id,
                membership_id=actor.membership_id,
                idempotency_key=idempotency_key,
                correlation_id=correlation_id,
            )
    except (DeliveryNotFoundError, DeliveryForbiddenError, DeliveryConflictError) as exc:
        return _service_error(exc, request, correlation_id)
    receipt = result.receipt
    signed = None if receipt is None else SubmitReceiptResponse(**receipt.signed_fields(), signature=receipt.signature)
    return SubmitResponse(
        **_attempt_values(result.attempt),
        replayed=result.replayed,
        receipt=signed,
        grading=GradingPlanResponse(
            mode=result.grading_mode,
            objective_status="QUEUED",
            essay_status="NOT_APPLICABLE" if result.grading_mode == GRADING_MODE_OBJECTIVE_ONLY else "QUEUED",
            result_url=f"/api/v1/attempts/{result.attempt.id}/grade",
        ),
    )


# --- live exam-room monitor (SSE) -------------------------------------------------------------------------------

PROCTOR_STAFF_ROLES = frozenset({"ADMIN", "PLATFORM_ADMIN", "SUPER_ADMIN", "TENANT_ADMIN", "TEACHER"})
PROCTOR_TENANT_WIDE_ROLES = frozenset({"ADMIN", "PLATFORM_ADMIN", "SUPER_ADMIN", "TENANT_ADMIN"})
PROCTOR_POLL_SECONDS = 2.0
PROCTOR_MAX_STREAM_SECONDS = 900.0  # then `reconnect`: the browser comes back with a fresh token check


@router.get("/assessments/{assessment_id}/live-proctor/stream")
async def get_live_proctor_stream(
    assessment_id: uuid.UUID, request: Request, credentials: OptionalBearer = None
) -> Any:
    """`text/event-stream` of the paper's open (and just closed) sittings: event `snapshot` on every change.

    Staff only; the owner, a tenant administrator, or a teacher of a class the paper was assigned to (their sittings
    only). Each poll is its own short RLS transaction: no connection is held while the stream waits.
    """
    actor, correlation_id, err = _authenticate(request, credentials)
    if err is not None:
        return err
    assert actor is not None
    roles = {role.upper() for role in actor.roles}
    if not roles & PROCTOR_STAFF_ROLES:
        return _problem(PlatformErrorCode.FORBIDDEN, "only staff may watch an exam room", request, correlation_id)
    tenant_wide = bool(roles & PROCTOR_TENANT_WIDE_ROLES)

    async def load() -> dict[str, Any] | None:
        async with tenant_transaction(
            actor.tenant_id, role=DbRole.APP_RW, membership_id=actor.membership_id
        ) as session:
            scope = await resolve_proctor_scope(
                session,
                tenant_id=actor.tenant_id,
                assessment_id=assessment_id,
                membership_id=actor.membership_id,
                tenant_wide=tenant_wide,
            )
            return None if scope is None else await live_proctor_snapshot(session, scope)

    if await load() is None:  # checked before the stream opens, so a stranger gets a plain 404
        return _problem(PlatformErrorCode.NOT_FOUND, "assessment not found", request, correlation_id)
    return StreamingResponse(
        poll_event_stream(
            load,
            event="snapshot",
            is_disconnected=request.is_disconnected,
            interval_seconds=PROCTOR_POLL_SECONDS,
            max_seconds=PROCTOR_MAX_STREAM_SECONDS,
        ),
        media_type="text/event-stream",
        headers={**SSE_HEADERS, "X-Correlation-Id": correlation_id},
    )
