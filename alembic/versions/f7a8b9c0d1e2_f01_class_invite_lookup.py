"""F01: f01_resolve_class_invite, the class an invite link names, for a learner who is not signed in yet

A learner opens `/lop-hoc/tham-gia/<invite_code>` before having an account or a token, so no tenant is known, and
`classes` is strict tenant RLS. `invite_code` is unique across the platform, so one code names at most one class.

The function follows Chapter 4 section 2d (as `f04_login_memberships`): SECURITY DEFINER owned by `ulp_migrator`, a
pinned search_path, EXECUTE for `ulp_app_rw` only. It answers the least a confirmation page needs (the class, its
academic year, the school) for an ACTIVE class of an ACTIVE tenant, never the roster or the teacher. `ulp_migrator`
reads `classes` through its own SELECT-only policy (`f01_invite_lookup_policy`: ACTIVE classes with an invite code),
the way `f04_owner_policy` lets it read the F04 tables; like that one, it lives in the migration, not in Chapter 4.

Revision ID: f7a8b9c0d1e2
Revises: e6f7a8b9c0d1
Create Date: 2026-11-17
"""

from alembic import op

revision = "f7a8b9c0d1e2"
down_revision = "e6f7a8b9c0d1"
branch_labels = None
depends_on = None

SIGNATURE = "f01_resolve_class_invite(varchar)"


def upgrade() -> None:
    op.execute("GRANT SELECT ON classes TO ulp_migrator")
    op.execute("DROP POLICY IF EXISTS f01_invite_lookup_policy ON classes")
    # only the rows an invite can name (no USING (true): the schema audit allows that to f04_owner_policy alone)
    op.execute(
        "CREATE POLICY f01_invite_lookup_policy ON classes FOR SELECT TO ulp_migrator "
        "USING (invite_code IS NOT NULL AND status = 'ACTIVE')"
    )
    op.execute(
        """
        CREATE OR REPLACE FUNCTION f01_resolve_class_invite(p_invite_code varchar)
        RETURNS TABLE (
            r_class_id uuid, r_tenant_id uuid, r_tenant_slug varchar, r_tenant_name varchar,
            r_class_name varchar, r_academic_year varchar
        )
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
            SELECT c.id, t.id, t.slug, t.name, c.name, c.academic_year
            FROM classes c JOIN tenants t ON t.id = c.tenant_id
            WHERE c.invite_code = p_invite_code AND c.status = 'ACTIVE' AND t.status = 'ACTIVE'
            LIMIT 1;
        $$
        """
    )
    op.execute(f"ALTER FUNCTION {SIGNATURE} OWNER TO ulp_migrator")
    op.execute(f"REVOKE ALL ON FUNCTION {SIGNATURE} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {SIGNATURE} TO ulp_app_rw")


def downgrade() -> None:
    op.execute(f"DROP FUNCTION IF EXISTS {SIGNATURE}")
    op.execute("DROP POLICY IF EXISTS f01_invite_lookup_policy ON classes")
    op.execute("REVOKE SELECT ON classes FROM ulp_migrator")
