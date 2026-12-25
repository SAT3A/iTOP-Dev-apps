"""Retire the MCP inventory without touching the REST or audit tables."""

from importlib import import_module

from alembic import op

revision = "0009_retire_legacy_mcp"
down_revision = "0008_rest_inventory"


def upgrade():
    # Refuse to drop anything outside the three known tables and their owned objects.
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("""
        DO $$ BEGIN
            IF NOT pg_try_advisory_xact_lock(473812, 3) THEN
                RAISE EXCEPTION 'Stop the legacy MCP worker before upgrading';
            END IF;
        END $$;
        DROP TABLE IF EXISTS legacy_mcp.ticket_attachments, legacy_mcp.tickets, legacy_mcp.ticket_syncs RESTRICT;
        DROP SCHEMA IF EXISTS legacy_mcp RESTRICT;
    """)


def downgrade():
    # Recreate the original empty tables. Restoring their rows requires the backup.
    op.execute("CREATE SCHEMA legacy_mcp")
    op.execute("SET LOCAL search_path = legacy_mcp")
    import_module("migrations.versions.0007_ticket_sync").upgrade()
    op.execute("SET LOCAL search_path = public")
