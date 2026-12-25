"""One durable request per inventory ID."""

from alembic import op

revision = "0012_preprocessing"
down_revision = "0011_ticket_facts"


def upgrade():
    op.execute("""
    CREATE TABLE audit_preprocessing_jobs (
        ticket_id bigint PRIMARY KEY CHECK(ticket_id>0),
        status text NOT NULL DEFAULT 'PENDING'
          CHECK(status IN ('PENDING','PROCESSING','COMPLETED','RETRY','FAILED')),
        generation bigint NOT NULL DEFAULT 1 CHECK(generation>0),
        claimed bigint CHECK(claimed BETWEEN 1 AND generation),
        attempts int NOT NULL DEFAULT 0,
        max_attempts int NOT NULL CHECK(max_attempts BETWEEN 1 AND 10),
        requested_at timestamptz NOT NULL DEFAULT clock_timestamp(),
        available_at timestamptz NOT NULL DEFAULT clock_timestamp(),
        started_at timestamptz, completed_at timestamptz,
        lease_until timestamptz, worker_id uuid, claim_token uuid,
        error_code text CHECK(error_code IN ('LEASE','DATABASE','RESOURCE','REMOVED',
           'AUTH','STRUCTURE','STORAGE','INVALID','INTERNAL')),
        outcome text CHECK(outcome IN ('CREATED','REUSED','REPROCESSED')),
        artifact_id uuid REFERENCES audit_ticket_facts(id) ON DELETE SET NULL,
        CHECK(attempts BETWEEN 0 AND max_attempts),
        CHECK((status='PROCESSING')=(claim_token IS NOT NULL)),
        CHECK((status='PROCESSING')=(worker_id IS NOT NULL)),
        CHECK((status='PROCESSING')=(lease_until IS NOT NULL)),
        CHECK(status!='PROCESSING' OR claimed IS NOT NULL),
        CHECK((status='COMPLETED')=(outcome IS NOT NULL))
    );
    CREATE INDEX preprocessing_ready ON audit_preprocessing_jobs(available_at,ticket_id)
        WHERE status IN ('PENDING','RETRY');
    CREATE INDEX preprocessing_expired ON audit_preprocessing_jobs(lease_until)
        WHERE status='PROCESSING';
    """)


def downgrade():
    op.execute("DROP TABLE audit_preprocessing_jobs")
