import os
from argparse import Namespace
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from threading import Event
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

import psycopg
import ticket_fixtures as fx
from test_ticket_snapshot import SnapshotAccess

from app.audit import jobs, reuse, worker
from app.db import connect
from app.fetch_tickets import sync
from scripts.enqueue_preprocessing import enqueue


def rows(n):
    return [
        dict(fx.ticket_cases()["pending"][1], id=700000 + i, ref=f"R-{700000 + i}")
        for i in range(n)
    ]


class Source:
    def __init__(self, data, attached):
        self.data = data
        self.attached = attached

    def get_all(self, q, *args):
        if q.startswith("SELECT Attachment"):
            return self.attached
        return self.data if q.startswith("SELECT UserRequest") else []

    def get(self, *args, **kwargs):
        return len(self.data), []


class Fixture(SnapshotAccess):
    def setUp(self):
        super().setUp()
        self.enterContext(
            patch.dict(
                os.environ,
                AUDIT_AUTO_PREPROCESS_ENABLED="true",
                AUDIT_WORKER_ORG_IDS="501",
                AUDIT_WORKER_PRIVATE="true",
                AUDIT_WORKER_MAX_ATTEMPTS="3",
                AUDIT_WORKER_CONCURRENCY="1",
                AUDIT_WORKER_BATCH_SIZE="10",
            )
        )
        self.db = self.enterContext(connect())
        self.assertRegex(self.db.info.dbname, r"^audit_t_[0-9a-f]{8}$")
        self.db.autocommit = True
        self.clean()
        self.addCleanup(self.clean)
        self.data = rows(1)
        self.config = jobs.settings()

    def clean(self):
        self.db.execute(
            "TRUNCATE audit_preprocessing_jobs,tickets,audit_ticket_facts CASCADE"
        )

    def publish(self, data=None, attached=(), since=None):
        self.db.execute("DROP TABLE IF EXISTS pg_temp.incoming,pg_temp.attached")
        sync.collect(
            self.db,
            Source(self.data if data is None else data, attached),
            {"id": -1, "since": since},
        )
        sync.publish(self.db, -1)

    def job(self):
        return self.db.execute("SELECT * FROM audit_preprocessing_jobs").fetchone()

    def claim(self):
        with self.db.transaction():
            return jobs.claim(self.db, uuid4(), 60)

    def expire(self):
        self.db.execute(
            "UPDATE audit_preprocessing_jobs SET lease_until=CASE WHEN status='PROCESSING' THEN now()-interval '1 minute' END,available_at=now()"
        )

    def step(self):
        return worker.step(self.db, uuid4(), self.config)

    def request(self):
        jobs.enqueue(self.db, "SELECT id FROM tickets")

    def count(self):
        return self.db.execute("SELECT count(*) n FROM audit_ticket_facts").fetchone()[
            "n"
        ]


class Automatic(Fixture):
    def test_disabled(self):
        os.environ["AUDIT_AUTO_PREPROCESS_ENABLED"] = "false"
        self.publish()
        self.assertIsNone(self.job())
        with self.assertRaises(PermissionError):
            worker.run(Event(), True)

    def test_invalid(self):
        for key, value in [
            ("CONCURRENCY", "0"),
            ("LEASE_SECONDS", "-1"),
            ("BATCH_SIZE", "9999"),
            ("POLL_SECONDS", "0"),
            ("MAX_ATTEMPTS", "30"),
        ]:
            with (
                patch.dict(os.environ, {"AUDIT_WORKER_" + key: value}),
                self.assertRaises(ValueError),
            ):
                jobs.settings()
        for value in ("", "*", "0", "501,"):
            with (
                patch.dict(os.environ, AUDIT_WORKER_ORG_IDS=value),
                self.assertRaises(PermissionError),
            ):
                worker.grants()
        with (
            patch.dict(os.environ, AUDIT_WORKER_PRIVATE="yes"),
            self.assertRaises(ValueError),
        ):
            worker.grants()

    def test_rollback(self):
        with self.assertRaises(RuntimeError), self.db.transaction():
            self.publish()
            self.assertEqual(self.job()["status"], "PENDING")
            raise RuntimeError
        self.assertIsNone(self.job())
        with (
            patch.object(jobs, "enqueue", side_effect=ValueError),
            self.assertRaises(ValueError),
        ):
            self.publish()
        self.assertFalse(self.db.execute("SELECT 1 FROM tickets").fetchone())

    def test_changes(self):
        self.publish()
        self.publish()
        self.assertEqual(self.job()["generation"], 1)
        for gen, key in enumerate(
            ("description", "solution", "public_log", "private_log", "status"), 2
        ):
            self.data[0][key] = (
                {"entries": [fx.entry("updated")]}
                if key.endswith("log")
                else "assigned"
            )
            self.publish()
            self.assertEqual(self.job()["generation"], gen)
        self.publish(
            [], [{"item_class": "UserRequest", "item_id": 700000}], datetime.now()
        )
        self.assertEqual(self.job()["generation"], 7)
        self.step()
        self.assertEqual(self.job()["status"], "COMPLETED")
        self.assertFalse(self.step())

    def test_dirty(self):
        self.publish()
        first = self.claim()
        result = worker.process(self.db, first["ticket_id"])
        self.data[0]["description"] = "new"
        self.publish()
        jobs.finish(self.db, first, result)
        self.assertEqual(self.job()["status"], "PENDING")
        self.step()
        self.assertEqual(self.job()["outcome"], "REPROCESSED")
        self.assertEqual(self.count(), 2)

    def test_ownership(self):
        self.publish()
        with connect() as db:
            old = jobs.claim(db, uuid4(), 60)
            self.assertIsNone(self.claim())
        self.assertIsNone(self.claim())
        self.expire()
        self.assertIsNone(jobs.finish(self.db, old, error="AUTH"))
        new = self.claim()
        self.assertNotEqual(old["claim_token"], new["claim_token"])
        self.assertIsNone(jobs.finish(self.db, old, error="AUTH"))
        self.expire()
        self.claim()
        self.expire()
        self.assertIsNone(self.claim())
        self.assertEqual(self.job()["error_code"], "LEASE")

    def test_retry(self):
        self.publish()
        with (
            patch.object(
                worker, "process", side_effect=psycopg.OperationalError("SECRET")
            ),
            self.assertLogs(worker.log, "INFO") as logs,
        ):
            self.step()
            self.assertEqual(self.job()["status"], "RETRY")
            self.assertFalse(self.step())
        self.assertNotIn("SECRET", str(logs.output) + str(self.job()))
        self.expire()
        self.step()
        self.assertEqual(self.job()["outcome"], "CREATED")

    def test_failed(self):
        self.publish()
        with patch.object(worker, "process", side_effect=TimeoutError):
            for _ in range(3):
                self.step()
                self.expire()
        self.assertEqual(self.job()["status"], "FAILED")
        args = Namespace(after=0, ticket_id=None, failed=True, limit=1, dry_run=True)
        self.assertEqual(enqueue(args), 1)
        self.assertEqual(self.job()["status"], "FAILED")
        args.dry_run = False
        self.assertEqual(enqueue(args), 1)
        self.assertEqual(self.job()["attempts"], 0)
        self.db.execute("DELETE FROM tickets")
        self.step()
        self.assertEqual(self.job()["error_code"], "REMOVED")

    def test_denied(self):
        self.publish()
        os.environ["AUDIT_WORKER_ORG_IDS"] = "502"
        self.step()
        self.assertEqual(self.job()["error_code"], "AUTH")
        self.assertEqual(self.count(), 0)
        self.data[0]["description"] = "changed"
        self.publish()
        self.assertEqual(self.job()["status"], "PENDING")

    def test_privacy(self):
        self.publish()
        self.step()
        private = self.job()["artifact_id"]
        reader = reuse.get_or_process_ticket_facts(
            self.job()["ticket_id"],
            access_token=self.reader,
            evaluation_time=datetime.now(UTC),
        )
        self.assertNotEqual(private, reader.artifact_id)
        os.environ["AUDIT_WORKER_PRIVATE"] = "false"
        self.request()
        self.step()
        self.assertEqual(self.job()["artifact_id"], reader.artifact_id)
        self.assertEqual(self.job()["outcome"], "REUSED")
        self.assertNotIn(self.reader, str(self.job()))

    def test_race(self):
        self.publish()
        with ThreadPoolExecutor(2) as pool:
            future = pool.submit(
                reuse.get_or_process_ticket_facts,
                self.job()["ticket_id"],
                access_token=self.reviewer,
                evaluation_time=datetime.now(UTC),
            )
            self.step()
            self.assertEqual(future.result().artifact_id, self.job()["artifact_id"])
        self.assertEqual(self.count(), 1)

    def test_stop(self):
        self.publish()
        stop = Event()
        stop.set()
        self.assertEqual(worker.run(stop), 0)
        self.assertEqual(self.job()["status"], "PENDING")
        self.assertEqual(worker.run(Event(), once=True), 1)
        self.assertEqual(self.job()["status"], "COMPLETED")

    def test_migration_without_backfill(self):
        from alembic import command
        from alembic.config import Config
        from sqlalchemy import create_engine
        from sqlalchemy.pool import NullPool

        from app.db import database_url

        self.publish()
        self.step()
        before = self.db.execute("SELECT * FROM tickets").fetchall()
        engine = create_engine(
            database_url().replace("postgresql://", "postgresql+psycopg://", 1),
            poolclass=NullPool,
        )
        config = Config("alembic.ini")
        with engine.connect() as connection:
            config.attributes["connection"] = connection
            command.downgrade(config, "0011_ticket_facts")
            try:
                self.assertIsNone(
                    self.db.execute(
                        "SELECT to_regclass('audit_preprocessing_jobs') AS q"
                    ).fetchone()["q"]
                )
            finally:
                command.upgrade(config, "head")
        self.assertIsNone(self.job())
        self.assertEqual(self.count(), 1)
        self.assertEqual(before, self.db.execute("SELECT * FROM tickets").fetchall())

    def test_version_and_recovery(self):
        self.publish()
        job = self.claim()
        first = worker.process(self.db, job["ticket_id"])
        self.expire()
        self.step()
        self.assertEqual(self.job()["artifact_id"], first.artifact_id)
        self.assertEqual(self.job()["outcome"], "REUSED")
        self.request()
        with patch.object(
            reuse,
            "_versions",
            return_value=first.compatibility.model_copy(
                update={"normalizer_version": "next"}
            ),
        ):
            self.step()
        self.assertEqual(self.job()["outcome"], "REPROCESSED")
        self.assertEqual(self.count(), 2)

    def test_bounded(self):
        self.publish(rows(5))
        os.environ["AUDIT_WORKER_CONCURRENCY"] = "2"
        self.assertEqual(worker.run(Event(), maximum=3), 3)
        self.assertEqual(self.count(), 3)
        self.assertEqual(worker.run(Event(), once=True), 2)
        self.assertEqual(self.count(), 5)


class WorkerUnit(TestCase):
    def test_missing_grant_before_io(self):
        with (
            patch.dict(
                os.environ,
                AUDIT_AUTO_PREPROCESS_ENABLED="true",
                AUDIT_WORKER_ORG_IDS="",
            ),
            patch.object(worker, "connect") as connection,
        ):
            with self.assertRaises(PermissionError):
                worker.run(Event(), once=True)
            connection.assert_not_called()

    def test_default_off(self):
        with patch.dict(os.environ, clear=True):
            self.assertFalse(jobs.flag("AUDIT_AUTO_PREPROCESS_ENABLED"))
            os.environ.update(
                AUDIT_AUTO_PREPROCESS_ENABLED="true", AUDIT_WORKER_ORG_IDS="501"
            )
            self.assertEqual(worker.grants(), ({501}, False))

    def test_safe_codes(self):
        for error, expected in [
            (reuse.FactStorageError("SECRET"), ("STORAGE", False)),
            (worker.snapshot.SnapshotReadError("SECRET"), ("STRUCTURE", False)),
            (psycopg.errors.SerializationFailure("SECRET"), ("DATABASE", True)),
            (PermissionError("SECRET"), ("AUTH", False)),
            (RuntimeError("SECRET"), ("INTERNAL", False)),
        ]:
            self.assertEqual(worker.classify(error), expected)

    def test_no_permission_override(self):
        with self.assertRaises(TypeError):
            worker.process(None, 1, allow_private=True)
        with self.assertRaises(TypeError):
            reuse.get_or_process_ticket_facts(
                1,
                access_token="",
                evaluation_time=datetime.now(UTC),
                allow_private=True,
            )
