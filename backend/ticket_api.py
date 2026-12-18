from typing import Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query
from psycopg.errors import UniqueViolation

from audit_db import connect

router = APIRouter(tags=["Tickets"])
Period = Literal["all", "today", "7d", "30d"]
DAYS = {"today": 1, "7d": 7, "30d": 30}
SUMMARY = """id, ticket_id, itop_attachment_id, item_class, creation_date, file_name,
    mime_type, file_size, extraction_status, extraction_method, character_count,
    page_count, error_message, extracted_at"""


def required(row):
    if row is None:
        raise HTTPException(404, "Data tidak ditemukan")
    return row


@router.post("/ticket-sync", status_code=202)
def start_sync(period: Period = "all", full_refresh: bool = False):
    try:
        with connect() as db:
            return db.execute("""INSERT INTO ticket_syncs(period,full_refresh)
                VALUES (%s,%s) RETURNING *""", (period, full_refresh)).fetchone()
    except UniqueViolation:
        raise HTTPException(409, "Sinkronisasi masih berjalan") from None


@router.get("/ticket-sync/{sync_id}")
def get_sync(sync_id: int):
    with connect() as db:
        return required(db.execute("SELECT * FROM ticket_syncs WHERE id=%s", (sync_id,)).fetchone())


@router.get("/tickets")
def inventory(period: Period = "all", has_attachment: bool | None = None,
              limit: int = Query(25, ge=1, le=100), offset: int = Query(0, ge=0)):
    with connect() as db:
        return db.execute("""
            SELECT t.*, a.*, attachment_count>0 AS has_attachment
            FROM tickets t CROSS JOIN LATERAL (
                SELECT count(*) AS attachment_count,
                    count(*) FILTER (WHERE extraction_status='completed') AS completed,
                    count(*) FILTER (WHERE extraction_status IN ('blocked','failed','unsupported')) AS issues
                FROM ticket_attachments WHERE ticket_id=t.id
            ) a
            WHERE (%(days)s::int IS NULL OR t.start_date >=
                (now() AT TIME ZONE 'Asia/Jakarta')::date - (%(days)s::int - 1))
              AND (%(filter)s::boolean IS NULL OR (attachment_count>0)=%(filter)s)
            ORDER BY start_date DESC NULLS LAST, t.id DESC LIMIT %(limit)s OFFSET %(offset)s
        """, dict(days=DAYS.get(period), filter=has_attachment, limit=limit, offset=offset)).fetchall()


@router.get("/tickets/{ticket_id}/attachments")
def ticket_files(ticket_id: int):
    with connect() as db:
        return db.execute(f"SELECT {SUMMARY} FROM ticket_attachments WHERE ticket_id=%s ORDER BY itop_attachment_id",
                          (ticket_id,)).fetchall()


@router.get("/attachments/statistics")
def statistics():
    with connect() as db:
        counts = db.execute("""SELECT extraction_status, count(*) AS n
            FROM ticket_attachments GROUP BY extraction_status""").fetchall()
        return {"blocked": db.execute(f"SELECT {SUMMARY} FROM ticket_attachments WHERE extraction_status='blocked' LIMIT 1").fetchone(),
                "latest": db.execute("SELECT * FROM ticket_syncs ORDER BY id DESC LIMIT 1").fetchone(),
                "tickets": db.execute("SELECT count(*) AS n FROM tickets").fetchone()["n"],
                "counts": {r["extraction_status"]: r["n"] for r in counts}}


@router.get("/attachments/{attachment_id}")
def get_file(attachment_id: UUID):
    with connect() as db:
        return required(db.execute(f"SELECT {SUMMARY}, extracted_text FROM ticket_attachments WHERE id=%s",
                                   (attachment_id,)).fetchone())


@router.post("/attachments/{attachment_id}/retry", status_code=202)
def retry(attachment_id: UUID):
    with connect() as db:
        row = db.execute("""UPDATE ticket_attachments SET extraction_status='pending', error_message=NULL
            WHERE id=%s AND extraction_status IN ('failed','blocked','unsupported') RETURNING id""",
                         (attachment_id,)).fetchone()
        if not row:
            raise HTTPException(409, "Lampiran tidak tersedia untuk dicoba ulang")
        return row
