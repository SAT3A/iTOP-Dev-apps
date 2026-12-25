"""Synthetic inputs at the ItopApi.get() boundary, independent of production constants."""

from datetime import datetime, timedelta

LOCAL_ID = 30144
SOURCE_ID = 36678
REF = "R-036724"
CREATED = "2026-10-15 11:12:41"
FIRST_PUBLIC = "2026-10-15 11:14:17"
EVENT_HTML = (
    "<p>Request: support the synthetic rehearsal.</p>"
    "<footer>Regards,<br>Demo Customer<br>Disclaimer: simulation only.</footer>"
)


def entry(message, html="", date=FIRST_PUBLIC):
    return {
        "date": date, "message": message, "message_html": html,
        "user_id": "73", "user_login": "synthetic.writer",
    }


def public_entries():
    received = "Your request has been received."
    return [
        entry(received, "<p>Your request has been received.</p>"),
        entry("Plain text update", date="2026-10-15 11:17:00"),
        entry("", "<p>Rehearsal moved to room B.</p>", "2026-10-15 11:16:00"),
        entry("   \t", date="2026-10-15 11:18:00"),
        entry("", "<div><br></div>", "2026-10-15 11:19:00"),
        entry("Regards, Demo Customer\nDisclaimer: simulation only.", EVENT_HTML,
              "2026-10-15 11:20:00"),
    ]


def private_entries():
    when = "2026-10-15 11:21:00"
    return [
        entry("Inspected staging queue.", date=when),
        entry("Restarted test consumer.", date=when),
        entry("Restarted test consumer.", date=when),
        entry("Checked backlog. Replayed synthetic events. Verified delivery.",
              date="2026-10-15 11:22:00"),
    ]


def long_entries(count=402):
    start = datetime.fromisoformat(FIRST_PUBLIC)
    return [
        entry(f"Synthetic update {i}", date=str(start + timedelta(seconds=i)))
        for i in range(count)
    ]


def _base(source_id, ref, status):
    return {
        "id": source_id, "ref": ref, "title": f"Lab ticket {ref}", "description": "Synthetic lab request",
        "status": status, "operational_status": "closed" if status == "closed" else "ongoing",
        "org_id": "501", "caller_id": "502", "team_id": "503", "agent_id": "504",
        "start_date": CREATED, "last_update": "2026-10-15 13:00:00",
        "end_date": "", "close_date": "", "private_log": {"entries": []},
    }


def _request(source_id, ref, status):
    return dict(
        _base(source_id, ref, status), priority="2", pending_reason="",
        resolution_date="", resolution_code="", solution="", public_log={"entries": []},
    )


def _change(source_id, ref):
    return dict(
        _base(source_id, ref, "assigned"),
        reason="Test environment maintenance", requestor_id="502", creation_date=CREATED,
        impact="Sandbox only", supervisor_group_id="510", supervisor_id="511",
        manager_group_id="512", manager_id="513", outage="no",
        fallback="Restore demo configuration", parent_id="0",
    )


def ticket_cases():
    """Return fresh named (class, source row) pairs. None and [] are distinct."""
    pending = _request(SOURCE_ID, REF, "pending")
    pending.update(
        pending_reason=(
            "Waiting for Demo Owner to approve the lab restart. Approval requested "
            "2026-10-15 11:13 WIB. Next follow-up 2026-10-15 15:00 WIB. Owner: Lab Ops."
        ),
        public_log={"entries": public_entries()}, private_log={"entries": private_entries()},
    )
    generic = _request(37001, "R-037001", "pending")
    generic.update(pending_reason="Pending", public_log=None)
    assigned = _request(37002, "I-037002", "assigned")
    assigned.update(description="Lab alarm reported.", agent_id="0")
    resolved = _request(37003, "I-037003", "resolved")
    resolved.update(resolution_date="2026-10-15 12:00:00", solution="")
    closed = _request(37004, "R-037004", "closed")
    closed.update(
        resolution_date="2026-10-15 12:30:00", resolution_code="fixed",
        solution="Restored the lab configuration.", close_date="2026-10-15 13:00:00",
    )
    event = _request(37005, "R-037005", "assigned")
    event.update(description=EVENT_HTML, public_log={"entries": long_entries()})
    problem = _base(37006, "P-037006", "new")
    problem.update(start_date=None, priority="3", resolution_date="")
    routine = _change(37007, "C-037007")
    emergency = _change(37008, "C-037008")
    emergency.update(approval_date=CREATED, approval_comment="Demo approved")
    normal = _change(37009, "C-037009")
    normal.update(approval_date=CREATED, approval_comment="Demo approved",
                  acceptance_date=CREATED, acceptance_comment="Demo accepted")
    return {
        "pending": ("UserRequest", pending),
        "generic": ("UserRequest", generic),
        "assigned": ("Incident", assigned),
        "resolved": ("Incident", resolved),
        "closed": ("UserRequest", closed),
        "event": ("UserRequest", event),
        "problem": ("Problem", problem),
        "routine": ("RoutineChange", routine),
        "emergency": ("EmergencyChange", emergency),
        "normal": ("NormalChange", normal),
    }


def attachment_rows():
    return [{"id": 71001, "item_class": "UserRequest", "item_id": str(SOURCE_ID)}]


# Oldest first. Times describe observations, not an exhaustive transition trace.
OBSERVATIONS = (
    (None, "assigned", "2026-10-15 11:15:00", "2026-10-15 11:30:00+07:00"),
    ("assigned", "resolved", "2026-10-15 12:30:00", "2026-10-15 12:45:00+07:00"),
    ("resolved", "closed", "2026-10-15 13:00:00", "2026-10-15 13:15:00+07:00"),
)
