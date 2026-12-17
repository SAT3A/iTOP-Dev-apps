"""Store the Markdown source of a policy version and its lifecycle status."""

from alembic import op


revision = "0004_policy_source"
down_revision = "0003_audit_scan"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("ALTER TABLE policies ADD COLUMN source_document_id text")
    op.execute("""
        CREATE UNIQUE INDEX policies_source_document_uidx
        ON policies (source_document_id) WHERE source_document_id IS NOT NULL
    """)
    op.execute("""
        ALTER TABLE policy_versions
        ADD COLUMN lifecycle_status text NOT NULL DEFAULT 'draft'
            CHECK (lifecycle_status IN ('draft', 'compiling', 'in_review', 'active', 'archived')),
        ADD COLUMN source_type text CHECK (source_type IN ('outline')),
        ADD COLUMN source_markdown text,
        ADD COLUMN source_hash text,
        ADD COLUMN source_meta jsonb NOT NULL DEFAULT '{}',
        ADD CONSTRAINT policy_versions_source_chk
            CHECK (source_type IS NULL OR (source_markdown IS NOT NULL AND source_hash IS NOT NULL))
    """)
    op.execute("""
        UPDATE policy_versions SET lifecycle_status = CASE
            WHEN published_at IS NOT NULL AND retired_at IS NULL THEN 'active'
            WHEN published_at IS NOT NULL THEN 'archived'
            ELSE 'draft'
        END
    """)


def downgrade():
    op.execute("ALTER TABLE policy_versions DROP CONSTRAINT policy_versions_source_chk")
    for column in ("source_meta", "source_hash", "source_markdown", "source_type", "lifecycle_status"):
        op.drop_column("policy_versions", column)
    op.execute("DROP INDEX policies_source_document_uidx")
    op.drop_column("policies", "source_document_id")
