"""FastAPI /api/v1 routes for A04 complete exam import, structure review, and approval."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Query, Request, status
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse, Response
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import BaseModel, ConfigDict, Field

from app.config import get_settings
from app.modules.exam_import.internal.service import (
    BrandedPdfRightsDeniedError,
    ExamImportInvalidStateError,
    ExamImportListItem,
    ExamImportNotFoundError,
    ExamImportStructureView,
    ExamImportValidationError,
    ProvenanceRecordView,
    QuestionDraftInput,
    SectionDraftInput,
    StimulusInput,
    approve_exam_import,
    auto_extract_exam_import_structure,
    create_exam_import_session,
    get_exam_import_structure,
    list_exam_imports,
    open_review_for_job,
    render_exam_import_page_png,
    update_exam_import_structure,
)
from app.platform.auth_context import (
    ActorContext,
    AuthTokenError,
    TenantSpoofingError,
)
from app.platform.errors import PlatformErrorCode
from app.platform.http_auth import OptionalBearer, problem_json, verify_actor
from app.platform.pagination import CursorError, resolve_correlation_id
from app.platform.tenancy import DbRole, tenant_transaction

router = APIRouter(prefix="/api/v1/exam-imports", tags=["exam_import"])

# A teacher uploads a PDF, checks the cut questions and their boxes, and approves the paper of their own class: every
# row stays in the teacher's tenant (RLS). Adding the questions to the bank (`promote_to_question_bank`) is refused
# to a teacher (403): the bank is read-only for them.
_IMPORT_ROLES = frozenset(
    {"ADMIN", "PLATFORM_ADMIN", "SUPER_ADMIN", "TENANT_ADMIN", "REVIEWER", "CONTENT_AUTHOR", "TEACHER"}
)
_BANK_ROLES = _IMPORT_ROLES - {"TEACHER"}  # who may `promote_to_question_bank` on approval


class QuestionDraftPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question_no: int = Field(ge=1)
    points: float
    page_number: int = Field(default=1, ge=1)
    candidate_id: uuid.UUID | None = None
    stimulus_id: str | None = Field(default=None, max_length=120)
    paired_answer: str | None = None
    item_type: str = Field(default="SINGLE_CHOICE", max_length=40)
    stem_md: str | None = None
    options_md: list[str] = Field(default_factory=list)
    bbox_json: dict[str, Any] | None = None
    original_question_label: str | None = Field(default=None, max_length=60)


class SectionDraftPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    section_code: str = Field(min_length=1, max_length=60)
    title: str = Field(min_length=1, max_length=255)
    questions: list[QuestionDraftPayload] = Field(default_factory=list)


class StimulusPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    stimulus_id: str = Field(min_length=1, max_length=120)
    title: str = Field(min_length=1, max_length=255)
    page_number: int = Field(default=1, ge=1)


class CreateExamImportRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    extraction_run_id: uuid.UUID
    sections: list[SectionDraftPayload]
    stimuli: list[StimulusPayload] = Field(default_factory=list)
    expected_total_points: float | None = 10.0
    rights_status_override: str | None = None
    first_item_y0_pt: float | None = Field(default=None, ge=0.0)
    create_question_candidates: bool = True


class UpdateExamImportRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sections: list[SectionDraftPayload] | None = None
    stimuli: list[StimulusPayload] | None = None
    expected_total_points: float | None = None


class ApproveExamImportRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    require_answer_keys: bool = True
    generate_branded_pdf: bool = False
    banner_text: str = Field(default="H2Edu - Hoc thong minh - Thi but pha", max_length=200)
    promote_to_question_bank: bool = False


class BannerPlanResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    original_page_height_pt: float
    expanded_page_height_pt: float
    top_expansion_pt: float
    shifted_first_item_y0_pt: float
    header_expanded: bool


class ValidationReportResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    valid: bool
    question_count: int
    total_points: float
    branded_pdf_allowed: bool
    errors: list[str]


class ProvenanceRecordResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    tenant_id: uuid.UUID
    document_version_id: uuid.UUID
    extraction_run_id: uuid.UUID
    page_no: int
    bbox_json: dict[str, Any] | list[Any] | None
    section_label: str | None
    original_question_label: str | None
    raw_snippet_text: str | None
    created_at: datetime


class ExamImportStructureResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    tenant_id: uuid.UUID
    extraction_run_id: uuid.UUID
    document_version_id: uuid.UUID
    source_document_id: uuid.UUID
    rights_status: str
    status: str
    proposed_structure_json: dict[str, Any]
    validation: ValidationReportResponse
    banner_plan: BannerPlanResponse
    branded_pdf_asset_id: uuid.UUID | None
    provenance_records: list[ProvenanceRecordResponse]
    created_at: datetime
    created_question_ids: list[uuid.UUID] = Field(default_factory=list)


class ExamImportListItemResponse(BaseModel):
    """What a review list needs: `id` is the `import_id` of `/studio/imports/{import_id}/review`."""

    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    extraction_run_id: uuid.UUID
    document_version_id: uuid.UUID | None
    title: str | None
    mime_type: str | None
    page_count: int | None
    status: str
    rights_status: str
    section_count: int
    question_count: int
    acquisition_job_id: uuid.UUID | None
    created_at: datetime


class ExamImportListResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[ExamImportListItemResponse]
    next_cursor: str | None
    has_more: bool
    limit: int


def _credentials_token(credentials: HTTPAuthorizationCredentials | None) -> str | None:
    return credentials.credentials if credentials else None


def _problem_response(
    *,
    code: PlatformErrorCode,
    detail: str,
    status_code: int,
    instance: str,
    correlation_id: str,
) -> JSONResponse:
    return problem_json(
        code=code,
        detail=detail,
        instance=instance,
        correlation_id=correlation_id,
        status_override=status_code,
    )


def _authenticate(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None,
    correlation_id: str,
) -> ActorContext | JSONResponse:
    get_settings()
    try:
        actor = verify_actor(request, credentials, allow_cookie=True)
        return actor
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


def _require_role(actor: ActorContext, request: Request, correlation_id: str) -> JSONResponse | None:
    if not ({r.upper() for r in actor.roles} & _IMPORT_ROLES):
        return _problem_response(
            code=PlatformErrorCode.FORBIDDEN,
            detail="Insufficient role permissions for exam import",
            status_code=403,
            instance=str(request.url.path),
            correlation_id=correlation_id,
        )
    return None


def _require_bank_role(actor: ActorContext, request: Request, correlation_id: str) -> JSONResponse | None:
    """Only an author, a reviewer or an administrator adds the approved questions to the question bank: a teacher
    approves the paper of their class but never writes the bank (`promote_to_question_bank`)."""
    if not ({r.upper() for r in actor.roles} & _BANK_ROLES):
        return _problem_response(
            code=PlatformErrorCode.FORBIDDEN,
            detail="only an author, reviewer or administrator may add questions to the question bank",
            status_code=403,
            instance=str(request.url.path),
            correlation_id=correlation_id,
        )
    return None


def _to_sections(payloads: list[SectionDraftPayload]) -> tuple[SectionDraftInput, ...]:
    return tuple(
        SectionDraftInput(
            section_code=sec.section_code,
            title=sec.title,
            questions=tuple(
                QuestionDraftInput(
                    question_no=q.question_no,
                    points=q.points,
                    page_number=q.page_number,
                    candidate_id=q.candidate_id,
                    stimulus_id=q.stimulus_id,
                    paired_answer=q.paired_answer,
                    item_type=q.item_type,
                    stem_md=q.stem_md,
                    options_md=tuple(q.options_md),
                    bbox_json=q.bbox_json,
                    original_question_label=q.original_question_label,
                )
                for q in sec.questions
            ),
        )
        for sec in payloads
    )


def _to_stimuli(payloads: list[StimulusPayload]) -> tuple[StimulusInput, ...]:
    return tuple(
        StimulusInput(stimulus_id=s.stimulus_id, title=s.title, page_number=s.page_number)
        for s in payloads
    )


def _prov_response(view: ProvenanceRecordView) -> ProvenanceRecordResponse:
    return ProvenanceRecordResponse(
        id=view.id,
        tenant_id=view.tenant_id,
        document_version_id=view.document_version_id,
        extraction_run_id=view.extraction_run_id,
        page_no=view.page_no,
        bbox_json=view.bbox_json,
        section_label=view.section_label,
        original_question_label=view.original_question_label,
        raw_snippet_text=view.raw_snippet_text,
        created_at=view.created_at,
    )


def _structure_to_response(view: ExamImportStructureView) -> ExamImportStructureResponse:
    return ExamImportStructureResponse(
        id=view.id,
        tenant_id=view.tenant_id,
        extraction_run_id=view.extraction_run_id,
        document_version_id=view.document_version_id,
        source_document_id=view.source_document_id,
        rights_status=view.rights_status,
        status=view.status,
        proposed_structure_json=view.proposed_structure_json,
        validation=ValidationReportResponse(
            valid=view.validation.valid,
            question_count=view.validation.question_count,
            total_points=view.validation.total_points,
            branded_pdf_allowed=view.validation.branded_pdf_allowed,
            errors=list(view.validation.errors),
        ),
        banner_plan=BannerPlanResponse(
            original_page_height_pt=view.banner_plan.original_page_height_pt,
            expanded_page_height_pt=view.banner_plan.expanded_page_height_pt,
            top_expansion_pt=view.banner_plan.top_expansion_pt,
            shifted_first_item_y0_pt=view.banner_plan.shifted_first_item_y0_pt,
            header_expanded=view.banner_plan.header_expanded,
        ),
        branded_pdf_asset_id=view.branded_pdf_asset_id,
        provenance_records=[_prov_response(p) for p in view.provenance_records],
        created_at=view.created_at,
        created_question_ids=list(view.created_question_ids),
    )


def _list_item_response(item: ExamImportListItem) -> ExamImportListItemResponse:
    return ExamImportListItemResponse(**{f: getattr(item, f) for f in ExamImportListItemResponse.model_fields})


@router.get("", status_code=status.HTTP_200_OK, response_model=ExamImportListResponse)
async def list_exam_imports_endpoint(
    request: Request,
    status_filter: Annotated[Literal["PENDING_REVIEW", "APPROVED", "REJECTED"] | None, Query(alias="status")] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    cursor: Annotated[str | None, Query(max_length=2048)] = None,
    credentials: OptionalBearer = None,
) -> ExamImportListResponse | JSONResponse:
    """The tenant's exam-import review sessions, newest first, to open `/studio/imports/{id}/review`."""
    correlation_id = resolve_correlation_id(request.headers.get("X-Correlation-ID"))
    auth = _authenticate(request, credentials, correlation_id)
    if isinstance(auth, JSONResponse):
        return auth
    if role_err := _require_role(auth, request, correlation_id):
        return role_err
    try:
        async with tenant_transaction(auth.tenant_id, role=DbRole.APP_RW) as session:
            page = await list_exam_imports(
                session,
                tenant_id=auth.tenant_id,
                cursor_secret=get_settings().secret_key,
                status=status_filter,
                limit=limit,
                cursor=cursor,
            )
    except (CursorError, ExamImportValidationError, ValueError) as exc:
        return _problem_response(
            code=PlatformErrorCode.VALIDATION_ERROR,
            detail=str(exc),
            status_code=422,
            instance=str(request.url.path),
            correlation_id=correlation_id,
        )
    return ExamImportListResponse(
        items=[_list_item_response(i) for i in page.items],
        next_cursor=page.next_cursor,
        has_more=page.has_more,
        limit=page.limit,
    )


@router.post("", status_code=status.HTTP_201_CREATED, response_model=ExamImportStructureResponse)
async def create_exam_import_endpoint(
    payload: CreateExamImportRequest,
    request: Request,
    credentials: OptionalBearer = None,
) -> ExamImportStructureResponse | JSONResponse:
    correlation_id = resolve_correlation_id(request.headers.get("X-Correlation-ID"))
    auth = _authenticate(request, credentials, correlation_id)
    if isinstance(auth, JSONResponse):
        return auth
    if role_err := _require_role(auth, request, correlation_id):
        return role_err

    try:
        async with tenant_transaction(auth.tenant_id, role=DbRole.APP_RW) as session:
            view = await create_exam_import_session(
                session,
                tenant_id=auth.tenant_id,
                extraction_run_id=payload.extraction_run_id,
                sections=_to_sections(payload.sections),
                stimuli=_to_stimuli(payload.stimuli),
                expected_total_points=payload.expected_total_points,
                rights_status_override=payload.rights_status_override,
                first_item_y0_pt=payload.first_item_y0_pt,
                create_question_candidates=payload.create_question_candidates,
                correlation_id=correlation_id,
            )
            return JSONResponse(
                status_code=status.HTTP_201_CREATED,
                content=jsonable_encoder(_structure_to_response(view)),
                headers={"X-Correlation-ID": correlation_id},
            )
    except ExamImportNotFoundError as exc:
        return _problem_response(
            code=PlatformErrorCode.NOT_FOUND,
            detail=str(exc),
            status_code=404,
            instance=str(request.url.path),
            correlation_id=correlation_id,
        )
    except ExamImportValidationError as exc:
        return _problem_response(
            code=PlatformErrorCode.VALIDATION_ERROR,
            detail=str(exc),
            status_code=422,
            instance=str(request.url.path),
            correlation_id=correlation_id,
        )


@router.post("/from-job/{job_id}", response_model=ExamImportStructureResponse)
async def open_review_for_job_endpoint(
    job_id: uuid.UUID,
    request: Request,
    credentials: OptionalBearer = None,
) -> ExamImportStructureResponse | JSONResponse:
    """Open (or find) the review session of an import job: 201 when created, 200 when it already existed.

    The `id` of the answer is the `import_id` of `/studio/imports/{import_id}/review`.
    """
    correlation_id = resolve_correlation_id(request.headers.get("X-Correlation-ID"))
    auth = _authenticate(request, credentials, correlation_id)
    if isinstance(auth, JSONResponse):
        return auth
    if role_err := _require_role(auth, request, correlation_id):
        return role_err

    try:
        async with tenant_transaction(auth.tenant_id, role=DbRole.APP_RW) as session:
            view, created = await open_review_for_job(
                session,
                tenant_id=auth.tenant_id,
                acquisition_job_id=job_id,
                correlation_id=correlation_id,
            )
            return JSONResponse(
                status_code=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
                content=jsonable_encoder(_structure_to_response(view)),
                headers={"X-Correlation-ID": correlation_id},
            )
    except ExamImportNotFoundError as exc:
        return _problem_response(
            code=PlatformErrorCode.NOT_FOUND,
            detail=str(exc),
            status_code=404,
            instance=str(request.url.path),
            correlation_id=correlation_id,
        )
    except ExamImportInvalidStateError as exc:
        return _problem_response(
            code=PlatformErrorCode.VALIDATION_ERROR,
            detail=str(exc),
            status_code=409,
            instance=str(request.url.path),
            correlation_id=correlation_id,
        )
    except ExamImportValidationError as exc:
        return _problem_response(
            code=PlatformErrorCode.VALIDATION_ERROR,
            detail=str(exc),
            status_code=422,
            instance=str(request.url.path),
            correlation_id=correlation_id,
        )


@router.get("/{import_id}/structure", status_code=status.HTTP_200_OK, response_model=ExamImportStructureResponse)
async def get_exam_import_structure_endpoint(
    import_id: uuid.UUID,
    request: Request,
    credentials: OptionalBearer = None,
) -> ExamImportStructureResponse | JSONResponse:
    correlation_id = resolve_correlation_id(request.headers.get("X-Correlation-ID"))
    auth = _authenticate(request, credentials, correlation_id)
    if isinstance(auth, JSONResponse):
        return auth
    if role_err := _require_role(auth, request, correlation_id):
        return role_err

    try:
        async with tenant_transaction(auth.tenant_id, role=DbRole.APP_RW) as session:
            view = await get_exam_import_structure(session, import_id=import_id)
            return JSONResponse(
                status_code=status.HTTP_200_OK,
                content=jsonable_encoder(_structure_to_response(view)),
                headers={"X-Correlation-ID": correlation_id},
            )
    except ExamImportNotFoundError as exc:
        return _problem_response(
            code=PlatformErrorCode.NOT_FOUND,
            detail=str(exc),
            status_code=404,
            instance=str(request.url.path),
            correlation_id=correlation_id,
        )


@router.patch("/{import_id}/structure", status_code=status.HTTP_200_OK, response_model=ExamImportStructureResponse)
async def update_exam_import_structure_endpoint(
    import_id: uuid.UUID,
    payload: UpdateExamImportRequest,
    request: Request,
    credentials: OptionalBearer = None,
) -> ExamImportStructureResponse | JSONResponse:
    correlation_id = resolve_correlation_id(request.headers.get("X-Correlation-ID"))
    auth = _authenticate(request, credentials, correlation_id)
    if isinstance(auth, JSONResponse):
        return auth
    if role_err := _require_role(auth, request, correlation_id):
        return role_err

    try:
        async with tenant_transaction(auth.tenant_id, role=DbRole.APP_RW) as session:
            view = await update_exam_import_structure(
                session,
                import_id=import_id,
                sections=_to_sections(payload.sections) if payload.sections is not None else None,
                stimuli=_to_stimuli(payload.stimuli) if payload.stimuli is not None else None,
                expected_total_points=payload.expected_total_points,
            )
            return JSONResponse(
                status_code=status.HTTP_200_OK,
                content=jsonable_encoder(_structure_to_response(view)),
                headers={"X-Correlation-ID": correlation_id},
            )
    except ExamImportNotFoundError as exc:
        return _problem_response(
            code=PlatformErrorCode.NOT_FOUND,
            detail=str(exc),
            status_code=404,
            instance=str(request.url.path),
            correlation_id=correlation_id,
        )
    except ExamImportInvalidStateError as exc:
        return _problem_response(
            code=PlatformErrorCode.VALIDATION_ERROR,
            detail=str(exc),
            status_code=409,
            instance=str(request.url.path),
            correlation_id=correlation_id,
        )


@router.get("/{import_id}/pages/{page_no}.png", status_code=status.HTTP_200_OK)
async def render_exam_import_page_endpoint(
    import_id: uuid.UUID,
    page_no: int,
    request: Request,
    dpi: Annotated[int, Query(ge=72, le=300)] = 150,
    credentials: OptionalBearer = None,
) -> Response:
    correlation_id = resolve_correlation_id(request.headers.get("X-Correlation-ID"))
    auth = _authenticate(request, credentials, correlation_id)
    if isinstance(auth, JSONResponse):
        return auth
    if role_err := _require_role(auth, request, correlation_id):
        return role_err

    try:
        async with tenant_transaction(auth.tenant_id, role=DbRole.APP_RW) as session:
            png_bytes = await render_exam_import_page_png(
                session,
                import_id=import_id,
                page_no=page_no,
                dpi=dpi,
            )
            return Response(
                content=png_bytes,
                media_type="image/png",
                headers={
                    "Cache-Control": "private, max-age=300",
                    "X-Correlation-ID": correlation_id,
                },
            )
    except ExamImportNotFoundError as exc:
        return _problem_response(
            code=PlatformErrorCode.NOT_FOUND,
            detail=str(exc),
            status_code=404,
            instance=str(request.url.path),
            correlation_id=correlation_id,
        )
    except ExamImportValidationError as exc:
        return _problem_response(
            code=PlatformErrorCode.VALIDATION_ERROR,
            detail=str(exc),
            status_code=422,
            instance=str(request.url.path),
            correlation_id=correlation_id,
        )


@router.post("/{import_id}/auto-extract", status_code=status.HTTP_200_OK, response_model=ExamImportStructureResponse)
async def auto_extract_exam_import_endpoint(
    import_id: uuid.UUID,
    request: Request,
    credentials: OptionalBearer = None,
) -> ExamImportStructureResponse | JSONResponse:
    correlation_id = resolve_correlation_id(request.headers.get("X-Correlation-ID"))
    auth = _authenticate(request, credentials, correlation_id)
    if isinstance(auth, JSONResponse):
        return auth
    if role_err := _require_role(auth, request, correlation_id):
        return role_err

    try:
        async with tenant_transaction(auth.tenant_id, role=DbRole.APP_RW) as session:
            view = await auto_extract_exam_import_structure(session, import_id=import_id)
            return JSONResponse(
                status_code=status.HTTP_200_OK,
                content=jsonable_encoder(_structure_to_response(view)),
                headers={"X-Correlation-ID": correlation_id},
            )
    except ExamImportNotFoundError as exc:
        return _problem_response(
            code=PlatformErrorCode.NOT_FOUND,
            detail=str(exc),
            status_code=404,
            instance=str(request.url.path),
            correlation_id=correlation_id,
        )
    except ExamImportInvalidStateError as exc:
        return _problem_response(
            code=PlatformErrorCode.VALIDATION_ERROR,
            detail=str(exc),
            status_code=409,
            instance=str(request.url.path),
            correlation_id=correlation_id,
        )
    except ExamImportValidationError as exc:
        return _problem_response(
            code=PlatformErrorCode.VALIDATION_ERROR,
            detail=str(exc),
            status_code=422,
            instance=str(request.url.path),
            correlation_id=correlation_id,
        )


@router.post("/{import_id}/approve", status_code=status.HTTP_200_OK, response_model=ExamImportStructureResponse)
async def approve_exam_import_endpoint(
    import_id: uuid.UUID,
    payload: ApproveExamImportRequest,
    request: Request,
    credentials: OptionalBearer = None,
) -> ExamImportStructureResponse | JSONResponse:
    correlation_id = resolve_correlation_id(request.headers.get("X-Correlation-ID"))
    auth = _authenticate(request, credentials, correlation_id)
    if isinstance(auth, JSONResponse):
        return auth
    if role_err := _require_role(auth, request, correlation_id):
        return role_err
    if payload.promote_to_question_bank and (bank_err := _require_bank_role(auth, request, correlation_id)):
        return bank_err

    try:
        async with tenant_transaction(auth.tenant_id, role=DbRole.APP_RW) as session:
            view = await approve_exam_import(
                session,
                tenant_id=auth.tenant_id,
                import_id=import_id,
                actor_id=auth.user_id,
                require_answer_keys=payload.require_answer_keys,
                generate_branded_pdf=payload.generate_branded_pdf,
                banner_text=payload.banner_text,
                promote_to_question_bank=payload.promote_to_question_bank,
                correlation_id=correlation_id,
            )
            return JSONResponse(
                status_code=status.HTTP_200_OK,
                content=jsonable_encoder(_structure_to_response(view)),
                headers={"X-Correlation-ID": correlation_id},
            )
    except ExamImportNotFoundError as exc:
        return _problem_response(
            code=PlatformErrorCode.NOT_FOUND,
            detail=str(exc),
            status_code=404,
            instance=str(request.url.path),
            correlation_id=correlation_id,
        )
    except BrandedPdfRightsDeniedError as exc:
        return _problem_response(
            code=PlatformErrorCode.RIGHTS_RESTRICTED,
            detail=str(exc),
            status_code=403,
            instance=str(request.url.path),
            correlation_id=correlation_id,
        )
    except ExamImportInvalidStateError as exc:
        return _problem_response(
            code=PlatformErrorCode.VALIDATION_ERROR,
            detail=str(exc),
            status_code=409,
            instance=str(request.url.path),
            correlation_id=correlation_id,
        )
    except ExamImportValidationError as exc:
        return _problem_response(
            code=PlatformErrorCode.VALIDATION_ERROR,
            detail=str(exc),
            status_code=422,
            instance=str(request.url.path),
            correlation_id=correlation_id,
        )
