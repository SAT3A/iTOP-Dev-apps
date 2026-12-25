"""Read-only iTop REST inventory. Stream into session-local staging, then publish atomically."""

import logging
import re
from itertools import batched

from psycopg.types.json import Jsonb

from app.audit import jobs
from app.db import connect
from app.fetch_tickets.itop_rest import ItopApi, ItopError

logger = logging.getLogger(__name__)
COMMON = (
    "ref",
    "title",
    "description",
    "status",
    "operational_status",
    "org_id",
    "caller_id",
    "team_id",
    "agent_id",
    "start_date",
    "last_update",
    "end_date",
    "close_date",
    "private_log",
)
REQUEST = ("priority", "pending_reason", "resolution_date", "resolution_code", "solution", "public_log")
CHANGE = (
    "reason",
    "requestor_id",
    "creation_date",
    "impact",
    "supervisor_group_id",
    "supervisor_id",
    "manager_group_id",
    "manager_id",
    "outage",
    "fallback",
    "parent_id",
)
APPROVAL = ("approval_date", "approval_comment")
CLASS_FIELDS = {
    "UserRequest": REQUEST,
    "Incident": REQUEST,
    "Problem": ("priority", "resolution_date"),
    "NormalChange": CHANGE + APPROVAL + ("acceptance_date", "acceptance_comment"),
    "EmergencyChange": CHANGE + APPROVAL,
    "RoutineChange": CHANGE,
}
PAGE_SIZE = 256
COLUMNS = (
    "itop_ticket_id",
    "ticket_ref",
    "ticket_class",
    "title",
    "description",
    "status",
    "operational_status",
    "priority",
    "pending_reason",
    "itop_org_id",
    "itop_caller_id",
    "itop_team_id",
    "itop_agent_id",
    "start_date",
    "last_update",
    "end_date",
    "close_date",
)


def journal(row, name):
    value = row.get(name)
    if value is None:
        return None
    if not isinstance(value, dict) or not isinstance(value.get("entries"), list):
        raise ItopError("Bentuk jurnal tidak dikenal")
    return Jsonb(value["entries"])


def normalize(kind, row):
    extra = CLASS_FIELDS[kind]
    missing = set(COMMON + extra).difference(row)
    if missing or not row.get("ref") or not row.get("status"):
        raise ItopError("Field tiket tidak lengkap")
    change = Jsonb({k: row[k] for k in extra}) if kind.endswith("Change") else None
    return (
        row["id"],
        row["ref"],
        kind,
        row["title"],
        row["description"],
        row["status"],
        row["operational_status"],
        row.get("priority") or None,
        row.get("pending_reason") or None,
        *(int(row[key] or 0) or None for key in ("org_id", "caller_id", "team_id", "agent_id")),
        *(
            row.get(key) or None
            for key in (
                "start_date",
                "last_update",
                "end_date",
                "close_date",
                "resolution_date",
                "resolution_code",
                "solution",
            )
        ),
        change,
        journal(row, "public_log"),
        journal(row, "private_log"),
    )


def collect(db, api, job):
    # No file contents or attachment rows stored permanently.
    db.execute("CREATE TEMP TABLE attached (kind text, remote_id bigint, PRIMARY KEY(kind,remote_id))")
    files = api.get_all("SELECT Attachment WHERE id > 0", "item_class,item_id", PAGE_SIZE)
    keys = {
        (r["item_class"], int(r["item_id"]))
        for r in files
        if r["item_class"] in CLASS_FIELDS and r["item_id"]
    }
    with db.cursor().copy("COPY attached FROM STDIN") as stream:
        for key in keys:
            stream.write_row(key)

    fields = ", ".join(COLUMNS)
    db.execute(f"CREATE TEMP TABLE incoming AS SELECT {fields} FROM tickets WITH NO DATA")
    db.execute("""ALTER TABLE incoming ADD PRIMARY KEY(itop_ticket_id),
        ADD resolution_date timestamp, ADD resolution_code text, ADD solution text,
        ADD change_data jsonb, ADD public_log jsonb, ADD private_log jsonb""")
    where = "id > 0"
    if job["since"]:
        where += f" AND last_update >= '{job['since']:%Y-%m-%d %H:%M:%S}'"
    expected, count = 0, 0
    for kind, extra in CLASS_FIELDS.items():
        db.execute("UPDATE ticket_syncs SET stage=%s WHERE id=%s", (kind, job["id"]))
        rows = api.get_all(f"SELECT {kind} WHERE {where}", ",".join(COMMON + extra), PAGE_SIZE)
        for batch in batched(rows, PAGE_SIZE):
            with db.cursor().copy("COPY incoming FROM STDIN") as stream:
                for row in batch:
                    stream.write_row(normalize(kind, row))
            count += len(batch)
            db.execute("UPDATE ticket_syncs SET ticket_count=%s WHERE id=%s", (count, job["id"]))
    if not job["since"]:
        expected, _ = api.get("SELECT Ticket WHERE id > 0", "ref", limit=1)
        if count != expected:
            raise ItopError("Jumlah per class tidak cocok dengan total Ticket")
    db.execute(
        "UPDATE ticket_syncs SET stage='publish', expected=%s WHERE id=%s",
        (expected if not job["since"] else count, job["id"]),
    )


def publish(db, job_id):
    fields = ", ".join(COLUMNS)
    changes = ", ".join(f"{k}=excluded.{k}" for k in COLUMNS[1:])
    enabled = jobs.flag("AUDIT_AUTO_PREPROCESS_ENABLED")
    with db.transaction():
        if enabled:
            # Compare the pre-publication image, ignoring sync bookkeeping.
            incoming = ", ".join("i." + k for k in COLUMNS)
            current = ", ".join("t." + k for k in COLUMNS)
            db.execute(f"""CREATE TEMP TABLE dirty ON COMMIT DROP AS
                SELECT i.itop_ticket_id FROM incoming i
                LEFT JOIN tickets t USING(itop_ticket_id)
                LEFT JOIN ticket_details d ON d.ticket_id=t.id
                LEFT JOIN ticket_logs p ON p.ticket_id=t.id AND p.kind='public'
                LEFT JOIN ticket_logs r ON r.ticket_id=t.id AND r.kind='private'
                WHERE d.ticket_id IS NULL OR
                ROW({incoming},i.resolution_date,i.resolution_code,i.solution,
                    i.change_data::text,i.public_log::text,i.private_log::text)
                IS DISTINCT FROM ROW({current},d.resolution_date,d.resolution_code,d.solution,
                    d.change_data::text,p.entries::text,r.entries::text)""")
        db.execute("""CREATE TEMP TABLE transitions ON COMMIT DROP AS
            SELECT i.itop_ticket_id, t.status AS previous_status, i.status AS new_status
            FROM incoming i LEFT JOIN tickets t USING(itop_ticket_id)
            WHERE i.status IS DISTINCT FROM t.status""")
        db.execute(f"""INSERT INTO tickets ({fields})
            SELECT {fields} FROM incoming ORDER BY itop_ticket_id
            ON CONFLICT (itop_ticket_id) DO UPDATE SET {changes}, synced_at=now()""")
        db.execute("""INSERT INTO ticket_status_history(ticket_id,previous_status,new_status,source_last_update)
            SELECT t.id,x.previous_status,x.new_status,t.last_update
            FROM transitions x JOIN tickets t USING(itop_ticket_id)""")
        db.execute("""INSERT INTO ticket_details(ticket_id,resolution_date,resolution_code,solution,change_data)
            SELECT t.id,i.resolution_date,i.resolution_code,i.solution,i.change_data
            FROM incoming i JOIN tickets t USING(itop_ticket_id)
            ON CONFLICT (ticket_id) DO UPDATE SET resolution_date=excluded.resolution_date,
            resolution_code=excluded.resolution_code,solution=excluded.solution,change_data=excluded.change_data""")
        db.execute("""DELETE FROM ticket_logs l USING incoming i, tickets t
            WHERE t.itop_ticket_id=i.itop_ticket_id AND l.ticket_id=t.id""")
        db.execute("""INSERT INTO ticket_logs(ticket_id,kind,entries)
            SELECT t.id,x.kind,x.entries FROM incoming i JOIN tickets t USING(itop_ticket_id)
            CROSS JOIN LATERAL (VALUES ('public',i.public_log),('private',i.private_log)) x(kind,entries)
            WHERE x.entries IS NOT NULL""")
        flags_sql = """WITH flags AS (
            SELECT t.id, a.remote_id IS NOT NULL AS present FROM tickets t
            LEFT JOIN attached a ON a.kind=t.ticket_class AND a.remote_id=t.itop_ticket_id
        ) UPDATE tickets t SET has_attachment=f.present FROM flags f
            WHERE t.id=f.id AND t.has_attachment IS DISTINCT FROM f.present"""
        if enabled:
            db.execute(f"""WITH changed AS ({flags_sql} RETURNING t.itop_ticket_id)
                INSERT INTO dirty SELECT * FROM changed""")
            jobs.enqueue(db, "SELECT t.id FROM dirty JOIN tickets t USING(itop_ticket_id)")
        else:
            db.execute(flags_sql)
        db.execute(
            """UPDATE ticket_syncs SET status='completed',finished_at=now(),stage='done'
                      WHERE id=%s""",
            (job_id,),
        )


class SyncBusy(Exception):
    pass


def reserve(full_refresh=False):
    """The background runner owns this session and its lock until completion."""
    db = connect()
    try:
        db.autocommit = True
        if not db.execute("SELECT pg_try_advisory_lock(473812,4) AS ok").fetchone()["ok"]:
            raise SyncBusy()
        db.execute("""UPDATE ticket_syncs SET status='failed',finished_at=now(),
                      error_summary='Proses terputus' WHERE status='running'""")
        job = db.execute(
            """INSERT INTO ticket_syncs (status, stage, since)
            SELECT 'running','attachments',CASE WHEN %s THEN NULL ELSE
                (max(started_at) AT TIME ZONE 'Asia/Jakarta') - interval '5 minutes' END
            FROM ticket_syncs WHERE status='completed' RETURNING *""",
            (full_refresh,),
        ).fetchone()
        return db, job
    except Exception:
        db.close()
        raise


def execute(db, job):
    with db:
        try:
            with ItopApi(timeout=120) as api:
                collect(db, api, job)
            publish(db, job["id"])
        except Exception as error:  # noqa: BLE001 - record failures at the background task boundary
            # Never put response bodies, tokens, journals or SQL parameters into job errors.
            reason = type(error).__name__
            if isinstance(error, ItopError) and re.fullmatch(r"[a-zA-Z0-9 .,/-]{1,100}", str(error)):
                reason = str(error)
            logger.error("REST sync %s failed at %s", job["id"], reason)
            db.execute(
                """UPDATE ticket_syncs SET status='failed',finished_at=now(),error_summary=%s
                          WHERE id=%s""",
                (reason, job["id"]),
            )


if __name__ == "__main__":
    connection, current = reserve()
    execute(connection, current)
    with connect() as reader:
        result = reader.execute("SELECT * FROM ticket_syncs WHERE id=%s", (current["id"],)).fetchone()
        print(result)
        if result["status"] != "completed":
            raise SystemExit(1)
