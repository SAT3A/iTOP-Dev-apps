"""Trusted, local deterministic preprocessing. One connection per processing lane."""

import logging
import os
import re
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import UTC, datetime
from time import monotonic
from uuid import uuid4

import psycopg
from pydantic import ValidationError

from app.db import connect

from . import jobs, reuse, snapshot

log = logging.getLogger(__name__)


def grants():
    raw = os.getenv("AUDIT_WORKER_ORG_IDS", "")
    if not jobs.flag("AUDIT_AUTO_PREPROCESS_ENABLED") or not re.fullmatch(
        r"[1-9][0-9]{0,18}(,[1-9][0-9]{0,18})*", raw
    ):
        raise PermissionError
    orgs = frozenset(map(int, raw.split(",")))
    if max(orgs) >= 2**63:
        raise PermissionError
    return orgs, jobs.flag("AUDIT_WORKER_PRIVATE")


def process(db, ticket_id):
    orgs, private = grants()

    @contextmanager
    def session():
        with db.transaction():
            yield db

    data = snapshot._read(ticket_id, private, session=session, orgs=orgs)
    source = snapshot._assemble(*data)
    if any(
        j.availability == snapshot.Availability.UNKNOWN
        for j in (source.journals.public, source.journals.private)
    ):
        raise snapshot.SnapshotReadError

    def authorize(key, _):
        current, allowed = grants()
        if source.ticket.itop_org_id not in current or allowed == key.denied:
            raise PermissionError
        if not db.execute(
            "SELECT 1 FROM tickets WHERE id=%s AND itop_org_id=%s",
            (ticket_id, source.ticket.itop_org_id),
        ).fetchone():
            raise PermissionError

    return reuse._process(
        source, None, datetime.now(UTC), session=session, authorize=authorize
    )


def classify(exc):
    if isinstance(exc, snapshot.TicketNotFound):
        return "REMOVED", False
    if isinstance(exc, PermissionError):
        return "AUTH", False
    if isinstance(exc, snapshot.SnapshotReadError):
        return "STRUCTURE", False
    if isinstance(exc, (psycopg.OperationalError, psycopg.InterfaceError)):
        return "DATABASE", True
    if isinstance(exc, (TimeoutError, MemoryError)):
        return "RESOURCE", True
    if isinstance(exc, (reuse.FactStorageError, ValidationError, psycopg.Error)):
        return "STORAGE", False
    if isinstance(exc, (ValueError, TypeError, OverflowError)):
        return "INVALID", False
    return "INTERNAL", False


def step(db, worker, config):
    with db.transaction():
        job = jobs.claim(db, worker, config.lease_seconds)
    if not job:
        return False
    started = monotonic()
    result = error = None
    retry = False
    try:
        result = process(db, job["ticket_id"])
    except Exception as exc:  # noqa: BLE001 - sanitize at job/CLI boundary
        error, retry = classify(exc)
    with db.transaction():
        row = jobs.finish(db, job, result, error, retry)
    log.info(
        "ticket=%d status=%s outcome=%s elapsed_ms=%.1f wait_ms=%.1f",
        job["ticket_id"],
        row["status"] if row else "EXPIRED",
        error or result.outcome,
        (monotonic() - started) * 1000,
        (job["started_at"] - job["requested_at"]).total_seconds() * 1000,
    )
    return True


def run(stop, once=False, maximum=None):
    config = jobs.settings()
    grants()
    worker = uuid4()

    def lane(limit):
        count = 0
        with connect() as db:
            db.autocommit = True
            db.execute(
                "SELECT set_config('statement_timeout',%s,false)",
                (str(config.lease_seconds * 1000),),
            )
            while count < limit and not stop.is_set():
                if not step(db, worker, config):
                    break
                count += 1
        return count

    total = 0
    with ThreadPoolExecutor(config.concurrency) as pool:
        while not stop.is_set():
            size = (
                min(config.batch_size, maximum - total)
                if maximum is not None
                else config.batch_size
            )
            if not size:
                break
            width = min(config.concurrency, size)
            try:
                count = sum(
                    pool.map(
                        lane, [size // width + (i < size % width) for i in range(width)]
                    )
                )
            except psycopg.Error:
                log.error("DATABASE")
                if once or maximum is not None:
                    raise
                stop.wait(config.poll_seconds)
                continue
            total += count
            if once or (maximum is not None and not count):
                break
            if not count:
                stop.wait(config.poll_seconds)
    return total
