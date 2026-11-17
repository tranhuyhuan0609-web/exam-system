"""C07: grade_reason RUBRIC_AI, the revision that scores the ESSAY items by their rubric

The first grade of an attempt (INITIAL) gives an ESSAY item 0 with the status REQUIRES_RUBRIC_GRADING. The essay
worker (`app.modules.grading` + `app.infrastructure.ai_solver`) then scores those items against the rubric with no
transaction open and writes the result as a new revision, like any regrade (`revision_no + 1`, the previous grade
`is_current = FALSE`), with its own reason so a teacher sees which grade the AI wrote. A teacher still corrects it with
MANUAL_OVERRIDE.

Revision ID: a8b9c0d1e2f3
Revises: f7a8b9c0d1e2
Create Date: 2026-11-17
"""

from alembic import op

revision = "a8b9c0d1e2f3"
down_revision = "f7a8b9c0d1e2"
branch_labels = None
depends_on = None

OLD = "('INITIAL', 'APPEAL_REGRADE', 'ERRATA_REGRADE', 'MANUAL_OVERRIDE')"
NEW = "('INITIAL', 'APPEAL_REGRADE', 'ERRATA_REGRADE', 'MANUAL_OVERRIDE', 'RUBRIC_AI')"


def upgrade() -> None:
    op.execute("ALTER TABLE grades DROP CONSTRAINT IF EXISTS ck_grades_grade_reason")
    op.execute(f"ALTER TABLE grades ADD CONSTRAINT ck_grades_grade_reason CHECK (grade_reason IN {NEW})")


def downgrade() -> None:
    op.execute("ALTER TABLE grades DROP CONSTRAINT IF EXISTS ck_grades_grade_reason")
    op.execute(f"ALTER TABLE grades ADD CONSTRAINT ck_grades_grade_reason CHECK (grade_reason IN {OLD})")
