"""GĐ 2A — Ngoại ngữ (Tiếng Anh THPT, IELTS, TOEIC): audio stimulus, item types, vocabulary flashcards.

1. `question_stimuli`: the stimulus type `AUDIO_CLIP` (a listening clip; `body_json.media` holds the audio asset),
   with `transcript_json` (timed dialogue lines) and `max_plays` (1 for an IELTS/TOEIC mock). Both are only for an
   AUDIO_CLIP. The transcript is the answer of a listening task: `ulp_exam_session_rw` now reads this table column by
   column WITHOUT `transcript_json` (as it is revoked from the answer tables, H-03).
2. `questions.item_type` / `question_candidates.item_type`: `FILL_IN_BLANK` (one or several blanks, accepted
   spellings), `MATCHING` and `SENTENCE_ORDERING` (MULTIPLE_SELECT already exists; its auto-grading is code only).
3. `flashcard_decks`: public decks of the system tenant (`visibility_scope`, `access_tier`, no owner membership for a
   SYSTEM_PUBLIC deck), a description and the vertical pack it belongs to, and `source_deck_id`: a learner subscribes
   to a public deck by copying it into the learner's tenant (composite-FK tenancy unchanged), at most once.
4. `flashcards`: vocabulary fields — `headword`, `part_of_speech`, `cefr_level`, `audio_asset_id` as columns
   (filtered, indexed, a real FK to the audio asset) and `lexical_json` (IPA, Vietnamese meaning, example and its
   translation). The API role may now edit a card's content (column grant) and delete cards / decks, which the
   learner's CRUD needs (it could only insert before).

Revision ID: 4e5f6a7b8c9d
Revises: 3d4e5f6a7b8c
Create Date: 2026-11-25
"""

from alembic import op

revision = "4e5f6a7b8c9d"
down_revision = "3d4e5f6a7b8c"
branch_labels = None
depends_on = None

STIMULUS_BEFORE = "'READING_PASSAGE', 'EXPERIMENT_CONTEXT', 'DATA_TABLE', 'SHARED_FIGURE'"
STIMULUS_AFTER = f"{STIMULUS_BEFORE}, 'AUDIO_CLIP'"
ITEM_BEFORE = "'SINGLE_CHOICE', 'MULTIPLE_SELECT', 'CLUSTER_TRUE_FALSE', 'SHORT_NUMERIC', 'ESSAY', 'GROUP_STEM'"
ITEM_AFTER = f"{ITEM_BEFORE}, 'FILL_IN_BLANK', 'MATCHING', 'SENTENCE_ORDERING'"

# what the exam room may read of a stimulus: everything but the transcript
EXAM_STIMULUS_COLUMNS = "id, tenant_id, stimulus_type, body_json, max_plays, created_at"
CARD_CONTENT_COLUMNS = "front_md, back_md, headword, part_of_speech, cefr_level, audio_asset_id, lexical_json"


def _set_check(table: str, name: str, column: str, values: str) -> None:
    op.execute(f"ALTER TABLE {table} DROP CONSTRAINT IF EXISTS {name}")
    op.execute(f"ALTER TABLE {table} ADD CONSTRAINT {name} CHECK ({column} IN ({values}))")


def upgrade() -> None:
    # 1. audio stimulus
    _set_check("question_stimuli", "ck_question_stimuli_stimulus_type", "stimulus_type", STIMULUS_AFTER)
    op.execute("ALTER TABLE question_stimuli ADD COLUMN transcript_json JSONB")
    op.execute("ALTER TABLE question_stimuli ADD COLUMN max_plays SMALLINT")
    op.execute(
        "ALTER TABLE question_stimuli ADD CONSTRAINT ck_question_stimuli_max_plays "
        "CHECK (max_plays IS NULL OR max_plays BETWEEN 1 AND 10)"
    )
    op.execute(
        "ALTER TABLE question_stimuli ADD CONSTRAINT ck_question_stimuli_audio_only_fields "
        "CHECK (stimulus_type = 'AUDIO_CLIP' OR (transcript_json IS NULL AND max_plays IS NULL))"
    )
    op.execute("REVOKE SELECT ON question_stimuli FROM ulp_exam_session_rw")
    op.execute(f"GRANT SELECT ({EXAM_STIMULUS_COLUMNS}) ON question_stimuli TO ulp_exam_session_rw")

    # 2. item types
    _set_check("questions", "ck_questions_item_type", "item_type", ITEM_AFTER)
    _set_check("question_candidates", "ck_question_candidates_item_type", "item_type", ITEM_AFTER)

    # 3. public vocabulary decks, subscriptions by copy
    op.execute("ALTER TABLE flashcard_decks ALTER COLUMN membership_id DROP NOT NULL")
    op.execute(
        "ALTER TABLE flashcard_decks "
        "ADD COLUMN visibility_scope VARCHAR(20) NOT NULL DEFAULT 'TENANT_PRIVATE', "
        "ADD COLUMN access_tier VARCHAR(20) NOT NULL DEFAULT 'FREE', "
        "ADD COLUMN description TEXT, "
        "ADD COLUMN pack_code VARCHAR(60), "
        "ADD COLUMN source_deck_id UUID"
    )
    op.execute(
        "ALTER TABLE flashcard_decks ADD CONSTRAINT ck_flashcard_decks_visibility_scope "
        "CHECK (visibility_scope IN ('SYSTEM_PUBLIC', 'TENANT_PRIVATE'))"
    )
    op.execute(
        "ALTER TABLE flashcard_decks ADD CONSTRAINT ck_flashcard_decks_access_tier "
        "CHECK (access_tier IN ('FREE', 'STUDENT_PRO', 'TEACHER_PRO', 'SCHOOL_ENTERPRISE'))"
    )
    # a private deck belongs to a learner; only a public (system) deck has no owner
    op.execute(
        "ALTER TABLE flashcard_decks ADD CONSTRAINT ck_flashcard_decks_owner "
        "CHECK (membership_id IS NOT NULL OR visibility_scope = 'SYSTEM_PUBLIC')"
    )
    op.execute(
        "CREATE UNIQUE INDEX uq_flashcard_decks_membership_source ON flashcard_decks (membership_id, source_deck_id) "
        "WHERE source_deck_id IS NOT NULL"
    )
    op.execute(
        "CREATE INDEX ix_flashcard_decks_public ON flashcard_decks (tenant_id, visibility_scope, pack_code)"
    )

    # 4. vocabulary fields of a card
    op.execute(
        "ALTER TABLE flashcards "
        "ADD COLUMN headword VARCHAR(120), "
        "ADD COLUMN part_of_speech VARCHAR(30), "
        "ADD COLUMN cefr_level VARCHAR(2), "
        "ADD COLUMN audio_asset_id UUID REFERENCES assets(id) ON DELETE SET NULL, "
        "ADD COLUMN lexical_json JSONB NOT NULL DEFAULT '{}'"
    )
    op.execute(
        "ALTER TABLE flashcards ADD CONSTRAINT ck_flashcards_cefr_level "
        "CHECK (cefr_level IS NULL OR cefr_level IN ('A1', 'A2', 'B1', 'B2', 'C1', 'C2'))"
    )
    op.execute(
        "ALTER TABLE flashcards ADD CONSTRAINT ck_flashcards_lexical_json_object "
        "CHECK (jsonb_typeof(lexical_json) = 'object')"
    )
    op.execute("CREATE INDEX ix_flashcards_deck ON flashcards (tenant_id, deck_id)")
    op.execute(
        "CREATE INDEX ix_flashcards_headword ON flashcards (tenant_id, lower(headword)) WHERE headword IS NOT NULL"
    )
    # a learner edits and deletes the cards of their own decks (RLS: own tenant; the API: own decks). UPDATE is
    # column by column: the content only, never the deck, the tenant or the source question of a card.
    op.execute(f"GRANT UPDATE ({CARD_CONTENT_COLUMNS}) ON flashcards TO ulp_app_rw")
    op.execute("GRANT DELETE ON flashcards, flashcard_decks TO ulp_app_rw")


def downgrade() -> None:
    op.execute("REVOKE DELETE ON flashcards, flashcard_decks FROM ulp_app_rw")
    op.execute(f"REVOKE UPDATE ({CARD_CONTENT_COLUMNS}) ON flashcards FROM ulp_app_rw")
    op.execute("DROP INDEX IF EXISTS ix_flashcards_headword")
    op.execute("DROP INDEX IF EXISTS ix_flashcards_deck")
    op.execute("ALTER TABLE flashcards DROP CONSTRAINT IF EXISTS ck_flashcards_lexical_json_object")
    op.execute("ALTER TABLE flashcards DROP CONSTRAINT IF EXISTS ck_flashcards_cefr_level")
    op.execute(
        "ALTER TABLE flashcards DROP COLUMN lexical_json, DROP COLUMN audio_asset_id, DROP COLUMN cefr_level, "
        "DROP COLUMN part_of_speech, DROP COLUMN headword"
    )

    op.execute("DROP INDEX IF EXISTS ix_flashcard_decks_public")
    op.execute("DROP INDEX IF EXISTS uq_flashcard_decks_membership_source")
    # system decks have no owner: they cannot survive the NOT NULL owner column
    op.execute("DELETE FROM flashcard_decks WHERE membership_id IS NULL")
    for name in ("ck_flashcard_decks_owner", "ck_flashcard_decks_access_tier", "ck_flashcard_decks_visibility_scope"):
        op.execute(f"ALTER TABLE flashcard_decks DROP CONSTRAINT IF EXISTS {name}")
    op.execute(
        "ALTER TABLE flashcard_decks DROP COLUMN source_deck_id, DROP COLUMN pack_code, DROP COLUMN description, "
        "DROP COLUMN access_tier, DROP COLUMN visibility_scope"
    )
    op.execute("ALTER TABLE flashcard_decks ALTER COLUMN membership_id SET NOT NULL")

    # a question or candidate of a new type makes this fail loudly: nothing of the bank is deleted to downgrade
    _set_check("question_candidates", "ck_question_candidates_item_type", "item_type", ITEM_BEFORE)
    _set_check("questions", "ck_questions_item_type", "item_type", ITEM_BEFORE)

    op.execute(f"REVOKE SELECT ({EXAM_STIMULUS_COLUMNS}) ON question_stimuli FROM ulp_exam_session_rw")
    op.execute("GRANT SELECT ON question_stimuli TO ulp_exam_session_rw")
    op.execute("ALTER TABLE question_stimuli DROP CONSTRAINT IF EXISTS ck_question_stimuli_audio_only_fields")
    op.execute("ALTER TABLE question_stimuli DROP CONSTRAINT IF EXISTS ck_question_stimuli_max_plays")
    op.execute("ALTER TABLE question_stimuli DROP COLUMN max_plays, DROP COLUMN transcript_json")
    _set_check("question_stimuli", "ck_question_stimuli_stimulus_type", "stimulus_type", STIMULUS_BEFORE)
