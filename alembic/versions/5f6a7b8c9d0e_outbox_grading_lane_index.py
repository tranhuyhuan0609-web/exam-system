"""Grading fast lane: partial index `ix_outbox_events_pending_type` on `outbox_events (event_type, created_at)`
WHERE status = 'PENDING'.

The fast lane of the worker claims only `attempt.submitted` / `attempt.expired`, oldest first. With 5,000 students
submitting at once behind an ingestion backlog, `ix_outbox_events_pending (created_at, event_id)` would make it walk
every pending event of every other type; this index serves `event_type IN (...) ORDER BY created_at` directly.

Built CONCURRENTLY (outside the migration transaction): the outbox is written by every request that changes state,
so a plain CREATE INDEX would block those writes for the whole build (zero-downtime rule, chapter 7.4).

Revision ID: 5f6a7b8c9d0e
Revises: 4e5f6a7b8c9d
Create Date: 2026-11-25
"""

from alembic import op

revision = "5f6a7b8c9d0e"
down_revision = "4e5f6a7b8c9d"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute(
            "CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_outbox_events_pending_type "
            "ON outbox_events (event_type, created_at) WHERE status = 'PENDING'"
        )


def downgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute("DROP INDEX CONCURRENTLY IF EXISTS ix_outbox_events_pending_type")
