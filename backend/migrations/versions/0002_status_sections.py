"""Store one policy section per ticket status."""

import re

import sqlalchemy as sa
from alembic import op


revision = "0002_status_sections"
down_revision = "0001_initial"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE policy_status_sections (
            policy_version_id bigint NOT NULL REFERENCES policy_versions(id),
            ticket_status text NOT NULL CHECK (ticket_status IN ('new', 'assigned', 'pending', 'resolved', 'closed')),
            section_ref text NOT NULL,
            title text NOT NULL,
            guidance text NOT NULL,
            PRIMARY KEY (policy_version_id, ticket_status),
            UNIQUE (policy_version_id, ticket_status, section_ref)
        )
    """)
    connection = op.get_bind()
    versions = connection.execute(sa.text("""
        SELECT v.id, v.body_markdown, p.slug
        FROM policy_versions v JOIN policies p ON p.id = v.policy_id
    """)).mappings()
    for version in versions:
        if version["slug"] != "it-operations-ticket-documentation-handover":
            raise RuntimeError("An existing custom policy needs a status mapping before migration")
        expected = ("new", "assigned", "pending", "resolved", "closed")
        for section_no, status in enumerate(expected, start=6):
            match = re.search(
                rf"(?ims)^##[ \t]+{section_no}\.[ \t]+(Status {status})[ \t]*\r?\n(.*?)(?=^##[ \t]|\Z)",
                version["body_markdown"],
            )
            if not match:
                raise RuntimeError(f"Version {version['id']} is missing status section {status}")
            guidance = re.sub(r"\n[ \t]*---[ \t]*\s*$", "", match[2]).strip()
            connection.execute(sa.text("""
                INSERT INTO policy_status_sections
                    (policy_version_id, ticket_status, section_ref, title, guidance)
                VALUES (:version_id, :status, :section_ref, :title, :guidance)
            """), {
                "version_id": version["id"], "status": status, "section_ref": f"§{section_no}",
                "title": match[1], "guidance": guidance,
            })
    op.execute("""
        ALTER TABLE audit_rules ADD CONSTRAINT audit_rules_status_section_fk
        FOREIGN KEY (policy_version_id, ticket_status, section_ref)
        REFERENCES policy_status_sections (policy_version_id, ticket_status, section_ref)
    """)
    op.drop_column("policy_versions", "body_markdown")


def downgrade():
    raise RuntimeError("The status split cannot recreate the original full SOP from the database")
