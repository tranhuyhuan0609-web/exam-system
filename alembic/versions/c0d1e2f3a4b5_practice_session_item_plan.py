"""D03: practice sessions remember their paper (`item_plan_json`) and their feedback mode (`immediate_feedback`).

A practice session used to keep its question list and feedback mode in the API process memory only: a restart or a
second worker lost the paper, and `GET /practice-sessions/{id}` could not say what to show. A learner-built paper
(/luyen-de) needs both to survive, so they are columns now:

* `immediate_feedback BOOLEAN NOT NULL DEFAULT TRUE`: the existing rows were all created with feedback on by default.
* `item_plan_json JSONB`: the ordered question versions of the paper (ids, cell, section, SINGLE_CHOICE option
  permutation) plus how it was built (kind, source, scope, seed, fill report). Ids and structure only, never an
  answer: it is what the learner sees anyway, and the answers stay in `question_version_answers`.

`practice_sessions` keeps its strict tenant RLS and privileges (ulp_app_rw SELECT, INSERT, UPDATE): only columns are
added.

Revision ID: c0d1e2f3a4b5
Revises: b9c0d1e2f3a4
Create Date: 2026-11-23
"""

from alembic import op

revision = "c0d1e2f3a4b5"
down_revision = "b9c0d1e2f3a4"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE practice_sessions ADD COLUMN IF NOT EXISTS immediate_feedback BOOLEAN NOT NULL DEFAULT TRUE"
    )
    op.execute("ALTER TABLE practice_sessions ADD COLUMN IF NOT EXISTS item_plan_json JSONB")
    op.execute(
        """
        ALTER TABLE practice_sessions ADD CONSTRAINT ck_practice_sessions_item_plan_shape
            CHECK (item_plan_json IS NULL OR jsonb_typeof(item_plan_json -> 'items') = 'array')
        """
    )


def downgrade() -> None:
    op.execute("ALTER TABLE practice_sessions DROP CONSTRAINT IF EXISTS ck_practice_sessions_item_plan_shape")
    op.execute("ALTER TABLE practice_sessions DROP COLUMN IF EXISTS item_plan_json")
    op.execute("ALTER TABLE practice_sessions DROP COLUMN IF EXISTS immediate_feedback")
