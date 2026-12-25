"""Task 05.T.2 synthetic fixtures using the real masked storage projection."""

from datetime import datetime, timedelta
from uuid import UUID

import ticket_fixtures as fx
from test_audit_processing import NOW, process_ticket_snapshot, sample

from app.audit.reuse import TicketFactResult, _versions
from app.audit.storage import storage_payload

PENDING = """[PENDING]
Reason: waiting for authorization
Waiting For: Demo Ops
Required: approval
Request Received: 2026-10-15 10:00
Standby Schedule: 14:00
Next Follow-up: 2026-10-16 15:00
Owner: Demo Operator"""

SIGNATURE = "\n\n".join(  # noqa: FLY002 - keep each footer component visible
    (
        "Best regards,",
        "Demo Engineer",
        "Senior Support Engineer",
        "PT Synthetic Lab",
        "Jl. Demo No. 123",
        "Phone: +62 000 000 000",
        "Fax: 00000000",
        "https://example.invalid",
        "“This email and its attachments are confidential and intended solely for the named recipient.”",
        "“Email ini beserta seluruh lampirannya bersifat rahasia dan hanya diperuntukkan bagi penerima yang dituju.”",
    )
)


def rows(texts):
    start = datetime.fromisoformat(fx.FIRST_PUBLIC)
    return [
        fx.entry(t, "", str(start + timedelta(minutes=i))) if isinstance(t, str) else t
        for i, t in enumerate(texts)
    ]


def images(n):
    return [
        fx.entry(
            "",
            '<img src="cid:illustration">',
            str(datetime(2026, 10, 15, 12) + timedelta(minutes=i)),
        )
        for i in range(n)
    ]


def result(public=(), private=(), **overrides):
    s = sample(
        public=rows(public),
        private=rows(private) if isinstance(private, (list, tuple)) else private,
        **overrides,
    )
    p = process_ticket_snapshot(s, NOW)
    return TicketFactResult(
        artifact_id=UUID(int=1),
        ticket_id=s.ticket.id,
        created_at=NOW,
        compatibility=_versions(s),
        outcome="CREATED",
        payload=storage_payload(p),
        temporal=p.temporal,
    )


def repeated():
    body = "Investigation still ongoing. " + (
        "Checking the synthetic service on 192.0.2.1. " * 26
    )
    public = [body] * 399 + ["Next check scheduled."] * 2 + ["Service restored."]
    return result(public, images(3) + ["Checked metrics", "Resolved"])


def many_images():
    return result(
        [f"Update {i}" for i in range(4)],
        images(28) + [f"Inspect node {i % 18}" for i in range(26)],
    )


def quoted():
    request = (
        "Customer requires maintenance window confirmation.\n"
        + ("Review the test service log.\n" * 30).rstrip()
    )
    block = "\n".join("> " + line for line in request.splitlines())
    return result(
        [request] + [f"Reply {i}\nOn Monday Demo wrote:\n{block}" for i in range(30)]
    )
