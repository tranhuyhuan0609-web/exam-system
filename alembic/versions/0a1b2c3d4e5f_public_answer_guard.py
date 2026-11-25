"""SEO Phase 0: the public answer guard (system job `public_answer_guard`).

`GET /api/v1/questions/published/{id}` shows the answer and the solution of a FREE SYSTEM_PUBLIC question only while
no school has that question (or the school question it was promoted from, same `stable_code` minus `SYS-`) in an
assignment that is open now. A visitor's read runs in the system tenant, which cannot see a school's assignments, so
the check runs as `ulp_system_scheduler` under the job `public_answer_guard`, with SELECT policies that name the job:

* assessment_assignments: only the assignments open now (`available_from <= now()` and `due_at` unset or later);
* assessment_items, question_versions, questions: the join keys only (column grants), never a stem, an option or an
  answer; question_version_answers is not granted at all;
* assessment_versions, assessments: no job policy, only SELECT on the columns the existing hybrid read policies of
  assessment_items / assessment_versions read in their EXISTS (PostgreSQL checks them for the reader).

The job only reads (no INSERT / UPDATE / DELETE policy) and every runtime role stays NOBYPASSRLS.

Revision ID: 0a1b2c3d4e5f
Revises: c0d1e2f3a4b5
Create Date: 2026-11-25
"""

from alembic import op
from app.platform.rls import system_job_policy

revision = "0a1b2c3d4e5f"
down_revision = "c0d1e2f3a4b5"
branch_labels = None
depends_on = None

JOB = "public_answer_guard"
OPEN_NOW = "available_from <= NOW() AND (due_at IS NULL OR due_at > NOW())"
# (table, policy, row condition, granted columns): the columns the guard joins on, plus those the tables' own
# policies read (the hybrid read policies of questions / question_versions look at the visibility and status columns)
READS = (
    ("assessment_assignments", "sys_answer_guard_assignments", OPEN_NOW,
     "id, tenant_id, assessment_version_id, available_from, due_at"),
    ("assessment_items", "sys_answer_guard_items", None, "tenant_id, assessment_version_id, question_version_id"),
    ("question_versions", "sys_answer_guard_versions", None,
     "id, tenant_id, question_id, visibility_scope, is_immutable"),
    ("questions", "sys_answer_guard_questions", None,
     "id, tenant_id, stable_code, visibility_scope, publication_status, rights_status"),
)  # fmt: skip
# No job policy on these two: the hybrid read policies of assessment_items / assessment_versions look into them
# (EXISTS), and PostgreSQL checks the reader's column privileges there too. Their own policies still apply.
POLICY_READS = {
    "assessment_versions": "id, tenant_id, assessment_id, is_immutable",
    "assessments": "id, tenant_id, visibility_scope, publication_status, rights_status",
}


def upgrade() -> None:
    for table, policy, condition, columns in READS:
        for stmt in system_job_policy(table, policy, JOB, "SELECT", row_condition=condition):
            op.execute(stmt)
        op.execute(f"GRANT SELECT ({columns}) ON {table} TO ulp_system_scheduler")
    for table, columns in POLICY_READS.items():
        op.execute(f"GRANT SELECT ({columns}) ON {table} TO ulp_system_scheduler")


def downgrade() -> None:
    for table, columns in POLICY_READS.items():
        op.execute(f"REVOKE SELECT ({columns}) ON {table} FROM ulp_system_scheduler")
    for table, policy, _condition, columns in READS:
        op.execute(f"REVOKE SELECT ({columns}) ON {table} FROM ulp_system_scheduler")
        op.execute(f"DROP POLICY IF EXISTS {policy} ON {table}")
