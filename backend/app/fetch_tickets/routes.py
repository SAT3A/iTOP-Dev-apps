"""PELAYAN: daftar endpoint yang dipanggil frontend.

Cuma terima request, oper ke service, terjemahin error jadi HTTP status.
"""

from typing import Literal

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query

from app.auth import current_user
from app.fetch_tickets import inventory, service, sync
from app.fetch_tickets.itop_rest import ItopError

router = APIRouter(prefix="/v2/tickets", tags=["Tickets v2"], dependencies=[Depends(current_user)])


@router.get("")
def list_tickets(status: str = "pending", limit: int = Query(25, ge=1, le=100), page: int = Query(1, ge=1)):
    try:
        return service.get_tickets(status, limit, page)
    except ValueError as error:
        raise HTTPException(422, str(error)) from None
    except ItopError as error:
        raise HTTPException(502, f"iTop: {error}") from None


@router.post("/sync", status_code=202)
def start_rest_sync(background: BackgroundTasks, full_refresh: bool = False):
    try:
        db, job = sync.reserve(full_refresh)
    except sync.SyncBusy:
        raise HTTPException(409, "Sinkronisasi REST masih berjalan") from None
    background.add_task(sync.execute, db, job)
    return job


@router.get("/sync/latest")
def latest_rest_sync():
    return inventory.progress()


@router.get("/sync/{sync_id}")
def rest_sync_status(sync_id: int):
    result = inventory.progress(sync_id)
    if not result:
        raise HTTPException(404, "Sinkronisasi tidak ditemukan")
    return result


@router.get("/inventory")
def local_inventory(
    page: int = Query(1, ge=1, le=10000000),
    limit: int = Query(25, ge=1, le=100),
    ticket_class: str | None = None,
    status: str | None = None,
    has_attachment: bool | None = None,
    ref: str | None = None,
):
    return inventory.page(page, limit, ticket_class, status, has_attachment, ref)


@router.get("/inventory/by-ref/{ticket_ref}")
def local_detail_by_ref(ticket_ref: str, user: str = Depends(current_user)):
    """Cari detail lokal dengan nomor tiket lengkap, misalnya R-038162."""
    try:
        result = inventory.detail_by_ref(ticket_ref, user)
    except inventory.AmbiguousTicketRef:
        raise HTTPException(409, "Nomor tiket tidak unik. Gunakan ID lokal.") from None
    if not result:
        raise HTTPException(404, "Tiket lokal tidak ditemukan")
    return result


@router.get("/inventory/{ticket_id}")
def local_detail(ticket_id: int, user: str = Depends(current_user)):
    result = inventory.detail(ticket_id, user)
    if not result:
        raise HTTPException(404, "Tiket lokal tidak ditemukan")
    return result


@router.get("/inventory/{ticket_id}/logs/{kind}")
def ticket_log(
    ticket_id: int,
    kind: Literal["public", "private"],
    page: int = Query(1, ge=1, le=10000000),
    limit: int = Query(20, ge=1, le=100),
    user: str = Depends(current_user),
):
    if kind == "private" and not inventory.private_access(user):
        raise HTTPException(403, "Tidak ada akses ke jurnal privat")
    result = inventory.logs(ticket_id, kind, page, limit)
    if result is None:
        raise HTTPException(404, "Jurnal tidak tersedia")
    return result


@router.get("/{ref}")
def ticket_detail(ref: str):
    try:
        ticket = service.get_ticket(ref)
    except ValueError as error:
        raise HTTPException(422, str(error)) from None
    except ItopError as error:
        raise HTTPException(502, f"iTop: {error}") from None
    if ticket is None:
        raise HTTPException(404, "Tiket tidak ditemukan")
    return ticket
