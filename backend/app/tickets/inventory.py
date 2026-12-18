"""Synchronize iTop metadata without downloading file contents."""
from datetime import timedelta
from itertools import batched
from zoneinfo import ZoneInfo

from app.integrations.itop import SourceError
from app.tickets.api import DAYS

WIB = ZoneInfo("Asia/Jakarta")


def synchronize(db, source, job):
    start = job["started_at"].astimezone(WIB)
    period = job["period"]
    since = None
    if not job["full_refresh"]:
        since = db.execute("""SELECT max(started_at) AS stamp FROM ticket_syncs
            WHERE status='completed' AND period IN ('all', %s)""", (period,)).fetchone()["stamp"]
    scope = "t.id > 0"
    if period != "all":
        day = start.date() - timedelta(days=DAYS[period] - 1)
        scope = f"t.start_date >= '{day} 00:00:00'"
    changed = scope
    if since:
        stamp = since.astimezone(WIB) - timedelta(minutes=5)
        changed += f" AND t.last_update >= '{stamp:%Y-%m-%d %H:%M:%S}'"

    def collect(query, field, required):
        rows = []
        for batch in batched(source.listing_rows(query, 500, required), 500):
            rows.extend(batch)
            db.execute(f"UPDATE ticket_syncs SET {field}=%s WHERE id=%s", (len(rows), job["id"]))
        return rows

    tickets = collect("SELECT Ticket AS t WHERE " + changed, "ticket_count",
                      ("id", "friendlyname", "title", "start_date"))
    # Reconcile attachment IDs independently. Adding a file may not touch last_update.
    files = collect("SELECT Attachment AS a JOIN Ticket AS t ON a.item_id = t.id "
                    "WHERE a.item_class = t.finalclass AND " + scope, "attachment_count",
                    ("id", "item_id", "item_class"))
    known = {r["itop_ticket_id"] for r in db.execute("SELECT itop_ticket_id FROM tickets")}
    missing = {int(r["item_id"]) for r in files} - known - {int(r["id"]) for r in tickets}
    for batch in batched(sorted(missing), 100):
        tickets.extend(source.listing_rows("SELECT Ticket WHERE id IN (" +
                       ",".join(map(str, batch)) + ")", 100))
    if missing - {int(r["id"]) for r in tickets}:
        raise SourceError("Attachment references a missing ticket. Repeat sync.")

    with db.transaction(), db.cursor() as cur:
        cur.execute("""CREATE TEMP TABLE incoming_tickets (
            remote_id bigint PRIMARY KEY, ref text, title text, opened timestamp, state text
        ) ON COMMIT DROP""")
        with cur.copy("COPY incoming_tickets FROM STDIN") as stream:
            for r in tickets:
                stream.write_row((r["id"], r.get("ref") or r["friendlyname"], r["title"],
                                  r.get("start_date") or None, r.get("operational_status")))
        cur.execute("""INSERT INTO tickets(itop_ticket_id,ticket_ref,title,start_date,operational_status)
            SELECT * FROM incoming_tickets ON CONFLICT (itop_ticket_id) DO UPDATE SET
                ticket_ref=excluded.ticket_ref, title=excluded.title, start_date=excluded.start_date,
                operational_status=excluded.operational_status, synced_at=now()""")
        cur.execute("""CREATE TEMP TABLE incoming_files (
            remote_id bigint PRIMARY KEY, parent bigint, kind text, created timestamp
        ) ON COMMIT DROP""")
        with cur.copy("COPY incoming_files FROM STDIN") as stream:
            for r in files:
                stream.write_row((r["id"], r["item_id"], r["item_class"], r.get("creation_date") or None))
        cur.execute("""INSERT INTO ticket_attachments(itop_attachment_id,ticket_id,item_class,creation_date)
            SELECT f.remote_id,t.id,f.kind,f.created FROM incoming_files f
            JOIN tickets t ON t.itop_ticket_id=f.parent
            ON CONFLICT (itop_attachment_id) DO UPDATE SET
                ticket_id=excluded.ticket_id, item_class=excluded.item_class, creation_date=excluded.creation_date,
                extraction_status='pending', extracted_text=NULL, error_message=NULL, extracted_at=NULL,
                extraction_method=NULL, page_count=NULL, file_hash=NULL
            WHERE ticket_attachments.creation_date IS DISTINCT FROM excluded.creation_date
               OR ticket_attachments.ticket_id <> excluded.ticket_id""")
        cur.execute("""UPDATE ticket_syncs SET status='completed', finished_at=now(),
            ticket_count=%s, attachment_count=%s WHERE id=%s""", (len(tickets), len(files), job["id"]))
