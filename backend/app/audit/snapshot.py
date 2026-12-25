"""Read a single ticket from one consistent local PostgreSQL snapshot."""

import psycopg
from pydantic import ValidationError

from app.auth.tokens import TokenError, verify_access_token
from app.db import connect
from app.fetch_tickets.inventory import private_access
from app.fetch_tickets.sync import CLASS_FIELDS, COMMON

from .schemas import (
    Availability,
    DataQuality,
    Details,
    Journal,
    Journals,
    SnapshotMetadata,
    Ticket,
    TicketSnapshot,
)


class TicketNotFound(LookupError):
    pass


class SnapshotReadError(RuntimeError):
    pass


def _journal(kind, states, rows):
    if kind in states:
        return Journal(availability=states[kind])
    if kind not in rows:
        return Journal(availability=Availability.MISSING)
    entries = rows[kind]
    if not isinstance(entries, list) or any(not isinstance(e, dict) for e in entries):
        return Journal(availability=Availability.UNKNOWN)
    return Journal(
        availability=Availability.AVAILABLE if entries else Availability.EMPTY,
        entries=entries,
        count=len(entries),
    )


def _read_journals(db, ticket_id, ticket_class, allow_private):
    # Exclude denied types from the SQL itself, even for an unknown class.
    extra = CLASS_FIELDS.get(ticket_class)
    states = {}
    kinds = []
    for kind in ("public", "private"):
        if kind == "private" and not allow_private:
            states[kind] = Availability.ACCESS_DENIED
        elif extra is None:
            states[kind] = Availability.UNKNOWN
        elif f"{kind}_log" not in COMMON + extra:
            states[kind] = Availability.NOT_APPLICABLE
        else:
            kinds.append(kind)
    rows = {}
    if kinds:
        result = db.execute(
            "SELECT kind, entries FROM ticket_logs WHERE ticket_id=%s AND kind=ANY(%s::text[])",
            (ticket_id, kinds),
        )
        rows = {row["kind"]: row["entries"] for row in result}
    return states, rows


def _read(ticket_id, allow_private, *, session=None, orgs=None):
    with (session or connect)() as db:
        db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        row = db.execute(
            """SELECT transaction_timestamp() AS captured_at,
                      t.id, t.itop_ticket_id, t.ticket_ref, t.ticket_class, t.title, t.description,
                      t.status, t.operational_status, t.priority, t.pending_reason, t.itop_org_id,
                      t.itop_caller_id, t.itop_team_id, t.itop_agent_id, t.start_date, t.last_update,
                      t.end_date, t.close_date, t.synced_at, t.has_attachment,
                      d.ticket_id AS detail_id, d.resolution_date, d.resolution_code,
                      d.solution, d.change_data
               FROM tickets t LEFT JOIN ticket_details d ON d.ticket_id=t.id
               WHERE t.id=%s""",
            (ticket_id,),
        ).fetchone()
        if row is None:
            raise TicketNotFound("Tiket lokal tidak ditemukan")
        if orgs is not None:
            if row["itop_org_id"] not in orgs:
                raise PermissionError
            if row["ticket_class"] not in CLASS_FIELDS:
                raise SnapshotReadError
        states, journals = _read_journals(
            db, ticket_id, row["ticket_class"], allow_private
        )
        history = db.execute(
            """SELECT id, previous_status, new_status, source_last_update, observed_at
               FROM ticket_status_history WHERE ticket_id=%s ORDER BY id ASC""",
            (ticket_id,),
        ).fetchall()
    return row, states, journals, history


def _assemble(row, states, journals, history):
    captured_at = row.pop("captured_at")
    has_details = row.pop("detail_id") is not None
    values = {key: row.pop(key) for key in Details.model_fields}
    ticket = Ticket(**row)
    extra = CLASS_FIELDS.get(ticket.ticket_class)
    applicable = None
    if extra is not None:
        applicable = tuple(key for key in values if key in extra)
        if ticket.ticket_class.endswith("Change"):
            applicable += ("change_data",)

    return TicketSnapshot(
        snapshot_metadata=SnapshotMetadata(
            captured_at=captured_at,
            synced_at=ticket.synced_at,
            ticket_id=ticket.id,
            itop_ticket_id=ticket.itop_ticket_id,
            ticket_ref=ticket.ticket_ref,
        ),
        ticket=ticket,
        details=Details(**values) if has_details else None,
        journals=Journals(
            public=_journal("public", states, journals),
            private=_journal("private", states, journals),
        ),
        status_history=history,
        data_quality=DataQuality(
            detail_row="PRESENT" if has_details else "MISSING",
            applicable_detail_fields=applicable,
        ),
    )


def get_ticket_snapshot(ticket_id: int, *, access_token: str) -> TicketSnapshot:
    """Use the raw application JWT, never a caller-supplied username or access flag."""
    if not isinstance(access_token, str) or not access_token:
        raise TokenError("Token dibutuhkan")
    user = verify_access_token(access_token)["sub"]
    if type(ticket_id) is not int or not 0 < ticket_id < 2**63:
        raise ValueError("ID inventory tidak valid")
    allow_private = private_access(user)
    try:
        data = _read(ticket_id, allow_private)
    except psycopg.Error:
        raise SnapshotReadError("Gagal membaca inventory lokal") from None
    try:
        return _assemble(*data)
    except ValidationError:
        raise SnapshotReadError("Data inventory tidak sesuai kontrak") from None
