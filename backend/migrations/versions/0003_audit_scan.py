"""Track scan coverage and hide audit runs whose results were reset."""

from alembic import op


revision = "0003_audit_scan"
down_revision = "0002_status_sections"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        ALTER TABLE audit_runs
        ADD COLUMN tickets_scanned integer NOT NULL DEFAULT 0 CHECK (tickets_scanned >= 0),
        ADD COLUMN results_reset_at timestamptz
    """)
    op.execute("""
        UPDATE audit_runs SET tickets_scanned = tickets_checked
    """)
    op.execute("""
        UPDATE audit_runs AS run SET results_reset_at = now()
        WHERE status = 'completed' AND tickets_checked > 0 AND NOT EXISTS (
            SELECT 1 FROM audit_results WHERE audit_run_id = run.id
        )
    """)


def downgrade():
    op.drop_column("audit_runs", "results_reset_at")
    op.drop_column("audit_runs", "tickets_scanned")
