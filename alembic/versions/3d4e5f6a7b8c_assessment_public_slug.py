"""SEO Phase 1: `assessments.slug`, the URL of a public paper (`/de-thi/<slug>`).

Optional (a school's own papers keep none) and unique within a tenant. Only the system tenant's PUBLISHED,
SYSTEM_PUBLIC, FREE papers are served by slug to a visitor (`GET /api/v1/assessments/published/{slug_or_id}`).

Revision ID: 3d4e5f6a7b8c
Revises: 2c3d4e5f6a7b
Create Date: 2026-11-25
"""

from alembic import op

revision = "3d4e5f6a7b8c"
down_revision = "2c3d4e5f6a7b"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE assessments ADD COLUMN IF NOT EXISTS slug VARCHAR(160)")
    op.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_assessments_tenant_slug ON assessments (tenant_id, slug) "
        "WHERE slug IS NOT NULL"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS uq_assessments_tenant_slug")
    op.execute("ALTER TABLE assessments DROP COLUMN IF EXISTS slug")
