"""FastAPI routes of the student exam builder (/luyen-de): any signed-in member of the tenant, no editor role.

* GET  /api/v1/practice-blueprints/matrix-tree       the book cut to the scope, with drawable counts per cell
* POST /api/v1/practice-blueprints/preview           draw the paper without storing it: counts, shortages, warnings
* POST /api/v1/practice-blueprints/generate          PRACTICE: a practice session + its answer-free paper (201)
                                                     TIMED: a LEARNER_PRIVATE published paper + a started attempt (201)
* POST /api/v1/practice-blueprints/resolve-matrix    phase 2 step 2: matrix rows (labels) -> lessons -> ExamMatrixSpec
* POST /api/v1/practice-blueprints/parse-image       phase 2 step 1: 501 until a vision reader is configured
* GET  /api/v1/practice-sessions/{id}/paper          the learner's own practice paper, answer-free

Learner endpoints never reuse the teacher `/assessments/*` routes. Database work runs as `ulp_app_rw` bound to the
learner's membership (the LEARNER_PRIVATE owner policy needs it); the attempt of a timed paper is started in its own
transaction as `ulp_exam_session_rw`, the role that cannot read any answer.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Query, Request, status
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from app.contracts.practice_blueprint import (
    CellShortageContract,
    FillPolicy,
    ParsedMatrixPreview,
    ParsedMatrixRow,
    PracticePaperContract,
    StudentPracticeBlueprintRequest,
)
from app.modules.assembly.public import availability_by_book
from app.modules.curriculum.public import get_published_curriculum_with_nodes
from app.modules.delivery.public import (
    DeliveryConflictError,
    DeliveryForbiddenError,
    DeliveryNotFoundError,
    start_exam_session,
)
from app.modules.practice.internal.blueprint import BlueprintError, CurriculumNodeLite, resolve_scope
from app.modules.practice.internal.blueprint_service import (
    BlueprintNotFoundError,
    BlueprintShortageError,
    CountsView,
    MatrixTreeView,
    PracticeQuotaExceededError,
    check_daily_paper_quota,
    create_practice_from_blueprint,
    create_timed_assessment_from_blueprint,
    daily_paper_quota,
    get_matrix_tree,
    get_practice_paper,
    plan_blueprint,
)
from app.modules.practice.internal.matrix_import import resolve_rows
from app.modules.practice.internal.service import PracticeNotFoundError, PracticeValidationError
from app.modules.practice.router import _authenticate, _problem_response
from app.platform.errors import PlatformErrorCode
from app.platform.http_auth import OptionalBearer
from app.platform.pagination import resolve_correlation_id
from app.platform.tenancy import DbRole, tenant_transaction

blueprint_router = APIRouter(prefix="/api/v1/practice-blueprints", tags=["practice-blueprints"])
paper_router = APIRouter(prefix="/api/v1/practice-sessions", tags=["practice"])


# --- response models --------------------------------------------------------------------------------------------------


class CountsModel(BaseModel):
    model_config = ConfigDict(extra="forbid")

    total: int
    by_type: dict[str, dict[str, int]]


class SkillModel(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID | None
    code: str | None
    title: str | None
    counts: CountsModel


class LessonModel(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    code: str
    title: str
    order_no: int
    counts: CountsModel
    skills: list[SkillModel]


class ChapterModel(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID | None
    code: str
    title: str
    counts: CountsModel
    lessons: list[LessonModel]


class MatrixTreeResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    curriculum_version_id: uuid.UUID
    code: str
    name: str
    subject_code: str
    grade_band: str
    scope_lesson_ids: list[uuid.UUID]
    counts: CountsModel
    chapters: list[ChapterModel]


class PreviewCellModel(BaseModel):
    model_config = ConfigDict(extra="forbid")

    cell_key: str
    lesson_node_id: uuid.UUID | None
    skill_node_id: uuid.UUID | None
    item_type: str
    difficulty_level: str
    required: int
    selected: int


class PreviewResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    seed: int
    title: str
    requested_questions: int
    selected_questions: int
    by_section: dict[str, int]
    cells: list[PreviewCellModel]
    shortfalls: list[CellShortageContract]
    substitutions: int
    warnings: list[str]


class GenerateResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    delivery: Literal["PRACTICE", "TIMED"]
    practice_session_id: uuid.UUID | None = None
    paper: PracticePaperContract | None = None
    assessment_id: uuid.UUID | None = None
    attempt_id: uuid.UUID | None = None
    duration_seconds: int | None = None
    title: str
    warnings: list[str]
    shortfalls: list[CellShortageContract]


class ResolveMatrixRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    curriculum_version_id: uuid.UUID
    cutoff_lesson_id: uuid.UUID | None = None
    lesson_node_ids: list[uuid.UUID] = Field(default_factory=list, max_length=200)
    rows: list[ParsedMatrixRow] = Field(min_length=1, max_length=200)
    fill_policy: FillPolicy = "STRICT"


# --- helpers ----------------------------------------------------------------------------------------------------------


def _counts(c: CountsView) -> CountsModel:
    return CountsModel(total=c.total, by_type=c.by_type)


def _tree_response(tree: MatrixTreeView) -> MatrixTreeResponse:
    return MatrixTreeResponse(
        curriculum_version_id=tree.curriculum_version_id,
        code=tree.code,
        name=tree.name,
        subject_code=tree.subject_code,
        grade_band=tree.grade_band,
        scope_lesson_ids=list(tree.scope_lesson_ids),
        counts=_counts(tree.counts),
        chapters=[
            ChapterModel(
                id=ch.id, code=ch.code, title=ch.title, counts=_counts(ch.counts),
                lessons=[
                    LessonModel(
                        id=ls.id, code=ls.code, title=ls.title, order_no=ls.order_no, counts=_counts(ls.counts),
                        skills=[SkillModel(id=s.id, code=s.code, title=s.title, counts=_counts(s.counts))
                                for s in ls.skills],
                    )
                    for ls in ch.lessons
                ],
            )
            for ch in tree.chapters
        ],
    )  # fmt: skip


def _ok(body: BaseModel, correlation_id: str, status_code: int = status.HTTP_200_OK) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content=jsonable_encoder(body.model_dump(mode="json")),
        headers={"X-Correlation-ID": correlation_id},
    )


def _error(exc: Exception, request: Request, correlation_id: str) -> JSONResponse:
    instance = str(request.url.path)
    if isinstance(exc, PracticeQuotaExceededError):
        return _problem_response(
            code=PlatformErrorCode.RATE_LIMIT_EXCEEDED, detail=str(exc), status_code=429, instance=instance,
            correlation_id=correlation_id,
            extensions={"domain_code": "PRACTICE_DAILY_QUOTA", "limit": exc.limit, "used": exc.used},
        )  # fmt: skip
    if isinstance(exc, BlueprintShortageError):
        return _problem_response(
            code=PlatformErrorCode.VALIDATION_ERROR, detail=str(exc), status_code=409, instance=instance,
            correlation_id=correlation_id,
            extensions={"domain_code": "MATRIX_POOL_SHORTAGE",
                        "shortfalls": [s.model_dump(mode="json") for s in exc.shortfalls]},
        )  # fmt: skip
    if isinstance(exc, BlueprintError):
        return _problem_response(
            code=PlatformErrorCode.VALIDATION_ERROR, detail=str(exc), status_code=422, instance=instance,
            correlation_id=correlation_id, extensions={"domain_code": exc.code},
        )  # fmt: skip
    if isinstance(exc, BlueprintNotFoundError | PracticeNotFoundError | DeliveryNotFoundError):
        return _problem_response(
            code=PlatformErrorCode.NOT_FOUND, detail=str(exc), status_code=404, instance=instance,
            correlation_id=correlation_id,
        )  # fmt: skip
    if isinstance(exc, DeliveryForbiddenError):
        return _problem_response(
            code=PlatformErrorCode.FORBIDDEN, detail=str(exc), status_code=403, instance=instance,
            correlation_id=correlation_id, extensions={"domain_code": exc.code},
        )  # fmt: skip
    if isinstance(exc, DeliveryConflictError):
        return _problem_response(
            code=PlatformErrorCode.VALIDATION_ERROR, detail=str(exc), status_code=409, instance=instance,
            correlation_id=correlation_id, extensions={"domain_code": exc.code},
        )  # fmt: skip
    assert isinstance(exc, PracticeValidationError)
    return _problem_response(
        code=PlatformErrorCode.VALIDATION_ERROR, detail=str(exc), status_code=422, instance=instance,
        correlation_id=correlation_id, extensions={"domain_code": "PRACTICE_ITEM_UNGRADABLE"},
    )  # fmt: skip


_HANDLED = (
    PracticeQuotaExceededError,
    BlueprintShortageError,
    BlueprintError,
    BlueprintNotFoundError,
    PracticeNotFoundError,
    PracticeValidationError,
    DeliveryNotFoundError,
    DeliveryForbiddenError,
    DeliveryConflictError,
)


# --- routes -----------------------------------------------------------------------------------------------------------


@blueprint_router.get("/matrix-tree", response_model=MatrixTreeResponse)
async def get_matrix_tree_endpoint(
    request: Request,
    curriculum_version_id: uuid.UUID,
    cutoff_node_id: uuid.UUID | None = None,
    lesson_ids: list[uuid.UUID] = Query(default_factory=list, max_length=200),  # noqa: B008
    credentials: OptionalBearer = None,
) -> JSONResponse:
    correlation_id = resolve_correlation_id(request.headers.get("X-Correlation-ID"))
    auth = _authenticate(request, credentials, correlation_id)
    if isinstance(auth, JSONResponse):
        return auth
    try:
        async with tenant_transaction(auth.tenant_id, role=DbRole.APP_RW, membership_id=auth.membership_id) as session:
            tree = await get_matrix_tree(
                session,
                tenant_id=auth.tenant_id,
                curriculum_version_id=curriculum_version_id,
                lesson_ids=lesson_ids,
                cutoff_node_id=cutoff_node_id,
            )
    except _HANDLED as exc:
        return _error(exc, request, correlation_id)
    return _ok(_tree_response(tree), correlation_id)


class QuotaResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    used: int
    limit: int
    remaining: int
    resets_at: datetime


@blueprint_router.get("/quota", response_model=QuotaResponse)
async def get_quota_endpoint(request: Request, credentials: OptionalBearer = None) -> JSONResponse:
    """How many papers the learner may still build today (the cap of `/generate`), and when it resets."""
    correlation_id = resolve_correlation_id(request.headers.get("X-Correlation-ID"))
    auth = _authenticate(request, credentials, correlation_id)
    if isinstance(auth, JSONResponse):
        return auth
    async with tenant_transaction(auth.tenant_id, role=DbRole.APP_RW, membership_id=auth.membership_id) as session:
        quota = await daily_paper_quota(session, membership_id=auth.membership_id)
    body = QuotaResponse(used=quota.used, limit=quota.limit, remaining=quota.remaining, resets_at=quota.resets_at)
    return _ok(body, correlation_id)


class BookTotalsResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    totals: dict[uuid.UUID, int]


@blueprint_router.get("/book-totals", response_model=BookTotalsResponse)
async def get_book_totals_endpoint(request: Request, credentials: OptionalBearer = None) -> JSONResponse:
    """How many questions the learner can draw from each book (a book with none is absent), for the book picker."""
    correlation_id = resolve_correlation_id(request.headers.get("X-Correlation-ID"))
    auth = _authenticate(request, credentials, correlation_id)
    if isinstance(auth, JSONResponse):
        return auth
    async with tenant_transaction(auth.tenant_id, role=DbRole.APP_RW, membership_id=auth.membership_id) as session:
        totals = await availability_by_book(session, tenant_id=auth.tenant_id)
    return _ok(BookTotalsResponse(totals=totals), correlation_id)


@blueprint_router.post("/preview", response_model=PreviewResponse)
async def preview_endpoint(
    payload: StudentPracticeBlueprintRequest,
    request: Request,
    credentials: OptionalBearer = None,
) -> JSONResponse:
    correlation_id = resolve_correlation_id(request.headers.get("X-Correlation-ID"))
    auth = _authenticate(request, credentials, correlation_id)
    if isinstance(auth, JSONResponse):
        return auth
    try:
        async with tenant_transaction(auth.tenant_id, role=DbRole.APP_RW, membership_id=auth.membership_id) as session:
            plan = await plan_blueprint(
                session, tenant_id=auth.tenant_id, membership_id=auth.membership_id, request=payload
            )
    except _HANDLED as exc:
        return _error(exc, request, correlation_id)
    selected_per_cell: dict[str, int] = {}
    by_section: dict[str, int] = {}
    for item in plan.selection.items:
        selected_per_cell[item.cell_key] = selected_per_cell.get(item.cell_key, 0) + 1
        by_section[item.section_code] = by_section.get(item.section_code, 0) + 1
    body = PreviewResponse(
        seed=plan.seed,
        title=plan.title,
        requested_questions=sum(c.count for c in plan.cells),
        selected_questions=len(plan.selection.items),
        by_section=by_section,
        cells=[
            PreviewCellModel(
                cell_key=c.cell_key,
                lesson_node_id=c.lesson_node_id,
                skill_node_id=c.skill_node_id,
                item_type=c.item_type,
                difficulty_level=c.difficulty_level,
                required=c.count,
                selected=selected_per_cell.get(c.cell_key, 0),
            )
            for c in plan.cells
        ],  # fmt: skip
        shortfalls=list(plan.shortfalls),
        substitutions=len(plan.selection.substitutions),
        warnings=list(plan.warnings),
    )
    return _ok(body, correlation_id)


@blueprint_router.post("/generate", response_model=GenerateResponse, status_code=status.HTTP_201_CREATED)
async def generate_endpoint(
    payload: StudentPracticeBlueprintRequest,
    request: Request,
    credentials: OptionalBearer = None,
) -> JSONResponse:
    correlation_id = resolve_correlation_id(request.headers.get("X-Correlation-ID"))
    auth = _authenticate(request, credentials, correlation_id)
    if isinstance(auth, JSONResponse):
        return auth
    try:
        if payload.delivery == "PRACTICE":
            async with tenant_transaction(
                auth.tenant_id, role=DbRole.APP_RW, membership_id=auth.membership_id
            ) as session:
                await check_daily_paper_quota(session, membership_id=auth.membership_id)
                paper = await create_practice_from_blueprint(
                    session, tenant_id=auth.tenant_id, membership_id=auth.membership_id, request=payload
                )
            body = GenerateResponse(
                delivery="PRACTICE",
                practice_session_id=paper.practice_session_id,
                paper=paper,
                title=paper.title,
                warnings=list(paper.warnings),
                shortfalls=list(paper.shortfalls),
            )
            return _ok(body, correlation_id, status.HTTP_201_CREATED)

        async with tenant_transaction(auth.tenant_id, role=DbRole.APP_RW, membership_id=auth.membership_id) as session:
            await check_daily_paper_quota(session, membership_id=auth.membership_id)
            timed = await create_timed_assessment_from_blueprint(
                session,
                tenant_id=auth.tenant_id,
                membership_id=auth.membership_id,
                user_id=auth.user_id,
                request=payload,
                correlation_id=correlation_id,
            )
        # The sitting itself: the exam-session role, which reads no answer, bound to the owner's membership.
        async with tenant_transaction(
            auth.tenant_id, role=DbRole.EXAM_SESSION_RW, membership_id=auth.membership_id
        ) as session:
            started = await start_exam_session(
                session,
                tenant_id=auth.tenant_id,
                membership_id=auth.membership_id,
                assessment_id=timed.assessment_id,
                correlation_id=correlation_id,
            )
    except _HANDLED as exc:
        return _error(exc, request, correlation_id)
    body = GenerateResponse(
        delivery="TIMED",
        assessment_id=timed.assessment_id,
        attempt_id=started.attempt.id,
        duration_seconds=started.duration_seconds,
        title=timed.title,
        warnings=list(timed.plan.warnings),
        shortfalls=list(timed.plan.shortfalls),
    )
    return _ok(body, correlation_id, status.HTTP_201_CREATED)


@blueprint_router.post("/resolve-matrix", response_model=ParsedMatrixPreview)
async def resolve_matrix_endpoint(
    payload: ResolveMatrixRequest,
    request: Request,
    credentials: OptionalBearer = None,
) -> JSONResponse:
    """Place matrix rows (as read off a picture, or typed) on lessons of the scope; the confident ones form `spec`."""
    correlation_id = resolve_correlation_id(request.headers.get("X-Correlation-ID"))
    auth = _authenticate(request, credentials, correlation_id)
    if isinstance(auth, JSONResponse):
        return auth
    try:
        async with tenant_transaction(auth.tenant_id, role=DbRole.APP_RW, membership_id=auth.membership_id) as session:
            found = await get_published_curriculum_with_nodes(session, payload.curriculum_version_id)
        if found is None:
            raise BlueprintNotFoundError("curriculum version not found")
        nodes = [
            CurriculumNodeLite(n.id, n.parent_id, n.node_level, n.code, n.title, n.sequence_order) for n in found[1]
        ]
        scope = resolve_scope(nodes, lesson_ids=payload.lesson_node_ids, cutoff_node_id=payload.cutoff_lesson_id)
        preview = resolve_rows(
            curriculum_version_id=payload.curriculum_version_id,
            rows=payload.rows,
            nodes=nodes,
            scope=scope,
            cutoff_lesson_id=payload.cutoff_lesson_id,
            fill_policy=payload.fill_policy,
        )
    except _HANDLED as exc:
        return _error(exc, request, correlation_id)
    return _ok(preview, correlation_id)


@blueprint_router.post("/parse-image", status_code=status.HTTP_501_NOT_IMPLEMENTED)
async def parse_image_endpoint(request: Request, credentials: OptionalBearer = None) -> JSONResponse:
    """Phase 2: a picture of a matrix table -> `ParsedMatrixPreview`. Not enabled yet (no vision reader configured)."""
    correlation_id = resolve_correlation_id(request.headers.get("X-Correlation-ID"))
    auth = _authenticate(request, credentials, correlation_id)
    if isinstance(auth, JSONResponse):
        return auth
    return _problem_response(
        code=PlatformErrorCode.VALIDATION_ERROR,
        detail="đọc ma trận từ ảnh chưa được bật; hãy nhập ma trận thủ công hoặc gửi các dòng tới /resolve-matrix",
        status_code=501,
        instance=str(request.url.path),
        correlation_id=correlation_id,
        extensions={"domain_code": "IMAGE_MATRIX_IMPORT_NOT_ENABLED"},
    )


@paper_router.get("/{session_id}/paper", response_model=PracticePaperContract)
async def get_paper_endpoint(
    session_id: uuid.UUID,
    request: Request,
    credentials: OptionalBearer = None,
) -> JSONResponse:
    correlation_id = resolve_correlation_id(request.headers.get("X-Correlation-ID"))
    auth = _authenticate(request, credentials, correlation_id)
    if isinstance(auth, JSONResponse):
        return auth
    try:
        async with tenant_transaction(auth.tenant_id, role=DbRole.APP_RW, membership_id=auth.membership_id) as session:
            paper = await get_practice_paper(
                session, tenant_id=auth.tenant_id, membership_id=auth.membership_id, session_id=session_id
            )
    except _HANDLED as exc:
        return _error(exc, request, correlation_id)
    return _ok(paper, correlation_id)
