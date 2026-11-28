"""FastAPI /api/v1 routes for C04 assembly: create a paper, assemble it into a draft version, publish it.

The tenant comes only from the signed JWT. Assembling is deterministic in `random_seed`; publishing freezes the
version and stores the grading key in its own table. None of these routes ever returns an answer.
"""

from __future__ import annotations

import re
import unicodedata
import uuid
from datetime import datetime
from decimal import Decimal
from typing import Annotated, Any, Literal
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, Form, Query, Request, UploadFile, status
from fastapi.responses import JSONResponse, Response
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import BaseModel, ConfigDict, Field

from app.config import get_settings
from app.infrastructure.ai_solver import AiSolver
from app.infrastructure.pdf_typesetter import PdfTypesetError, Renderer, chromium_pdf, render_exam_pdf
from app.modules.assembly.internal.from_pdf import (
    DURATIONS_MINUTES,
    TeacherPaperDraftResult,
    TeacherPaperError,
    TeacherPaperResult,
    confirm_paper_draft,
    create_paper_from_pdf,
    edit_draft_question,
    get_paper_draft,
)
from app.modules.assembly.internal.printing import attach_figures, load_printable_paper
from app.modules.assembly.internal.public_papers import get_public_assessment, list_public_assessments
from app.modules.assembly.internal.service import (
    AssemblyShortageFailed,
    AssessmentConflictError,
    AssessmentNotFoundError,
    AssessmentRecord,
    AssessmentVersionRecord,
    PublishGateBlockedError,
    TopicCount,
    assemble_assessment,
    create_assessment,
    get_assessment,
    list_assessments,
    lookup_shareable_assessment,
    pool_summary,
    publish_assessment,
)
from app.modules.assembly.internal.similar import (
    ApprovedQuestion,
    SimilarDraft,
    SimilarQuestion,
    build_similar_draft,
    commit_similar_paper,
)
from app.modules.delivery.public import prewarm_paper
from app.modules.questions.public import default_numeric_checker
from app.platform.auth_context import (
    ActorContext,
    AuthTokenError,
    TenantSpoofingError,
)
from app.platform.errors import PlatformErrorCode
from app.platform.http_auth import OptionalBearer, problem_json, verify_actor
from app.platform.models import SYSTEM_PUBLIC_TENANT_ID
from app.platform.pagination import CursorError, decode_cursor, encode_cursor, resolve_correlation_id
from app.platform.tenancy import DbRole, tenant_transaction

router = APIRouter(prefix="/api/v1", tags=["assembly"])

PublicationStatusName = Literal["DRAFT", "READY", "PUBLISHED", "ARCHIVED", "TAKEN_DOWN"]
EDITOR_ROLES = frozenset({"ADMIN", "PLATFORM_ADMIN", "SUPER_ADMIN", "TENANT_ADMIN", "TEACHER", "CONTENT_AUTHOR"})
# Who turns a PDF into a paper and an exam room: a teacher, or an administrator of the school.
TEACHER_PAPER_ROLES = frozenset({"ADMIN", "PLATFORM_ADMIN", "SUPER_ADMIN", "TENANT_ADMIN", "TEACHER"})
TENANT_WIDE_ROLES = frozenset({"ADMIN", "PLATFORM_ADMIN", "SUPER_ADMIN", "TENANT_ADMIN"})
PUBLIC_ASSESSMENT_CREATOR_ROLES = TENANT_WIDE_ROLES | {"CONTENT_AUTHOR"}
MAX_PDF_BYTES = 25 * 1024 * 1024


class CreateAssessmentRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=1, max_length=500)
    subject_code: str = Field(min_length=1, max_length=50)
    grade_band: str = Field(min_length=1, max_length=30)
    exam_type_code: str = Field(min_length=1, max_length=50)
    visibility_scope: Literal["SYSTEM_PUBLIC", "TENANT_PRIVATE", "TEACHER_PRIVATE", "LEARNER_PRIVATE"] | None = None
    access_tier: Literal["FREE", "STUDENT_PRO", "TEACHER_PRO"] = "FREE"
    # What the author may claim; LICENSED and the rest come from a rights review (A09).
    rights_status: Literal["PENDING_REVIEW", "OWNED"] = "PENDING_REVIEW"


MatrixItemType = Literal["SINGLE_CHOICE", "CLUSTER_TRUE_FALSE", "SHORT_NUMERIC", "ESSAY"]


def _default_matrix_types() -> list[MatrixItemType]:
    return ["SINGLE_CHOICE", "CLUSTER_TRUE_FALSE", "SHORT_NUMERIC"]


class TopicCountIn(BaseModel):
    """One line of the matrix: `question_count` questions of a topic (with its subtree)."""

    model_config = ConfigDict(extra="forbid")

    taxonomy_node_id: uuid.UUID
    question_count: int = Field(ge=1, le=100)
    difficulty_level: Literal["NB", "TH", "VD", "VDC"] | None = None
    item_types: list[MatrixItemType] = Field(default_factory=_default_matrix_types, min_length=1)


class AssembleRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    framework_code: str = Field(default="THPTQG_2025", min_length=1, max_length=60)
    subject_code: str | None = Field(default=None, min_length=1, max_length=50)
    random_seed: int = Field(ge=0, lt=2**62)
    taxonomy_node_ids: list[uuid.UUID] = Field(default_factory=list, max_length=100)
    # The teacher's matrix: when given, the paper is these topics x counts instead of the framework's sections.
    taxonomy_counts: list[TopicCountIn] = Field(default_factory=list, max_length=50)
    total_points: Decimal | None = Field(default=None, gt=0, le=100)
    duration_minutes: int | None = Field(default=None, ge=5, le=300)


class AssessmentResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    tenant_id: uuid.UUID
    visibility_scope: str
    owner_membership_id: uuid.UUID | None = None
    share_code: str | None = None
    title: str
    subject_code: str
    grade_band: str
    exam_type_code: str
    access_tier: str
    current_version_id: uuid.UUID | None
    verification_status: str
    rights_status: str
    publication_status: str
    created_at: datetime


class ShareAssessmentResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    title: str
    subject_code: str
    grade_band: str
    exam_type_code: str
    visibility_scope: str
    access_tier: str
    share_code: str | None
    publication_status: str
    duration_seconds: int
    question_count: int


class ItemResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question_version_id: uuid.UUID
    section_code: str
    sequence_order: int
    points: Decimal


class VersionResponse(BaseModel):
    """A version with its answer-free structure and items."""

    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    tenant_id: uuid.UUID
    assessment_id: uuid.UUID
    version_no: int
    scoring_scheme_id: uuid.UUID
    duration_seconds: int
    total_points: Decimal
    base_seed: int
    is_immutable: bool
    published_at: datetime | None
    structure_snapshot: dict[str, Any]
    items: list[ItemResponse]


class PublishResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    assessment: AssessmentResponse
    version: VersionResponse
    answer_key_checksum: str
    publication_id: uuid.UUID
    event_id: uuid.UUID


def _assessment_response(record: AssessmentRecord) -> AssessmentResponse:
    return AssessmentResponse(**{f: getattr(record, f) for f in AssessmentResponse.model_fields})


def _version_response(record: AssessmentVersionRecord) -> VersionResponse:
    values = {f: getattr(record, f) for f in VersionResponse.model_fields if f != "items"}
    items = [ItemResponse(**{f: getattr(i, f) for f in ItemResponse.model_fields}) for i in record.items]
    return VersionResponse(items=items, **values)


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
    request: Request, credentials: HTTPAuthorizationCredentials | None, roles: frozenset[str] = EDITOR_ROLES
) -> tuple[ActorContext | None, str, JSONResponse | None]:
    correlation_id = resolve_correlation_id(request.headers.get("x-correlation-id"))
    try:
        actor = verify_actor(request, credentials)
    except AuthTokenError as exc:
        return None, correlation_id, _problem(PlatformErrorCode.UNAUTHORIZED, str(exc), request, correlation_id)
    except TenantSpoofingError as exc:
        return None, correlation_id, _problem(PlatformErrorCode.FORBIDDEN, str(exc), request, correlation_id)
    if not ({r.upper() for r in actor.roles} & roles):
        return (
            None,
            correlation_id,
            _problem(
                PlatformErrorCode.FORBIDDEN, "an author or administrator role is required", request, correlation_id
            ),
        )
    return actor, correlation_id, None


def _service_error(exc: Exception, request: Request, correlation_id: str) -> JSONResponse:
    if isinstance(exc, AssessmentNotFoundError):
        return _problem(PlatformErrorCode.NOT_FOUND, str(exc), request, correlation_id)
    if isinstance(exc, AssessmentConflictError):
        return _problem(
            PlatformErrorCode.VALIDATION_ERROR,
            str(exc),
            request,
            correlation_id,
            status_override=status.HTTP_409_CONFLICT,
            extensions={"reason": exc.code},
        )
    if isinstance(exc, AssemblyShortageFailed):
        shortage = exc.shortage
        return _problem(
            PlatformErrorCode.VALIDATION_ERROR,
            str(exc),
            request,
            correlation_id,
            status_override=422,
            extensions={
                "reason": "POOL_SHORTAGE",
                "section_code": shortage.section_code,
                "item_type": shortage.item_type,
                "required": shortage.required,
                "selected": shortage.selected,
                "candidates": shortage.candidates,
            },
        )
    if isinstance(exc, PublishGateBlockedError):
        return _problem(
            PlatformErrorCode.PUBLISH_GATE_BLOCKED,
            str(exc),
            request,
            correlation_id,
            extensions={"blocking_codes": list(exc.codes)},
        )
    return _problem(PlatformErrorCode.VALIDATION_ERROR, str(exc), request, correlation_id)


# --- public practice papers (SEO): no login, no answer ----------------------------------------------------------------
# Declared BEFORE the `/assessments/{assessment_id}/...` routes so "published" is never read as an id.

PUBLIC_PAPERS_ROUTE = "/api/v1/assessments/published"
_PUBLIC_PAPER_CACHE = {"Cache-Control": "public, max-age=300"}


class PublicPaperEntryResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    slug: str
    title: str
    subject_code: str
    grade_band: str
    exam_type_code: str
    question_count: int
    duration_seconds: int
    total_points: Decimal
    created_at: datetime


class PublicPaperListResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[PublicPaperEntryResponse]
    next_cursor: str | None
    has_more: bool
    limit: int


class PublicPaperItemResponse(BaseModel):
    """A question of the paper as a visitor sees it: stem and options, never an answer."""

    model_config = ConfigDict(extra="forbid")

    sequence_order: int
    section_code: str
    points: Decimal
    question_id: uuid.UUID
    item_type: str
    difficulty_level: str
    stem: dict[str, Any]
    options: list[dict[str, Any]]


class PublicPaperSectionResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    section_code: str
    item_type: str
    question_count: int
    points: Decimal


class PublicPaperDetailResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    paper: PublicPaperEntryResponse
    sections: list[PublicPaperSectionResponse]
    items: list[PublicPaperItemResponse]


def _paper_entry(entry: Any) -> PublicPaperEntryResponse:
    return PublicPaperEntryResponse(**{name: getattr(entry, name) for name in entry.__dataclass_fields__})


@router.get("/assessments/published", response_model=PublicPaperListResponse)
async def get_public_papers(
    request: Request,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    cursor: Annotated[str | None, Query(max_length=2048)] = None,
    subject_code: Annotated[str | None, Query(max_length=40, pattern=r"^[A-Za-z_]+$")] = None,
) -> Any:
    """The system tenant's PUBLISHED, SYSTEM_PUBLIC, FREE practice papers (with a slug), oldest first. No login."""
    correlation_id = resolve_correlation_id(request.headers.get("x-correlation-id"))
    secret = get_settings().secret_key
    system = str(SYSTEM_PUBLIC_TENANT_ID)
    after: uuid.UUID | None = None
    if cursor is not None:
        try:
            decoded = decode_cursor(
                cursor, secret=secret, allowed_sort_fields=frozenset({"id"}), expected_sort_field="id",
                expected_direction="asc", tenant_id=system, route=PUBLIC_PAPERS_ROUTE,
            )  # fmt: skip
            after = uuid.UUID(decoded.tie_id)
        except (CursorError, ValueError) as exc:
            return _problem(PlatformErrorCode.VALIDATION_ERROR, str(exc), request, correlation_id, status_override=422)
    async with tenant_transaction(SYSTEM_PUBLIC_TENANT_ID, role=DbRole.APP_RW) as session:
        entries, has_more = await list_public_assessments(
            session, after_id=after, limit=limit, subject_code=subject_code
        )
    next_cursor = (
        encode_cursor(
            sort_field="id",
            sort_value=str(entries[-1].id),
            tie_id=str(entries[-1].id),
            direction="asc",
            secret=secret,
            tenant_id=system,
            route=PUBLIC_PAPERS_ROUTE,
        )  # fmt: skip
        if has_more and entries
        else None
    )
    page = PublicPaperListResponse(
        items=[_paper_entry(e) for e in entries], next_cursor=next_cursor, has_more=has_more, limit=limit
    )
    return JSONResponse(
        content=page.model_dump(mode="json"), headers={**_PUBLIC_PAPER_CACHE, "X-Correlation-Id": correlation_id}
    )


@router.get("/assessments/published/{slug_or_id}", response_model=PublicPaperDetailResponse)
async def get_public_paper(slug_or_id: str, request: Request) -> Any:
    """One public practice paper by slug or id: its matrix and its questions' stems and options. No answer is read
    (the key stays in assessment_answer_keys); each question's own page shows its answer unless it is in an
    assignment open now. Anything not public, free and published is a 404. No login."""
    correlation_id = resolve_correlation_id(request.headers.get("x-correlation-id"))
    if len(slug_or_id) > 160 or not re.fullmatch(r"[A-Za-z0-9-]+", slug_or_id):
        return _problem(PlatformErrorCode.NOT_FOUND, "paper not found", request, correlation_id)
    async with tenant_transaction(SYSTEM_PUBLIC_TENANT_ID, role=DbRole.APP_RW) as session:
        paper = await get_public_assessment(session, slug_or_id)
    if paper is None:
        return _problem(PlatformErrorCode.NOT_FOUND, "paper not found", request, correlation_id)
    body = PublicPaperDetailResponse(
        paper=_paper_entry(paper.entry),
        sections=[PublicPaperSectionResponse(**s) for s in paper.sections()],
        items=[
            PublicPaperItemResponse(**{name: getattr(i, name) for name in i.__dataclass_fields__}) for i in paper.items
        ],
    )
    return JSONResponse(
        content=body.model_dump(mode="json"), headers={**_PUBLIC_PAPER_CACHE, "X-Correlation-Id": correlation_id}
    )


@router.get("/assessments/published/{slug}/pdf")
async def get_public_paper_pdf(
    slug: str, request: Request, part: str = "de", credentials: OptionalBearer = None
) -> Any:
    """A public paper as a printable A4 PDF for a signed-in user: `part=de` the paper, `part=dap-an` its key and
    worked solutions. A key is printed only as the question's own public page would show it (not while a school has
    the question in an assignment open now: that question reads "đang ẩn"). 401 without a sign-in; 404 for anything
    that is not a public, free, published paper."""
    from app.modules.assembly.internal.paper_pdf import file_name, load_paper_for_print, locked_codes, render_paper_pdf
    from app.modules.assets.public import AssetNotFoundError, fetch_asset_bytes, locate_asset

    correlation_id = resolve_correlation_id(request.headers.get("x-correlation-id"))
    try:
        verify_actor(request, credentials)
    except (AuthTokenError, TenantSpoofingError) as exc:
        return _problem(PlatformErrorCode.UNAUTHORIZED, str(exc), request, correlation_id)
    if part not in ("de", "dap-an") or len(slug) > 160 or not re.fullmatch(r"[a-z0-9-]+", slug):
        return _problem(PlatformErrorCode.NOT_FOUND, "paper not found", request, correlation_id)
    locations = {}
    async with tenant_transaction(SYSTEM_PUBLIC_TENANT_ID, role=DbRole.APP_RW) as session:
        paper = await load_paper_for_print(session, slug)
        if paper is not None:
            for item in paper.items:
                for asset_id in item.figure_ids:
                    try:
                        locations[asset_id] = await locate_asset(session, asset_id=asset_id)
                    except AssetNotFoundError:
                        continue
    if paper is None:
        return _problem(PlatformErrorCode.NOT_FOUND, "paper not found", request, correlation_id)
    for item in paper.items:  # storage reads after the transaction (network I/O)
        for asset_id in item.figure_ids:
            if (loc := locations.get(asset_id)) is not None and loc.mime_type.startswith("image/"):
                try:
                    item.figures.append((loc.mime_type, await fetch_asset_bytes(loc)))
                except AssetNotFoundError:
                    continue
    if part == "dap-an":
        locked = await locked_codes({i.stable_code for i in paper.items})
        for item in paper.items:
            item.locked = item.stable_code in locked
    data = await render_paper_pdf(paper, part)
    name = file_name(paper, part)
    ascii_name = re.sub(r"[^A-Za-z0-9.-]+", "-", paper.slug + ("-dap-an" if part == "dap-an" else "")) + ".pdf"
    return Response(
        content=data,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(name)}",
            "Cache-Control": "private, no-store",
            "X-Correlation-Id": correlation_id,
        },
    )


@router.post("/assessments", response_model=AssessmentResponse, status_code=status.HTTP_201_CREATED)
async def post_assessment(body: CreateAssessmentRequest, request: Request, credentials: OptionalBearer = None) -> Any:
    """Create a paper (no version yet): DRAFT, UNCHECKED, rights as claimed.

    Only administrators (or bank authors) may create public tenant/system assessments (`TENANT_PRIVATE`,
    `SYSTEM_PUBLIC`). A teacher defaults to `TEACHER_PRIVATE` owned by `actor.membership_id`.
    """
    actor, correlation_id, err = _authenticate(request, credentials)
    if err is not None:
        return err
    assert actor is not None
    role_set = {r.upper() for r in actor.roles}
    can_create_public = bool(role_set & PUBLIC_ASSESSMENT_CREATOR_ROLES)
    visibility_scope = body.visibility_scope
    if visibility_scope is None:
        visibility_scope = "TENANT_PRIVATE" if can_create_public else "TEACHER_PRIVATE"
    elif visibility_scope == "LEARNER_PRIVATE":
        return _problem(
            PlatformErrorCode.FORBIDDEN,
            "LEARNER_PRIVATE assessments are only created from the student self-practice endpoint",
            request,
            correlation_id,
        )
    elif visibility_scope in ("SYSTEM_PUBLIC", "TENANT_PRIVATE") and not can_create_public:
        return _problem(
            PlatformErrorCode.FORBIDDEN,
            "chỉ quản trị viên mới có quyền tạo đề thi công khai",
            request,
            correlation_id,
        )
    if visibility_scope == "SYSTEM_PUBLIC" and actor.tenant_id != SYSTEM_PUBLIC_TENANT_ID:
        return _problem(
            PlatformErrorCode.VALIDATION_ERROR,
            "SYSTEM_PUBLIC assessments can only be created in the system tenant",
            request,
            correlation_id,
        )
    owner_membership_id = actor.membership_id if visibility_scope == "TEACHER_PRIVATE" else None
    async with tenant_transaction(actor.tenant_id, role=DbRole.APP_RW, membership_id=actor.membership_id) as session:
        record = await create_assessment(
            session,
            tenant_id=actor.tenant_id,
            title=body.title,
            subject_code=body.subject_code,
            grade_band=body.grade_band,
            exam_type_code=body.exam_type_code,
            visibility_scope=visibility_scope,
            owner_membership_id=owner_membership_id,
            access_tier=body.access_tier,
            rights_status=body.rights_status,
        )
    return _assessment_response(record)


@router.get("/assessments", response_model=list[AssessmentResponse])
async def get_assessments(
    request: Request,
    publication_status: Annotated[PublicationStatusName, Query()] = "PUBLISHED",
    credentials: OptionalBearer = None,
) -> Any:
    """Public papers of the tenant/system plus private papers owned by the caller.

    Teachers see only public papers + their own `TEACHER_PRIVATE` papers; learners see only public papers +
    their own `LEARNER_PRIVATE` practice papers.
    """
    correlation_id = resolve_correlation_id(request.headers.get("x-correlation-id"))
    try:
        actor = verify_actor(request, credentials)
    except AuthTokenError as exc:
        return _problem(PlatformErrorCode.UNAUTHORIZED, str(exc), request, correlation_id)
    except TenantSpoofingError as exc:
        return _problem(PlatformErrorCode.FORBIDDEN, str(exc), request, correlation_id)
    if publication_status != "PUBLISHED" and not ({r.upper() for r in actor.roles} & EDITOR_ROLES):
        return _problem(
            PlatformErrorCode.FORBIDDEN, "an author or administrator role is required", request, correlation_id
        )
    async with tenant_transaction(actor.tenant_id, role=DbRole.APP_RW, membership_id=actor.membership_id) as session:
        records = await list_assessments(
            session,
            publication_status=publication_status,
            viewer_membership_id=actor.membership_id,
        )
    return [_assessment_response(r) for r in records]


@router.get("/assessments/by-code/{code}", response_model=ShareAssessmentResponse)
async def get_assessment_by_share_code(code: str, request: Request, credentials: OptionalBearer = None) -> Any:
    """Resolve a published paper by its short `share_code` or UUID link for any signed-in tenant member."""
    correlation_id = resolve_correlation_id(request.headers.get("x-correlation-id"))
    try:
        actor = verify_actor(request, credentials)
    except AuthTokenError as exc:
        return _problem(PlatformErrorCode.UNAUTHORIZED, str(exc), request, correlation_id)
    except TenantSpoofingError as exc:
        return _problem(PlatformErrorCode.FORBIDDEN, str(exc), request, correlation_id)
    async with tenant_transaction(actor.tenant_id, role=DbRole.APP_RW, membership_id=actor.membership_id) as session:
        found = await lookup_shareable_assessment(session, code=code)
    if found is None:
        return _problem(PlatformErrorCode.NOT_FOUND, "assessment not found", request, correlation_id)
    return ShareAssessmentResponse(
        id=found.id,
        title=found.title,
        subject_code=found.subject_code,
        grade_band=found.grade_band,
        exam_type_code=found.exam_type_code,
        visibility_scope=found.visibility_scope,
        access_tier=found.access_tier,
        share_code=found.share_code,
        publication_status=found.publication_status,
        duration_seconds=found.duration_seconds,
        question_count=found.question_count,
    )


async def _authorize_assessment_mutation(
    session: Any,
    *,
    assessment_id: uuid.UUID,
    actor: ActorContext,
    request: Request,
    correlation_id: str,
) -> JSONResponse | None:
    existing = await get_assessment(session, assessment_id)
    if existing is None:
        return _problem(PlatformErrorCode.NOT_FOUND, "assessment not found", request, correlation_id)
    can_manage_public = bool({r.upper() for r in actor.roles} & PUBLIC_ASSESSMENT_CREATOR_ROLES)
    if existing.owner_membership_id is not None and existing.owner_membership_id != actor.membership_id:
        return _problem(PlatformErrorCode.NOT_FOUND, "assessment not found", request, correlation_id)
    if existing.owner_membership_id is None and not can_manage_public:
        return _problem(
            PlatformErrorCode.FORBIDDEN,
            "chỉ quản trị viên mới có quyền chỉnh sửa hoặc xuất bản đề thi công khai",
            request,
            correlation_id,
        )
    return None


@router.post("/assessments/{assessment_id}/assemble", response_model=VersionResponse)
async def post_assemble(
    assessment_id: uuid.UUID, body: AssembleRequest, request: Request, credentials: OptionalBearer = None
) -> Any:
    """Pick the questions for the framework and subject into a DRAFT version (replaces the previous draft)."""
    actor, correlation_id, err = _authenticate(request, credentials)
    if err is not None:
        return err
    assert actor is not None
    try:
        async with tenant_transaction(
            actor.tenant_id, role=DbRole.APP_RW, membership_id=actor.membership_id
        ) as session:
            guard_err = await _authorize_assessment_mutation(
                session, assessment_id=assessment_id, actor=actor, request=request, correlation_id=correlation_id
            )
            if guard_err is not None:
                return guard_err
            version = await assemble_assessment(
                session,
                assessment_id,
                framework_code=body.framework_code,
                subject_code=body.subject_code,
                random_seed=body.random_seed,
                taxonomy_node_ids=body.taxonomy_node_ids,
                taxonomy_counts=[
                    TopicCount(
                        taxonomy_node_id=c.taxonomy_node_id,
                        question_count=c.question_count,
                        difficulty_level=c.difficulty_level,
                        item_types=tuple(c.item_types),
                    )
                    for c in body.taxonomy_counts
                ],
                total_points=body.total_points,
                duration_seconds=None if body.duration_minutes is None else body.duration_minutes * 60,
            )
    except (AssessmentNotFoundError, AssessmentConflictError, AssemblyShortageFailed) as exc:
        return _service_error(exc, request, correlation_id)
    return _version_response(version)


@router.post("/assessments/{assessment_id}/publish", response_model=PublishResponse)
async def post_publish(assessment_id: uuid.UUID, request: Request, credentials: OptionalBearer = None) -> Any:
    """Freeze the draft version, store its grading key apart and publish the paper."""
    actor, correlation_id, err = _authenticate(request, credentials)
    if err is not None:
        return err
    assert actor is not None
    try:
        async with tenant_transaction(
            actor.tenant_id, role=DbRole.APP_RW, membership_id=actor.membership_id
        ) as session:
            guard_err = await _authorize_assessment_mutation(
                session, assessment_id=assessment_id, actor=actor, request=request, correlation_id=correlation_id
            )
            if guard_err is not None:
                return guard_err
            result = await publish_assessment(
                session, assessment_id, published_by=actor.user_id, correlation_id=correlation_id
            )
    except (AssessmentNotFoundError, AssessmentConflictError, PublishGateBlockedError) as exc:
        return _service_error(exc, request, correlation_id)
    # the version is now locked: load its structure into the exam paper cache before students open it
    await prewarm_paper(actor.tenant_id, result.version.id)
    return PublishResponse(
        assessment=_assessment_response(result.assessment),
        version=_version_response(result.version),
        answer_key_checksum=result.answer_key_checksum,
        publication_id=result.publication_id,
        event_id=result.event_id,
    )


class PoolTopicCountResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    taxonomy_node_id: uuid.UUID
    code_path: str
    item_type: str
    difficulty_level: str
    available: int


@router.get("/assessments/pool-summary", response_model=list[PoolTopicCountResponse])
async def get_pool_summary(
    request: Request,
    subject_code: Annotated[str, Query(min_length=1, max_length=50)],
    credentials: OptionalBearer = None,
) -> Any:
    """How many drawable questions each topic holds, per item type and difficulty: what a matrix may ask for.

    Counts only, never a question: this is what a teacher sees of the bank.
    """
    actor, correlation_id, err = _authenticate(request, credentials)
    if err is not None:
        return err
    assert actor is not None
    async with tenant_transaction(actor.tenant_id, role=DbRole.APP_RW) as session:
        rows = await pool_summary(session, subject_code=subject_code)
    return [PoolTopicCountResponse(**{f: getattr(r, f) for f in PoolTopicCountResponse.model_fields}) for r in rows]


class KeyReviewItem(BaseModel):
    """Where a question's key came from; the key itself is never sent (the teacher is not told the answers)."""

    model_config = ConfigDict(extra="forbid")

    position: int
    label: str | None
    section_code: str | None
    item_type: str
    source: str
    confidence: str
    needs_review: bool


class SkippedQuestionItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    label: str | None
    section_code: str | None
    reason: str
    # `review=true` only: the printed question as a picture (asset id), to show what was left out
    image_asset_id: str | None = None


class TeacherPaperResponse(BaseModel):
    """What the teacher gets back: the paper and its room, never a question or an answer."""

    model_config = ConfigDict(extra="forbid")

    assessment_id: uuid.UUID
    assessment_version_id: uuid.UUID
    assignment_id: uuid.UUID | None
    title: str
    question_count: int
    skipped_question_count: int
    duration_minutes: int
    exam_room_url: str | None
    assignment_url: str | None
    share_code: str | None = None
    share_url: str | None = None
    key_review: list[KeyReviewItem] = []
    skipped_questions: list[SkippedQuestionItem] = []


class DraftQuestionItem(BaseModel):
    """A question of the teacher's own paper under review, key included (never sent to a learner)."""

    model_config = ConfigDict(extra="forbid")

    position: int
    label: str | None
    section_code: str | None
    item_type: str
    points: str
    stem_text: str
    options: list[str]
    answer: dict[str, Any]
    figure_asset_ids: list[str]
    source: str
    confidence: str
    needs_review: bool


class TeacherPaperDraftResponse(BaseModel):
    """`review=true`: nothing is published yet. Check the questions (KaTeX), fix one with
    `PATCH /teacher/assessments/draft/questions/{position}`, then `POST /teacher/assessments/draft/confirm`.
    `draft_token` carries the draft (signed, valid 24 h); every call returns the new one."""

    model_config = ConfigDict(extra="forbid")

    status: Literal["DRAFT"] = "DRAFT"
    draft_token: str
    expires_at: int
    title: str
    duration_minutes: int
    class_id: uuid.UUID | None
    question_count: int
    skipped_question_count: int
    questions: list[DraftQuestionItem]
    skipped_questions: list[SkippedQuestionItem] = []


class DraftTokenRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    draft_token: str = Field(min_length=10, max_length=20_000)


class DraftQuestionEditRequest(DraftTokenRequest):
    stem_text: str = Field(min_length=1, max_length=20_000)
    options: list[str] = Field(default_factory=list, max_length=8)
    answer: Any = Field(description="A–D, a 4-mark 'ĐSĐS' string or {a: true, ...}, a number, or an essay rubric")


def _draft_response(result: TeacherPaperDraftResult) -> TeacherPaperDraftResponse:
    draft = result.draft
    return TeacherPaperDraftResponse(
        draft_token=result.token,
        expires_at=draft.expires_at,
        title=draft.title,
        duration_minutes=draft.duration_minutes,
        class_id=draft.class_id,
        question_count=len(result.questions),
        skipped_question_count=len(draft.skipped),
        questions=[
            DraftQuestionItem(
                **{**vars_of(q), "options": list(q.options), "figure_asset_ids": list(q.figure_asset_ids)}
            )  # noqa: E501
            for q in result.questions
        ],
        skipped_questions=[SkippedQuestionItem(**vars_of(s)) for s in draft.skipped],
    )


def _paper_response(result: TeacherPaperResult) -> TeacherPaperResponse:
    class_url = None if result.class_id is None else f"/teacher/classes/{result.class_id}"
    return TeacherPaperResponse(
        assessment_id=result.assessment_id,
        assessment_version_id=result.assessment_version_id,
        assignment_id=result.assignment_id,
        title=result.title,
        question_count=result.question_count,
        skipped_question_count=result.skipped_question_count,
        duration_minutes=result.duration_minutes,
        exam_room_url=class_url,
        assignment_url=None if class_url is None else f"{class_url}?assignment_id={result.assignment_id}",
        share_code=result.share_code,
        share_url=None if not result.share_code else f"/de-thi/{result.share_code}",
        key_review=[KeyReviewItem(**vars_of(k)) for k in result.key_review],
        skipped_questions=[SkippedQuestionItem(**vars_of(q)) for q in result.skipped],
    )


def vars_of(record: Any) -> dict[str, Any]:
    """The fields of a frozen slotted dataclass, for building its response model."""
    return {name: getattr(record, name) for name in record.__dataclass_fields__}


def get_paper_solver() -> AiSolver:
    """The configured AI solver; tests override this dependency."""
    return AiSolver(numeric_checker=default_numeric_checker())


@router.post("/teacher/assessments/from-pdf", response_model=TeacherPaperResponse, status_code=status.HTTP_201_CREATED)
async def post_teacher_paper_from_pdf(
    request: Request,
    file: Annotated[UploadFile, File()],
    title: Annotated[str, Form(min_length=1, max_length=500)],
    subject_code: Annotated[str, Form(min_length=1, max_length=50)],
    grade_band: Annotated[str, Form(min_length=1, max_length=30)] = "GRADE_12",
    duration_minutes: Annotated[int, Form()] = 45,
    class_id: Annotated[uuid.UUID | None, Form()] = None,
    starts_at: Annotated[datetime | None, Form()] = None,
    due_at: Annotated[datetime | None, Form()] = None,
    review: Annotated[bool, Form()] = False,
    credentials: OptionalBearer = None,
    solver: AiSolver = Depends(get_paper_solver),  # noqa: B008
) -> Any:
    """A teacher's PDF -> questions solved and silently added to the bank -> a published paper -> an open room.

    `duration_minutes` is one of 15, 30, 45, 60, 90, 120, 150, 180. With `class_id` (a class the caller runs) the
    paper is assigned to it at once (`starts_at` / `due_at` optional). With `review=true` nothing is published: the
    answer is a `TeacherPaperDraftResponse` (the questions with their keys, to check), and the paper is published on
    `POST /teacher/assessments/draft/confirm`. 422 `reason`: INVALID_FILE, NO_QUESTIONS_FOUND, NO_USABLE_QUESTION,
    TEXT_UNREADABLE, INVALID_DURATION; 404 for a class the teacher does not run.
    """
    actor, correlation_id, err = _authenticate(request, credentials, TEACHER_PAPER_ROLES)
    if err is not None:
        return err
    assert actor is not None
    raw = await file.read(MAX_PDF_BYTES + 1)
    if len(raw) > MAX_PDF_BYTES:
        return _problem(
            PlatformErrorCode.VALIDATION_ERROR, f"the PDF is larger than {MAX_PDF_BYTES} bytes", request,
            correlation_id, extensions={"reason": "FILE_TOO_LARGE"},
        )  # fmt: skip
    if duration_minutes not in DURATIONS_MINUTES:
        return _problem(
            PlatformErrorCode.VALIDATION_ERROR, f"duration_minutes must be one of {DURATIONS_MINUTES}", request,
            correlation_id, extensions={"reason": "INVALID_DURATION"},
        )  # fmt: skip
    tenant_wide = bool({r.upper() for r in actor.roles} & TENANT_WIDE_ROLES)
    try:
        # no transaction here: the function opens short ones around the database steps, never around the AI
        result = await create_paper_from_pdf(
            tenant_id=actor.tenant_id,
            teacher_id=actor.user_id,
            teacher_membership_id=actor.membership_id,
            tenant_wide=tenant_wide,
            raw_pdf=raw,
            filename=file.filename or "de-thi.pdf",
            title=title,
            subject_code=subject_code,
            grade_band=grade_band,
            duration_minutes=duration_minutes,
            solver=solver,
            class_id=class_id,
            starts_at=starts_at,
            due_at=due_at,
            correlation_id=correlation_id,
            review=review,
        )
    except TeacherPaperError as exc:
        return _paper_error(exc, request, correlation_id)
    except (AssessmentNotFoundError, AssessmentConflictError, PublishGateBlockedError) as exc:
        return _service_error(exc, request, correlation_id)
    body = _draft_response(result) if isinstance(result, TeacherPaperDraftResult) else _paper_response(result)
    return JSONResponse(
        status_code=status.HTTP_201_CREATED,
        content=body.model_dump(mode="json"),
        headers={"X-Correlation-Id": correlation_id},
    )


def _paper_error(exc: TeacherPaperError, request: Request, correlation_id: str) -> JSONResponse:
    code = status.HTTP_404_NOT_FOUND if exc.code == "DRAFT_QUESTION_NOT_FOUND" else 422
    return _problem(
        PlatformErrorCode.VALIDATION_ERROR, str(exc), request, correlation_id, status_override=code,
        extensions={"reason": exc.code},
    )  # fmt: skip


@router.post("/teacher/assessments/draft/view", response_model=TeacherPaperDraftResponse)
async def post_teacher_paper_draft_view(
    body: DraftTokenRequest, request: Request, credentials: OptionalBearer = None
) -> Any:
    """The draft again (after a reload), read from its token: only its own teacher can open it."""
    actor, correlation_id, err = _authenticate(request, credentials, TEACHER_PAPER_ROLES)
    if err is not None:
        return err
    assert actor is not None
    try:
        result = await get_paper_draft(token=body.draft_token, tenant_id=actor.tenant_id, teacher_id=actor.user_id)
    except TeacherPaperError as exc:
        return _paper_error(exc, request, correlation_id)
    return _draft_response(result)


@router.patch("/teacher/assessments/draft/questions/{position}", response_model=TeacherPaperDraftResponse)
async def patch_teacher_paper_draft_question(
    position: int, body: DraftQuestionEditRequest, request: Request, credentials: OptionalBearer = None
) -> Any:
    """Fix one question of the draft (its text, options or key); the answer carries the new `draft_token`."""
    actor, correlation_id, err = _authenticate(request, credentials, TEACHER_PAPER_ROLES)
    if err is not None:
        return err
    assert actor is not None
    try:
        result = await edit_draft_question(
            token=body.draft_token, tenant_id=actor.tenant_id, teacher_id=actor.user_id, position=position,
            stem_text=body.stem_text, options=body.options, answer=body.answer,
        )  # fmt: skip
    except TeacherPaperError as exc:
        return _paper_error(exc, request, correlation_id)
    return _draft_response(result)


@router.post(
    "/teacher/assessments/draft/confirm", response_model=TeacherPaperResponse, status_code=status.HTTP_201_CREATED
)
async def post_teacher_paper_draft_confirm(
    body: DraftTokenRequest,
    request: Request,
    credentials: OptionalBearer = None,
    solver: AiSolver = Depends(get_paper_solver),  # noqa: B008
) -> Any:
    """Publish the reviewed paper: its questions, the paper itself, and the assignment to the class (if any)."""
    actor, correlation_id, err = _authenticate(request, credentials, TEACHER_PAPER_ROLES)
    if err is not None:
        return err
    assert actor is not None
    try:
        result = await confirm_paper_draft(
            token=body.draft_token, tenant_id=actor.tenant_id, teacher_id=actor.user_id,
            tenant_wide=bool({r.upper() for r in actor.roles} & TENANT_WIDE_ROLES), correlation_id=correlation_id,
            has_provider=solver.has_provider,
        )  # fmt: skip
    except TeacherPaperError as exc:
        return _paper_error(exc, request, correlation_id)
    except (AssessmentNotFoundError, AssessmentConflictError, PublishGateBlockedError) as exc:
        return _service_error(exc, request, correlation_id)
    return JSONResponse(
        status_code=status.HTTP_201_CREATED,
        content=_paper_response(result).model_dump(mode="json"),
        headers={"X-Correlation-Id": correlation_id},
    )


# --- print a paper (Pha 1.1) ------------------------------------------------------------------------------------------


def get_pdf_renderer() -> Renderer:
    """Headless Chromium (Playwright); tests override this dependency."""
    return chromium_pdf


def _ascii_filename(title: str, suffix: str) -> str:
    base = unicodedata.normalize("NFKD", title).encode("ascii", "ignore").decode("ascii")
    base = re.sub(r"[^A-Za-z0-9]+", "-", base).strip("-").lower()[:80] or "de-thi"
    return f"{base}{suffix}.pdf"


@router.get(
    "/assessments/{assessment_id}/pdf",
    responses={200: {"content": {"application/pdf": {}}, "description": "the paper as an A4 PDF"}},
)
async def get_assessment_pdf(
    assessment_id: uuid.UUID,
    request: Request,
    include_solutions: Annotated[bool, Query()] = False,
    credentials: OptionalBearer = None,
    renderer: Renderer = Depends(get_pdf_renderer),  # noqa: B008
) -> Any:
    """The published paper as a clean A4 PDF to print for the class; `include_solutions=true` adds the key table and
    the worked solutions. A teacher prints the papers they published or assigned, an administrator any paper of the
    tenant; a learner never (403), and another paper answers 404."""
    actor, correlation_id, err = _authenticate(request, credentials, TEACHER_PAPER_ROLES)
    if err is not None:
        return err
    assert actor is not None
    tenant_wide = bool({r.upper() for r in actor.roles} & TENANT_WIDE_ROLES)
    try:
        async with tenant_transaction(
            actor.tenant_id, role=DbRole.APP_RW, membership_id=actor.membership_id
        ) as session:
            paper = await load_printable_paper(
                session,
                assessment_id=assessment_id,
                tenant_id=actor.tenant_id,
                user_id=actor.user_id,
                tenant_wide=tenant_wide,
                include_solutions=include_solutions,
            )
    except AssessmentNotFoundError as exc:
        return _service_error(exc, request, correlation_id)
    # figures are read from storage and the paper is printed with no transaction open
    paper = await attach_figures(paper)
    try:
        pdf = await render_exam_pdf(
            title=paper.title,
            subtitle=paper.school_name,
            minutes=paper.duration_minutes,
            parts=paper.parts,
            solutions=paper.include_solutions,
            footer=f"{paper.school_name} · {paper.title}",
            renderer=renderer,
        )
    except PdfTypesetError as exc:
        return _problem(
            PlatformErrorCode.INTERNAL_ERROR, str(exc), request, correlation_id, status_override=503,
            extensions={"reason": "PDF_RENDERER_UNAVAILABLE"},
        )  # fmt: skip
    filename = _ascii_filename(paper.title, "-dap-an" if include_solutions else "")
    return Response(
        content=pdf,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "no-store",
            "X-Correlation-Id": correlation_id,
        },
    )


# --- SIMILAR: a new paper with the structure of a teacher's paper (Pha 1.3) ---------------------------------------


class SimilarOption(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key: str = Field(min_length=1, max_length=10)
    text: str = Field(max_length=5000)


class SimilarQuestionResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    item_type: str
    stem_text: str
    options: list[SimilarOption]
    answer_schema: dict[str, Any] | None
    solution_steps: str | None
    difficulty_level: str
    taxonomy_node_id: uuid.UUID | None
    content_hash: str
    structural_hash: str


class SimilarCandidateResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    variant_no: int
    question: SimilarQuestionResponse
    verification_flag: Literal["VERIFIED", "DISPUTED", "UNVERIFIED", "INVALID"]
    dispute_reasons: list[str]
    checker_answer: dict[str, Any] | None
    numeric_check: str | None


class SimilarSlotResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    slot_no: int
    section_code: str
    item_type: str
    points: Decimal
    has_figure: bool
    figure_asset_ids: list[uuid.UUID]
    slot_flag: Literal["HAS_FIGURE"] | None
    original_label: str
    original: SimilarQuestionResponse
    candidates: list[SimilarCandidateResponse]


class SimilarSectionSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")

    section_code: str
    item_type: str
    question_count: int
    points: Decimal


class SimilarPaperDraftResponse(BaseModel):
    """The original's structure, slot by slot, with the proposed questions and their checks (nothing is stored)."""

    model_config = ConfigDict(extra="forbid")

    source_filename: str
    subject_code: str
    grade_band: str
    variation_count: int
    slot_count: int
    total_points: Decimal
    sections: list[SimilarSectionSummary]
    slots: list[SimilarSlotResponse]
    warnings: list[str]


class SimilarApprovedQuestion(BaseModel):
    """One slot as the teacher approved it: a candidate (possibly edited) or the original."""

    model_config = ConfigDict(extra="forbid")

    slot_no: int = Field(ge=1, le=200)
    item_type: Literal["SINGLE_CHOICE", "CLUSTER_TRUE_FALSE", "SHORT_NUMERIC", "ESSAY"]
    stem_text: str = Field(min_length=1, max_length=20_000)
    options: list[SimilarOption] = Field(default_factory=list, max_length=6)
    answer_schema: dict[str, Any]
    points: Decimal = Field(gt=0, le=10)
    difficulty_level: Literal["NB", "TH", "VD", "VDC"] = "TH"
    taxonomy_node_id: uuid.UUID | None = None
    solution_steps: str | None = Field(default=None, max_length=20_000)
    figure_asset_ids: list[uuid.UUID] = Field(default_factory=list, max_length=4)


class SimilarCommitRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=1, max_length=500)
    subject_code: str = Field(min_length=1, max_length=50)
    grade_band: str = Field(default="GRADE_12", min_length=1, max_length=30)
    duration_minutes: int = 45
    class_id: uuid.UUID | None = None
    starts_at: datetime | None = None
    due_at: datetime | None = None
    questions: list[SimilarApprovedQuestion] = Field(min_length=1, max_length=200)


def _similar_question(q: SimilarQuestion) -> SimilarQuestionResponse:
    return SimilarQuestionResponse(
        item_type=q.item_type,
        stem_text=q.stem_text,
        options=[SimilarOption(key=k, text=t) for k, t in q.options],
        answer_schema=q.answer_schema,
        solution_steps=q.solution_steps,
        difficulty_level=q.difficulty_level,
        taxonomy_node_id=q.taxonomy_node_id,
        content_hash=q.content_hash,
        structural_hash=q.structural_hash,
    )


def _similar_draft_response(draft: SimilarDraft) -> SimilarPaperDraftResponse:
    sections: dict[tuple[str, str], SimilarSectionSummary] = {}
    for s in draft.slots:
        cell = sections.setdefault(
            (s.section_code, s.item_type),
            SimilarSectionSummary(section_code=s.section_code, item_type=s.item_type, question_count=0, points=0),
        )
        cell.question_count += 1
        cell.points += s.points
    return SimilarPaperDraftResponse(
        source_filename=draft.source_filename,
        subject_code=draft.subject_code,
        grade_band=draft.grade_band,
        variation_count=draft.variation_count,
        slot_count=len(draft.slots),
        total_points=sum((s.points for s in draft.slots), Decimal("0")),
        sections=list(sections.values()),
        slots=[
            SimilarSlotResponse(
                slot_no=s.slot_no,
                section_code=s.section_code,
                item_type=s.item_type,
                points=s.points,
                has_figure=s.has_figure,
                figure_asset_ids=list(s.figure_asset_ids),
                slot_flag=s.slot_flag,  # type: ignore[arg-type]
                original_label=s.original_label,
                original=_similar_question(s.original),
                candidates=[
                    SimilarCandidateResponse(
                        variant_no=c.variant_no,
                        question=_similar_question(c.question),
                        verification_flag=c.verification_flag,  # type: ignore[arg-type]
                        dispute_reasons=list(c.dispute_reasons),
                        checker_answer=c.checker_answer,
                        numeric_check=c.numeric_check,
                    )
                    for c in s.candidates
                ],
            )
            for s in draft.slots
        ],
        warnings=list(draft.warnings),
    )


@router.post("/teacher/assessments/similar/draft", response_model=SimilarPaperDraftResponse)
async def post_similar_draft(
    request: Request,
    file: Annotated[UploadFile, File(description="the original paper, .pdf or .docx")],
    subject_code: Annotated[str, Form(min_length=1, max_length=50)],
    grade_band: Annotated[str, Form(min_length=1, max_length=30)] = "GRADE_12",
    variation_count: Annotated[int, Form(ge=1, le=3)] = 1,
    credentials: OptionalBearer = None,
    solver: AiSolver = Depends(get_paper_solver),  # noqa: B008
) -> Any:
    """Read the original paper slot by slot and propose a similar question for each one, checked independently
    (SymPy for SHORT_NUMERIC, a second solve that never sees the key, A08 hashes against the original). Nothing is
    stored except the figures of the slots kept as they are. 422 `reason`: INVALID_FILE, NO_QUESTIONS_FOUND."""
    actor, correlation_id, err = _authenticate(request, credentials, TEACHER_PAPER_ROLES)
    if err is not None:
        return err
    assert actor is not None
    raw = await file.read(MAX_PDF_BYTES + 1)
    if len(raw) > MAX_PDF_BYTES:
        return _problem(
            PlatformErrorCode.VALIDATION_ERROR, f"the file is larger than {MAX_PDF_BYTES} bytes", request,
            correlation_id, extensions={"reason": "FILE_TOO_LARGE"},
        )  # fmt: skip
    try:
        # no transaction here: the function opens short ones for the reads, never around the AI
        draft = await build_similar_draft(
            tenant_id=actor.tenant_id,
            raw_file=raw,
            filename=file.filename or "de-goc.pdf",
            subject_code=subject_code,
            grade_band=grade_band,
            variation_count=variation_count,
            solver=solver,
            numeric_checker=default_numeric_checker(),
        )
    except TeacherPaperError as exc:
        return _problem(
            PlatformErrorCode.VALIDATION_ERROR, str(exc), request, correlation_id, status_override=422,
            extensions={"reason": exc.code},
        )  # fmt: skip
    return _similar_draft_response(draft)


@router.post(
    "/teacher/assessments/similar/commit", response_model=TeacherPaperResponse, status_code=status.HTTP_201_CREATED
)
async def post_similar_commit(body: SimilarCommitRequest, request: Request, credentials: OptionalBearer = None) -> Any:
    """Store the approved questions (the teacher's review decision), publish a paper with the original's order and
    points, and assign it to `class_id` when given. 422 `reason`: INVALID_QUESTION, INVALID_DURATION, ..."""
    actor, correlation_id, err = _authenticate(request, credentials, TEACHER_PAPER_ROLES)
    if err is not None:
        return err
    assert actor is not None
    tenant_wide = bool({r.upper() for r in actor.roles} & TENANT_WIDE_ROLES)
    approved = [
        ApprovedQuestion(
            slot_no=q.slot_no,
            item_type=q.item_type,
            stem_text=q.stem_text,
            options=tuple((o.key, o.text) for o in q.options),
            answer_schema=q.answer_schema,
            points=q.points,
            difficulty_level=q.difficulty_level,
            taxonomy_node_id=q.taxonomy_node_id,
            solution_steps=q.solution_steps,
            figure_asset_ids=tuple(q.figure_asset_ids),
        )
        for q in body.questions
    ]
    try:
        result = await commit_similar_paper(
            tenant_id=actor.tenant_id,
            teacher_id=actor.user_id,
            teacher_membership_id=actor.membership_id,
            tenant_wide=tenant_wide,
            title=body.title,
            subject_code=body.subject_code,
            grade_band=body.grade_band,
            duration_minutes=body.duration_minutes,
            questions=approved,
            class_id=body.class_id,
            starts_at=body.starts_at,
            due_at=body.due_at,
            correlation_id=correlation_id,
        )
    except TeacherPaperError as exc:
        return _problem(
            PlatformErrorCode.VALIDATION_ERROR, str(exc), request, correlation_id, status_override=422,
            extensions={"reason": exc.code},
        )  # fmt: skip
    except (AssessmentNotFoundError, AssessmentConflictError, PublishGateBlockedError) as exc:
        return _service_error(exc, request, correlation_id)
    class_url = None if result.class_id is None else f"/teacher/classes/{result.class_id}"
    return JSONResponse(
        status_code=status.HTTP_201_CREATED,
        content=TeacherPaperResponse(
            assessment_id=result.assessment_id,
            assessment_version_id=result.assessment_version_id,
            assignment_id=result.assignment_id,
            title=result.title,
            question_count=result.question_count,
            skipped_question_count=result.skipped_question_count,
            duration_minutes=result.duration_minutes,
            exam_room_url=class_url,
            assignment_url=None if class_url is None else f"{class_url}?assignment_id={result.assignment_id}",
            share_code=result.share_code,
            share_url=None if not result.share_code else f"/de-thi/{result.share_code}",
        ).model_dump(mode="json"),
        headers={"X-Correlation-Id": correlation_id},
    )
