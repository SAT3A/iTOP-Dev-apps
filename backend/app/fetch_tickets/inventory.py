"""Read the local REST inventory. Keep journals out of list responses."""

from app.db import connect
from app.envfile import private_log_users


def progress(sync_id=None):
    with connect() as db:
        return db.execute(
            """SELECT s.*,
            CASE WHEN s.status='running' AND NOT EXISTS (
                SELECT 1 FROM pg_locks WHERE locktype='advisory' AND classid=473812
                  AND objid=4 AND objsubid=2 AND granted
                  AND database=(SELECT oid FROM pg_database WHERE datname=current_database())
            ) THEN true ELSE false END AS interrupted
            FROM ticket_syncs s WHERE (%(id)s::bigint IS NULL OR s.id=%(id)s)
            ORDER BY s.id DESC LIMIT 1""",
            {"id": sync_id},
        ).fetchone()


def page(number, limit, ticket_class=None, status=None, has_attachment=None, ref=None):
    params = {
        "ticket_class": ticket_class,
        "status": status,
        "has_attachment": has_attachment,
        "ref": ref,
        "limit": limit,
        "offset": (number - 1) * limit,
    }
    where = """WHERE (%(ticket_class)s::text IS NULL OR ticket_class=%(ticket_class)s)
        AND (%(status)s::text IS NULL OR status=%(status)s)
        AND (%(has_attachment)s::boolean IS NULL OR has_attachment=%(has_attachment)s)
        AND (%(ref)s::text IS NULL OR ticket_ref=%(ref)s)"""
    with connect() as db:
        db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        total = db.execute("SELECT count(*) AS n FROM tickets " + where, params).fetchone()["n"]
        rows = db.execute(
            """SELECT id,itop_ticket_id,ticket_ref,ticket_class,title,status,
            operational_status,priority,start_date,last_update,has_attachment FROM tickets """
            + where
            + " ORDER BY start_date DESC NULLS LAST,id DESC LIMIT %(limit)s OFFSET %(offset)s",
            params,
        ).fetchall()
        options = db.execute("""SELECT ticket_class, array_agg(DISTINCT status ORDER BY status) AS statuses
                               FROM tickets GROUP BY ticket_class ORDER BY ticket_class""").fetchall()
    return {"total": total, "page": number, "limit": limit, "items": rows, "filters": options}


def private_access(user):
    return user in {s.strip() for s in private_log_users().split(",") if s.strip()}


class AmbiguousTicketRef(Exception):
    pass


def detail(ticket_id, user):
    return _detail(ticket_id, user, by_ref=False)


def detail_by_ref(ticket_ref, user):
    return _detail(ticket_ref, user, by_ref=True)


def _detail(value, user, *, by_ref):
    column = "t.ticket_ref" if by_ref else "t.id"
    with connect() as db:
        rows = db.execute(
            f"""SELECT t.*,d.resolution_date,d.resolution_code,d.solution,d.change_data
            FROM tickets t LEFT JOIN ticket_details d ON d.ticket_id=t.id
            WHERE {column}=%s LIMIT 2""",
            (value,),
        ).fetchall()
        if not rows:
            return None
        if len(rows) > 1:
            raise AmbiguousTicketRef
        row = rows[0]
        ticket_id = row["id"]
        row["logs"] = db.execute(
            """SELECT kind,jsonb_array_length(entries) AS count FROM ticket_logs
            WHERE ticket_id=%s AND (kind='public' OR %s) ORDER BY kind DESC""",
            (ticket_id, private_access(user)),
        ).fetchall()
        row["history"] = db.execute(
            """SELECT previous_status,new_status,source_last_update,observed_at
            FROM ticket_status_history WHERE ticket_id=%s ORDER BY id DESC""",
            (ticket_id,),
        ).fetchall()
        row["analysis"] = db.execute(
            """SELECT model,source_last_update,created_at,result
            FROM ticket_ai_results WHERE ticket_id=%s ORDER BY id DESC LIMIT 1""",
            (ticket_id,),
        ).fetchone()
        return row


def logs(ticket_id, kind, number, limit):
    with connect() as db:
        return db.execute(
            """SELECT jsonb_array_length(entries) AS total,
              ARRAY(SELECT entries->n FROM generate_series(%s::integer,
                least(%s::integer,jsonb_array_length(entries))-1) AS n) AS items
            FROM ticket_logs WHERE ticket_id=%s AND kind=%s""",
            ((number - 1) * limit, number * limit, ticket_id, kind),
        ).fetchone()
