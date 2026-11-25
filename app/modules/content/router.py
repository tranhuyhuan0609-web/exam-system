"""FastAPI /api/v1 routes for B01 content: create an item, fork a new version, publish a version.

The tenant comes only from the signed JWT. Publishing validates the version with the B02 Block Studio
(KaTeX, forbidden commands, embedded assets the tenant may use) and then freezes it; the publish gate
(VERIFIED, cleared rights) is checked by the service and by the database.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Query, Request, status
from fastapi.responses import JSONResponse, Response
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import and_, select

from app.config import get_settings
from app.modules.authoring.public import (
    collect_asset_references,
    load_asset_catalog,
    materialize_version_blocks,
    validate_content_version,
)
from app.modules.content.internal.models import ContentItem, ContentVersion
from app.modules.content.internal.preview import (
    ContentPreviewNotFoundError,
    build_content_preview,
    locate_content_preview,
)
from app.modules.content.internal.service import (
    ContentConflictError,
    ContentItemRecord,
    ContentNotFoundError,
    ContentValidationFailedError,
    ContentVersionRecord,
    PublishGateBlockedError,
    blocks_from_json,
    create_content_item,
    create_next_version,
    get_content_version,
    get_published_content_by_slug,
    publish_version,
)
from app.modules.content.internal.versioning import ContentBlockDraft, ContentBlockType, ContentVersionState
from app.platform.auth_context import (
    ActorContext,
    AuthTokenError,
    TenantSpoofingError,
)
from app.platform.errors import PlatformErrorCode
from app.platform.http_auth import ACCESS_TOKEN_COOKIE, OptionalBearer, problem_json, verify_actor
from app.platform.models import SYSTEM_PUBLIC_TENANT_ID
from app.platform.pagination import CursorError, decode_cursor, encode_cursor, resolve_correlation_id
from app.platform.tenancy import DbRole, tenant_transaction

router = APIRouter(prefix="/api/v1", tags=["content"])

EDITOR_ROLES = frozenset({"ADMIN", "PLATFORM_ADMIN", "SUPER_ADMIN", "TENANT_ADMIN", "CONTENT_AUTHOR"})
SLUG_PATTERN = r"^[a-z0-9]+(?:-[a-z0-9]+)*$"


class BlockIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    block_order: int = Field(ge=0, le=100_000)
    block_type: Literal[
        "THEORY_SUMMARY", "FORMULA_BOX", "METHOD_STEPS", "TIP_WARNING",
        "WORKED_EXAMPLE", "INTERACTIVE_QUESTION_EMBED", "HTML_TABLE", "TEXTBOOK_EXERCISE_QA",
    ]  # fmt: skip
    payload_json: dict[str, Any] = Field(default_factory=dict)


class CreateContentRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    content_type: Literal["ARTICLE", "LESSON", "VIDEO", "DOCUMENT", "FLASHCARD_SET", "VOCABULARY_SET"]
    slug: str = Field(min_length=1, max_length=255, pattern=SLUG_PATTERN)
    title: str = Field(min_length=1, max_length=500)
    summary_md: str | None = Field(default=None, max_length=100_000)
    blocks: list[BlockIn] = Field(default_factory=list, max_length=500)
    curriculum_node_id: uuid.UUID | None = None
    primary_taxonomy_node_id: uuid.UUID | None = None
    visibility_scope: Literal["SYSTEM_PUBLIC", "TENANT_PRIVATE", "SHARED_PARTNER"] = "TENANT_PRIVATE"
    access_tier: Literal["FREE", "STUDENT_PRO", "TEACHER_PRO"] = "FREE"
    # What the author may claim; LICENSED and the rest come from a rights review (A09).
    rights_status: Literal["PENDING_REVIEW", "OWNED"] = "PENDING_REVIEW"


class CreateVersionRequest(BaseModel):
    """Fields left out keep the value of the version being forked."""

    model_config = ConfigDict(extra="forbid")

    title: str | None = Field(default=None, min_length=1, max_length=500)
    summary_md: str | None = Field(default=None, max_length=100_000)
    blocks: list[BlockIn] | None = Field(default=None, max_length=500)


class ContentItemResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    tenant_id: uuid.UUID
    visibility_scope: str
    content_type: str
    slug: str
    curriculum_node_id: uuid.UUID | None
    primary_taxonomy_node_id: uuid.UUID | None
    current_version_id: uuid.UUID | None
    acquisition_status: str
    verification_status: str
    rights_status: str
    publication_status: str
    access_tier: str
    created_at: datetime


class ContentVersionResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    tenant_id: uuid.UUID
    content_item_id: uuid.UUID
    version_no: int
    title: str
    summary_md: str | None
    blocks: list[dict[str, Any]]
    status: str
    is_immutable: bool
    created_by: uuid.UUID | None
    created_at: datetime


class CreateContentResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    item: ContentItemResponse
    version: ContentVersionResponse


class PublishResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    item: ContentItemResponse
    version: ContentVersionResponse
    publication_id: uuid.UUID
    event_id: uuid.UUID
    linked_asset_ids: list[uuid.UUID]


class ContentBySlugResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    item: ContentItemResponse
    version: ContentVersionResponse
    has_pdf: bool


def _item_response(item: ContentItemRecord) -> ContentItemResponse:
    return ContentItemResponse(**{f: getattr(item, f) for f in ContentItemResponse.model_fields})


def _version_response(version: ContentVersionRecord) -> ContentVersionResponse:
    values = {f: getattr(version, f) for f in ContentVersionResponse.model_fields if f != "blocks"}
    return ContentVersionResponse(blocks=list(version.blocks), **values)


def _problem(
    code: PlatformErrorCode, detail: str, request: Request, correlation_id: str, status_override: int | None = None
) -> JSONResponse:
    return problem_json(
        code=code,
        detail=detail,
        instance=request.url.path,
        correlation_id=correlation_id,
        status_override=status_override,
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
    if not ({r.upper() for r in actor.roles} & EDITOR_ROLES):
        return (
            None,
            correlation_id,
            _problem(
                PlatformErrorCode.FORBIDDEN, "an author or administrator role is required", request, correlation_id
            ),
        )
    return actor, correlation_id, None


def _drafts(blocks: list[BlockIn] | None) -> tuple[ContentBlockDraft, ...] | None:
    if blocks is None:
        return None
    return tuple(ContentBlockDraft(b.block_order, ContentBlockType(b.block_type), b.payload_json) for b in blocks)


@router.post("/content", response_model=CreateContentResponse, status_code=status.HTTP_201_CREATED)
async def post_content(body: CreateContentRequest, request: Request, credentials: OptionalBearer = None) -> Any:
    """Create a content item with its first version (DRAFT)."""
    actor, correlation_id, err = _authenticate(request, credentials)
    if err is not None:
        return err
    assert actor is not None
    if body.visibility_scope == "SYSTEM_PUBLIC" and actor.tenant_id != SYSTEM_PUBLIC_TENANT_ID:
        return _problem(
            PlatformErrorCode.VALIDATION_ERROR,
            "SYSTEM_PUBLIC content can only be created in the system tenant",
            request,
            correlation_id,
        )
    try:
        async with tenant_transaction(actor.tenant_id, role=DbRole.APP_RW) as session:
            item, version = await create_content_item(
                session,
                tenant_id=actor.tenant_id,
                created_by=actor.user_id,
                content_type=body.content_type,
                slug=body.slug,
                title=body.title,
                summary_md=body.summary_md,
                blocks=_drafts(body.blocks) or (),
                curriculum_node_id=body.curriculum_node_id,
                primary_taxonomy_node_id=body.primary_taxonomy_node_id,
                visibility_scope=body.visibility_scope,
                access_tier=body.access_tier,
                rights_status=body.rights_status,
            )
    except ContentNotFoundError as exc:
        return _problem(PlatformErrorCode.NOT_FOUND, str(exc), request, correlation_id)
    except ContentConflictError as exc:
        return _problem(PlatformErrorCode.VALIDATION_ERROR, str(exc), request, correlation_id, status_override=409)
    return CreateContentResponse(item=_item_response(item), version=_version_response(version))


@router.post(
    "/content/{content_id}/versions", response_model=ContentVersionResponse, status_code=status.HTTP_201_CREATED
)
async def post_content_version(
    content_id: uuid.UUID, body: CreateVersionRequest, request: Request, credentials: OptionalBearer = None
) -> Any:
    """Start the next version (`version_no + 1`, DRAFT) of a published item: published versions never change."""
    actor, correlation_id, err = _authenticate(request, credentials)
    if err is not None:
        return err
    assert actor is not None
    try:
        async with tenant_transaction(actor.tenant_id, role=DbRole.APP_RW) as session:
            version = await create_next_version(
                session,
                content_id,
                created_by=actor.user_id,
                title=body.title,
                summary_md=body.summary_md,
                blocks=_drafts(body.blocks),
            )
    except ContentNotFoundError as exc:
        return _problem(PlatformErrorCode.NOT_FOUND, str(exc), request, correlation_id)
    except ContentConflictError as exc:
        return _problem(PlatformErrorCode.VALIDATION_ERROR, str(exc), request, correlation_id, status_override=409)
    return _version_response(version)


@router.post("/content-versions/{version_id}/publish", response_model=PublishResponse)
async def post_publish_content_version(
    version_id: uuid.UUID, request: Request, credentials: OptionalBearer = None
) -> Any:
    """Validate (B02) and publish a DRAFT version; the version becomes immutable."""
    actor, correlation_id, err = _authenticate(request, credentials)
    if err is not None:
        return err
    assert actor is not None
    try:
        async with tenant_transaction(actor.tenant_id, role=DbRole.APP_RW) as session:
            existing = await get_content_version(session, version_id)
            if existing is None:
                return _problem(PlatformErrorCode.NOT_FOUND, "content version not found", request, correlation_id)
            refs = collect_asset_references(blocks_from_json(existing.blocks))
            catalog = await load_asset_catalog(session, refs)

            def validator(state: ContentVersionState) -> Any:
                return validate_content_version(state, asset_catalog=catalog)

            own = [uuid.UUID(k) for k, entry in catalog.items() if entry.tenant_id == str(actor.tenant_id)]
            if existing.status == "DRAFT" and not existing.is_immutable:
                # The blocks as rows (B02), written before the freeze: once the version is frozen the database
                # refuses any change to its blocks (trg_freeze_content_blocks). A failed publish rolls back both.
                await materialize_version_blocks(
                    session,
                    tenant_id=actor.tenant_id,
                    version_id=existing.id,
                    blocks=blocks_from_json(existing.blocks),
                )
            result = await publish_version(
                session,
                version_id,
                published_by=actor.user_id,
                validator=validator,
                own_asset_ids=own,
                correlation_id=correlation_id,
            )
    except ContentNotFoundError as exc:
        return _problem(PlatformErrorCode.NOT_FOUND, str(exc), request, correlation_id)
    except ContentConflictError as exc:
        return _problem(PlatformErrorCode.VALIDATION_ERROR, str(exc), request, correlation_id, status_override=409)
    except ContentValidationFailedError as exc:
        return _problem(PlatformErrorCode.PUBLISH_GATE_BLOCKED, str(exc), request, correlation_id)
    except PublishGateBlockedError as exc:
        return _problem(PlatformErrorCode.PUBLISH_GATE_BLOCKED, str(exc), request, correlation_id)
    return PublishResponse(
        item=_item_response(result.item),
        version=_version_response(result.version),
        publication_id=result.publication_id,
        event_id=result.event_id,
        linked_asset_ids=list(result.linked_asset_ids),
    )


def _is_anonymous(request: Request, credentials: HTTPAuthorizationCredentials | None) -> bool:
    """No credential of any kind came with the request: no bearer, no `Authorization` header (a malformed one counts
    as a credential, so it is refused rather than ignored) and no session cookie."""
    return credentials is None and not request.headers.get("authorization") and not request.cookies.get(
        ACCESS_TOKEN_COOKIE
    )


@router.get("/content/by-slug/{slug}", response_model=ContentBySlugResponse)
async def get_content_by_slug(
    slug: str, request: Request, credentials: OptionalBearer = None
) -> Any:
    """Resolve a published content item + its current version by slug for Study Hub hydration.

    Signed in (a bearer token or the session cookie): the caller's own tenant's items first, then the system ones, as
    ever; a wrong or expired token is a 401 / 403 (never "treated as a visitor").
    Anonymous (no credential at all, SEO / Next.js server components): the system tenant's PUBLISHED, SYSTEM_PUBLIC,
    FREE items only, in the system tenant's RLS context; anything else is a 404, a draft and another school's private
    item included. That answer is cacheable by anyone (`public, max-age=300`, `Vary: Authorization, Cookie`)."""
    correlation_id = resolve_correlation_id(request.headers.get("x-correlation-id"))
    if _is_anonymous(request, credentials):
        async with tenant_transaction(SYSTEM_PUBLIC_TENANT_ID, role=DbRole.APP_RW) as session:
            found = await get_published_content_by_slug(
                session, slug=slug, viewer_tenant_id=SYSTEM_PUBLIC_TENANT_ID, public_only=True
            )
        if found is None:
            return _problem(
                PlatformErrorCode.NOT_FOUND, f"published content with slug {slug!r} not found", request, correlation_id
            )
        body = ContentBySlugResponse(
            item=_item_response(found.item), version=_version_response(found.version), has_pdf=found.has_pdf
        )
        return JSONResponse(
            content=body.model_dump(mode="json"),
            headers={
                "Cache-Control": "public, max-age=300",
                "Vary": "Authorization, Cookie",
                "X-Correlation-Id": correlation_id,
            },
        )
    try:
        actor = verify_actor(request, credentials, allow_cookie=True)
    except AuthTokenError as exc:
        return _problem(PlatformErrorCode.UNAUTHORIZED, str(exc), request, correlation_id)
    except TenantSpoofingError as exc:
        return _problem(PlatformErrorCode.FORBIDDEN, str(exc), request, correlation_id)
    async with tenant_transaction(actor.tenant_id, role=DbRole.APP_RW) as session:
        found = await get_published_content_by_slug(session, slug=slug, viewer_tenant_id=actor.tenant_id)
    if found is None:
        return _problem(
            PlatformErrorCode.NOT_FOUND,
            f"published content with slug {slug!r} not found",
            request,
            correlation_id,
        )
    return ContentBySlugResponse(
        item=_item_response(found.item),
        version=_version_response(found.version),
        has_pdf=found.has_pdf,
    )


@router.get(
    "/content/{content_item_id}/preview.pdf",
    responses={200: {"content": {"application/pdf": {}}, "description": "at most the first 2 pages"}},
)
async def get_content_preview_pdf(
    content_item_id: uuid.UUID, request: Request, credentials: OptionalBearer = None
) -> Any:
    """The first 2 pages of a published document, with a preview banner, for any member who can see the item
    (its own tenant's or a published system item). The full PDF is never served here."""
    correlation_id = resolve_correlation_id(request.headers.get("x-correlation-id"))
    try:
        actor = verify_actor(request, credentials)
    except AuthTokenError as exc:
        return _problem(PlatformErrorCode.UNAUTHORIZED, str(exc), request, correlation_id)
    except TenantSpoofingError as exc:
        return _problem(PlatformErrorCode.FORBIDDEN, str(exc), request, correlation_id)
    try:
        async with tenant_transaction(actor.tenant_id, role=DbRole.APP_RW) as session:
            source = await locate_content_preview(session, item_id=content_item_id)
        preview = await build_content_preview(source)  # storage and slicing with no transaction open
    except ContentPreviewNotFoundError as exc:
        return _problem(PlatformErrorCode.NOT_FOUND, str(exc), request, correlation_id)
    headers = {
        "Content-Disposition": f'inline; filename="xem-thu-{content_item_id}.pdf"',
        "Cache-Control": "private, max-age=300",
        "X-Correlation-Id": correlation_id,
        "X-Access-Tier": preview.source.access_tier,
    }
    if preview.total_pages is not None:
        headers["X-Total-Pages"] = str(preview.total_pages)
    return Response(content=preview.pdf, media_type="application/pdf", headers=headers)


# --- public, read-only listing of the published material (SEO) ---------------------------------------------------

PUBLISHED_LISTING_ROUTE = "/api/v1/content/published"
_PUBLISHED_SORT = "id"


class PublishedContentEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    slug: str
    title: str
    content_type: str
    access_tier: str
    created_at: datetime
    # the topic nodes (public system ids) a page needs to file the lesson under its chapter / lesson / Dạng
    curriculum_node_id: uuid.UUID | None = None
    primary_taxonomy_node_id: uuid.UUID | None = None


class PublishedContentPage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[PublishedContentEntry]
    next_cursor: str | None
    has_more: bool
    limit: int


@router.get("/content/published", response_model=PublishedContentPage)
async def get_published_content(
    request: Request,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    cursor: Annotated[str | None, Query(max_length=2048)] = None,
    content_type: Annotated[str | None, Query(max_length=40, pattern=r"^[A-Z_]+$")] = None,
) -> Any:
    """Every SYSTEM_PUBLIC item that is PUBLISHED, oldest first, as slug + title + topic node ids only (no blocks,
    no asset, no answer): what the Next.js sitemap and Server Components need. No login: it runs in the system
    tenant's RLS context, and the query asks for the system tenant's published public rows on top of that."""
    correlation_id = resolve_correlation_id(request.headers.get("x-correlation-id"))
    secret = get_settings().secret_key
    system = str(SYSTEM_PUBLIC_TENANT_ID)
    after: uuid.UUID | None = None
    if cursor is not None:
        try:
            decoded = decode_cursor(
                cursor,
                secret=secret,
                allowed_sort_fields=frozenset({_PUBLISHED_SORT}),
                expected_sort_field=_PUBLISHED_SORT,
                expected_direction="asc",
                tenant_id=system,
                route=PUBLISHED_LISTING_ROUTE,
            )
            after = uuid.UUID(decoded.tie_id)
        except (CursorError, ValueError) as exc:
            return _problem(PlatformErrorCode.VALIDATION_ERROR, str(exc), request, correlation_id)
    conditions = [
        ContentItem.tenant_id == SYSTEM_PUBLIC_TENANT_ID,
        ContentItem.visibility_scope == "SYSTEM_PUBLIC",
        ContentItem.publication_status == "PUBLISHED",
        ContentItem.current_version_id.is_not(None),
    ]
    if after is not None:
        conditions.append(ContentItem.id > after)
    if content_type is not None:
        conditions.append(ContentItem.content_type == content_type)
    query = (
        select(ContentItem, ContentVersion.title)
        .join(ContentVersion, ContentVersion.id == ContentItem.current_version_id)
        .where(and_(*conditions))
        .order_by(ContentItem.id)
        .limit(limit + 1)
    )
    async with tenant_transaction(SYSTEM_PUBLIC_TENANT_ID, role=DbRole.APP_RW) as session:
        rows = (await session.execute(query)).all()
    has_more = len(rows) > limit
    rows = rows[:limit]
    next_cursor = (
        encode_cursor(
            sort_field=_PUBLISHED_SORT,
            sort_value=str(rows[-1][0].id),
            tie_id=str(rows[-1][0].id),
            direction="asc",
            secret=secret,
            tenant_id=system,
            route=PUBLISHED_LISTING_ROUTE,
        )
        if has_more and rows
        else None
    )
    page = PublishedContentPage(
        items=[
            PublishedContentEntry(
                id=item.id,
                slug=item.slug,
                title=title,
                content_type=item.content_type,
                access_tier=item.access_tier,
                created_at=item.created_at,
                curriculum_node_id=item.curriculum_node_id,
                primary_taxonomy_node_id=item.primary_taxonomy_node_id,
            )
            for item, title in rows
        ],
        next_cursor=next_cursor,
        has_more=has_more,
        limit=limit,
    )
    return JSONResponse(
        content=page.model_dump(mode="json"),
        headers={"Cache-Control": "public, max-age=300", "X-Correlation-Id": correlation_id},
    )
