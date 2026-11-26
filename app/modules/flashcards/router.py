"""FastAPI /api/v1 routes for D04 Flashcards & Spaced Repetition (FSRS v5)."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Query, Request, Response, status
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import BaseModel, ConfigDict, Field

from app.config import get_settings
from app.modules.flashcards.internal.service import (
    FlashcardDeckView,
    FlashcardNotFoundError,
    FlashcardReviewView,
    FlashcardValidationError,
    NewFlashcardInput,
    RevisionScheduleItemView,
    create_flashcard_deck,
    get_revision_schedule,
    review_flashcard,
)
from app.modules.flashcards.internal.vocabulary import (
    CardInput,
    CardView,
    DeckDetailView,
    DeckSummaryView,
    FlashcardForbiddenError,
    add_card,
    delete_card,
    delete_deck,
    due_today,
    get_my_deck,
    get_public_deck,
    list_my_decks,
    list_public_decks,
    read_public_deck_for_copy,
    subscribe_public_deck,
    update_card,
)
from app.platform.auth_context import (
    ActorContext,
    AuthTokenError,
    TenantSpoofingError,
)
from app.platform.errors import PlatformErrorCode
from app.platform.http_auth import OptionalBearer, problem_json, verify_actor
from app.platform.models import SYSTEM_PUBLIC_TENANT_ID
from app.platform.pagination import resolve_correlation_id
from app.platform.tenancy import DbRole, tenant_transaction

router = APIRouter(prefix="/api/v1", tags=["flashcards"])



class FlashcardCreateItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    front_md: str = Field(min_length=1, max_length=10_000)
    back_md: str = Field(min_length=1, max_length=10_000)
    source_question_version_id: uuid.UUID | None = None


class CreateDeckRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=1, max_length=255)
    cards: list[FlashcardCreateItem] = Field(default_factory=list, max_length=100)


class ReviewFlashcardRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    rating: int = Field(ge=1, le=4)
    reviewed_at: datetime | None = None


class FlashcardResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    tenant_id: uuid.UUID
    deck_id: uuid.UUID
    front_md: str
    back_md: str
    source_question_version_id: uuid.UUID | None
    created_at: datetime


class FlashcardDeckResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    tenant_id: uuid.UUID
    membership_id: uuid.UUID
    title: str
    created_at: datetime
    cards: list[FlashcardResponse]


class FlashcardReviewResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schedule_id: uuid.UUID
    flashcard_id: uuid.UUID
    membership_id: uuid.UUID
    tenant_id: uuid.UUID
    rating: int
    scheduler_version: str
    stability: Decimal
    difficulty: Decimal
    retrievability: Decimal
    reps: int
    lapses: int
    interval_days: int
    last_review_at: datetime
    due_at: datetime
    next_review_date: date


class RevisionScheduleItemResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schedule_id: uuid.UUID
    flashcard_id: uuid.UUID
    deck_id: uuid.UUID
    deck_title: str
    front_md: str
    back_md: str
    scheduler_version: str
    stability: Decimal
    difficulty: Decimal
    retrievability: Decimal
    reps: int
    lapses: int
    last_review_at: datetime | None
    due_at: datetime
    next_review_date: date
    is_due: bool


class RevisionScheduleResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    timezone: str
    items: list[RevisionScheduleItemResponse]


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


def _serialize_deck(deck: FlashcardDeckView) -> FlashcardDeckResponse:
    return FlashcardDeckResponse(
        id=deck.id,
        tenant_id=deck.tenant_id,
        membership_id=deck.membership_id,
        title=deck.title,
        created_at=deck.created_at,
        cards=[
            FlashcardResponse(
                id=c.id,
                tenant_id=c.tenant_id,
                deck_id=c.deck_id,
                front_md=c.front_md,
                back_md=c.back_md,
                source_question_version_id=c.source_question_version_id,
                created_at=c.created_at,
            )
            for c in deck.cards
        ],
    )


def _serialize_review(res: FlashcardReviewView) -> FlashcardReviewResponse:
    return FlashcardReviewResponse(
        schedule_id=res.schedule_id,
        flashcard_id=res.flashcard_id,
        membership_id=res.membership_id,
        tenant_id=res.tenant_id,
        rating=res.rating,
        scheduler_version=res.scheduler_version,
        stability=res.stability,
        difficulty=res.difficulty,
        retrievability=res.retrievability,
        reps=res.reps,
        lapses=res.lapses,
        interval_days=res.interval_days,
        last_review_at=res.last_review_at,
        due_at=res.due_at,
        next_review_date=res.next_review_date,
    )


def _serialize_schedule_item(item: RevisionScheduleItemView) -> RevisionScheduleItemResponse:
    return RevisionScheduleItemResponse(
        schedule_id=item.schedule_id,
        flashcard_id=item.flashcard_id,
        deck_id=item.deck_id,
        deck_title=item.deck_title,
        front_md=item.front_md,
        back_md=item.back_md,
        scheduler_version=item.scheduler_version,
        stability=item.stability,
        difficulty=item.difficulty,
        retrievability=item.retrievability,
        reps=item.reps,
        lapses=item.lapses,
        last_review_at=item.last_review_at,
        due_at=item.due_at,
        next_review_date=item.next_review_date,
        is_due=item.is_due,
    )


@router.post("/flashcard-decks", response_model=FlashcardDeckResponse, status_code=status.HTTP_201_CREATED)
async def create_flashcard_deck_endpoint(
    payload: CreateDeckRequest,
    request: Request,
    credentials: OptionalBearer = None,
) -> JSONResponse:
    correlation_id = resolve_correlation_id(request.headers.get("X-Correlation-ID"))
    auth = _authenticate(request, credentials, correlation_id)
    if isinstance(auth, JSONResponse):
        return auth

    try:
        async with tenant_transaction(auth.tenant_id, role=DbRole.APP_RW) as session:
            deck = await create_flashcard_deck(
                session,
                tenant_id=auth.tenant_id,
                membership_id=auth.membership_id,
                title=payload.title,
                cards=[
                    NewFlashcardInput(
                        front_md=c.front_md,
                        back_md=c.back_md,
                        source_question_version_id=c.source_question_version_id,
                    )
                    for c in payload.cards
                ],
            )
    except FlashcardValidationError as exc:
        return _problem_response(
            code=PlatformErrorCode.VALIDATION_ERROR,
            detail=str(exc),
            status_code=422,
            instance=str(request.url.path),
            correlation_id=correlation_id,
        )

    return JSONResponse(
        status_code=status.HTTP_201_CREATED,
        content=jsonable_encoder(_serialize_deck(deck)),
        headers={"X-Correlation-ID": correlation_id},
    )


@router.post("/flashcards/{flashcard_id}/review", response_model=FlashcardReviewResponse)
async def review_flashcard_endpoint(
    flashcard_id: uuid.UUID,
    payload: ReviewFlashcardRequest,
    request: Request,
    credentials: OptionalBearer = None,
) -> JSONResponse:
    correlation_id = resolve_correlation_id(request.headers.get("X-Correlation-ID"))
    auth = _authenticate(request, credentials, correlation_id)
    if isinstance(auth, JSONResponse):
        return auth

    try:
        async with tenant_transaction(auth.tenant_id, role=DbRole.APP_RW) as session:
            reviewed = await review_flashcard(
                session,
                tenant_id=auth.tenant_id,
                membership_id=auth.membership_id,
                flashcard_id=flashcard_id,
                rating=payload.rating,
                reviewed_at=payload.reviewed_at,
            )
    except FlashcardNotFoundError as exc:
        return _problem_response(
            code=PlatformErrorCode.NOT_FOUND,
            detail=str(exc),
            status_code=404,
            instance=str(request.url.path),
            correlation_id=correlation_id,
        )
    except FlashcardValidationError as exc:
        return _problem_response(
            code=PlatformErrorCode.VALIDATION_ERROR,
            detail=str(exc),
            status_code=422,
            instance=str(request.url.path),
            correlation_id=correlation_id,
        )

    return JSONResponse(
        status_code=status.HTTP_200_OK,
        content=jsonable_encoder(_serialize_review(reviewed)),
        headers={"X-Correlation-ID": correlation_id},
    )


@router.get("/revision-schedule", response_model=RevisionScheduleResponse)
async def get_revision_schedule_endpoint(
    request: Request,
    due_only: Annotated[bool, Query()] = True,
    as_of: Annotated[datetime | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    credentials: OptionalBearer = None,
) -> JSONResponse:
    correlation_id = resolve_correlation_id(request.headers.get("X-Correlation-ID"))
    auth = _authenticate(request, credentials, correlation_id)
    if isinstance(auth, JSONResponse):
        return auth

    try:
        async with tenant_transaction(auth.tenant_id, role=DbRole.APP_RW) as session:
            items = await get_revision_schedule(
                session,
                tenant_id=auth.tenant_id,
                membership_id=auth.membership_id,
                due_only=due_only,
                as_of=as_of,
                limit=limit,
            )
    except FlashcardValidationError as exc:
        return _problem_response(
            code=PlatformErrorCode.VALIDATION_ERROR,
            detail=str(exc),
            status_code=422,
            instance=str(request.url.path),
            correlation_id=correlation_id,
        )

    return JSONResponse(
        status_code=status.HTTP_200_OK,
        content=jsonable_encoder(
            RevisionScheduleResponse(
                timezone="Asia/Ho_Chi_Minh",
                items=[_serialize_schedule_item(i) for i in items],
            )
        ),
        headers={"X-Correlation-ID": correlation_id},
    )


# --- GĐ 2A: vocabulary decks (public decks, own decks and cards, subscribe, today's queue) ------------------------

_PUBLIC_DECK_CACHE = {"Cache-Control": "public, max-age=300"}


class CardIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    front_md: str = Field(min_length=1, max_length=10_000)
    back_md: str = Field(min_length=1, max_length=10_000)
    headword: str | None = Field(default=None, max_length=120)
    part_of_speech: str | None = Field(default=None, max_length=30)
    cefr_level: str | None = Field(default=None, pattern=r"^[ABC][12]$")
    audio_asset_id: uuid.UUID | None = None
    # phonetic_ipa, meaning_vi, example_sentence, example_translation
    lexical: dict[str, str] = Field(default_factory=dict)

    def to_input(self) -> CardInput:
        return CardInput(
            front_md=self.front_md, back_md=self.back_md, headword=self.headword, part_of_speech=self.part_of_speech,
            cefr_level=self.cefr_level, audio_asset_id=self.audio_asset_id, lexical=self.lexical,
        )  # fmt: skip


class CardOut(BaseModel):
    id: uuid.UUID
    deck_id: uuid.UUID
    front_md: str
    back_md: str
    headword: str | None
    part_of_speech: str | None
    cefr_level: str | None
    audio_asset_id: uuid.UUID | None
    lexical: dict[str, str]
    created_at: datetime


class DeckSummaryOut(BaseModel):
    id: uuid.UUID
    title: str
    description: str | None
    visibility_scope: str
    access_tier: str
    pack_code: str | None
    source_deck_id: uuid.UUID | None
    card_count: int
    due_count: int
    created_at: datetime


class DeckDetailOut(BaseModel):
    deck: DeckSummaryOut
    cards: list[CardOut]
    preview_only: bool


class DeckListOut(BaseModel):
    items: list[DeckSummaryOut]


class SubscribeOut(BaseModel):
    deck: DeckSummaryOut
    created: bool


class DueCardOut(BaseModel):
    schedule_id: uuid.UUID
    card: CardOut
    deck_title: str
    reps: int
    lapses: int
    due_at: datetime
    is_new: bool


class DueQueueOut(BaseModel):
    timezone: str = "Asia/Ho_Chi_Minh"
    due_before: datetime
    due_count: int
    new_count: int
    items: list[DueCardOut]


def _card_out(c: CardView) -> CardOut:
    return CardOut(**{name: getattr(c, name) for name in CardOut.model_fields})


def _deck_out(d: DeckSummaryView) -> DeckSummaryOut:
    return DeckSummaryOut(**{name: getattr(d, name) for name in DeckSummaryOut.model_fields})


def _detail_out(d: DeckDetailView) -> DeckDetailOut:
    return DeckDetailOut(deck=_deck_out(d.deck), cards=[_card_out(c) for c in d.cards], preview_only=d.preview_only)


def _ok(
    model: BaseModel, correlation_id: str, *, status_code: int = 200, headers: dict[str, str] | None = None
) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content=jsonable_encoder(model),
        headers={**(headers or {}), "X-Correlation-ID": correlation_id},
    )


def _vocab_error(exc: Exception, request: Request, correlation_id: str) -> JSONResponse:
    if isinstance(exc, FlashcardNotFoundError):
        code, status_code = PlatformErrorCode.NOT_FOUND, 404
    elif isinstance(exc, FlashcardForbiddenError):
        code, status_code = PlatformErrorCode.FORBIDDEN, 403
    else:
        code, status_code = PlatformErrorCode.VALIDATION_ERROR, 422
    return _problem_response(
        code=code, detail=str(exc), status_code=status_code, instance=str(request.url.path),
        correlation_id=correlation_id,
    )  # fmt: skip


_VOCAB_ERRORS = (FlashcardNotFoundError, FlashcardForbiddenError, FlashcardValidationError)


@router.get("/flashcards/public-decks", response_model=DeckListOut)
async def list_public_decks_endpoint(
    request: Request, pack_code: Annotated[str | None, Query(max_length=60, pattern=r"^[A-Za-z0-9_]+$")] = None
) -> JSONResponse:
    """The public vocabulary decks (no sign-in, cacheable): EN_THPT, IELTS_ACADEMIC, TOEIC_LR ..."""
    correlation_id = resolve_correlation_id(request.headers.get("X-Correlation-ID"))
    async with tenant_transaction(SYSTEM_PUBLIC_TENANT_ID, role=DbRole.APP_RW) as session:
        decks = await list_public_decks(session, pack_code=pack_code)
    return _ok(DeckListOut(items=[_deck_out(d) for d in decks]), correlation_id, headers=_PUBLIC_DECK_CACHE)


@router.get("/flashcards/public-decks/{deck_id}", response_model=DeckDetailOut)
async def get_public_deck_endpoint(
    deck_id: uuid.UUID, request: Request, credentials: OptionalBearer = None
) -> JSONResponse:
    """A public deck and its cards. No sign-in needed for a FREE deck; a paid one shows a preview of 5 cards unless the
    signed-in caller's tier includes it."""
    correlation_id = resolve_correlation_id(request.headers.get("X-Correlation-ID"))
    tier = "FREE"
    if credentials is not None:
        auth = _authenticate(request, credentials, correlation_id)
        if isinstance(auth, ActorContext):
            tier = auth.entitlement_tier
    try:
        async with tenant_transaction(SYSTEM_PUBLIC_TENANT_ID, role=DbRole.APP_RW) as session:
            detail = await get_public_deck(session, deck_id, entitlement_tier=tier)
    except _VOCAB_ERRORS as exc:
        return _vocab_error(exc, request, correlation_id)
    headers = _PUBLIC_DECK_CACHE if credentials is None else {"Cache-Control": "private, no-store"}
    return _ok(_detail_out(detail), correlation_id, headers=headers)


@router.post("/flashcards/public-decks/{deck_id}/subscribe", response_model=SubscribeOut)
async def subscribe_public_deck_endpoint(
    deck_id: uuid.UUID, request: Request, credentials: OptionalBearer = None
) -> JSONResponse:
    """Copy a public deck into the caller's decks with every card due today: 201 the first time, 200 afterwards (the
    same copy). Read in the system tenant, written in the caller's (two short transactions)."""
    correlation_id = resolve_correlation_id(request.headers.get("X-Correlation-ID"))
    auth = _authenticate(request, credentials, correlation_id)
    if isinstance(auth, JSONResponse):
        return auth
    try:
        async with tenant_transaction(SYSTEM_PUBLIC_TENANT_ID, role=DbRole.APP_RW) as session:
            source = await read_public_deck_for_copy(session, deck_id)
        async with tenant_transaction(auth.tenant_id, role=DbRole.APP_RW) as session:
            deck, created = await subscribe_public_deck(
                session, source, tenant_id=auth.tenant_id, membership_id=auth.membership_id,
                entitlement_tier=auth.entitlement_tier,
            )  # fmt: skip
    except _VOCAB_ERRORS as exc:
        return _vocab_error(exc, request, correlation_id)
    return _ok(SubscribeOut(deck=_deck_out(deck), created=created), correlation_id, status_code=201 if created else 200)


@router.get("/flashcards/my-decks", response_model=DeckListOut)
async def list_my_decks_endpoint(request: Request, credentials: OptionalBearer = None) -> JSONResponse:
    correlation_id = resolve_correlation_id(request.headers.get("X-Correlation-ID"))
    auth = _authenticate(request, credentials, correlation_id)
    if isinstance(auth, JSONResponse):
        return auth
    async with tenant_transaction(auth.tenant_id, role=DbRole.APP_RW) as session:
        decks = await list_my_decks(session, tenant_id=auth.tenant_id, membership_id=auth.membership_id)
    return _ok(DeckListOut(items=[_deck_out(d) for d in decks]), correlation_id)


@router.get("/flashcards/my-decks/{deck_id}", response_model=DeckDetailOut)
async def get_my_deck_endpoint(
    deck_id: uuid.UUID, request: Request, credentials: OptionalBearer = None
) -> JSONResponse:
    correlation_id = resolve_correlation_id(request.headers.get("X-Correlation-ID"))
    auth = _authenticate(request, credentials, correlation_id)
    if isinstance(auth, JSONResponse):
        return auth
    try:
        async with tenant_transaction(auth.tenant_id, role=DbRole.APP_RW) as session:
            detail = await get_my_deck(session, deck_id, tenant_id=auth.tenant_id, membership_id=auth.membership_id)
    except _VOCAB_ERRORS as exc:
        return _vocab_error(exc, request, correlation_id)
    return _ok(_detail_out(detail), correlation_id)


@router.delete("/flashcards/my-decks/{deck_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_my_deck_endpoint(deck_id: uuid.UUID, request: Request, credentials: OptionalBearer = None) -> Response:
    correlation_id = resolve_correlation_id(request.headers.get("X-Correlation-ID"))
    auth = _authenticate(request, credentials, correlation_id)
    if isinstance(auth, JSONResponse):
        return auth
    try:
        async with tenant_transaction(auth.tenant_id, role=DbRole.APP_RW) as session:
            await delete_deck(session, deck_id, tenant_id=auth.tenant_id, membership_id=auth.membership_id)
    except _VOCAB_ERRORS as exc:
        return _vocab_error(exc, request, correlation_id)
    return Response(status_code=204, headers={"X-Correlation-ID": correlation_id})


@router.post("/flashcards/my-decks/{deck_id}/cards", response_model=CardOut, status_code=status.HTTP_201_CREATED)
async def add_card_endpoint(
    deck_id: uuid.UUID, payload: CardIn, request: Request, credentials: OptionalBearer = None
) -> JSONResponse:
    correlation_id = resolve_correlation_id(request.headers.get("X-Correlation-ID"))
    auth = _authenticate(request, credentials, correlation_id)
    if isinstance(auth, JSONResponse):
        return auth
    try:
        async with tenant_transaction(auth.tenant_id, role=DbRole.APP_RW) as session:
            card = await add_card(
                session, deck_id, payload.to_input(), tenant_id=auth.tenant_id, membership_id=auth.membership_id
            )
    except _VOCAB_ERRORS as exc:
        return _vocab_error(exc, request, correlation_id)
    return _ok(_card_out(card), correlation_id, status_code=201)


@router.put("/flashcards/cards/{card_id}", response_model=CardOut)
async def update_card_endpoint(
    card_id: uuid.UUID, payload: CardIn, request: Request, credentials: OptionalBearer = None
) -> JSONResponse:
    correlation_id = resolve_correlation_id(request.headers.get("X-Correlation-ID"))
    auth = _authenticate(request, credentials, correlation_id)
    if isinstance(auth, JSONResponse):
        return auth
    try:
        async with tenant_transaction(auth.tenant_id, role=DbRole.APP_RW) as session:
            card = await update_card(
                session, card_id, payload.to_input(), tenant_id=auth.tenant_id, membership_id=auth.membership_id
            )
    except _VOCAB_ERRORS as exc:
        return _vocab_error(exc, request, correlation_id)
    return _ok(_card_out(card), correlation_id)


@router.delete("/flashcards/cards/{card_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_card_endpoint(card_id: uuid.UUID, request: Request, credentials: OptionalBearer = None) -> Response:
    correlation_id = resolve_correlation_id(request.headers.get("X-Correlation-ID"))
    auth = _authenticate(request, credentials, correlation_id)
    if isinstance(auth, JSONResponse):
        return auth
    try:
        async with tenant_transaction(auth.tenant_id, role=DbRole.APP_RW) as session:
            await delete_card(session, card_id, tenant_id=auth.tenant_id, membership_id=auth.membership_id)
    except _VOCAB_ERRORS as exc:
        return _vocab_error(exc, request, correlation_id)
    return Response(status_code=204, headers={"X-Correlation-ID": correlation_id})


@router.get("/flashcards/due-today", response_model=DueQueueOut)
async def due_today_endpoint(
    request: Request,
    deck_id: Annotated[uuid.UUID | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    credentials: OptionalBearer = None,
) -> JSONResponse:
    """Today's review queue (overdue first, then new cards); rate each with POST /flashcards/{id}/review (FSRS v5)."""
    correlation_id = resolve_correlation_id(request.headers.get("X-Correlation-ID"))
    auth = _authenticate(request, credentials, correlation_id)
    if isinstance(auth, JSONResponse):
        return auth
    try:
        async with tenant_transaction(auth.tenant_id, role=DbRole.APP_RW) as session:
            queue = await due_today(
                session, tenant_id=auth.tenant_id, membership_id=auth.membership_id, deck_id=deck_id, limit=limit
            )
    except _VOCAB_ERRORS as exc:
        return _vocab_error(exc, request, correlation_id)
    items = [
        DueCardOut(
            schedule_id=i.schedule_id, card=_card_out(i.card), deck_title=i.deck_title, reps=i.reps,
            lapses=i.lapses, due_at=i.due_at, is_new=i.is_new,
        )  # fmt: skip
        for i in queue.items
    ]
    return _ok(
        DueQueueOut(due_before=queue.as_of, due_count=queue.due_count, new_count=queue.new_count, items=items),
        correlation_id,
    )
