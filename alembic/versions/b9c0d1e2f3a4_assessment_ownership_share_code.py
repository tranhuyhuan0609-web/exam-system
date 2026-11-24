"""C04/C05: assessments ownership (TEACHER_PRIVATE / LEARNER_PRIVATE), share_code, and RLS owner isolation.

* `assessments.owner_membership_id`: nullable UUID referencing `(owner_membership_id, tenant_id)` in `memberships`.
  Required whenever `visibility_scope IN ('TEACHER_PRIVATE', 'LEARNER_PRIVATE')`.
* `assessments.share_code`: short unique-per-tenant code so a student with a link or code can resolve and sit
  a teacher's published `TEACHER_PRIVATE` assessment, while keeping it out of public listings.
* `current_app_membership_id()` + `learner_private_owner_policy` (`AS RESTRICTIVE`): a `LEARNER_PRIVATE`
  assessment can only be read/written by its own membership (`owner_membership_id = current_app_membership_id()`).

Revision ID: b9c0d1e2f3a4
Revises: a8b9c0d1e2f3
Create Date: 2026-11-23
"""

from alembic import op

revision = "b9c0d1e2f3a4"
down_revision = "a8b9c0d1e2f3"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE OR REPLACE FUNCTION current_app_membership_id() RETURNS uuid AS $$
            SELECT NULLIF(current_setting('app.current_membership_id', true), '')::uuid;
        $$ LANGUAGE sql STABLE;
        """
    )
    op.execute("ALTER TABLE assessments ADD COLUMN IF NOT EXISTS owner_membership_id UUID")
    op.execute("ALTER TABLE assessments ADD COLUMN IF NOT EXISTS share_code VARCHAR(20)")

    op.execute("ALTER TABLE assessments DROP CONSTRAINT IF EXISTS ck_assessments_visibility_scope")
    op.execute(
        """
        ALTER TABLE assessments ADD CONSTRAINT ck_assessments_visibility_scope
            CHECK (visibility_scope IN ('SYSTEM_PUBLIC', 'TENANT_PRIVATE', 'TEACHER_PRIVATE', 'LEARNER_PRIVATE'))
        """
    )
    op.execute("ALTER TABLE assessments DROP CONSTRAINT IF EXISTS ck_assessments_private_owner")
    op.execute(
        """
        ALTER TABLE assessments ADD CONSTRAINT ck_assessments_private_owner
            CHECK (visibility_scope NOT IN ('TEACHER_PRIVATE', 'LEARNER_PRIVATE') OR owner_membership_id IS NOT NULL)
        """
    )
    op.execute("ALTER TABLE assessments DROP CONSTRAINT IF EXISTS fk_assessments_owner_membership_tenant")
    op.execute(
        """
        ALTER TABLE assessments ADD CONSTRAINT fk_assessments_owner_membership_tenant
            FOREIGN KEY (owner_membership_id, tenant_id) REFERENCES memberships(id, tenant_id) ON DELETE RESTRICT
        """
    )

    op.execute(
        """
        UPDATE assessments
        SET share_code = upper(substr(encode(sha256(convert_to(id::text, 'UTF8')), 'hex'), 1, 8))
        WHERE share_code IS NULL
        """
    )

    op.execute(
        """
        CREATE UNIQUE INDEX IF NOT EXISTS uq_assessments_tenant_share_code
            ON assessments (tenant_id, upper(share_code)) WHERE share_code IS NOT NULL
        """
    )
    op.execute(
        """
        CREATE INDEX IF NOT EXISTS ix_assessments_owner_membership
            ON assessments (tenant_id, owner_membership_id, created_at DESC) WHERE owner_membership_id IS NOT NULL
        """
    )

    op.execute("DROP POLICY IF EXISTS learner_private_owner_policy ON assessments")
    op.execute(
        """
        CREATE POLICY learner_private_owner_policy ON assessments AS RESTRICTIVE FOR ALL
            USING (
                visibility_scope <> 'LEARNER_PRIVATE'
                OR owner_membership_id = (SELECT current_app_membership_id())
            )
            WITH CHECK (
                visibility_scope <> 'LEARNER_PRIVATE'
                OR owner_membership_id = (SELECT current_app_membership_id())
            )
        """
    )


def downgrade() -> None:
    op.execute("DROP POLICY IF EXISTS learner_private_owner_policy ON assessments")
    op.execute("DROP INDEX IF EXISTS ix_assessments_owner_membership")
    op.execute("DROP INDEX IF EXISTS uq_assessments_tenant_share_code")
    op.execute("ALTER TABLE assessments DROP CONSTRAINT IF EXISTS fk_assessments_owner_membership_tenant")
    op.execute("ALTER TABLE assessments DROP CONSTRAINT IF EXISTS ck_assessments_private_owner")
    op.execute("ALTER TABLE assessments DROP CONSTRAINT IF EXISTS ck_assessments_visibility_scope")
    op.execute(
        """
        ALTER TABLE assessments ADD CONSTRAINT ck_assessments_visibility_scope
            CHECK (visibility_scope IN ('SYSTEM_PUBLIC', 'TENANT_PRIVATE'))
        """
    )
    op.execute("ALTER TABLE assessments DROP COLUMN IF EXISTS share_code")
    op.execute("ALTER TABLE assessments DROP COLUMN IF EXISTS owner_membership_id")
    op.execute("DROP FUNCTION IF EXISTS current_app_membership_id()")
