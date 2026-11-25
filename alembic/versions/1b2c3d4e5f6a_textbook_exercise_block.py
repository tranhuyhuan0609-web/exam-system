"""SEO Phase 1: the content block `TEXTBOOK_EXERCISE_QA` (a worked exercise of a textbook / workbook).

A lesson page of one SGK series may carry the exercises of that book (SGK or SBT): which book, page and exercise, the
statement, the answer and the steps of the solution (KaTeX). The block is validated by B02 like the others; only the
CHECK of `content_blocks.block_type` changes (`content_versions.blocks_json` has no constraint on block types).

Revision ID: 1b2c3d4e5f6a
Revises: 0a1b2c3d4e5f
Create Date: 2026-11-25
"""

from alembic import op

revision = "1b2c3d4e5f6a"
down_revision = "0a1b2c3d4e5f"
branch_labels = None
depends_on = None

BEFORE = (
    "'THEORY_SUMMARY', 'FORMULA_BOX', 'METHOD_STEPS', 'TIP_WARNING', 'WORKED_EXAMPLE', "
    "'INTERACTIVE_QUESTION_EMBED', 'HTML_TABLE'"
)
AFTER = f"{BEFORE}, 'TEXTBOOK_EXERCISE_QA'"


def _set_check(values: str) -> None:
    op.execute("ALTER TABLE content_blocks DROP CONSTRAINT IF EXISTS ck_content_blocks_block_type")
    op.execute(f"ALTER TABLE content_blocks ADD CONSTRAINT ck_content_blocks_block_type CHECK (block_type IN ({values}))")


def upgrade() -> None:
    _set_check(AFTER)


def downgrade() -> None:
    op.execute("DELETE FROM content_blocks WHERE block_type = 'TEXTBOOK_EXERCISE_QA'")
    _set_check(BEFORE)
