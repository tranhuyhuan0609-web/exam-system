"""FastAPI /api/v1 routes for C07 grading: grade or regrade an attempt, release a grade, file an appeal.

Grading runs as `ulp_worker_grading` (the only runtime role that reads answer keys); releasing and appeals run as
`ulp_app_rw`, which can stamp `released_at` but cannot change a score. A regrade for an appeal resolves that appeal
once the new revision is committed.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any, Literal

from fastapi import APIRouter, Request, status
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse, Response
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import BaseModel, ConfigDict, Field

from app.modules.grading.internal.co_grading import (
    DEFAULT_LEASE_SECONDS,
    MAX_LEASE_SECONDS,
    LeaseState,
    get_lease_store,
    lease_key,
)
from app.modules.grading.internal.result_view import get_attempt_grade_view
from app.modules.grading.internal.rubric_manual import (
    RUBRIC_STATUSES,
    CriterionScore,
    current_grade_of_attempt,
    grade_item_by_rubric,
)
from app.modules.grading.internal.service import (
    AppealRecord,
    GradeRecord,
    GradingConflictError,
    GradingNotFoundError,
    check_open_appeal,
    file_appeal,
    grade_attempt,
    override_grade,
    release_grade,
    resolve_appeal,
)
from app.platform.auth_context import (
    ActorContext,
    AuthTokenError,
    TenantSpoofingError,
)
from app.platform.errors import PlatformErrorCode
from app.platform.http_auth import OptionalBearer, problem_json, verify_actor
from app.platform.pagination import resolve_correlation_id
from app.platform.tenancy import DbRole, tenant_transaction

router = APIRouter(prefix="/api/v1", tags=["grading"])

GRADER_ROLES = frozenset({"ADMIN", "PLATFORM_ADMIN", "SUPER_ADMIN", "TENANT_ADMIN", "TEACHER"})


class GradeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    grade_reason: Literal["INITIAL", "APPEAL_REGRADE", "ERRATA_REGRADE", "MANUAL_OVERRIDE"] = "INITIAL"
    appeal_id: uuid.UUID | None = None
    resolution_note: str | None = Field(default=None, max_length=2000)


class OverrideRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)  # 15 characters of reason, not of padding

    total_score: Decimal = Field(ge=0, le=1000, max_digits=6, decimal_places=2)
    reason: str = Field(min_length=15, max_length=2000)


class LeaseRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ttl_seconds: int = Field(default=DEFAULT_LEASE_SECONDS, ge=30, le=MAX_LEASE_SECONDS)


class LeaseResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    attempt_id: uuid.UUID
    question_version_id: uuid.UUID
    holder_user_id: uuid.UUID
    ttl_seconds: int
    granted: bool


class CriterionScoreRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    criterion_id: str = Field(min_length=1, max_length=64)
    points: Decimal = Field(ge=0, le=100, max_digits=5, decimal_places=2)
    comment: str | None = Field(default=None, max_length=2000)


class RubricScoreRequest(BaseModel):
    """`expected_revision_no` is mandatory: the revision the teacher read (compare-and-swap, never last-write-wins)."""

    model_config = ConfigDict(extra="forbid")

    expected_revision_no: int = Field(ge=1)
    rubric_version_id: uuid.UUID | None = None
    criteria: list[CriterionScoreRequest] = Field(min_length=1, max_length=50)
    feedback: str | None = Field(default=None, max_length=4000)


class AppealRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason_text: str = Field(min_length=10, max_length=4000)
    question_version_id: uuid.UUID | None = None


class GradeResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    attempt_id: uuid.UUID
    revision_no: int
    is_current: bool
    grade_reason: str
    total_score: Decimal
    section_breakdown: dict[str, Any]
    items: list[dict[str, Any]]
    graded_by: uuid.UUID | None
    graded_at: datetime
    released_at: datetime | None


class AppealResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    grade_id: uuid.UUID
    question_version_id: uuid.UUID | None
    reason_text: str
    status: str
    resolution_note: str | None
    created_at: datetime
    resolved_at: datetime | None


def _grade_response(record: GradeRecord) -> GradeResponse:
    values = {f: getattr(record, f) for f in GradeResponse.model_fields if f != "items"}
    return GradeResponse(items=list(record.items), **values)


def _appeal_response(record: AppealRecord) -> AppealResponse:
    return AppealResponse(**{f: getattr(record, f) for f in AppealResponse.model_fields})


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
    request: Request, credentials: HTTPAuthorizationCredentials | None, *, grader: bool
) -> tuple[ActorContext | None, str, JSONResponse | None]:
    correlation_id = resolve_correlation_id(request.headers.get("x-correlation-id"))
    try:
        actor = verify_actor(request, credentials)
    except AuthTokenError as exc:
        return None, correlation_id, _problem(PlatformErrorCode.UNAUTHORIZED, str(exc), request, correlation_id)
    except TenantSpoofingError as exc:
        return None, correlation_id, _problem(PlatformErrorCode.FORBIDDEN, str(exc), request, correlation_id)
    if grader and not ({r.upper() for r in actor.roles} & GRADER_ROLES):
        return (
            None,
            correlation_id,
            _problem(
                PlatformErrorCode.FORBIDDEN, "a teacher or administrator role is required", request, correlation_id
            ),
        )
    return actor, correlation_id, None


def _service_error(exc: Exception, request: Request, correlation_id: str) -> JSONResponse:
    if isinstance(exc, GradingNotFoundError):
        return _problem(PlatformErrorCode.NOT_FOUND, str(exc), request, correlation_id)
    if isinstance(exc, GradingConflictError):
        return _problem(
            PlatformErrorCode.VALIDATION_ERROR,
            str(exc),
            request,
            correlation_id,
            status_override=status.HTTP_409_CONFLICT,
            extensions={"reason": exc.code},
        )
    return _problem(PlatformErrorCode.VALIDATION_ERROR, str(exc), request, correlation_id)


class ResultItemResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question_version_id: str | None
    section_code: str | None
    item_type: str | None
    status: str | None
    is_correct: bool | None
    points: float
    earned_points: float
    max_points: float
    rubric_feedback: str | None
    reference_solution: str | None
    graded_by_ai: bool
    difficulty_level: str | None


class ResultSectionResponse(BaseModel):
    model_config = ConfigDict(extra="allow")  # also keeps the stored strings `earned`, `max`, `items`

    score: float
    max_points: float
    item_count: int


class AttemptGradeResponse(BaseModel):
    """The current grade of an attempt as a result page reads it (scores as numbers)."""

    model_config = ConfigDict(extra="forbid")

    attempt_id: uuid.UUID
    grade_id: uuid.UUID
    revision_no: int
    grade_reason: str
    total_score: float
    max_score: float
    section_breakdown: dict[str, ResultSectionResponse]
    items: list[ResultItemResponse]
    graded_at: datetime
    released_at: datetime | None
    visible_because: Literal["RELEASED", "REVEAL_POLICY", "SELF_PRACTICE", "STAFF"]
    pending_essay_count: int


@router.get("/attempts/{attempt_id}/grade", response_model=AttemptGradeResponse)
async def get_attempt_grade(attempt_id: uuid.UUID, request: Request, credentials: OptionalBearer = None) -> Any:
    """The current grade of an attempt: for the learner who sat it once the grade may be shown (released, or the
    assignment's reveal policy allows it, or a self-practice sitting), for the class's teacher and the tenant's
    administrators. 404: no such attempt for the caller, or not graded yet; 409 `GRADE_NOT_RELEASED`: graded, not
    shown to the learner yet."""
    actor, correlation_id, err = _authenticate(request, credentials, grader=False)
    if err is not None:
        return err
    assert actor is not None
    try:
        async with tenant_transaction(actor.tenant_id, role=DbRole.APP_RW) as session:
            view = await get_attempt_grade_view(
                session,
                attempt_id,
                tenant_id=actor.tenant_id,
                user_id=actor.user_id,
                membership_id=actor.membership_id,
                roles={r.upper() for r in actor.roles},
            )
    except (GradingNotFoundError, GradingConflictError) as exc:
        return _service_error(exc, request, correlation_id)
    return AttemptGradeResponse(
        **{f: getattr(view, f) for f in AttemptGradeResponse.model_fields if f not in ("section_breakdown", "items")},
        section_breakdown={k: ResultSectionResponse(**v) for k, v in view.section_breakdown.items()},
        items=[ResultItemResponse(**i) for i in view.items],
    )


@router.post("/attempts/{attempt_id}/grade", response_model=GradeResponse, status_code=status.HTTP_201_CREATED)
async def post_grade(
    attempt_id: uuid.UUID, body: GradeRequest, request: Request, credentials: OptionalBearer = None
) -> Any:
    """Grade a submitted attempt (revision 1) or regrade it (revision + 1, the previous one kept, not current)."""
    actor, correlation_id, err = _authenticate(request, credentials, grader=True)
    if err is not None:
        return err
    assert actor is not None
    if body.appeal_id is not None and body.grade_reason != "APPEAL_REGRADE":
        return _problem(
            PlatformErrorCode.VALIDATION_ERROR,
            "appeal_id goes with grade_reason APPEAL_REGRADE",
            request,
            correlation_id,
        )
    try:
        if body.appeal_id is not None:
            async with tenant_transaction(actor.tenant_id, role=DbRole.APP_RW) as session:
                await check_open_appeal(session, body.appeal_id, attempt_id)
        async with tenant_transaction(actor.tenant_id, role=DbRole.WORKER_GRADING) as session:
            grade = await grade_attempt(
                session,
                attempt_id,
                graded_by=actor.user_id,
                grade_reason=body.grade_reason,
                correlation_id=correlation_id,
            )
        if body.appeal_id is not None:
            async with tenant_transaction(actor.tenant_id, role=DbRole.APP_RW) as session:
                await resolve_appeal(
                    session,
                    body.appeal_id,
                    resolved_by=actor.user_id,
                    status="APPROVED_REGRADED",
                    resolution_note=body.resolution_note or f"regraded as revision {grade.revision_no}",
                )
    except (GradingNotFoundError, GradingConflictError) as exc:
        return _service_error(exc, request, correlation_id)
    return _grade_response(grade)


@router.post("/grades/{grade_id}/release", response_model=GradeResponse)
async def post_release(grade_id: uuid.UUID, request: Request, credentials: OptionalBearer = None) -> Any:
    """Release the current grade to the student (once; releasing again returns it unchanged)."""
    actor, correlation_id, err = _authenticate(request, credentials, grader=True)
    if err is not None:
        return err
    assert actor is not None
    try:
        async with tenant_transaction(actor.tenant_id, role=DbRole.APP_RW) as session:
            grade, _ = await release_grade(session, grade_id, correlation_id=correlation_id)
    except (GradingNotFoundError, GradingConflictError) as exc:
        return _service_error(exc, request, correlation_id)
    return _grade_response(grade)


@router.post("/grades/{grade_id}/override", response_model=GradeResponse, status_code=status.HTTP_201_CREATED)
async def post_override(
    grade_id: uuid.UUID, body: OverrideRequest, request: Request, credentials: OptionalBearer = None
) -> Any:
    """Set the total of the current grade by hand (MANUAL_OVERRIDE, revision + 1): a reason is required, audited."""
    actor, correlation_id, err = _authenticate(request, credentials, grader=True)
    if err is not None:
        return err
    assert actor is not None
    try:
        async with tenant_transaction(actor.tenant_id, role=DbRole.WORKER_GRADING) as session:
            grade = await override_grade(
                session,
                grade_id,
                total_score=body.total_score,
                reason=body.reason,
                actor_id=actor.user_id,
                correlation_id=correlation_id,
            )
    except (GradingNotFoundError, GradingConflictError) as exc:
        return _service_error(exc, request, correlation_id)
    return JSONResponse(
        status_code=status.HTTP_201_CREATED,
        content=jsonable_encoder(_grade_response(grade)),
        headers={"X-Correlation-Id": correlation_id},
    )


@router.post("/grades/{grade_id}/appeals", response_model=AppealResponse, status_code=status.HTTP_201_CREATED)
async def post_appeal(
    grade_id: uuid.UUID, body: AppealRequest, request: Request, credentials: OptionalBearer = None
) -> Any:
    """The student of the attempt appeals its released grade."""
    actor, correlation_id, err = _authenticate(request, credentials, grader=False)
    if err is not None:
        return err
    assert actor is not None
    try:
        async with tenant_transaction(actor.tenant_id, role=DbRole.APP_RW) as session:
            appeal = await file_appeal(
                session,
                grade_id,
                membership_id=actor.membership_id,
                reason_text=body.reason_text,
                question_version_id=body.question_version_id,
            )
    except (GradingNotFoundError, GradingConflictError) as exc:
        return _service_error(exc, request, correlation_id)
    return JSONResponse(
        status_code=status.HTTP_201_CREATED,
        content=jsonable_encoder(_appeal_response(appeal)),
        headers={"X-Correlation-Id": correlation_id},
    )


# --- co-grading: lease + rubric score of one essay item ------------------------------------------------------------


def _lease_response(attempt_id: uuid.UUID, question_version_id: uuid.UUID, state: LeaseState) -> LeaseResponse:
    return LeaseResponse(
        attempt_id=attempt_id,
        question_version_id=question_version_id,
        holder_user_id=state.holder,
        ttl_seconds=state.ttl_seconds,
        granted=state.granted,
    )


def _lease_held(state: LeaseState, request: Request, correlation_id: str) -> JSONResponse:
    return _problem(
        PlatformErrorCode.VALIDATION_ERROR,
        "another grader holds this item",
        request,
        correlation_id,
        status_override=status.HTTP_409_CONFLICT,
        extensions={
            "reason": "GRADING_LEASE_HELD",
            "holder_user_id": str(state.holder),
            "ttl_seconds": state.ttl_seconds,
        },
    )


async def _check_rubric_item(actor: ActorContext, attempt_id: uuid.UUID, question_version_id: uuid.UUID) -> None:
    """The attempt has a current grade (visible under RLS) with that item graded by rubric."""
    async with tenant_transaction(actor.tenant_id, role=DbRole.APP_RW) as session:
        grade = await current_grade_of_attempt(session, attempt_id)
    if grade is None:
        raise GradingNotFoundError("the attempt has no grade")
    item = next((d for d in grade.items if d.get("question_version_id") == str(question_version_id)), None)
    if item is None:
        raise GradingConflictError("QUESTION_NOT_ON_PAPER", "the question is not on this attempt's paper")
    if item.get("status") not in RUBRIC_STATUSES:
        raise GradingConflictError("ITEM_NOT_RUBRIC_GRADED", "only an item graded by rubric can be claimed")


@router.post("/attempts/{attempt_id}/items/{question_version_id}/grading-lease", response_model=LeaseResponse)
async def post_grading_lease(
    attempt_id: uuid.UUID,
    question_version_id: uuid.UUID,
    request: Request,
    body: LeaseRequest | None = None,
    credentials: OptionalBearer = None,
) -> Any:
    """Claim (or renew) one essay item for grading. 409 `GRADING_LEASE_HELD` names the colleague who holds it."""
    actor, correlation_id, err = _authenticate(request, credentials, grader=True)
    if err is not None:
        return err
    assert actor is not None
    try:
        await _check_rubric_item(actor, attempt_id, question_version_id)
    except (GradingNotFoundError, GradingConflictError) as exc:
        return _service_error(exc, request, correlation_id)
    ttl = (body or LeaseRequest()).ttl_seconds
    state = await get_lease_store().claim(
        lease_key(actor.tenant_id, attempt_id, question_version_id), actor.user_id, ttl
    )
    if not state.granted:
        return _lease_held(state, request, correlation_id)
    return _lease_response(attempt_id, question_version_id, state)


@router.delete(
    "/attempts/{attempt_id}/items/{question_version_id}/grading-lease",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    response_model=None,
)
async def delete_grading_lease(
    attempt_id: uuid.UUID, question_version_id: uuid.UUID, request: Request, credentials: OptionalBearer = None
) -> Any:
    """Release one's own lease (idempotent: no lease is fine). Another grader's lease is 409, never released."""
    actor, correlation_id, err = _authenticate(request, credentials, grader=True)
    if err is not None:
        return err
    assert actor is not None
    store = get_lease_store()
    key = lease_key(actor.tenant_id, attempt_id, question_version_id)
    state = await store.current(key)
    if state is not None and state.holder != actor.user_id:
        return _lease_held(state, request, correlation_id)
    await store.release(key, actor.user_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/attempts/{attempt_id}/items/{question_version_id}/rubric-score",
    response_model=GradeResponse,
    status_code=status.HTTP_201_CREATED,
)
async def post_rubric_score(
    attempt_id: uuid.UUID,
    question_version_id: uuid.UUID,
    body: RubricScoreRequest,
    request: Request,
    credentials: OptionalBearer = None,
) -> Any:
    """Score one essay item by rubric criteria (revision + 1, MANUAL_OVERRIDE, audited). 409 `GRADING_LEASE_HELD`
    when a colleague holds the item; 409 `GRADE_REVISION_CONFLICT` when the grade moved past `expected_revision_no`."""
    actor, correlation_id, err = _authenticate(request, credentials, grader=True)
    if err is not None:
        return err
    assert actor is not None
    state = await get_lease_store().current(lease_key(actor.tenant_id, attempt_id, question_version_id))
    if state is not None and state.holder != actor.user_id:
        return _lease_held(state, request, correlation_id)
    try:
        async with tenant_transaction(actor.tenant_id, role=DbRole.WORKER_GRADING) as session:
            grade = await grade_item_by_rubric(
                session,
                attempt_id,
                question_version_id,
                expected_revision_no=body.expected_revision_no,
                scores=[CriterionScore(c.criterion_id, c.points, c.comment) for c in body.criteria],
                actor_id=actor.user_id,
                correlation_id=correlation_id,
                rubric_version_id=body.rubric_version_id,
                feedback=body.feedback,
            )
    except (GradingNotFoundError, GradingConflictError) as exc:
        return _service_error(exc, request, correlation_id)
    return JSONResponse(
        status_code=status.HTTP_201_CREATED,
        content=jsonable_encoder(_grade_response(grade)),
        headers={"X-Correlation-Id": correlation_id},
    )
