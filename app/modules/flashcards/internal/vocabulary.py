"""GĐ 2A — D04 vocabulary: public decks of the system tenant, a learner's own decks and cards (CRUD), subscribing to
a public deck, and today's review queue (FSRS v5 in `fsrs.py`, applied by `service.review_flashcard`).

A public deck lives in the system tenant (`visibility_scope = 'SYSTEM_PUBLIC'`, no owner). A learner subscribes by
COPY: the deck and its cards are copied into the learner's tenant (`source_deck_id` names the original, at most one
copy per learner) with a schedule per card due now. `revision_schedules` keeps its composite tenant FK and no hybrid
RLS policy is needed; a copy does not follow later edits of the original. Reads of public decks run in the system
tenant's transaction (the caller passes it), writes in the learner's.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, time, timedelta
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.flashcards.internal.fsrs import SCHEDULER_VERSION, VN_TZ
from app.modules.flashcards.internal.models import CEFR_LEVELS, Flashcard, FlashcardDeck, RevisionSchedule
from app.modules.flashcards.internal.service import FlashcardNotFoundError, FlashcardValidationError
from app.platform.models import SYSTEM_PUBLIC_TENANT_ID

PUBLIC = "SYSTEM_PUBLIC"
PRIVATE = "TENANT_PRIVATE"
MAX_CARDS_PER_DECK = 2000
# cards made in one transaction share `created_at` (NOW() is the transaction's time): a word list is read A to Z,
# then by creation, then by id, so the order never changes between two reads
CARD_ORDER = (func.lower(Flashcard.headword).asc().nulls_last(), Flashcard.created_at, Flashcard.id)
LEXICAL_KEYS = ("phonetic_ipa", "meaning_vi", "example_sentence", "example_translation")
_TIER_RANK = {"FREE": 0, "STUDENT_PRO": 1, "TEACHER_PRO": 1, "SCHOOL_ENTERPRISE": 2}


class FlashcardForbiddenError(PermissionError):
    """The deck is not the caller's to change, or needs a higher subscription tier."""


@dataclass(frozen=True)
class CardInput:
    """A card: its two faces and, for a word, the vocabulary fields."""

    front_md: str
    back_md: str
    headword: str | None = None
    part_of_speech: str | None = None
    cefr_level: str | None = None
    audio_asset_id: uuid.UUID | None = None
    lexical: Mapping[str, Any] = field(default_factory=dict)  # phonetic_ipa, meaning_vi, example_sentence, ...


@dataclass(frozen=True)
class CardView:
    id: uuid.UUID
    deck_id: uuid.UUID
    front_md: str
    back_md: str
    headword: str | None
    part_of_speech: str | None
    cefr_level: str | None
    audio_asset_id: uuid.UUID | None
    lexical: dict[str, Any]
    created_at: datetime


@dataclass(frozen=True)
class DeckSummaryView:
    id: uuid.UUID
    title: str
    description: str | None
    visibility_scope: str
    access_tier: str
    pack_code: str | None
    source_deck_id: uuid.UUID | None
    card_count: int
    due_count: int  # the caller's cards due by the end of today (0 for a public deck)
    created_at: datetime


@dataclass(frozen=True)
class DeckDetailView:
    deck: DeckSummaryView
    cards: tuple[CardView, ...]
    preview_only: bool = False  # a paid public deck shown to a visitor: a few cards only


@dataclass(frozen=True)
class DueCardView:
    schedule_id: uuid.UUID
    card: CardView
    deck_title: str
    reps: int
    lapses: int
    due_at: datetime
    is_new: bool


@dataclass(frozen=True)
class DueQueueView:
    as_of: datetime
    due_count: int
    new_count: int
    items: tuple[DueCardView, ...]


# --- validation --------------------------------------------------------------------------------------------------


def _clean_text(value: str | None, *, name: str, limit: int, required: bool = False) -> str | None:
    cleaned = (value or "").strip()
    if required and not cleaned:
        raise FlashcardValidationError(f"{name} must not be blank")
    if len(cleaned) > limit:
        raise FlashcardValidationError(f"{name} is longer than {limit} characters")
    return cleaned or None


def clean_card(card: CardInput) -> dict[str, Any]:
    """The column values of a card, validated: both faces, a known CEFR level, lexical fields as short texts."""
    cefr = (card.cefr_level or "").strip().upper() or None
    if cefr is not None and cefr not in CEFR_LEVELS:
        raise FlashcardValidationError(f"cefr_level must be one of {CEFR_LEVELS}")
    unknown = set(card.lexical) - set(LEXICAL_KEYS)
    if unknown:
        raise FlashcardValidationError(f"unknown lexical fields {sorted(unknown)}; allowed {LEXICAL_KEYS}")
    lexical: dict[str, str] = {}
    for key in LEXICAL_KEYS:
        value = card.lexical.get(key)
        if value is None:
            continue
        if not isinstance(value, str):
            raise FlashcardValidationError(f"{key} must be a text")
        if value.strip():
            lexical[key] = _clean_text(value, name=key, limit=1000) or ""
    return {
        "front_md": _clean_text(card.front_md, name="front_md", limit=10_000, required=True),
        "back_md": _clean_text(card.back_md, name="back_md", limit=10_000, required=True),
        "headword": _clean_text(card.headword, name="headword", limit=120),
        "part_of_speech": _clean_text(card.part_of_speech, name="part_of_speech", limit=30),
        "cefr_level": cefr,
        "audio_asset_id": card.audio_asset_id,
        "lexical_json": lexical,
    }


def _card_view(card: Flashcard) -> CardView:
    return CardView(
        id=card.id, deck_id=card.deck_id, front_md=card.front_md, back_md=card.back_md, headword=card.headword,
        part_of_speech=card.part_of_speech, cefr_level=card.cefr_level, audio_asset_id=card.audio_asset_id,
        lexical=dict(card.lexical_json or {}), created_at=card.created_at,
    )  # fmt: skip


def end_of_today_vn(as_of: datetime | None = None) -> datetime:
    """The end of the learner's day (Asia/Ho_Chi_Minh) of `as_of`: "due today" means due before it."""
    now = (as_of or datetime.now(UTC)).astimezone(VN_TZ)
    return datetime.combine(now.date() + timedelta(days=1), time.min, tzinfo=VN_TZ)


def tier_allows(entitlement_tier: str, access_tier: str) -> bool:
    return _TIER_RANK.get(entitlement_tier.upper(), 0) >= _TIER_RANK.get(access_tier.upper(), 99)


# --- reads ----------------------------------------------------------------------------------------------------------


async def _summaries(
    session: AsyncSession, decks: Sequence[FlashcardDeck], *, membership_id: uuid.UUID | None, as_of: datetime | None
) -> list[DeckSummaryView]:
    ids = [d.id for d in decks]
    counts: dict[uuid.UUID, int] = {}
    due: dict[uuid.UUID, int] = {}
    if ids:
        counts = dict(
            (
                await session.execute(
                    select(Flashcard.deck_id, func.count())
                    .where(Flashcard.deck_id.in_(ids))
                    .group_by(Flashcard.deck_id)
                )
            ).all()
        )
        if membership_id is not None:
            due = dict(
                (
                    await session.execute(
                        select(Flashcard.deck_id, func.count())
                        .join(RevisionSchedule, RevisionSchedule.flashcard_id == Flashcard.id)
                        .where(
                            Flashcard.deck_id.in_(ids),
                            RevisionSchedule.membership_id == membership_id,
                            RevisionSchedule.due_at < end_of_today_vn(as_of),
                        )
                        .group_by(Flashcard.deck_id)
                    )
                ).all()
            )
    return [
        DeckSummaryView(
            id=d.id, title=d.title, description=d.description, visibility_scope=d.visibility_scope,
            access_tier=d.access_tier, pack_code=d.pack_code, source_deck_id=d.source_deck_id,
            card_count=counts.get(d.id, 0), due_count=due.get(d.id, 0), created_at=d.created_at,
        )  # fmt: skip
        for d in decks
    ]


async def list_public_decks(session: AsyncSession, *, pack_code: str | None = None) -> list[DeckSummaryView]:
    """The public decks (run in the system tenant's transaction), by pack then title."""
    stmt = select(FlashcardDeck).where(
        FlashcardDeck.tenant_id == SYSTEM_PUBLIC_TENANT_ID, FlashcardDeck.visibility_scope == PUBLIC
    )
    if pack_code:
        stmt = stmt.where(FlashcardDeck.pack_code == pack_code.strip().upper())
    decks = (await session.execute(stmt.order_by(FlashcardDeck.pack_code, FlashcardDeck.title))).scalars().all()
    return await _summaries(session, decks, membership_id=None, as_of=None)


async def get_public_deck(
    session: AsyncSession, deck_id: uuid.UUID, *, entitlement_tier: str = "FREE", preview_cards: int = 5
) -> DeckDetailView:
    """A public deck and its cards (system tenant transaction); a paid deck shows `preview_cards` cards to a caller
    whose tier does not include it."""
    deck = await session.scalar(
        select(FlashcardDeck).where(
            FlashcardDeck.id == deck_id,
            FlashcardDeck.tenant_id == SYSTEM_PUBLIC_TENANT_ID,
            FlashcardDeck.visibility_scope == PUBLIC,
        )
    )
    if deck is None:
        raise FlashcardNotFoundError(f"public deck {deck_id} not found")
    preview = not tier_allows(entitlement_tier, deck.access_tier)
    stmt = select(Flashcard).where(Flashcard.deck_id == deck.id).order_by(*CARD_ORDER)
    if preview:
        stmt = stmt.limit(preview_cards)
    cards = (await session.execute(stmt)).scalars().all()
    (summary,) = await _summaries(session, [deck], membership_id=None, as_of=None)
    return DeckDetailView(summary, tuple(_card_view(c) for c in cards), preview_only=preview)


async def _own_deck(
    session: AsyncSession, deck_id: uuid.UUID, *, tenant_id: uuid.UUID, membership_id: uuid.UUID
) -> FlashcardDeck:
    deck = await session.scalar(
        select(FlashcardDeck).where(FlashcardDeck.id == deck_id, FlashcardDeck.tenant_id == tenant_id)
    )
    if deck is None or deck.membership_id != membership_id:
        raise FlashcardNotFoundError(f"deck {deck_id} not found")  # another learner's deck: the same 404
    return deck


async def list_my_decks(
    session: AsyncSession, *, tenant_id: uuid.UUID, membership_id: uuid.UUID, as_of: datetime | None = None
) -> list[DeckSummaryView]:
    decks = (
        await session.execute(
            select(FlashcardDeck)
            .where(FlashcardDeck.tenant_id == tenant_id, FlashcardDeck.membership_id == membership_id)
            .order_by(FlashcardDeck.created_at.desc())
        )
    ).scalars().all()
    return await _summaries(session, decks, membership_id=membership_id, as_of=as_of)


async def get_my_deck(
    session: AsyncSession, deck_id: uuid.UUID, *, tenant_id: uuid.UUID, membership_id: uuid.UUID
) -> DeckDetailView:
    deck = await _own_deck(session, deck_id, tenant_id=tenant_id, membership_id=membership_id)
    cards = (
        await session.execute(
            select(Flashcard).where(Flashcard.deck_id == deck.id).order_by(*CARD_ORDER)
        )
    ).scalars().all()
    (summary,) = await _summaries(session, [deck], membership_id=membership_id, as_of=None)
    return DeckDetailView(summary, tuple(_card_view(c) for c in cards))


# --- writes (the learner's own decks) -----------------------------------------------------------------------------


async def add_card(
    session: AsyncSession, deck_id: uuid.UUID, card: CardInput, *, tenant_id: uuid.UUID, membership_id: uuid.UUID
) -> CardView:
    """A new card in one of the caller's decks, scheduled for today."""
    deck = await _own_deck(session, deck_id, tenant_id=tenant_id, membership_id=membership_id)
    count = await session.scalar(select(func.count()).select_from(Flashcard).where(Flashcard.deck_id == deck.id))
    if (count or 0) >= MAX_CARDS_PER_DECK:
        raise FlashcardValidationError(f"a deck holds at most {MAX_CARDS_PER_DECK} cards")
    row = Flashcard(tenant_id=tenant_id, deck_id=deck.id, **clean_card(card))
    session.add(row)
    await session.flush()
    session.add(
        RevisionSchedule(
            tenant_id=tenant_id, membership_id=membership_id, flashcard_id=row.id,
            scheduler_version=SCHEDULER_VERSION, due_at=datetime.now(UTC),
        )  # fmt: skip
    )
    await session.flush()
    await session.refresh(row)
    return _card_view(row)


async def _own_card(
    session: AsyncSession, card_id: uuid.UUID, *, tenant_id: uuid.UUID, membership_id: uuid.UUID
) -> Flashcard:
    found = (
        await session.execute(
            select(Flashcard, FlashcardDeck)
            .join(FlashcardDeck, FlashcardDeck.id == Flashcard.deck_id)
            .where(Flashcard.id == card_id, Flashcard.tenant_id == tenant_id)
        )
    ).first()
    if found is None or found[1].membership_id != membership_id:
        raise FlashcardNotFoundError(f"flashcard {card_id} not found")
    return found[0]


async def update_card(
    session: AsyncSession, card_id: uuid.UUID, card: CardInput, *, tenant_id: uuid.UUID, membership_id: uuid.UUID
) -> CardView:
    """Replace a card's content; its review history (schedule) is kept."""
    row = await _own_card(session, card_id, tenant_id=tenant_id, membership_id=membership_id)
    for name, value in clean_card(card).items():
        setattr(row, name, value)
    await session.flush()
    return _card_view(row)


async def delete_card(
    session: AsyncSession, card_id: uuid.UUID, *, tenant_id: uuid.UUID, membership_id: uuid.UUID
) -> None:
    row = await _own_card(session, card_id, tenant_id=tenant_id, membership_id=membership_id)
    await session.execute(delete(Flashcard).where(Flashcard.id == row.id))  # its schedules cascade


async def delete_deck(
    session: AsyncSession, deck_id: uuid.UUID, *, tenant_id: uuid.UUID, membership_id: uuid.UUID
) -> None:
    deck = await _own_deck(session, deck_id, tenant_id=tenant_id, membership_id=membership_id)
    await session.execute(delete(FlashcardDeck).where(FlashcardDeck.id == deck.id))  # cards, schedules cascade


# --- subscribe to a public deck (copy) -----------------------------------------------------------------------------


@dataclass(frozen=True)
class PublicDeckCopy:
    """What is copied of a public deck, read in the system tenant's transaction."""

    id: uuid.UUID
    title: str
    description: str | None
    access_tier: str
    pack_code: str | None
    cards: tuple[CardInput, ...]


async def read_public_deck_for_copy(session: AsyncSession, deck_id: uuid.UUID) -> PublicDeckCopy:
    deck = await session.scalar(
        select(FlashcardDeck).where(
            FlashcardDeck.id == deck_id,
            FlashcardDeck.tenant_id == SYSTEM_PUBLIC_TENANT_ID,
            FlashcardDeck.visibility_scope == PUBLIC,
        )
    )
    if deck is None:
        raise FlashcardNotFoundError(f"public deck {deck_id} not found")
    cards = (
        await session.execute(
            select(Flashcard).where(Flashcard.deck_id == deck.id).order_by(*CARD_ORDER)
        )
    ).scalars().all()
    return PublicDeckCopy(
        deck.id, deck.title, deck.description, deck.access_tier, deck.pack_code,
        tuple(
            CardInput(
                c.front_md, c.back_md, c.headword, c.part_of_speech, c.cefr_level, c.audio_asset_id,
                dict(c.lexical_json or {}),
            )
            for c in cards
        ),
    )  # fmt: skip


async def subscribe_public_deck(
    session: AsyncSession,
    source: PublicDeckCopy,
    *,
    tenant_id: uuid.UUID,
    membership_id: uuid.UUID,
    entitlement_tier: str,
) -> tuple[DeckSummaryView, bool]:
    """(the learner's copy, created?): copy `source` into the learner's tenant with every card due now. Subscribing
    again returns the existing copy (unique per learner and public deck). A paid deck needs the matching tier."""
    if not tier_allows(entitlement_tier, source.access_tier):
        raise FlashcardForbiddenError(f"deck needs the {source.access_tier} tier")
    existing = await session.scalar(
        select(FlashcardDeck).where(
            FlashcardDeck.tenant_id == tenant_id,
            FlashcardDeck.membership_id == membership_id,
            FlashcardDeck.source_deck_id == source.id,
        )
    )
    if existing is not None:
        (summary,) = await _summaries(session, [existing], membership_id=membership_id, as_of=None)
        return summary, False
    deck = FlashcardDeck(
        tenant_id=tenant_id, membership_id=membership_id, title=source.title, description=source.description,
        visibility_scope=PRIVATE, access_tier="FREE", pack_code=source.pack_code, source_deck_id=source.id,
    )  # fmt: skip
    session.add(deck)
    await session.flush()
    now = datetime.now(UTC)
    for card in source.cards:
        row = Flashcard(tenant_id=tenant_id, deck_id=deck.id, **clean_card(card))
        session.add(row)
        await session.flush()
        session.add(
            RevisionSchedule(
                tenant_id=tenant_id, membership_id=membership_id, flashcard_id=row.id,
                scheduler_version=SCHEDULER_VERSION, due_at=now,
            )  # fmt: skip
        )
    await session.flush()
    await session.refresh(deck)
    (summary,) = await _summaries(session, [deck], membership_id=membership_id, as_of=None)
    return summary, True


# --- today's queue ---------------------------------------------------------------------------------------------------


async def due_today(
    session: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    membership_id: uuid.UUID,
    as_of: datetime | None = None,
    deck_id: uuid.UUID | None = None,
    limit: int = 50,
) -> DueQueueView:
    """The caller's cards due before the end of today (Asia/Ho_Chi_Minh): overdue first, then new cards. Each is rated
    with `POST /flashcards/{id}/review` (FSRS v5), which moves it to its next date."""
    if not 1 <= limit <= 200:
        raise FlashcardValidationError("limit must be between 1 and 200")
    cutoff = end_of_today_vn(as_of)
    conditions = [
        RevisionSchedule.tenant_id == tenant_id,
        RevisionSchedule.membership_id == membership_id,
        RevisionSchedule.due_at < cutoff,
    ]
    if deck_id is not None:
        conditions.append(Flashcard.deck_id == deck_id)
    base = (
        select(RevisionSchedule, Flashcard, FlashcardDeck)
        .join(Flashcard, Flashcard.id == RevisionSchedule.flashcard_id)
        .join(FlashcardDeck, FlashcardDeck.id == Flashcard.deck_id)
        .where(*conditions)
    )
    rows = (
        await session.execute(
            base.order_by((RevisionSchedule.reps == 0).asc(), RevisionSchedule.due_at.asc(), Flashcard.id).limit(limit)
        )
    ).all()
    totals = (
        await session.execute(
            select(func.count(), func.count().filter(RevisionSchedule.reps == 0))
            .select_from(RevisionSchedule)
            .join(Flashcard, Flashcard.id == RevisionSchedule.flashcard_id)
            .where(*conditions)
        )
    ).one()
    items = tuple(
        DueCardView(
            schedule_id=s.id, card=_card_view(c), deck_title=d.title, reps=s.reps, lapses=s.lapses,
            due_at=s.due_at.astimezone(VN_TZ), is_new=s.reps == 0,
        )  # fmt: skip
        for s, c, d in rows
    )
    return DueQueueView(as_of=cutoff, due_count=int(totals[0]), new_count=int(totals[1]), items=items)
