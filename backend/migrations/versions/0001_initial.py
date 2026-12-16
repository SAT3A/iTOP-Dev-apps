"""Create versioned policies and audit records."""

from alembic import op


revision = "0001_initial"
down_revision = None
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE policies (
            id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            slug text NOT NULL UNIQUE,
            title text NOT NULL,
            archived_at timestamptz
        )
    """)
    op.execute("""
        CREATE TABLE policy_versions (
            id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            policy_id bigint NOT NULL REFERENCES policies(id),
            version_no integer NOT NULL CHECK (version_no > 0),
            body_markdown text NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            published_at timestamptz,
            retired_at timestamptz,
            UNIQUE (policy_id, version_no)
        )
    """)
    op.execute("""
        CREATE UNIQUE INDEX policy_versions_one_active
        ON policy_versions (policy_id)
        WHERE published_at IS NOT NULL AND retired_at IS NULL
    """)
    op.execute("""
        CREATE TABLE audit_rules (
            id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            policy_version_id bigint NOT NULL REFERENCES policy_versions(id),
            rule_code text NOT NULL,
            section_ref text NOT NULL,
            ticket_class text NOT NULL,
            ticket_status text NOT NULL,
            evaluator text NOT NULL,
            severity text NOT NULL CHECK (severity IN ('low', 'medium', 'high', 'critical')),
            pass_criteria text NOT NULL,
            evidence_sources jsonb NOT NULL,
            params jsonb NOT NULL DEFAULT '{}',
            UNIQUE (policy_version_id, rule_code)
        )
    """)
    op.execute("""
        CREATE TABLE audit_runs (
            id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            trigger_type text NOT NULL CHECK (trigger_type IN ('manual', 'scheduled')),
            environment text NOT NULL,
            scope jsonb NOT NULL,
            status text NOT NULL CHECK (status IN ('running', 'completed', 'failed')),
            started_at timestamptz NOT NULL DEFAULT now(),
            finished_at timestamptz,
            tickets_checked integer NOT NULL DEFAULT 0,
            error_summary text
        )
    """)
    op.execute("""
        CREATE TABLE audit_run_policy_versions (
            audit_run_id bigint NOT NULL REFERENCES audit_runs(id),
            policy_version_id bigint NOT NULL REFERENCES policy_versions(id),
            PRIMARY KEY (audit_run_id, policy_version_id)
        )
    """)
    op.execute("""
        CREATE TABLE audit_results (
            id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            audit_run_id bigint NOT NULL REFERENCES audit_runs(id),
            audit_rule_id bigint NOT NULL REFERENCES audit_rules(id),
            ticket_id bigint NOT NULL,
            ticket_class text NOT NULL,
            ticket_ref text NOT NULL,
            ticket_title text NOT NULL,
            outcome text NOT NULL CHECK (outcome IN ('pass', 'finding', 'needs_review')),
            reason text NOT NULL,
            evidence jsonb NOT NULL,
            UNIQUE (audit_run_id, audit_rule_id, ticket_class, ticket_id)
        )
    """)


def downgrade():
    for table in (
        "audit_results", "audit_run_policy_versions", "audit_runs",
        "audit_rules", "policy_versions", "policies",
    ):
        op.drop_table(table)
