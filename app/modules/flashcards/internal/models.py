"""SQLAlchemy ORM models for D04 Flashcards & Spaced Repetition (spec chapter 4)."""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base
from app.platform.models import NOW, UUID_V7

DECK_VISIBILITY_SCOPES = ("SYSTEM_PUBLIC", "TENANT_PRIVATE")
CEFR_LEVELS = ("A1", "A2", "B1", "B2", "C1", "C2")


class FlashcardDeck(Base):
    """A learner's deck (owned by a membership), or a public deck of the system tenant (no owner) that learners
    subscribe to by copy: the copy names its `source_deck_id` (at most one copy per learner and public deck)."""

    __tablename__ = "flashcard_decks"
    __table_args__ = (
        CheckConstraint(
            "visibility_scope IN ('SYSTEM_PUBLIC', 'TENANT_PRIVATE')", name="ck_flashcard_decks_visibility_scope"
        ),
        CheckConstraint(
            "access_tier IN ('FREE', 'STUDENT_PRO', 'TEACHER_PRO', 'SCHOOL_ENTERPRISE')",
            name="ck_flashcard_decks_access_tier",
        ),
        CheckConstraint(
            "membership_id IS NOT NULL OR visibility_scope = 'SYSTEM_PUBLIC'", name="ck_flashcard_decks_owner"
        ),
        Index(
            "uq_flashcard_decks_membership_source", "membership_id", "source_deck_id", unique=True,
            postgresql_where=text("source_deck_id IS NOT NULL"),
        ),
        Index("ix_flashcard_decks_public", "tenant_id", "visibility_scope", "pack_code"),
        UniqueConstraint("id", "tenant_id", name="uq_flashcard_decks_id_tenant_id"),
        ForeignKeyConstraint(
            ["membership_id", "tenant_id"],
            ["memberships.id", "memberships.tenant_id"],
            ondelete="CASCADE",
            name="fk_flashcard_decks_membership_tenant",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=UUID_V7)
    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    membership_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    visibility_scope: Mapped[str] = mapped_column(
        String(20), nullable=False, server_default=text("'TENANT_PRIVATE'")
    )
    access_tier: Mapped[str] = mapped_column(String(20), nullable=False, server_default=text("'FREE'"))
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    pack_code: Mapped[str | None] = mapped_column(String(60), nullable=True)
    source_deck_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=NOW)


class Flashcard(Base):
    """One card of a deck: a formula, an error to review, or a word (headword, part of speech, CEFR level, its
    pronunciation clip; IPA, Vietnamese meaning and an example with its translation in `lexical_json`)."""

    __tablename__ = "flashcards"
    __table_args__ = (
        CheckConstraint(
            "cefr_level IS NULL OR cefr_level IN ('A1', 'A2', 'B1', 'B2', 'C1', 'C2')",
            name="ck_flashcards_cefr_level",
        ),
        CheckConstraint("jsonb_typeof(lexical_json) = 'object'", name="ck_flashcards_lexical_json_object"),
        Index("ix_flashcards_deck", "tenant_id", "deck_id"),
        Index(
            "ix_flashcards_headword", "tenant_id", text("lower(headword)"),
            postgresql_where=text("headword IS NOT NULL"),
        ),
        UniqueConstraint("id", "tenant_id", name="uq_flashcards_id_tenant_id"),
        ForeignKeyConstraint(
            ["deck_id", "tenant_id"],
            ["flashcard_decks.id", "flashcard_decks.tenant_id"],
            ondelete="CASCADE",
            name="fk_flashcards_deck_tenant",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=UUID_V7)
    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    deck_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    front_md: Mapped[str] = mapped_column(Text, nullable=False)
    back_md: Mapped[str] = mapped_column(Text, nullable=False)
    source_question_version_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("question_versions.id"), nullable=True
    )
    headword: Mapped[str | None] = mapped_column(String(120), nullable=True)
    part_of_speech: Mapped[str | None] = mapped_column(String(30), nullable=True)
    cefr_level: Mapped[str | None] = mapped_column(String(2), nullable=True)
    audio_asset_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("assets.id", ondelete="SET NULL"), nullable=True
    )
    lexical_json: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, server_default=text("'{}'"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=NOW)


class RevisionSchedule(Base):
    """FSRS v5 spaced-repetition memory state & next due timestamp per learner-card pair."""

    __tablename__ = "revision_schedules"
    __table_args__ = (
        UniqueConstraint("membership_id", "flashcard_id", name="uq_revision_schedules_membership_flashcard"),
        ForeignKeyConstraint(
            ["membership_id", "tenant_id"],
            ["memberships.id", "memberships.tenant_id"],
            ondelete="CASCADE",
            name="fk_revision_schedules_membership_tenant",
        ),
        ForeignKeyConstraint(
            ["flashcard_id", "tenant_id"],
            ["flashcards.id", "flashcards.tenant_id"],
            ondelete="CASCADE",
            name="fk_revision_schedules_flashcard_tenant",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=UUID_V7)
    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    membership_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    flashcard_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    scheduler_version: Mapped[str] = mapped_column(
        String(30), nullable=False, server_default=text("'FSRS_V5'")
    )
    stability: Mapped[Decimal] = mapped_column(
        Numeric(8, 4), nullable=False, server_default=text("1.0000")
    )
    difficulty: Mapped[Decimal] = mapped_column(
        Numeric(6, 4), nullable=False, server_default=text("5.0000")
    )
    retrievability: Mapped[Decimal] = mapped_column(
        Numeric(5, 4), nullable=False, server_default=text("1.0000")
    )
    reps: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    lapses: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    last_review_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    due_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=NOW)
