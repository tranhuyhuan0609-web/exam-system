"""FastAPI /api/v1 routes for F01 Groups, Classes & Soft-Delete Roster."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Query, Request, status
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import BaseModel, ConfigDict, Field

from app.config import get_settings
from app.modules.classes.internal.invites import (
    InviteOtherTenantError,
    join_class_by_invite,
    normalize_invite_code,
    resolve_class_invite,
)
from app.modules.classes.internal.roster import ClassMemberStatus, ClassRole, ClassroomPolicyError
from app.modules.classes.internal.service import (
    ClassConflictError,
    ClassMemberView,
    ClassNotFoundError,
    ClassSummaryView,
    ClassValidationError,
    ClassView,
    GroupView,
    add_class_member,
    create_class,
    create_group,
    get_class,
    get_class_roster,
    is_class_participant,
    list_classes,
    list_groups,
    remove_class_member,
)
from app.platform.auth_context import (
    ActorContext,
    AuthTokenError,
    TenantSpoofingError,
)
from app.platform.client_ip import client_ip_of
from app.platform.errors import PlatformErrorCode
from app.platform.http_auth import OptionalBearer, problem_json, verify_actor
from app.platform.login_throttle import get_login_throttle
from app.platform.pagination import resolve_correlation_id
from app.platform.tenancy import DbRole, tenant_transaction

router = APIRouter(prefix="/api/v1", tags=["classes"])

_STAFF_ROLES = frozenset({"ADMIN", "PLATFORM_ADMIN", "SUPER_ADMIN", "TENANT_ADMIN", "TEACHER"})
# Roles that see every class of the tenant; a teacher or learner sees only the classes they belong to.
_TENANT_WIDE_ROLES = frozenset({"ADMIN", "PLATFORM_ADMIN", "SUPER_ADMIN", "TENANT_ADMIN"})


class CreateGroupRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=255)


class GroupResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    tenant_id: uuid.UUID
    name: str
    created_at: datetime


class CreateClassRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=255)
    group_id: uuid.UUID | None = None
    teacher_membership_id: uuid.UUID | None = None
    academic_year: str | None = Field(default=None, max_length=30)
    invite_code: str | None = Field(default=None, max_length=30)


class ClassResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    tenant_id: uuid.UUID
    group_id: uuid.UUID | None
    teacher_membership_id: uuid.UUID
    name: str
    academic_year: str | None
    invite_code: str | None
    status: str
    created_at: datetime


class ClassSummaryResponse(ClassResponse):
    active_student_count: int


class AddClassMemberRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    membership_id: uuid.UUID
    role_in_class: ClassRole = ClassRole.STUDENT


class ClassMemberResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    tenant_id: uuid.UUID
    class_id: uuid.UUID
    membership_id: uuid.UUID
    role_in_class: str
    status: str
    joined_at: datetime
    left_at: datetime | None


class ClassDetailResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    classroom: ClassResponse
    members: list[ClassMemberResponse]
    active_student_count: int


def _problem_response(
    *,
    code: PlatformErrorCode,
    detail: str,
    status_code: int,
    instance: str,
    correlation_id: str,
    extensions: dict[str, Any] | None = None,
) -> JSONResponse:
    return problem_json(
        code=code,
        detail=detail,
        instance=instance,
        correlation_id=correlation_id,
        status_override=status_code,
        extensions=extensions,
    )


def _authenticate(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None,
    correlation_id: str,
    *,
    staff_only: bool = False,
) -> ActorContext | JSONResponse:
    get_settings()
    try:
        actor = verify_actor(request, credentials, allow_cookie=True)
    except TenantSpoofingError as exc:
        return _problem_response(
            code=PlatformErrorCode.FORBIDDEN,
            detail=str(exc),
            status_code=403,
            instance=str(request.url.path),
            correlation_id=correlation_id,
        )
    except AuthTokenError as exc:
        return _problem_response(
            code=PlatformErrorCode.UNAUTHORIZED,
            detail=str(exc),
            status_code=401,
            instance=str(request.url.path),
            correlation_id=correlation_id,
        )

    if staff_only and not any(role.upper() in _STAFF_ROLES for role in actor.roles):
        return _problem_response(
            code=PlatformErrorCode.FORBIDDEN,
            detail="Staff or teacher role is required for classroom management",
            status_code=403,
            instance=str(request.url.path),
            correlation_id=correlation_id,
        )
    return actor


def _serialize_group(view: GroupView) -> GroupResponse:
    return GroupResponse(id=view.id, tenant_id=view.tenant_id, name=view.name, created_at=view.created_at)


def _serialize_class(view: ClassView) -> ClassResponse:
    return ClassResponse(
        id=view.id,
        tenant_id=view.tenant_id,
        group_id=view.group_id,
        teacher_membership_id=view.teacher_membership_id,
        name=view.name,
        academic_year=view.academic_year,
        invite_code=view.invite_code,
        status=view.status,
        created_at=view.created_at,
    )


def _serialize_class_summary(view: ClassSummaryView) -> ClassSummaryResponse:
    return ClassSummaryResponse(
        id=view.id,
        tenant_id=view.tenant_id,
        group_id=view.group_id,
        teacher_membership_id=view.teacher_membership_id,
        name=view.name,
        academic_year=view.academic_year,
        invite_code=view.invite_code,
        status=view.status,
        created_at=view.created_at,
        active_student_count=view.active_student_count,
    )


def _serialize_member(view: ClassMemberView) -> ClassMemberResponse:
    return ClassMemberResponse(
        id=view.id,
        tenant_id=view.tenant_id,
        class_id=view.class_id,
        membership_id=view.membership_id,
        role_in_class=view.role_in_class,
        status=view.status,
        joined_at=view.joined_at,
        left_at=view.left_at,
    )


@router.post("/groups", response_model=GroupResponse, status_code=status.HTTP_201_CREATED)
async def create_group_endpoint(
    payload: CreateGroupRequest,
    request: Request,
    credentials: OptionalBearer = None,
) -> JSONResponse:
    correlation_id = resolve_correlation_id(request.headers.get("X-Correlation-ID"))
    auth = _authenticate(request, credentials, correlation_id, staff_only=True)
    if isinstance(auth, JSONResponse):
        return auth

    try:
        async with tenant_transaction(auth.tenant_id, role=DbRole.APP_RW) as session:
            created = await create_group(session, tenant_id=auth.tenant_id, name=payload.name)
    except ClassValidationError as exc:
        return _problem_response(
            code=PlatformErrorCode.VALIDATION_ERROR,
            detail=str(exc),
            status_code=422,
            instance=str(request.url.path),
            correlation_id=correlation_id,
        )

    return JSONResponse(
        status_code=status.HTTP_201_CREATED,
        content=jsonable_encoder(_serialize_group(created)),
        headers={"X-Correlation-ID": correlation_id},
    )


@router.get("/groups", response_model=list[GroupResponse])
async def list_groups_endpoint(
    request: Request,
    credentials: OptionalBearer = None,
) -> JSONResponse:
    correlation_id = resolve_correlation_id(request.headers.get("X-Correlation-ID"))
    auth = _authenticate(request, credentials, correlation_id)
    if isinstance(auth, JSONResponse):
        return auth

    async with tenant_transaction(auth.tenant_id, role=DbRole.APP_RW) as session:
        rows = await list_groups(session, tenant_id=auth.tenant_id)
    return JSONResponse(
        status_code=status.HTTP_200_OK,
        content=jsonable_encoder([_serialize_group(r) for r in rows]),
        headers={"X-Correlation-ID": correlation_id},
    )


@router.post("/classes", response_model=ClassResponse, status_code=status.HTTP_201_CREATED)
async def create_class_endpoint(
    payload: CreateClassRequest,
    request: Request,
    credentials: OptionalBearer = None,
) -> JSONResponse:
    correlation_id = resolve_correlation_id(request.headers.get("X-Correlation-ID"))
    auth = _authenticate(request, credentials, correlation_id, staff_only=True)
    if isinstance(auth, JSONResponse):
        return auth

    teacher_mid = payload.teacher_membership_id or auth.membership_id
    try:
        async with tenant_transaction(auth.tenant_id, role=DbRole.APP_RW) as session:
            created = await create_class(
                session,
                tenant_id=auth.tenant_id,
                teacher_membership_id=teacher_mid,
                name=payload.name,
                group_id=payload.group_id,
                academic_year=payload.academic_year,
                invite_code=payload.invite_code,
            )
    except ClassNotFoundError as exc:
        return _problem_response(
            code=PlatformErrorCode.NOT_FOUND,
            detail=str(exc),
            status_code=404,
            instance=str(request.url.path),
            correlation_id=correlation_id,
        )
    except ClassConflictError as exc:
        return _problem_response(
            code=PlatformErrorCode.VALIDATION_ERROR,
            detail=str(exc),
            status_code=409,
            instance=str(request.url.path),
            correlation_id=correlation_id,
        )
    except ClassValidationError as exc:
        return _problem_response(
            code=PlatformErrorCode.VALIDATION_ERROR,
            detail=str(exc),
            status_code=422,
            instance=str(request.url.path),
            correlation_id=correlation_id,
        )

    return JSONResponse(
        status_code=status.HTTP_201_CREATED,
        content=jsonable_encoder(_serialize_class(created)),
        headers={"X-Correlation-ID": correlation_id},
    )


@router.get("/classes", response_model=list[ClassSummaryResponse])
async def list_classes_endpoint(
    request: Request,
    include_archived: Annotated[bool, Query()] = False,
    credentials: OptionalBearer = None,
) -> JSONResponse:
    """The caller's classes (taught or joined); tenant administrators get every class of the tenant."""
    correlation_id = resolve_correlation_id(request.headers.get("X-Correlation-ID"))
    auth = _authenticate(request, credentials, correlation_id)
    if isinstance(auth, JSONResponse):
        return auth

    tenant_wide = any(role.upper() in _TENANT_WIDE_ROLES for role in auth.roles)
    async with tenant_transaction(auth.tenant_id, role=DbRole.APP_RW) as session:
        classes = await list_classes(
            session,
            tenant_id=auth.tenant_id,
            membership_id=None if tenant_wide else auth.membership_id,
            include_archived=include_archived,
        )
    return JSONResponse(
        status_code=status.HTTP_200_OK,
        content=jsonable_encoder([_serialize_class_summary(c) for c in classes]),
        headers={"X-Correlation-ID": correlation_id},
    )


@router.get("/classes/{class_id}", response_model=ClassDetailResponse)
async def get_class_endpoint(
    class_id: uuid.UUID,
    request: Request,
    include_inactive: Annotated[bool, Query()] = True,
    credentials: OptionalBearer = None,
) -> JSONResponse:
    correlation_id = resolve_correlation_id(request.headers.get("X-Correlation-ID"))
    auth = _authenticate(request, credentials, correlation_id)
    if isinstance(auth, JSONResponse):
        return auth

    tenant_wide = any(role.upper() in _TENANT_WIDE_ROLES for role in auth.roles)
    try:
        async with tenant_transaction(auth.tenant_id, role=DbRole.APP_RW) as session:
            classroom = await get_class(session, tenant_id=auth.tenant_id, class_id=class_id)
            # Same tenant is not enough: a class is seen by who teaches it or sits in it. Anyone else gets the
            # answer of a class that does not exist, so the ids of other classes are not confirmed.
            if not tenant_wide and not await is_class_participant(
                session, tenant_id=auth.tenant_id, class_id=class_id, membership_id=auth.membership_id
            ):
                raise ClassNotFoundError(f"class {class_id} not found in tenant")
            roster = await get_class_roster(
                session, tenant_id=auth.tenant_id, class_id=class_id, include_inactive=include_inactive
            )
    except ClassNotFoundError as exc:
        return _problem_response(
            code=PlatformErrorCode.NOT_FOUND,
            detail=str(exc),
            status_code=404,
            instance=str(request.url.path),
            correlation_id=correlation_id,
        )

    active_students = sum(
        1 for m in roster if m.status == ClassMemberStatus.ACTIVE.value and m.role_in_class == ClassRole.STUDENT.value
    )
    body = ClassDetailResponse(
        classroom=_serialize_class(classroom),
        members=[_serialize_member(m) for m in roster],
        active_student_count=active_students,
    )
    return JSONResponse(
        status_code=status.HTTP_200_OK,
        content=jsonable_encoder(body),
        headers={"X-Correlation-ID": correlation_id},
    )


@router.post("/classes/{class_id}/members", response_model=ClassMemberResponse, status_code=status.HTTP_201_CREATED)
async def add_class_member_endpoint(
    class_id: uuid.UUID,
    payload: AddClassMemberRequest,
    request: Request,
    credentials: OptionalBearer = None,
) -> JSONResponse:
    correlation_id = resolve_correlation_id(request.headers.get("X-Correlation-ID"))
    auth = _authenticate(request, credentials, correlation_id, staff_only=True)
    if isinstance(auth, JSONResponse):
        return auth

    try:
        async with tenant_transaction(auth.tenant_id, role=DbRole.APP_RW) as session:
            member = await add_class_member(
                session,
                tenant_id=auth.tenant_id,
                class_id=class_id,
                membership_id=payload.membership_id,
                role_in_class=payload.role_in_class,
            )
    except ClassNotFoundError as exc:
        return _problem_response(
            code=PlatformErrorCode.NOT_FOUND,
            detail=str(exc),
            status_code=404,
            instance=str(request.url.path),
            correlation_id=correlation_id,
        )
    except ClassValidationError as exc:
        return _problem_response(
            code=PlatformErrorCode.VALIDATION_ERROR,
            detail=str(exc),
            status_code=422,
            instance=str(request.url.path),
            correlation_id=correlation_id,
        )

    return JSONResponse(
        status_code=status.HTTP_201_CREATED,
        content=jsonable_encoder(_serialize_member(member)),
        headers={"X-Correlation-ID": correlation_id},
    )


@router.delete("/classes/{class_id}/members/{member_id}", response_model=ClassMemberResponse)
async def remove_class_member_endpoint(
    class_id: uuid.UUID,
    member_id: uuid.UUID,
    request: Request,
    left_at: Annotated[datetime | None, Query()] = None,
    credentials: OptionalBearer = None,
) -> JSONResponse:
    correlation_id = resolve_correlation_id(request.headers.get("X-Correlation-ID"))
    auth = _authenticate(request, credentials, correlation_id, staff_only=True)
    if isinstance(auth, JSONResponse):
        return auth

    try:
        async with tenant_transaction(auth.tenant_id, role=DbRole.APP_RW) as session:
            member = await remove_class_member(
                session,
                tenant_id=auth.tenant_id,
                class_id=class_id,
                member_or_membership_id=member_id,
                left_at=left_at,
            )
    except ClassNotFoundError as exc:
        return _problem_response(
            code=PlatformErrorCode.NOT_FOUND,
            detail=str(exc),
            status_code=404,
            instance=str(request.url.path),
            correlation_id=correlation_id,
        )
    except ClassroomPolicyError as exc:
        return _problem_response(
            code=PlatformErrorCode.VALIDATION_ERROR,
            detail=str(exc),
            status_code=422,
            instance=str(request.url.path),
            correlation_id=correlation_id,
            extensions={"policy_code": exc.code},
        )

    return JSONResponse(
        status_code=status.HTTP_200_OK,
        content=jsonable_encoder(_serialize_member(member)),
        headers={"X-Correlation-ID": correlation_id},
    )


# --- invite links (F01): a learner opens /lop-hoc/tham-gia/<invite_code> -------------------------------------------

_JOIN_ROLES = frozenset({"LEARNER", "STUDENT"})
# a wrong code counts against the caller's address like a failed sign-in, so codes cannot be enumerated
_INVITE_THROTTLE_KEY = "invite-code-lookup"


class ClassInviteResponse(BaseModel):
    """What a confirmation page shows before the learner signs in: never the roster or the teacher."""

    model_config = ConfigDict(extra="forbid")

    invite_code: str
    class_name: str
    academic_year: str | None
    school_name: str
    tenant_slug: str


class JoinByCodeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    invite_code: str = Field(min_length=1, max_length=30)


class JoinByCodeResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    class_id: uuid.UUID
    class_name: str
    academic_year: str | None
    member: ClassMemberResponse
    already_member: bool


async def _resolve_invite_or_problem(request: Request, raw_code: str, correlation_id: str) -> Any:
    settings = get_settings()
    ip = client_ip_of(request, settings.trusted_proxies)
    throttle = get_login_throttle()
    decision = await throttle.check(ip, _INVITE_THROTTLE_KEY)
    if not decision.allowed:
        blocked = _problem_response(
            code=PlatformErrorCode.RATE_LIMIT_EXCEEDED,
            detail="too many wrong invite codes, try again later",
            status_code=429,
            instance=str(request.url.path),
            correlation_id=correlation_id,
        )
        blocked.headers["Retry-After"] = str(decision.retry_after_seconds)
        return blocked
    preview = await resolve_class_invite(raw_code)
    if preview is None:
        if normalize_invite_code(raw_code) is not None:
            await throttle.record_failure(ip, _INVITE_THROTTLE_KEY)
        return _problem_response(
            code=PlatformErrorCode.NOT_FOUND,
            detail="this invite link is not valid or the class is closed",
            status_code=404,
            instance=str(request.url.path),
            correlation_id=correlation_id,
            extensions={"reason": "INVITE_NOT_FOUND"},
        )
    return preview


@router.get("/classes/invite/{invite_code}", response_model=ClassInviteResponse)
async def get_class_invite_endpoint(invite_code: str, request: Request) -> JSONResponse:
    """The class an invite code names (no sign-in needed): its name, academic year and school only."""
    correlation_id = resolve_correlation_id(request.headers.get("X-Correlation-ID"))
    resolved = await _resolve_invite_or_problem(request, invite_code, correlation_id)
    if isinstance(resolved, JSONResponse):
        return resolved
    body = ClassInviteResponse(
        invite_code=invite_code.strip(),
        class_name=resolved.class_name,
        academic_year=resolved.academic_year,
        school_name=resolved.tenant_name,
        tenant_slug=resolved.tenant_slug,
    )
    return JSONResponse(
        status_code=status.HTTP_200_OK,
        content=jsonable_encoder(body),
        headers={"X-Correlation-ID": correlation_id, "Cache-Control": "no-store"},
    )


@router.post("/classes/join-by-code", response_model=JoinByCodeResponse)
async def join_class_by_code_endpoint(
    payload: JoinByCodeRequest,
    request: Request,
    credentials: OptionalBearer = None,
) -> JSONResponse:
    """The signed-in learner joins the class of the code (their JWT's tenant and membership, never the body's)."""
    correlation_id = resolve_correlation_id(request.headers.get("X-Correlation-ID"))
    auth = _authenticate(request, credentials, correlation_id)
    if isinstance(auth, JSONResponse):
        return auth
    if not any(role.upper() in _JOIN_ROLES for role in auth.roles):
        return _problem_response(
            code=PlatformErrorCode.FORBIDDEN,
            detail="only a learner account joins a class with an invite code",
            status_code=403,
            instance=str(request.url.path),
            correlation_id=correlation_id,
        )
    resolved = await _resolve_invite_or_problem(request, payload.invite_code, correlation_id)
    if isinstance(resolved, JSONResponse):
        return resolved
    try:
        async with tenant_transaction(auth.tenant_id, role=DbRole.APP_RW) as session:
            joined = await join_class_by_invite(
                session, tenant_id=auth.tenant_id, membership_id=auth.membership_id, preview=resolved
            )
    except InviteOtherTenantError as exc:
        return _problem_response(
            code=PlatformErrorCode.VALIDATION_ERROR,
            detail=str(exc),
            status_code=409,
            instance=str(request.url.path),
            correlation_id=correlation_id,
            extensions={"reason": "INVITE_OTHER_TENANT", "tenant_slug": exc.tenant_slug},
        )
    except (ClassNotFoundError, ClassValidationError) as exc:
        return _problem_response(
            code=PlatformErrorCode.NOT_FOUND,
            detail=str(exc),
            status_code=404,
            instance=str(request.url.path),
            correlation_id=correlation_id,
        )
    body = JoinByCodeResponse(
        class_id=joined.preview.class_id,
        class_name=joined.preview.class_name,
        academic_year=joined.preview.academic_year,
        member=_serialize_member(joined.member),
        already_member=joined.already_member,
    )
    return JSONResponse(
        status_code=status.HTTP_200_OK,
        content=jsonable_encoder(body),
        headers={"X-Correlation-ID": correlation_id},
    )
