"""KOKI: logika tiket (OQL, field, filter, validasi).
Nggak tau soal HTTP/FastAPI. Cuma nyiapin "resep" lalu nyuruh itop_rest belanja.
"""
import re

from app.fetch_tickets.itop_rest import ItopApi

TICKET_CLASS = "UserRequest"
STATUSES = {"new", "assigned", "pending", "resolved", "closed"}
FIELDS = "ref,title,status,priority,pending_reason,start_date,last_update"
REF_PATTERN = re.compile(r"[A-Z]{1,12}-\d{1,20}")


def get_tickets(status="pending", limit=25, page=1):
    """List tiket per status, satu halaman."""
    if status not in STATUSES:
        raise ValueError(f"Status tidak dikenal: {status}")
    oql = f"SELECT {TICKET_CLASS} WHERE status = '{status}'"
    with ItopApi() as itop:
        total, rows = itop.get(oql, FIELDS, limit=limit, page=page)
    return {"total": total, "page": page, "limit": limit, "items": rows}


def get_ticket(ref):
    """Detail satu tiket berdasarkan ref (contoh: R-038162). None kalau nggak ada."""
    if not REF_PATTERN.fullmatch(ref):
        raise ValueError(f"Format ref tidak valid: {ref}")
    oql = f"SELECT {TICKET_CLASS} WHERE ref = '{ref}'"
    with ItopApi() as itop:
        _, rows = itop.get(oql, FIELDS, limit=1)
    return rows[0] if rows else None
