"""Operator only. No implicit bulk actions."""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.audit import jobs, worker
from app.db import connect


def enqueue(args):
    orgs, _ = worker.grants()
    filters = ["t.itop_org_id=ANY(%s)", "t.id>%s"]
    params = [list(orgs), args.after]
    if args.ticket_id:
        filters.append("t.id=%s")
        params.append(args.ticket_id)
    if args.failed:
        filters.append("j.status='FAILED'")
    elif not args.ticket_id:
        filters.append("j.ticket_id IS NULL")
    query = (
        """SELECT t.id FROM tickets t LEFT JOIN audit_preprocessing_jobs j
        ON j.ticket_id=t.id WHERE """
        + " AND ".join(filters)
        + " ORDER BY t.id LIMIT %s"
    )
    with connect() as db:
        ids = [r["id"] for r in db.execute(query, (*params, args.limit or 1))]
        if ids and not args.dry_run:
            return jobs.enqueue(
                db,
                "SELECT id FROM tickets WHERE id=ANY(%s) AND itop_org_id=ANY(%s)",
                (ids, list(orgs)),
            )
        return len(ids)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--ticket-id", type=int)
    group.add_argument("--limit", type=int)
    parser.add_argument("--after", type=int, default=0)
    parser.add_argument("--failed", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    if (
        args.after < 0
        or (args.ticket_id is not None and args.ticket_id < 1)
        or (args.limit is not None and not 1 <= args.limit <= 1000)
    ):
        parser.error("Invalid range")
    try:
        print("candidates" if args.dry_run else "requested", enqueue(args))
    except Exception as exc:  # noqa: BLE001 - sanitize at job/CLI boundary
        sys.exit(worker.classify(exc)[0])
