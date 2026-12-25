"""Reusable preprocessing artifacts. Inventory deletion only disconnects the live link."""

from alembic import op

revision = "0011_ticket_facts"
down_revision = "0010_tickets_only"


def upgrade():
    op.execute("""
        SET LOCAL lock_timeout = '5s';
        CREATE TABLE audit_ticket_facts (
            id uuid PRIMARY KEY,
            ticket_id bigint REFERENCES tickets(id) ON DELETE SET NULL,
            original_ticket_id bigint NOT NULL CHECK (ticket_id = original_ticket_id),
            source_fingerprint text NOT NULL CHECK (source_fingerprint ~ '^[a-f0-9]{64}$'),
            snapshot_version text NOT NULL,
            processed_version text NOT NULL,
            normalizer_version text NOT NULL,
            extractor_version text NOT NULL,
            source_timezone text NOT NULL,
            masked_text jsonb NOT NULL CHECK (jsonb_typeof(masked_text) = 'object'),
            static_facts jsonb NOT NULL CHECK (jsonb_typeof(static_facts) = 'object'),
            sensitive_data jsonb NOT NULL CHECK (jsonb_typeof(sensitive_data) = 'object'),
            stats jsonb NOT NULL CHECK (jsonb_typeof(stats) = 'object'),
            created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            UNIQUE (ticket_id, source_fingerprint, snapshot_version, processed_version,
                    normalizer_version, extractor_version, source_timezone)
        );
        CREATE FUNCTION audit_artifact_guard() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF OLD.ticket_id IS NOT NULL AND NEW.ticket_id IS NULL
               AND (to_jsonb(NEW) - 'ticket_id') = (to_jsonb(OLD) - 'ticket_id') THEN
                RETURN NEW;
            END IF;
            RAISE EXCEPTION 'Immutable ticket artifact';
        END $$;
        CREATE TRIGGER immutable_ticket_artifact BEFORE UPDATE ON audit_ticket_facts
            FOR EACH ROW EXECUTE FUNCTION audit_artifact_guard();

        CREATE TABLE audit_ticket_observations (
            id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            artifact_id uuid NOT NULL REFERENCES audit_ticket_facts(id) ON DELETE RESTRICT,
            captured_at timestamptz NOT NULL,
            synced_at timestamptz NOT NULL,
            observed_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            last_seen_at timestamptz NOT NULL CHECK (last_seen_at >= captured_at),
            last_synced_at timestamptz NOT NULL
        );
        CREATE INDEX audit_observation_latest ON audit_ticket_observations
            (artifact_id, captured_at DESC, id DESC);
    """)


def downgrade():
    op.execute("""
        DROP TABLE audit_ticket_observations;
        DROP TABLE audit_ticket_facts;
        DROP FUNCTION audit_artifact_guard();
    """)
