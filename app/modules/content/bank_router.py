"""FastAPI routes of the content bank (/studio/content): list, statistics, detail with versions, in-place edit of a
draft version, approve & publish. The same shape as the question bank, for the same editors.

Included by `router.py` AFTER its `/content/published` and `/content/by-slug/...` routes: `/content/{content_id}`
would otherwise read "published" as a UUID (a 422).
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.modules.authoring.public import (
    collect_asset_references,
    load_asset_catalog,
    materialize_version_blocks,
    validate_content_version,
)
from app.modules.content.internal.bank import (
    ContentBankEntry,
    content_bank_counts,
    get_content_bank_detail,
    list_content_bank,
    mark_content_verified,
    republish_current_version,
    set_content_topic,
)
from app.modules.content.internal.models import CLEARED_RIGHTS
from app.modules.content.internal.service import (
    ContentConflictError,
    ContentNotFoundError,
    ContentValidationFailedError,
    PublishGateBlockedError,
    blocks_from_json,
    get_content_version,
    publish_version,
    set_draft_version_blocks,
)
from app.modules.content.internal.versioning import ContentVersionState
from app.modules.content.router import (
    BlockIn,
    ContentItemResponse,
    ContentVersionResponse,
    _authenticate,
    _drafts,
    _item_response,
    _problem,
    _version_response,
)
from app.modules.review.public import (
    ReviewConflictError,
    ReviewDecisionType,
    ReviewEntityType,
    create_review_task,
    decide_review_task,
)
from app.platform.errors import PlatformErrorCode
from app.platform.http_auth import OptionalBearer
from app.platform.pagination import CursorError
from app.platform.tenancy import DbRole, tenant_transaction

bank_router = APIRouter(prefix="/api/v1", tags=["content-bank"])

ADMIN_ROLES = frozenset({"ADMIN", "PLATFORM_ADMIN", "SUPER_ADMIN", "TENANT_ADMIN"})
BankPublicationStatus = Literal["DRAFT", "READY", "PUBLISHED", "ARCHIVED", "TAKEN_DOWN"]
BankVerificationStatus = Literal["UNCHECKED", "AUTO_VERIFIED", "VERIFIED", "DISPUTED", "REJECTED"]
BankContentType = Literal["ARTICLE", "LESSON", "VIDEO", "DOCUMENT", "FLASHCARD_SET", "VOCABULARY_SET"]


class ContentBankItemResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    item: ContentItemResponse
    taxonomy_code_path: str | None
    version_id: uuid.UUID
    version_no: int
    title: str
    summary_md: str | None
    status: str
    is_immutable: bool
    block_count: int
    blocks_preview: list[dict[str, Any]]


class ContentBankListResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[ContentBankItemResponse]
    next_cursor: str | None
    has_more: bool
    limit: int


class ContentVersionSummaryResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    version_no: int
    title: str
    status: str
    is_immutable: bool
    created_at: datetime


class ContentBankDetailResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    item: ContentItemResponse
    taxonomy_code_path: str | None
    shown_version: ContentVersionResponse
    versions: list[ContentVersionSummaryResponse]
    can_edit: bool  # the caller's own tenant's item (a system item seen from a school is read only)


class ContentTopicCountResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    taxonomy_node_id: uuid.UUID | None
    code_path: str | None
    content_type: str
    publication_status: str
    available: int


class ApproveAndPublishRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # left out: the item's own rights when already cleared, else ALLOWED_DERIVATIVE
    rights_status: Literal["OWNED", "LICENSED", "ALLOWED_DERIVATIVE"] | None = None
    publish: bool = True
    reason: str = Field(default="Duyệt & Mở quyền từ Ngân hàng học liệu", min_length=3, max_length=2000)


class ApproveAndPublishResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    item: ContentItemResponse
    published_version_id: uuid.UUID | None


class PatchVersionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str | None = Field(default=None, min_length=1, max_length=500)
    summary_md: str | None = Field(default=None, max_length=100_000)
    blocks: list[BlockIn] = Field(max_length=500)


async def _record_approval(
    session: AsyncSession, *, tenant_id: uuid.UUID, reviewer_id: uuid.UUID, version_id: uuid.UUID, reason: str
) -> None:
    """The reviewer's APPROVE on the version, in the A09 review log (a CONTENT_VERSION task, opened if needed)."""
    task_id = await session.scalar(
        text(
            "SELECT id FROM review_tasks WHERE tenant_id = :t AND entity_type = :e AND entity_id = :v "
            "AND status IN ('OPEN', 'IN_REVIEW') LIMIT 1"
        ),
        {"t": tenant_id, "e": ReviewEntityType.CONTENT_VERSION.value, "v": version_id},
    )
    if task_id is None:
        task = await create_review_task(
            session, tenant_id=tenant_id, entity_type=ReviewEntityType.CONTENT_VERSION.value, entity_id=version_id,
            queue_name="CONTENT_BANK",
        )  # fmt: skip
        task_id = task.id
    await decide_review_task(
        session, task_id, tenant_id=tenant_id, reviewer_id=reviewer_id,
        decision=ReviewDecisionType.APPROVE.value, reason=reason.strip(),
    )  # fmt: skip


def _bank_item_response(entry: ContentBankEntry) -> ContentBankItemResponse:
    return ContentBankItemResponse(
        item=_item_response(entry.item),
        taxonomy_code_path=entry.taxonomy_code_path,
        version_id=entry.version.id,
        version_no=entry.version.version_no,
        title=entry.version.title,
        summary_md=entry.version.summary_md,
        status=entry.version.status,
        is_immutable=entry.version.is_immutable,
        block_count=entry.block_count,
        blocks_preview=entry.blocks_preview(),
    )


@bank_router.get("/content", response_model=ContentBankListResponse)
async def get_content_bank(
    request: Request,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    cursor: Annotated[str | None, Query(max_length=2048)] = None,
    content_type: Annotated[BankContentType | None, Query()] = None,
    publication_status: Annotated[BankPublicationStatus | None, Query()] = None,
    verification_status: Annotated[BankVerificationStatus | None, Query()] = None,
    primary_taxonomy_node_id: Annotated[uuid.UUID | None, Query(description="this node and all under it")] = None,
    taxonomy_code_prefix: Annotated[
        str | None, Query(max_length=255, pattern=r"^[A-Za-z0-9_]+(?:\.[A-Za-z0-9_]+)*$")
    ] = None,
    q: Annotated[str | None, Query(max_length=200, description="text in the title, the slug or the summary")] = None,
    credentials: OptionalBearer = None,
) -> Any:
    """The content bank of the tenant and the system material, newest first, with a preview of the first blocks."""
    actor, correlation_id, err = _authenticate(request, credentials)
    if err is not None:
        return err
    assert actor is not None
    try:
        async with tenant_transaction(actor.tenant_id, role=DbRole.APP_RW) as session:
            page = await list_content_bank(
                session,
                tenant_id=actor.tenant_id,
                cursor_secret=get_settings().secret_key,
                limit=limit,
                cursor=cursor,
                content_type=content_type,
                publication_status=publication_status,
                verification_status=verification_status,
                primary_taxonomy_node_id=primary_taxonomy_node_id,
                taxonomy_code_prefix=taxonomy_code_prefix,
                q=q,
            )
    except (CursorError, ValueError) as exc:
        return _problem(PlatformErrorCode.VALIDATION_ERROR, str(exc), request, correlation_id)
    return ContentBankListResponse(
        items=[_bank_item_response(e) for e in page.items],
        next_cursor=page.next_cursor,
        has_more=page.has_more,
        limit=page.limit,
    )


@bank_router.get("/content/stats", response_model=list[ContentTopicCountResponse])
async def get_content_bank_stats(request: Request, credentials: OptionalBearer = None) -> Any:
    """How many items each topic holds, by type and publication status (the client sums them up the tree)."""
    actor, _correlation_id, err = _authenticate(request, credentials)
    if err is not None:
        return err
    assert actor is not None
    async with tenant_transaction(actor.tenant_id, role=DbRole.APP_RW) as session:
        counts = await content_bank_counts(session, tenant_id=actor.tenant_id)
    return [
        ContentTopicCountResponse(
            taxonomy_node_id=c.taxonomy_node_id,
            code_path=c.code_path,
            content_type=c.content_type,
            publication_status=c.publication_status,
            available=c.available,
        )
        for c in counts
    ]


@bank_router.get("/content/{content_id}", response_model=ContentBankDetailResponse)
async def get_content_bank_item(
    content_id: uuid.UUID,
    request: Request,
    version_id: Annotated[uuid.UUID | None, Query()] = None,
    credentials: OptionalBearer = None,
) -> Any:
    """An item, the version asked for (else its newest) with all its blocks, and the list of its versions."""
    actor, correlation_id, err = _authenticate(request, credentials)
    if err is not None:
        return err
    assert actor is not None
    try:
        async with tenant_transaction(actor.tenant_id, role=DbRole.APP_RW) as session:
            detail = await get_content_bank_detail(
                session, content_id, tenant_id=actor.tenant_id, version_id=version_id
            )
    except ContentNotFoundError as exc:
        return _problem(PlatformErrorCode.NOT_FOUND, str(exc), request, correlation_id)
    return ContentBankDetailResponse(
        item=_item_response(detail.entry.item),
        taxonomy_code_path=detail.entry.taxonomy_code_path,
        shown_version=_version_response(detail.shown),
        versions=[
            ContentVersionSummaryResponse(
                id=v.id, version_no=v.version_no, title=v.title, status=v.status, is_immutable=v.is_immutable,
                created_at=v.created_at,
            )
            for v in detail.versions
        ],  # fmt: skip
        can_edit=detail.entry.item.tenant_id == actor.tenant_id,
    )


@bank_router.patch("/content-versions/{version_id}", response_model=ContentVersionResponse)
async def patch_content_version(
    version_id: uuid.UUID, body: PatchVersionRequest, request: Request, credentials: OptionalBearer = None
) -> Any:
    """Edit a DRAFT version in place (title, summary, blocks); a published one is frozen: fork it instead (409)."""
    actor, correlation_id, err = _authenticate(request, credentials)
    if err is not None:
        return err
    assert actor is not None
    try:
        async with tenant_transaction(actor.tenant_id, role=DbRole.APP_RW) as session:
            existing = await get_content_version(session, version_id)
            if existing is None or existing.tenant_id != actor.tenant_id:
                raise ContentNotFoundError("content version not found")
            version = await set_draft_version_blocks(
                session, version_id, _drafts(body.blocks) or (), title=body.title, summary_md=body.summary_md
            )
    except ContentNotFoundError as exc:
        return _problem(PlatformErrorCode.NOT_FOUND, str(exc), request, correlation_id)
    except ContentConflictError as exc:
        return _problem(PlatformErrorCode.VALIDATION_ERROR, str(exc), request, correlation_id, status_override=409)
    return _version_response(version)


@bank_router.post("/content/{content_id}/approve-and-publish", response_model=ApproveAndPublishResponse)
async def post_approve_and_publish_content(
    content_id: uuid.UUID, body: ApproveAndPublishRequest, request: Request, credentials: OptionalBearer = None
) -> Any:
    """The bank's approve and publish buttons: an administrator marks the item VERIFIED with cleared rights
    (SYSTEM_PUBLIC in the system tenant) and, with `publish`, validates (B02) and publishes its newest version.
    All or nothing: a version the Block Studio rejects leaves the item as it was."""
    actor, correlation_id, err = _authenticate(request, credentials)
    if err is not None:
        return err
    assert actor is not None
    if not ({r.upper() for r in actor.roles} & ADMIN_ROLES):
        return _problem(PlatformErrorCode.FORBIDDEN, "an administrator role is required", request, correlation_id)
    published_version_id: uuid.UUID | None = None
    try:
        async with tenant_transaction(actor.tenant_id, role=DbRole.APP_RW) as session:
            before = await get_content_bank_detail(session, content_id, tenant_id=actor.tenant_id)
            if before.entry.item.tenant_id != actor.tenant_id:
                raise ContentNotFoundError("content item not found")
            current_rights = before.entry.item.rights_status
            rights = body.rights_status or (
                current_rights if current_rights in CLEARED_RIGHTS else "ALLOWED_DERIVATIVE"
            )
            newest = before.versions[-1]
            await _record_approval(
                session, tenant_id=actor.tenant_id, reviewer_id=actor.user_id, version_id=newest.id,
                reason=body.reason,
            )  # fmt: skip
            item = await mark_content_verified(session, content_id, tenant_id=actor.tenant_id, rights_status=rights)
            if body.publish and newest.status == "DRAFT" and not newest.is_immutable:
                blocks = blocks_from_json(newest.blocks)
                catalog = await load_asset_catalog(session, collect_asset_references(blocks))

                def validator(state: ContentVersionState) -> Any:
                    return validate_content_version(state, asset_catalog=catalog)

                own = [uuid.UUID(k) for k, entry in catalog.items() if entry.tenant_id == str(actor.tenant_id)]
                # the blocks as rows before the freeze (trg_freeze_content_blocks refuses them afterwards)
                await materialize_version_blocks(
                    session, tenant_id=actor.tenant_id, version_id=newest.id, blocks=blocks
                )
                result = await publish_version(
                    session, newest.id, published_by=actor.user_id, validator=validator, own_asset_ids=own,
                    correlation_id=correlation_id,
                )  # fmt: skip
                item, published_version_id = result.item, result.version.id
            elif body.publish and item.publication_status != "PUBLISHED":
                item = await republish_current_version(session, content_id)
                published_version_id = item.current_version_id
    except ContentNotFoundError as exc:
        return _problem(PlatformErrorCode.NOT_FOUND, str(exc), request, correlation_id)
    except (ContentConflictError, ReviewConflictError) as exc:
        return _problem(PlatformErrorCode.VALIDATION_ERROR, str(exc), request, correlation_id, status_override=409)
    except (ContentValidationFailedError, PublishGateBlockedError) as exc:
        return _problem(PlatformErrorCode.PUBLISH_GATE_BLOCKED, str(exc), request, correlation_id)
    except ValueError as exc:
        return _problem(PlatformErrorCode.VALIDATION_ERROR, str(exc), request, correlation_id)
    return ApproveAndPublishResponse(item=_item_response(item), published_version_id=published_version_id)


class SetTopicRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    primary_taxonomy_node_id: uuid.UUID | None


@bank_router.patch("/content/{content_id}/topic", response_model=ContentItemResponse)
async def patch_content_topic(
    content_id: uuid.UUID, body: SetTopicRequest, request: Request, credentials: OptionalBearer = None
) -> Any:
    """Move an item to another topic (Môn / Chương / Bài / Dạng) of the taxonomy."""
    actor, correlation_id, err = _authenticate(request, credentials)
    if err is not None:
        return err
    assert actor is not None
    try:
        async with tenant_transaction(actor.tenant_id, role=DbRole.APP_RW) as session:
            item = await set_content_topic(
                session, content_id, tenant_id=actor.tenant_id, taxonomy_node_id=body.primary_taxonomy_node_id
            )
    except ContentNotFoundError as exc:
        return _problem(PlatformErrorCode.NOT_FOUND, str(exc), request, correlation_id)
    return _item_response(item)
