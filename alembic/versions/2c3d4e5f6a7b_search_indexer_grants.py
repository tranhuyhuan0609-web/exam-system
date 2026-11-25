"""SEO Phase 1: the search indexer (outbox consumer of content.published / question.version.published).

An outbox consumer runs as an inbox-writing role, here ulp_worker_ingestion, in the event's tenant. To keep
`search_documents` in line with what was published it may read, column by column, the status and the reader-facing
text of a lesson / question (title, summary, blocks, stem) and write the projection. Never an answer:
question_version_answers stays revoked from this role (H-03). The columns also cover what the tables' own hybrid read
policies look at (PostgreSQL checks the reader's privileges there too). Row-level security is unchanged: the consumer
still sees only its event's tenant (and the system tenant's public rows).

Revision ID: 2c3d4e5f6a7b
Revises: 1b2c3d4e5f6a
Create Date: 2026-11-25
"""

from alembic import op

revision = "2c3d4e5f6a7b"
down_revision = "1b2c3d4e5f6a"
branch_labels = None
depends_on = None

COLUMN_READS = {
    "content_items": "id, tenant_id, visibility_scope, publication_status, rights_status, access_tier, "
    "current_version_id",
    "content_versions": "id, tenant_id, content_item_id, title, summary_md, blocks_json, status, is_immutable",
    "questions": "id, tenant_id, visibility_scope, publication_status, rights_status, access_tier, current_version_id, "
    "stable_code",
    "question_versions": "id, tenant_id, question_id, visibility_scope, is_immutable, stem_json",
}


def upgrade() -> None:
    for table, columns in COLUMN_READS.items():
        op.execute(f"GRANT SELECT ({columns}) ON {table} TO ulp_worker_ingestion")
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON search_documents TO ulp_worker_ingestion")


def downgrade() -> None:
    op.execute("REVOKE SELECT, INSERT, UPDATE, DELETE ON search_documents FROM ulp_worker_ingestion")
    for table, columns in COLUMN_READS.items():
        op.execute(f"REVOKE SELECT ({columns}) ON {table} FROM ulp_worker_ingestion")
