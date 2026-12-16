import os

from fastapi import APIRouter, HTTPException

from audit_db import connect, lock_audit_state


router = APIRouter(prefix="/demo/audit-results-reset")


def enabled():
    return os.getenv("AUDIT_DEMO_RESET") == "1"


@router.get("")
def reset_available():
    return {"enabled": enabled()}


@router.delete("")
def reset_results():
    if not enabled():
        raise HTTPException(404, "Fitur reset demo dinonaktifkan")
    with connect() as db:
        lock_audit_state(db)
        if db.execute("SELECT 1 FROM audit_runs WHERE status = 'running' LIMIT 1").fetchone():
            raise HTTPException(409, "Tunggu audit yang sedang berjalan selesai sebelum reset")
        removed = db.execute("DELETE FROM audit_results").rowcount
        db.execute("""
            UPDATE audit_runs SET results_reset_at = now()
            WHERE status = 'completed' AND results_reset_at IS NULL
        """)
        return {"removed_results": removed}
