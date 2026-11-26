"""FastAPI /api/v1 routes for C01 questions: list and read the bank, create a question, fork a version, validate one.

The tenant comes only from the signed JWT. Every version is checked by the typed authoring core (6 item types)
before it is stored; answers are written to `question_version_answers` and never returned (nor read) by these routes.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, File, Form, Query, Request, Response, UploadFile, status
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import BaseModel, ConfigDict, Field

from app.config import get_settings
from app.modules.assembly.public import assessment_versions_using
from app.modules.assets.public import AssetNotFoundError, fetch_asset_bytes, locate_asset
from app.modules.assignments.public import any_open_assignment
from app.modules.parsers.public import (
    BULK_IMPORT_MAX_QUESTIONS,
    BULK_IMPORT_TEMPLATE_MEDIA_TYPES,
    BulkImportFileError,
    bulk_import_template,
    parse_bulk_import_file,
)
from app.modules.questions.internal.bulk_import import (
    BulkImportItem,
    BulkImportPreviewItem,
    confirm_bulk_import,
    preview_bulk_import,
)
from app.modules.questions.internal.promotion import (
    get_public_answer,
    get_public_answers,
    guard_question_version_ids,
)
from app.modules.questions.internal.service import (
    MAX_PUBLIC_PRACTICE,
    OptionInput,
    PublishGateBlockedError,
    QuestionConflictError,
    QuestionDetail,
    QuestionListItem,
    QuestionNotFoundError,
    QuestionRecord,
    QuestionValidationFailedError,
    QuestionVersionRecord,
    StimulusInput,
    VersionSummary,
    create_next_version,
    create_question,
    get_public_question,
    get_question,
    get_question_detail,
    list_public_questions,
    list_question_versions,
    list_questions,
    public_practice_versions,
    publish_question_version,
    update_question_rights,
    validate_question_version,
)
from app.modules.review.public import ReviewConflictError, ReviewNotFoundError, approve_question_version
from app.platform.auth_context import (
    ActorContext,
    AuthTokenError,
    TenantSpoofingError,
)
from app.platform.errors import PlatformErrorCode
from app.platform.http_auth import OptionalBearer, problem_json, verify_actor
from app.platform.models import SYSTEM_PUBLIC_TENANT_ID
from app.platform.pagination import CursorError, decode_cursor, encode_cursor, resolve_correlation_id
from app.platform.tenancy import DbRole, SystemJob, system_job_transaction, tenant_transaction

log = logging.getLogger("app.modules.questions.router")
router = APIRouter(prefix="/api/v1", tags=["questions"])

# The question bank is strictly restricted to administrators and internal bank editors/reviewers;
# teachers (TEACHER) and learners (LEARNER) must never read or mutate the question bank directly.
EDITOR_ROLES = frozenset({"ADMIN", "PLATFORM_ADMIN", "SUPER_ADMIN", "TENANT_ADMIN", "CONTENT_AUTHOR", "REVIEWER"})
REVIEWER_ROLES = frozenset({"ADMIN", "PLATFORM_ADMIN", "SUPER_ADMIN", "TENANT_ADMIN", "REVIEWER"})
RIGHTS_ROLES = frozenset({"ADMIN", "PLATFORM_ADMIN", "SUPER_ADMIN", "TENANT_ADMIN"})
READER_ROLES = EDITOR_ROLES
STABLE_CODE_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9._:-]*$"


class OptionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key: str = Field(min_length=1, max_length=10)
    text: str = Field(min_length=1, max_length=20_000)


class StimulusIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    stimulus_type: Literal["READING_PASSAGE", "EXPERIMENT_CONTEXT", "DATA_TABLE", "SHARED_FIGURE", "AUDIO_CLIP"]
    body: dict[str, Any]
    # AUDIO_CLIP only: {"segments": [{"start": 0.0, "end": 3.2, "speaker": "A", "text": "..."}]} and 1..10 plays
    transcript: dict[str, Any] | None = None
    max_plays: int | None = Field(default=None, ge=1, le=10)


class CreateQuestionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    stable_code: str = Field(min_length=1, max_length=100, pattern=STABLE_CODE_PATTERN)
    item_type: Literal[
        "SINGLE_CHOICE", "MULTIPLE_SELECT", "CLUSTER_TRUE_FALSE", "SHORT_NUMERIC", "ESSAY", "GROUP_STEM",
        "FILL_IN_BLANK", "MATCHING", "SENTENCE_ORDERING",
    ]  # fmt: skip
    difficulty_level: Literal["NB", "TH", "VD", "VDC"] = "TH"
    stem_text: str = Field(min_length=1, max_length=50_000)
    options: list[OptionIn] = Field(default_factory=list, max_length=10)
    answer_schema: dict[str, Any]
    rationale: dict[str, Any] | None = None
    stimulus_id: uuid.UUID | None = None
    stimulus: StimulusIn | None = None
    primary_taxonomy_node_id: uuid.UUID | None = None
    curriculum_node_id: uuid.UUID | None = None
    exam_framework_tags: list[Annotated[str, Field(min_length=1, max_length=50)]] = Field(
        default_factory=lambda: ["SGK_KNTT"], min_length=1, max_length=20
    )
    visibility_scope: Literal["SYSTEM_PUBLIC", "TENANT_PRIVATE", "SHARED_PARTNER"] = "TENANT_PRIVATE"
    access_tier: Literal["FREE", "STUDENT_PRO", "TEACHER_PRO"] = "FREE"
    # What the author may claim; LICENSED and the rest come from a rights review (A09).
    rights_status: Literal["PENDING_REVIEW", "OWNED"] = "PENDING_REVIEW"
    asset_ids: list[uuid.UUID] = Field(default_factory=list, max_length=50)


class PublishQuestionRequest(BaseModel):
    """`version_id` left out publishes the newest version; it must be the newest (older drafts are superseded)."""

    model_config = ConfigDict(extra="forbid")

    version_id: uuid.UUID | None = None


class UpdateRightsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    rights_status: Literal["OWNED", "LICENSED", "ALLOWED_DERIVATIVE", "PENDING_REVIEW", "RESTRICTED"]
    reason: str = Field(min_length=5, max_length=1000)


class VerifyQuestionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str = Field(min_length=5, max_length=1000)
    version_id: uuid.UUID | None = None


class CreateVersionRequest(BaseModel):
    """Fields left out keep the value of the version being forked; the item type never changes."""

    model_config = ConfigDict(extra="forbid")

    change_reason: str = Field(min_length=1, max_length=500)
    stem_text: str | None = Field(default=None, min_length=1, max_length=50_000)
    options: list[OptionIn] | None = Field(default=None, max_length=10)
    answer_schema: dict[str, Any] | None = None
    rationale: dict[str, Any] | None = None
    asset_ids: list[uuid.UUID] = Field(default_factory=list, max_length=50)


class QuestionResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    tenant_id: uuid.UUID
    visibility_scope: str
    stable_code: str
    item_type: str
    primary_taxonomy_node_id: uuid.UUID | None
    curriculum_node_id: uuid.UUID | None
    exam_framework_tags: list[str]
    difficulty_level: str
    current_version_id: uuid.UUID | None
    acquisition_status: str
    verification_status: str
    rights_status: str
    publication_status: str
    access_tier: str
    created_at: datetime


class QuestionVersionResponse(BaseModel):
    """A version without its answer."""

    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    tenant_id: uuid.UUID
    question_id: uuid.UUID
    version_no: int
    visibility_scope: str
    stimulus_id: uuid.UUID | None
    stem: dict[str, Any]
    options: list[dict[str, Any]]
    numeric_parse_policy: dict[str, Any]
    content_hash: str
    structural_hash: str
    is_immutable: bool
    change_reason: str | None
    created_by: uuid.UUID | None
    approved_by: uuid.UUID | None
    created_at: datetime


class QuestionListItemResponse(QuestionResponse):
    """A question of the bank list with the version it shows (the published one, else the newest draft)."""

    version_id: uuid.UUID
    version_no: int
    is_immutable: bool
    stimulus_id: uuid.UUID | None
    stem_text: str
    options: list[dict[str, Any]]


class QuestionListResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[QuestionListItemResponse]
    next_cursor: str | None
    has_more: bool
    limit: int


class VersionSummaryResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    version_no: int
    is_immutable: bool
    is_current: bool
    change_reason: str | None
    created_by: uuid.UUID | None
    created_at: datetime


class QuestionDetailResponse(BaseModel):
    """One question: its row, the version the bank shows (no answer) and the list of its versions."""

    model_config = ConfigDict(extra="forbid")

    question: QuestionResponse
    shown_version: QuestionVersionResponse | None
    versions: list[VersionSummaryResponse]


class PublishQuestionResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: QuestionResponse
    version: QuestionVersionResponse
    publication_id: uuid.UUID
    event_id: uuid.UUID


class CreateQuestionResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: QuestionResponse
    version: QuestionVersionResponse


class ValidationResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version_id: uuid.UUID
    valid: bool
    code: str | None
    message: str | None


def _question_response(question: QuestionRecord) -> QuestionResponse:
    values = {f: getattr(question, f) for f in QuestionResponse.model_fields if f != "exam_framework_tags"}
    return QuestionResponse(exam_framework_tags=list(question.exam_framework_tags), **values)


def _version_response(version: QuestionVersionRecord) -> QuestionVersionResponse:
    values = {f: getattr(version, f) for f in QuestionVersionResponse.model_fields if f != "options"}
    return QuestionVersionResponse(options=list(version.options), **values)


def _list_item_response(item: QuestionListItem) -> QuestionListItemResponse:
    base = _question_response(item.question).model_dump()
    return QuestionListItemResponse(
        **base,
        version_id=item.version_id,
        version_no=item.version_no,
        is_immutable=item.is_immutable,
        stimulus_id=item.stimulus_id,
        stem_text=item.stem_text,
        options=list(item.options),
    )


def _detail_response(detail: QuestionDetail) -> QuestionDetailResponse:
    def summary(v: VersionSummary) -> VersionSummaryResponse:
        return VersionSummaryResponse(**{f: getattr(v, f) for f in VersionSummaryResponse.model_fields})

    return QuestionDetailResponse(
        question=_question_response(detail.question),
        shown_version=None if detail.shown_version is None else _version_response(detail.shown_version),
        versions=[summary(v) for v in detail.versions],
    )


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
    request: Request,
    credentials: HTTPAuthorizationCredentials | None,
    roles: frozenset[str] = EDITOR_ROLES,
) -> tuple[ActorContext | None, str, JSONResponse | None]:
    """The actor, when one of `roles` is theirs: `EDITOR_ROLES` (the default) for every write, `READER_ROLES` for
    the read-only listing and detail."""
    correlation_id = resolve_correlation_id(request.headers.get("x-correlation-id"))
    try:
        actor = verify_actor(request, credentials)
    except AuthTokenError as exc:
        return None, correlation_id, _problem(PlatformErrorCode.UNAUTHORIZED, str(exc), request, correlation_id)
    except TenantSpoofingError as exc:
        return None, correlation_id, _problem(PlatformErrorCode.FORBIDDEN, str(exc), request, correlation_id)
    if not ({r.upper() for r in actor.roles} & roles):
        message = "an author or administrator role is required"
        return None, correlation_id, _problem(PlatformErrorCode.FORBIDDEN, message, request, correlation_id)
    return actor, correlation_id, None


def _service_error(exc: Exception, request: Request, correlation_id: str) -> JSONResponse:
    if isinstance(exc, QuestionNotFoundError):
        return _problem(PlatformErrorCode.NOT_FOUND, str(exc), request, correlation_id)
    if isinstance(exc, QuestionConflictError):
        return _problem(
            PlatformErrorCode.VALIDATION_ERROR,
            str(exc),
            request,
            correlation_id,
            status_override=status.HTTP_409_CONFLICT,
            extensions={"reason": exc.code},
        )
    if isinstance(exc, PublishGateBlockedError):
        return _problem(
            PlatformErrorCode.PUBLISH_GATE_BLOCKED,
            str(exc),
            request,
            correlation_id,
            extensions={"blocking_codes": list(exc.codes)},
        )
    if isinstance(exc, QuestionValidationFailedError):
        return _problem(
            PlatformErrorCode.VALIDATION_ERROR,
            str(exc),
            request,
            correlation_id,
            status_override=422,
            extensions={"reason": exc.code},
        )
    return _problem(PlatformErrorCode.VALIDATION_ERROR, str(exc), request, correlation_id)


def _options(options: list[OptionIn] | None) -> tuple[OptionInput, ...] | None:
    return None if options is None else tuple(OptionInput(key=o.key, text=o.text) for o in options)


QuestionItemTypeName = Literal[
    "SINGLE_CHOICE", "MULTIPLE_SELECT", "CLUSTER_TRUE_FALSE", "SHORT_NUMERIC", "ESSAY", "GROUP_STEM"
]
DifficultyName = Literal["NB", "TH", "VD", "VDC"]
PublicationStatusName = Literal["DRAFT", "READY", "PUBLISHED", "ARCHIVED", "TAKEN_DOWN"]


@router.get("/questions", response_model=QuestionListResponse)
async def get_questions(
    request: Request,
    q: Annotated[str | None, Query(max_length=200, description="text in the stem or in the stable_code")] = None,
    item_type: Annotated[QuestionItemTypeName | None, Query()] = None,
    difficulty_level: Annotated[DifficultyName | None, Query()] = None,
    curriculum_node_id: Annotated[uuid.UUID | None, Query(description="this node and all under it")] = None,
    taxonomy_node_id: Annotated[uuid.UUID | None, Query(description="this node and all under it")] = None,
    publication_status: Annotated[PublicationStatusName | None, Query()] = None,
    tag: Annotated[
        str | None,
        Query(max_length=50, description="framework/modality tag e.g. DRAG_DROP or ALSO_ESSAY"),
    ] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    cursor: Annotated[str | None, Query(max_length=2048)] = None,
    credentials: OptionalBearer = None,
) -> Any:
    """The bank of the tenant and the SYSTEM_PUBLIC questions, newest first, with stem and options, never an answer."""
    actor, correlation_id, err = _authenticate(request, credentials, READER_ROLES)
    if err is not None:
        return err
    assert actor is not None
    try:
        async with tenant_transaction(actor.tenant_id, role=DbRole.APP_RW) as session:
            page = await list_questions(
                session,
                tenant_id=actor.tenant_id,
                cursor_secret=get_settings().secret_key,
                q=q,
                item_type=item_type,
                difficulty_level=difficulty_level,
                curriculum_node_id=curriculum_node_id,
                taxonomy_node_id=taxonomy_node_id,
                publication_status=publication_status,
                tag=tag,
                limit=limit,
                cursor=cursor,
            )
    except (CursorError, ValueError) as exc:
        return _problem(PlatformErrorCode.VALIDATION_ERROR, str(exc), request, correlation_id)
    return QuestionListResponse(
        items=[_list_item_response(i) for i in page.items],
        next_cursor=page.next_cursor,
        has_more=page.has_more,
        limit=page.limit,
    )


# --- the public read (SEO): published free system questions, no sign-in, no answer ----------------------------------
# Declared BEFORE `/questions/{question_id}`: otherwise "published" would be read as a UUID (a 422).

PUBLIC_QUESTIONS_ROUTE = "/api/v1/questions/published"
_PUBLIC_SORT = "id"
_PUBLIC_CACHE = {"Cache-Control": "public, max-age=300"}
# a page that shows an answer is cached briefly: an assignment opened meanwhile must hide it again soon
_PUBLIC_ANSWER_CACHE = {"Cache-Control": "public, max-age=60"}


class PublicPracticeResponse(BaseModel):
    """The inline practice of one question under a lesson: the full stem, the options and, unless a school has the
    question in an assignment open now, the public key and the solution steps (as on its own page)."""

    model_config = ConfigDict(extra="forbid")

    stem: dict[str, Any]
    options: list[dict[str, Any]]
    correct_answer: dict[str, Any] | None = None
    solution_summary: str | None = None


class PublicQuestionEntryResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    stable_code: str
    item_type: str
    difficulty_level: str
    created_at: datetime
    stem_excerpt: str = ""
    primary_taxonomy_node_id: uuid.UUID | None = None
    curriculum_node_id: uuid.UUID | None = None
    practice: PublicPracticeResponse | None = None  # only with include_practice=true


class PublicQuestionListResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[PublicQuestionEntryResponse]
    next_cursor: str | None
    has_more: bool
    limit: int


class PublicQuestion(BaseModel):
    """What a visitor learns of a question: identity and kind, never its author, a hash or a review state."""

    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    stable_code: str
    item_type: str
    difficulty_level: str
    exam_framework_tags: list[str]
    publication_status: str
    visibility_scope: str
    created_at: datetime
    primary_taxonomy_node_id: uuid.UUID | None = None
    curriculum_node_id: uuid.UUID | None = None


class PublicQuestionVersion(BaseModel):
    """The stem and the options of the published version. No answer, no rationale, no author."""

    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    version_no: int
    stimulus_id: uuid.UUID | None
    stem: dict[str, Any]
    options: list[dict[str, Any]]
    created_at: datetime


class PublicStimulusResponse(BaseModel):
    """The shared context of a cluster question (a reading passage, a data table, a figure): no tenant, no author."""

    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    stimulus_type: str
    body: dict[str, Any]


class PublicQuestionDetailResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: PublicQuestion
    shown_version: PublicQuestionVersion
    stimulus: PublicStimulusResponse | None = None
    # FREE system questions only, and only while no school has the question in an assignment open now
    correct_answer: dict[str, Any] | None = None
    solution_summary: str | None = None


@router.get("/questions/published", response_model=PublicQuestionListResponse)
async def get_public_questions(
    request: Request,
    limit: Annotated[int | None, Query(ge=1, le=500)] = None,
    cursor: Annotated[str | None, Query(max_length=2048)] = None,
    taxonomy_node_id: Annotated[uuid.UUID | None, Query()] = None,
    curriculum_node_id: Annotated[uuid.UUID | None, Query()] = None,
    item_type: Annotated[str | None, Query(max_length=40, pattern=r"^[A-Z_]+$")] = None,
    difficulty_level: Annotated[Literal["NB", "TH", "VD", "VDC"] | None, Query()] = None,
    include_practice: Annotated[bool, Query()] = False,
) -> Any:
    """The system tenant's PUBLISHED, SYSTEM_PUBLIC, free questions, oldest first, with the start of their stem (for a
    sitemap, the question list, a lesson's practice column: `taxonomy_node_id` / `curriculum_node_id` /
    `item_type` / `difficulty_level` narrow it).
    `include_practice=true` (a lesson's practice: one topic or lesson, at most 20 questions) adds to each entry what
    the inline check needs (`practice`: stem, options, key and solution): one request instead of one per question.
    The key is withheld exactly as on the question's own page (an assignment open now hides it; fail closed).
    No login and no credential is read: every caller gets the same cacheable answer. A cursor that was not issued by
    this route, was altered or has expired is a 422."""
    correlation_id = resolve_correlation_id(request.headers.get("x-correlation-id"))
    if limit is None:  # a practice list is short by default; any other read keeps its 100
        limit = 10 if include_practice else 100
    if include_practice and ((taxonomy_node_id is None and curriculum_node_id is None) or limit > MAX_PUBLIC_PRACTICE):
        return _problem(
            PlatformErrorCode.VALIDATION_ERROR,
            f"include_practice needs taxonomy_node_id or curriculum_node_id and limit <= {MAX_PUBLIC_PRACTICE}",
            request, correlation_id, status_override=422,
        )  # fmt: skip
    secret = get_settings().secret_key
    system = str(SYSTEM_PUBLIC_TENANT_ID)
    after: uuid.UUID | None = None
    if cursor is not None:
        try:
            decoded = decode_cursor(
                cursor,
                secret=secret,
                allowed_sort_fields=frozenset({_PUBLIC_SORT}),
                expected_sort_field=_PUBLIC_SORT,
                expected_direction="asc",
                tenant_id=system,
                route=PUBLIC_QUESTIONS_ROUTE,
            )
            after = uuid.UUID(decoded.tie_id)
        except (CursorError, ValueError) as exc:
            return _problem(PlatformErrorCode.VALIDATION_ERROR, str(exc), request, correlation_id, status_override=422)
    async with tenant_transaction(SYSTEM_PUBLIC_TENANT_ID, role=DbRole.APP_RW) as session:
        entries, has_more = await list_public_questions(
            session, after_id=after, limit=limit, taxonomy_node_id=taxonomy_node_id,
            curriculum_node_id=curriculum_node_id, item_type=item_type, difficulty_level=difficulty_level,
        )  # fmt: skip
        practice: dict[uuid.UUID, PublicPracticeResponse] = {}
        if include_practice and entries:
            versions = await public_practice_versions(session, [e.id for e in entries])
            answers = await get_public_answers(session, [v.version_id for v in versions.values()])
    if include_practice and entries:
        codes = {e.id: e.stable_code for e in entries if e.id in versions}
        locked = await _codes_in_open_assignment(set(codes.values()))
        for qid, v in versions.items():
            answer = None if codes[qid] in locked else answers.get(v.version_id)
            practice[qid] = PublicPracticeResponse(
                stem=v.stem, options=v.options,
                correct_answer=None if answer is None else answer.correct_answer,
                solution_summary=None if answer is None else answer.solution_summary,
            )  # fmt: skip
    next_cursor = (
        encode_cursor(
            sort_field=_PUBLIC_SORT,
            sort_value=str(entries[-1].id),
            tie_id=str(entries[-1].id),
            direction="asc",
            secret=secret,
            tenant_id=system,
            route=PUBLIC_QUESTIONS_ROUTE,
        )
        if has_more and entries
        else None
    )
    page = PublicQuestionListResponse(
        items=[PublicQuestionEntryResponse(**vars_of_entry(e), practice=practice.get(e.id)) for e in entries],
        next_cursor=next_cursor,
        has_more=has_more,
        limit=limit,
    )
    # a page that shows a key is cached as briefly as the question's own page
    shows_key = any(p.correct_answer is not None or p.solution_summary is not None for p in practice.values())
    cache = _PUBLIC_ANSWER_CACHE if shows_key else _PUBLIC_CACHE
    # the plain list keeps its contract: `practice` appears only when it was asked for
    content = page.model_dump(mode="json", exclude=None if include_practice else {"items": {"__all__": {"practice"}}})
    return JSONResponse(content=content, headers={**cache, "X-Correlation-Id": correlation_id})


def vars_of_entry(entry: Any) -> dict[str, Any]:
    return {name: getattr(entry, name) for name in entry.__dataclass_fields__}


async def _in_open_assignment(stable_code: str) -> bool:
    """Is this public question (or the school question it was promoted from) in an assignment open now, in any
    tenant? Read as the `public_answer_guard` system job (join keys only). Any failure counts as yes: fail closed."""
    try:
        async with system_job_transaction(SystemJob.PUBLIC_ANSWER_GUARD) as session:
            versions = await guard_question_version_ids(session, stable_code=stable_code)
            return await any_open_assignment(session, await assessment_versions_using(session, versions))
    except Exception:  # noqa: BLE001 - the answer stays hidden, the page itself is still served
        log.exception("public answer guard failed for %s", stable_code)
        return True


async def _codes_in_open_assignment(stable_codes: set[str]) -> set[str]:
    """`_in_open_assignment` for a lesson's practice list, in one `public_answer_guard` transaction: the codes whose
    answer must stay hidden. Any failure hides every answer (fail closed)."""
    if not stable_codes:
        return set()
    try:
        async with system_job_transaction(SystemJob.PUBLIC_ANSWER_GUARD) as session:
            locked: set[str] = set()
            for code in sorted(stable_codes):
                versions = await guard_question_version_ids(session, stable_code=code)
                if await any_open_assignment(session, await assessment_versions_using(session, versions)):
                    locked.add(code)
            return locked
    except Exception:  # noqa: BLE001 - the answers stay hidden, the list itself is still served
        log.exception("public answer guard failed for a practice list")
        return set(stable_codes)


@router.get("/questions/published/{question_id}", response_model=PublicQuestionDetailResponse)
async def get_public_question_by_id(question_id: uuid.UUID, request: Request) -> Any:
    """One published free system question for a visitor: its stem and options and, for SEO, its answer key and the
    steps of its solution (`correct_answer`, `solution_summary`) unless a school has the question in an assignment
    open now (then both are null, with nothing saying why). Never the rationale's provenance, votes or an author.
    A draft, a private question, another school's, a paid one and an unknown id are all the same 404. No login."""
    correlation_id = resolve_correlation_id(request.headers.get("x-correlation-id"))
    async with tenant_transaction(SYSTEM_PUBLIC_TENANT_ID, role=DbRole.APP_RW) as session:
        found = await get_public_question(session, question_id)
        answer = None if found is None else await get_public_answer(session, found.version.id)
    if found is None:
        return _problem(PlatformErrorCode.NOT_FOUND, "question not found", request, correlation_id)
    q, v = found.question, found.version
    if answer is not None and await _in_open_assignment(q.stable_code):
        answer = None
    body = PublicQuestionDetailResponse(
        question=PublicQuestion(
            id=q.id, stable_code=q.stable_code, item_type=q.item_type, difficulty_level=q.difficulty_level,
            exam_framework_tags=list(q.exam_framework_tags), publication_status=q.publication_status,
            visibility_scope=q.visibility_scope, created_at=q.created_at,
            primary_taxonomy_node_id=q.primary_taxonomy_node_id, curriculum_node_id=q.curriculum_node_id,
        ),
        shown_version=PublicQuestionVersion(
            id=v.id, version_no=v.version_no, stimulus_id=v.stimulus_id, stem=dict(v.stem),
            options=[dict(o) for o in v.options], created_at=v.created_at,
        ),
        stimulus=None
        if found.stimulus is None
        else PublicStimulusResponse(
            id=found.stimulus.id, stimulus_type=found.stimulus.stimulus_type, body=found.stimulus.body
        ),
        correct_answer=None if answer is None else answer.correct_answer,
        solution_summary=None if answer is None else answer.solution_summary,
    )  # fmt: skip
    cache = _PUBLIC_CACHE if answer is None else _PUBLIC_ANSWER_CACHE
    return JSONResponse(content=body.model_dump(mode="json"), headers={**cache, "X-Correlation-Id": correlation_id})


PUBLIC_IMAGE_TYPES = frozenset({"image/png", "image/jpeg", "image/webp", "image/gif"})  # never SVG (scripts) or PDF


@router.get("/questions/published/{question_id}/assets/{asset_id}")
async def get_public_question_asset(question_id: uuid.UUID, asset_id: uuid.UUID, request: Request) -> Any:
    """The image of a public question (a figure of its stem, its options or its stimulus) for a visitor: no login, no
    cookie. It is served only when the question is a published, SYSTEM_PUBLIC, FREE one of the system tenant AND the
    asset is one the public answer of that question refers to (`GET /questions/published/{id}`); anything else (a
    draft, a private or paid question, another question's image, an unknown id, a file that is not an image) is the
    same 404. The authenticated `/api/v1/assets/*` routes are untouched."""
    correlation_id = resolve_correlation_id(request.headers.get("x-correlation-id"))

    def gone() -> JSONResponse:
        return _problem(PlatformErrorCode.NOT_FOUND, "asset not found", request, correlation_id)

    async with tenant_transaction(SYSTEM_PUBLIC_TENANT_ID, role=DbRole.APP_RW) as session:
        found = await get_public_question(session, question_id)
        if found is None or asset_id not in found.asset_ids():
            return gone()
        try:
            location = await locate_asset(session, asset_id=asset_id)
        except AssetNotFoundError:
            return gone()
    if location.mime_type not in PUBLIC_IMAGE_TYPES:
        return gone()
    try:
        content = await fetch_asset_bytes(location)  # storage is network I/O: no transaction is open
    except AssetNotFoundError:
        return gone()
    return Response(
        content=content,
        media_type=location.mime_type,
        headers={
            "Cache-Control": "public, max-age=3600",
            "X-Content-Type-Options": "nosniff",
            "Content-Disposition": "inline",
            "Content-Security-Policy": "default-src 'none'; img-src 'self'; sandbox",
            "X-Correlation-Id": correlation_id,
        },
    )


# --- bulk import from a template (Excel / Word / text, no AI) ----------------------------------------------------

# A content author or an administrator fills the bank from a file; a reviewer reviews, a teacher never writes the bank.
BULK_IMPORT_ROLES = EDITOR_ROLES - {"REVIEWER"}
BULK_IMPORT_MAX_UPLOAD_BYTES = 5 * 1024 * 1024


class BulkImportOption(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key: str = Field(min_length=1, max_length=10)
    text: str = Field(max_length=5000)


class BulkImportQuestionIn(BaseModel):
    """One question as the preview gave it (the author may have corrected it); it is checked again on confirm."""

    model_config = ConfigDict(extra="forbid")

    label: str = Field(default="", max_length=40)
    item_type: Literal["SINGLE_CHOICE", "CLUSTER_TRUE_FALSE", "SHORT_NUMERIC", "ESSAY"]
    stem_text: str = Field(min_length=1, max_length=20_000)
    options: list[BulkImportOption] = Field(default_factory=list, max_length=6)
    answer_schema: dict[str, Any]
    difficulty_level: DifficultyName = "TH"
    explanation: str = Field(default="", max_length=20_000)


class BulkImportPreviewQuestion(BaseModel):
    model_config = ConfigDict(extra="forbid")

    index: int
    label: str
    item_type: str
    stem_text: str
    options: list[BulkImportOption]
    answer_schema: dict[str, Any] | None
    difficulty_level: str
    explanation: str
    content_hash: str
    errors: list[str]
    warnings: list[str]
    duplicate_question_id: uuid.UUID | None
    duplicate_of_index: int | None
    importable: bool


class BulkImportPreviewResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    filename: str
    total_count: int
    importable_count: int
    error_count: int
    duplicate_count: int
    questions: list[BulkImportPreviewQuestion]


class BulkImportConfirmRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    questions: list[BulkImportQuestionIn] = Field(min_length=1, max_length=BULK_IMPORT_MAX_QUESTIONS)
    rights_status: Literal["OWNED", "LICENSED", "ALLOWED_DERIVATIVE", "PENDING_REVIEW"] = "PENDING_REVIEW"
    taxonomy_node_id: uuid.UUID | None = None
    exam_framework_tags: list[str] = Field(default_factory=lambda: ["SGK_KNTT"], max_length=10)
    submit_for_review: bool = False


class BulkImportRejected(BaseModel):
    model_config = ConfigDict(extra="forbid")

    label: str
    reason: str


class BulkImportConfirmResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    created_count: int
    duplicate_count: int
    rejected_count: int
    question_ids: list[uuid.UUID]
    duplicate_question_ids: list[uuid.UUID]
    rejected: list[BulkImportRejected]
    review_task_ids: list[uuid.UUID]


def _bulk_actor(
    request: Request, credentials: HTTPAuthorizationCredentials | None
) -> tuple[ActorContext | None, str, JSONResponse | None]:
    actor, correlation_id, err = _authenticate(request, credentials)
    if err is None and actor is not None and not ({r.upper() for r in actor.roles} & BULK_IMPORT_ROLES):
        err = _problem(
            PlatformErrorCode.FORBIDDEN, "a content author or administrator role is required", request, correlation_id
        )
    return (None, correlation_id, err) if err is not None else (actor, correlation_id, None)


def _preview_question(p: BulkImportPreviewItem) -> BulkImportPreviewQuestion:
    return BulkImportPreviewQuestion(
        index=p.index,
        label=p.item.label,
        item_type=p.item.item_type,
        stem_text=p.item.stem_text,
        options=[BulkImportOption(key=k, text=t) for k, t in p.item.options],
        answer_schema=None if p.item.answer_schema is None else dict(p.item.answer_schema),
        difficulty_level=p.item.difficulty_level,
        explanation=p.item.explanation,
        content_hash=p.content_hash,
        errors=list(p.errors),
        warnings=list(p.warnings),
        duplicate_question_id=p.duplicate_question_id,
        duplicate_of_index=p.duplicate_of_index,
        importable=p.importable,
    )


@router.get("/questions/bulk-import/template.{kind}")
async def get_bulk_import_template(
    kind: Literal["xlsx", "docx", "txt"], request: Request, credentials: OptionalBearer = None
) -> Any:
    """The sample file to fill (every sample question imports as-is)."""
    _, _, err = _bulk_actor(request, credentials)
    if err is not None:
        return err
    content = await asyncio.to_thread(bulk_import_template, kind)
    return Response(
        content=content,
        media_type=BULK_IMPORT_TEMPLATE_MEDIA_TYPES[kind],
        headers={"Content-Disposition": f'attachment; filename="mau-nhap-cau-hoi.{kind}"'},
    )


@router.post("/questions/bulk-import/preview", response_model=BulkImportPreviewResponse)
async def post_bulk_import_preview(
    request: Request,
    file: Annotated[UploadFile, File(description=".xlsx, .docx or .txt, at most 500 questions")],
    default_difficulty: Annotated[DifficultyName, Form()] = "TH",
    credentials: OptionalBearer = None,
) -> Any:
    """Read the file and check every question (its own rules, the bank's rules, duplicates). Nothing is stored."""
    actor, correlation_id, err = _bulk_actor(request, credentials)
    if err is not None:
        return err
    assert actor is not None
    data = await file.read(BULK_IMPORT_MAX_UPLOAD_BYTES + 1)
    filename = file.filename or "upload"
    try:
        if len(data) > BULK_IMPORT_MAX_UPLOAD_BYTES:
            raise BulkImportFileError("File quá lớn (tối đa 5 MB).")
        parsed = await asyncio.to_thread(parse_bulk_import_file, filename, data)
    except BulkImportFileError as exc:
        return _problem(
            PlatformErrorCode.VALIDATION_ERROR,
            str(exc),
            request,
            correlation_id,
            status_override=422,
            extensions={"reason": "INVALID_IMPORT_FILE"},
        )
    async with tenant_transaction(actor.tenant_id, role=DbRole.APP_RW) as session:
        items = await preview_bulk_import(
            session, tenant_id=actor.tenant_id, parsed=parsed, default_difficulty=default_difficulty
        )
    return BulkImportPreviewResponse(
        filename=filename,
        total_count=len(items),
        importable_count=sum(1 for i in items if i.importable),
        error_count=sum(1 for i in items if i.errors),
        duplicate_count=sum(1 for i in items if not i.errors and not i.importable),
        questions=[_preview_question(i) for i in items],
    )


@router.post("/questions/bulk-import/confirm", response_model=BulkImportConfirmResponse)
async def post_bulk_import_confirm(
    body: BulkImportConfirmRequest, request: Request, credentials: OptionalBearer = None
) -> Any:
    """Store the kept questions as DRAFTs (deduplicated); with `submit_for_review` each one is queued for review."""
    actor, correlation_id, err = _bulk_actor(request, credentials)
    if err is not None:
        return err
    assert actor is not None
    items = [
        BulkImportItem(
            label=q.label,
            item_type=q.item_type,
            stem_text=q.stem_text,
            options=tuple((o.key, o.text) for o in q.options),
            answer_schema=q.answer_schema,
            difficulty_level=q.difficulty_level,
            explanation=q.explanation,
        )
        for q in body.questions
    ]
    try:
        async with tenant_transaction(actor.tenant_id, role=DbRole.APP_RW) as session:
            result = await confirm_bulk_import(
                session,
                tenant_id=actor.tenant_id,
                created_by=actor.user_id,
                items=items,
                rights_status=body.rights_status,
                taxonomy_node_id=body.taxonomy_node_id,
                exam_framework_tags=body.exam_framework_tags,
                submit_for_review=body.submit_for_review,
            )
    except (QuestionNotFoundError, QuestionValidationFailedError) as exc:
        return _service_error(exc, request, correlation_id)
    return BulkImportConfirmResponse(
        created_count=len(result.created_question_ids),
        duplicate_count=len(result.duplicate_question_ids),
        rejected_count=len(result.rejected),
        question_ids=list(result.created_question_ids),
        duplicate_question_ids=list(result.duplicate_question_ids),
        rejected=[BulkImportRejected(label=label, reason=reason) for label, reason in result.rejected],
        review_task_ids=list(result.review_task_ids),
    )


@router.get("/questions/{question_id}", response_model=QuestionDetailResponse)
async def get_question_by_id(question_id: uuid.UUID, request: Request, credentials: OptionalBearer = None) -> Any:
    """One question of the tenant (or a SYSTEM_PUBLIC one) with its versions; another tenant's id is a 404."""
    actor, correlation_id, err = _authenticate(request, credentials, READER_ROLES)
    if err is not None:
        return err
    assert actor is not None
    try:
        async with tenant_transaction(actor.tenant_id, role=DbRole.APP_RW) as session:
            detail = await get_question_detail(session, question_id)
    except QuestionNotFoundError as exc:
        return _service_error(exc, request, correlation_id)
    return _detail_response(detail)


@router.post("/questions", response_model=CreateQuestionResponse, status_code=status.HTTP_201_CREATED)
async def post_question(body: CreateQuestionRequest, request: Request, credentials: OptionalBearer = None) -> Any:
    """Create a question with its first version (a draft) and its answer."""
    actor, correlation_id, err = _authenticate(request, credentials)
    if err is not None:
        return err
    assert actor is not None
    if body.visibility_scope == "SYSTEM_PUBLIC" and actor.tenant_id != SYSTEM_PUBLIC_TENANT_ID:
        return _problem(
            PlatformErrorCode.VALIDATION_ERROR,
            "SYSTEM_PUBLIC questions can only be created in the system tenant",
            request,
            correlation_id,
        )
    try:
        async with tenant_transaction(actor.tenant_id, role=DbRole.APP_RW) as session:
            question, version = await create_question(
                session,
                tenant_id=actor.tenant_id,
                created_by=actor.user_id,
                stable_code=body.stable_code,
                item_type=body.item_type,
                difficulty_level=body.difficulty_level,
                stem_text=body.stem_text,
                options=_options(body.options) or (),
                answer_schema=body.answer_schema,
                rationale=body.rationale,
                stimulus_id=body.stimulus_id,
                stimulus=None
                if body.stimulus is None
                else StimulusInput(
                    stimulus_type=body.stimulus.stimulus_type, body=body.stimulus.body,
                    transcript=body.stimulus.transcript, max_plays=body.stimulus.max_plays,
                ),  # fmt: skip
                primary_taxonomy_node_id=body.primary_taxonomy_node_id,
                curriculum_node_id=body.curriculum_node_id,
                exam_framework_tags=body.exam_framework_tags,
                visibility_scope=body.visibility_scope,
                access_tier=body.access_tier,
                rights_status=body.rights_status,
                asset_ids=body.asset_ids,
            )
    except (QuestionNotFoundError, QuestionConflictError, QuestionValidationFailedError, ValueError) as exc:
        return _service_error(exc, request, correlation_id)
    return CreateQuestionResponse(question=_question_response(question), version=_version_response(version))


@router.post(
    "/questions/{question_id}/versions", response_model=QuestionVersionResponse, status_code=status.HTTP_201_CREATED
)
async def post_question_version(
    question_id: uuid.UUID, body: CreateVersionRequest, request: Request, credentials: OptionalBearer = None
) -> Any:
    """Start `version_no + 1` (a draft) of a published question: a published version never changes."""
    actor, correlation_id, err = _authenticate(request, credentials)
    if err is not None:
        return err
    assert actor is not None
    try:
        async with tenant_transaction(actor.tenant_id, role=DbRole.APP_RW) as session:
            version = await create_next_version(
                session,
                question_id,
                created_by=actor.user_id,
                change_reason=body.change_reason,
                stem_text=body.stem_text,
                options=_options(body.options),
                answer_schema=body.answer_schema,
                rationale=body.rationale,
                asset_ids=body.asset_ids,
            )
    except (QuestionNotFoundError, QuestionConflictError, QuestionValidationFailedError, ValueError) as exc:
        return _service_error(exc, request, correlation_id)
    return _version_response(version)


@router.post("/questions/{question_id}/publish", response_model=PublishQuestionResponse)
async def post_publish_question(
    question_id: uuid.UUID,
    request: Request,
    body: PublishQuestionRequest | None = None,
    credentials: OptionalBearer = None,
) -> Any:
    """Publish the newest draft version of a question of the tenant: it is frozen with its answer, and the question
    becomes PUBLISHED so papers can draw it.

    The gate is the A09 one (the same as `chk_question_publish_gate`): the question must be VERIFIED by a human review
    decision (`POST /review-tasks` on the version, then `/review-tasks/{id}/decisions` APPROVE), its rights cleared
    (OWNED, LICENSED or ALLOWED_DERIVATIVE), and the version valid. `422 PUBLISH_GATE_BLOCKED` lists `blocking_codes`.
    """
    actor, correlation_id, err = _authenticate(request, credentials)
    if err is not None:
        return err
    assert actor is not None
    requested = None if body is None else body.version_id
    try:
        async with tenant_transaction(actor.tenant_id, role=DbRole.APP_RW) as session:
            question = await get_question(session, question_id)
            # SYSTEM_PUBLIC rows are visible to every tenant but are not theirs to publish: same answer as missing.
            if question is None or question.tenant_id != actor.tenant_id:
                raise QuestionNotFoundError("question not found")
            versions = await list_question_versions(session, question_id)
            if not versions:
                raise QuestionNotFoundError("question has no version")
            if requested is None:
                version_id = max(versions, key=lambda v: v.version_no).id
            elif any(v.id == requested for v in versions):
                version_id = requested
            else:
                raise QuestionNotFoundError("question version not found")
            result = await publish_question_version(
                session,
                version_id,
                approved_by=actor.user_id,
                correlation_id=correlation_id,
                require_version_review=True,
            )
    except (
        QuestionNotFoundError,
        QuestionConflictError,
        QuestionValidationFailedError,
        PublishGateBlockedError,
    ) as exc:
        return _service_error(exc, request, correlation_id)
    return PublishQuestionResponse(
        question=_question_response(result.question),
        version=_version_response(result.version),
        publication_id=result.publication_id,
        event_id=result.event_id,
    )


@router.post("/questions/{question_id}/rights", response_model=QuestionResponse)
async def post_update_question_rights(
    question_id: uuid.UUID,
    body: UpdateRightsRequest,
    request: Request,
    credentials: OptionalBearer = None,
) -> Any:
    """Clear or update copyright clearance (`rights_status`) on a question; administrator roles only, audited."""
    actor, correlation_id, err = _authenticate(request, credentials, RIGHTS_ROLES)
    if err is not None:
        return err
    assert actor is not None
    try:
        async with tenant_transaction(actor.tenant_id, role=DbRole.APP_RW) as session:
            updated = await update_question_rights(
                session,
                tenant_id=actor.tenant_id,
                actor_id=actor.user_id,
                question_id=question_id,
                rights_status=body.rights_status,
                reason=body.reason,
                correlation_id=correlation_id,
            )
    except (QuestionNotFoundError, QuestionConflictError, ValueError) as exc:
        return _service_error(exc, request, correlation_id)
    return _question_response(updated)


@router.post("/questions/{question_id}/verify", response_model=QuestionResponse)
async def post_verify_question(
    question_id: uuid.UUID,
    body: VerifyQuestionRequest,
    request: Request,
    credentials: OptionalBearer = None,
) -> Any:
    """Validate and record an A09 APPROVE review decision on a draft question version (`VERIFIED`)."""
    actor, correlation_id, err = _authenticate(request, credentials, REVIEWER_ROLES)
    if err is not None:
        return err
    assert actor is not None
    try:
        async with tenant_transaction(actor.tenant_id, role=DbRole.APP_RW) as session:
            question = await get_question(session, question_id)
            if question is None or question.tenant_id != actor.tenant_id:
                raise QuestionNotFoundError("question not found")
            versions = await list_question_versions(session, question_id)
            if not versions:
                raise QuestionNotFoundError("question has no version")
            target_version = (
                max(versions, key=lambda v: v.version_no)
                if body.version_id is None
                else next((v for v in versions if v.id == body.version_id), None)
            )
            if target_version is None:
                raise QuestionNotFoundError("question version not found")
            report = await validate_question_version(session, target_version.id)
            if not report.valid:
                raise QuestionValidationFailedError(report.code or "INVALID", report.message or "validation failed")
            await approve_question_version(
                session,
                tenant_id=actor.tenant_id,
                reviewer_id=actor.user_id,
                version_id=target_version.id,
                reason=body.reason.strip(),
            )
            fresh = await get_question(session, question_id)
            assert fresh is not None
    except (QuestionNotFoundError, QuestionConflictError, QuestionValidationFailedError) as exc:
        return _service_error(exc, request, correlation_id)
    except ReviewNotFoundError as exc:
        return _problem(PlatformErrorCode.NOT_FOUND, str(exc), request, correlation_id)
    except ReviewConflictError as exc:
        return _problem(
            PlatformErrorCode.VALIDATION_ERROR,
            str(exc),
            request,
            correlation_id,
            status_override=status.HTTP_409_CONFLICT,
            extensions={"reason": exc.code},
        )
    return _question_response(fresh)


@router.post("/question-versions/{version_id}/validate", response_model=ValidationResponse)
async def post_validate_question_version(
    version_id: uuid.UUID, request: Request, credentials: OptionalBearer = None
) -> Any:
    """Re-run the typed checks on a stored version and its answer; reports, changes nothing."""
    actor, correlation_id, err = _authenticate(request, credentials)
    if err is not None:
        return err
    assert actor is not None
    try:
        async with tenant_transaction(actor.tenant_id, role=DbRole.APP_RW) as session:
            report = await validate_question_version(session, version_id)
    except QuestionNotFoundError as exc:
        return _service_error(exc, request, correlation_id)
    return ValidationResponse(
        version_id=report.version_id, valid=report.valid, code=report.code, message=report.message
    )
