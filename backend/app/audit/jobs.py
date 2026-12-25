"""Queue operations. Caller owns the transaction."""

import os
from uuid import uuid4

from pydantic import BaseModel, Field


def flag(name):
    value = os.getenv(name, "false").lower()
    if value not in ("true", "false"):
        raise ValueError(name)
    return value == "true"


class Settings(BaseModel):
    batch_size: int = Field(ge=1, le=500)
    concurrency: int = Field(ge=1, le=8)
    poll_seconds: int = Field(ge=1, le=300)
    max_attempts: int = Field(ge=1, le=10)
    lease_seconds: int = Field(ge=10, le=3600)


def settings():
    defaults = {
        "batch_size": 10,
        "concurrency": 1,
        "poll_seconds": 5,
        "max_attempts": 3,
        "lease_seconds": 300,
    }
    return Settings(
        **{k: os.getenv("AUDIT_WORKER_" + k.upper(), v) for k, v in defaults.items()}
    )


def enqueue(db, select_ids, params=()):
    # select_ids is internal SQL only. Keep live ownership even when dirty.
    return db.execute(
        f"""
        INSERT INTO audit_preprocessing_jobs AS j(ticket_id,max_attempts)
        SELECT DISTINCT id,%s::int FROM ({select_ids}) candidates ORDER BY id
        ON CONFLICT(ticket_id) DO UPDATE SET
        generation=j.generation+1,requested_at=clock_timestamp(),available_at=clock_timestamp(),
        max_attempts=excluded.max_attempts,attempts=0,completed_at=NULL,
        error_code=NULL,outcome=NULL,artifact_id=NULL,
        started_at=CASE WHEN j.status='PROCESSING' THEN j.started_at END,
        status=CASE WHEN j.status='PROCESSING' THEN j.status ELSE 'PENDING' END
        """,
        (settings().max_attempts, *params),
    ).rowcount


def claim(db, worker, seconds):
    # Retire one exhausted abandonment per claim, keeping transactions bounded.
    db.execute("""UPDATE audit_preprocessing_jobs SET status='FAILED',error_code='LEASE',
        completed_at=clock_timestamp(),worker_id=NULL,lease_until=NULL,claim_token=NULL
        WHERE ticket_id=(SELECT ticket_id FROM audit_preprocessing_jobs
        WHERE status='PROCESSING' AND lease_until<=now() AND attempts>=max_attempts
        ORDER BY lease_until LIMIT 1 FOR UPDATE SKIP LOCKED)""")
    return db.execute(
        """WITH ready AS (
        SELECT ticket_id FROM audit_preprocessing_jobs
        WHERE (status IN ('PENDING','RETRY') AND available_at<=now())
           OR (status='PROCESSING' AND lease_until<=now() AND attempts<max_attempts)
        ORDER BY available_at,ticket_id LIMIT 1 FOR UPDATE SKIP LOCKED)
        UPDATE audit_preprocessing_jobs j SET status='PROCESSING',claimed=generation,
        attempts=attempts+1,started_at=clock_timestamp(),worker_id=%s,claim_token=%s,
        lease_until=clock_timestamp()+%s*interval '1 second', error_code=NULL
        FROM ready WHERE j.ticket_id=ready.ticket_id RETURNING j.*""",
        (worker, uuid4(), seconds),
    ).fetchone()


def finish(db, job, result=None, error=None, retry=False):
    state = (
        "COMPLETED"
        if result
        else ("RETRY" if retry and job["attempts"] < job["max_attempts"] else "FAILED")
    )
    delay = min(300, 5 * 2 ** (job["attempts"] - 1))
    return db.execute(
        """UPDATE audit_preprocessing_jobs SET
        status=CASE WHEN generation<>claimed THEN 'PENDING' ELSE %s END,
        outcome=CASE WHEN generation=claimed THEN %s END,
        artifact_id=CASE WHEN generation=claimed THEN %s::uuid END,
        error_code=CASE WHEN generation=claimed THEN %s END,
        completed_at=CASE WHEN generation=claimed AND %s THEN clock_timestamp() END,
        available_at=CASE WHEN generation=claimed AND %s THEN clock_timestamp()+%s*interval '1 second'
                          ELSE available_at END,
        worker_id=NULL,claim_token=NULL,lease_until=NULL
        WHERE ticket_id=%s AND claim_token=%s AND status='PROCESSING'
          AND lease_until>clock_timestamp() RETURNING status""",
        (
            state,
            result.outcome if result else None,
            result.artifact_id if result else None,
            error,
            state != "RETRY",
            state == "RETRY",
            delay,
            job["ticket_id"],
            job["claim_token"],
        ),
    ).fetchone()
