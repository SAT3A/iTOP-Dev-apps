"""Local ticket inventory, extraction queue and sync checkpoints."""
from alembic import op

revision = "0007_ticket_sync"
down_revision = "0006_full_document_v3"


def upgrade():
    op.execute("""
        CREATE TABLE ticket_syncs (
            id bigserial PRIMARY KEY,
            period text NOT NULL CHECK (period IN ('all','30d','7d','today')),
            status text NOT NULL DEFAULT 'queued',
            full_refresh boolean NOT NULL DEFAULT false,
            started_at timestamptz, finished_at timestamptz,
            ticket_count int NOT NULL DEFAULT 0,
            attachment_count int NOT NULL DEFAULT 0,
            error_summary text
        );
        CREATE UNIQUE INDEX one_ticket_sync ON ticket_syncs ((1))
            WHERE status IN ('queued','running');
        CREATE TABLE tickets (
            id bigserial PRIMARY KEY,
            itop_ticket_id bigint UNIQUE NOT NULL,
            ticket_ref text NOT NULL, title text NOT NULL,
            start_date timestamp, operational_status text,
            synced_at timestamptz NOT NULL DEFAULT now()
        );
        CREATE INDEX ticket_dates ON tickets (start_date DESC NULLS LAST, id DESC);
        CREATE TABLE ticket_attachments (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            ticket_id bigint NOT NULL REFERENCES tickets(id),
            itop_attachment_id bigint UNIQUE NOT NULL,
            item_class text NOT NULL, creation_date timestamp,
            file_name text, mime_type text, file_size bigint, file_hash text,
            extraction_status text NOT NULL DEFAULT 'pending'
                CHECK (extraction_status IN ('pending','downloading','processing','completed','failed','unsupported','blocked')),
            extraction_method text, extracted_text text,
            character_count int GENERATED ALWAYS AS (char_length(extracted_text)) STORED,
            page_count int, error_message text, extracted_at timestamptz,
            created_at timestamptz NOT NULL DEFAULT now()
        );
        CREATE INDEX attachment_ticket ON ticket_attachments(ticket_id);
        CREATE INDEX extraction_queue ON ticket_attachments(extraction_status, created_at);
        CREATE INDEX extraction_cache ON ticket_attachments(file_hash) WHERE extraction_status='completed';
    """)


def downgrade():
    op.execute("DROP TABLE ticket_attachments, tickets, ticket_syncs")
