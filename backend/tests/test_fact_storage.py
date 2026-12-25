"""Task 05. PostgreSQL cases run only under scripts/test_env.py."""

import os
import re
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier
from unittest.mock import patch
from urllib.parse import urlsplit

import psycopg
import ticket_fixtures as fx
from alembic import command
from alembic.config import Config
from pydantic import ValidationError
from sqlalchemy import create_engine
from sqlalchemy.pool import NullPool
from test_audit_processing import NOW, sample
from test_ticket_snapshot import SnapshotAccess, insert_case

from app.audit import reuse
from app.audit.fingerprint import source_fingerprint as digest
from app.audit.processing import process_ticket_snapshot
from app.audit.schemas import Availability, Observation
from app.audit.snapshot import TicketNotFound
from app.audit.storage import StoragePayload, storage_payload
from app.auth import TokenError
from app.db import connect, database_url


class FingerprintTests(unittest.TestCase):
    def test_stable_heartbeat_and_identity(self):
        s = sample()
        tomorrow = NOW + timedelta(days=1)
        updated = s.model_copy(
            update={
                "ticket": s.ticket.model_copy(update={"synced_at": tomorrow}),
                "snapshot_metadata": s.snapshot_metadata.model_copy(
                    update={"captured_at": tomorrow, "synced_at": tomorrow}
                ),
            }
        )
        self.assertEqual(digest(s), digest(updated))
        self.assertEqual(digest(s), digest(sample()))
        self.assertRegex(digest(s), r"^[a-f0-9]{64}$")
        for field, value in (
            ("status", "assigned"),
            ("operational_status", "closed"),
            ("title", "Other"),
            ("description", "Edited"),
            ("itop_agent_id", 771),
            ("priority", "3"),
            ("has_attachment", False),
        ):
            self.assertNotEqual(
                digest(s),
                digest(
                    s.model_copy(
                        update={"ticket": s.ticket.model_copy(update={field: value})}
                    )
                ),
            )
        self.assertNotEqual(digest(s), digest(sample(solution="Solved")))
        self.assertNotEqual(digest(s), digest(sample(no_details=True)))
        observation = Observation(
            id=1,
            previous_status=None,
            new_status="pending",
            observed_at=NOW,
            source_last_update=None,
        )
        self.assertNotEqual(
            digest(s), digest(s.model_copy(update={"status_history": (observation,)}))
        )

    def test_journal_boundaries(self):
        entries = fx.public_entries()
        original = digest(sample())
        for changed in (
            entries[::-1],
            entries + [entries[0]],
            [{**entries[0], "message_html": "edited"}, *entries[1:]],
        ):
            self.assertNotEqual(original, digest(sample(public=changed)))
        self.assertNotEqual(original, digest(sample(private=[fx.entry("new")])))
        cases = [{}, *({"message": x} for x in (None, "", [], 0, False))]
        self.assertEqual(len({digest(sample(public=[x])) for x in cases}), len(cases))
        self.assertEqual(
            len(
                {
                    digest(sample(private=x))
                    for x in (
                        [],
                        Availability.MISSING,
                        Availability.NOT_APPLICABLE,
                        Availability.ACCESS_DENIED,
                        Availability.UNKNOWN,
                    )
                }
            ),
            5,
        )
        self.assertEqual(
            digest(sample(public=[{"message": "a", "user_id": 1}])),
            digest(sample(public=[{"user_id": 1, "message": "a"}])),
        )

    def test_change_order_protects_member_references(self):
        s = sample()

        def changed(d):
            return s.model_copy(
                update={
                    "details": s.details.model_copy(
                        update={"change_data": {"items": [d]}}
                    )
                }
            )

        a = changed({"x": "password=exampleAlpha", "y": 2})
        b = changed({"y": 2, "x": "password=exampleAlpha"})
        self.assertNotEqual(digest(a), digest(b))
        paths = [
            process_ticket_snapshot(t, NOW).sensitive_data.detections[0].source_field
            for t in (a, b)
        ]
        self.assertEqual(
            paths,
            ["details.change_data.items[0]{0}", "details.change_data.items[0]{1}"],
        )

    def test_credentials_and_invalid_source(self):
        a, b = (sample(description="password=example" + x) for x in ("Alpha", "Bravo"))
        self.assertNotEqual(digest(a), digest(b))
        self.assertEqual(
            process_ticket_snapshot(a, NOW).masked_normalized,
            process_ticket_snapshot(b, NOW).masked_normalized,
        )
        with self.assertRaisesRegex(ValueError, "fingerprint"):
            digest(sample(public=[{"message": float("nan")}]))

    def test_allowlist_and_roundtrip(self):
        for name in fx.ticket_cases():
            p = storage_payload(process_ticket_snapshot(sample(name), NOW))
            self.assertEqual(
                StoragePayload.model_validate_json(p.model_dump_json(), strict=True), p
            )
        for obj in (sample(), process_ticket_snapshot(sample(), NOW)):
            with self.assertRaises(TypeError):
                reuse._insert(None, None, obj)
        for group in ("status", "evidence", "coverage", "unsafe"):
            p = storage_payload(process_ticket_snapshot(sample(), NOW)).model_dump(
                mode="json"
            )
            if group == "status":
                p["static_facts"]["ticket"]["status"] = "password=example"
            elif group == "coverage":
                p["sensitive_data"]["coverage"]["empty"]["unknown_key"] = 3
            elif group == "evidence":
                p["static_facts"]["evidence"]["created_at"] = ["arbitrary"]
            else:
                p["masked_text"]["private_journals"][0]["user_login"] = "example"
            with self.assertRaises(ValidationError):
                StoragePayload.model_validate(p)


class FactDatabase(SnapshotAccess):
    def setUp(self):
        if not re.fullmatch(r"/audit_t_[0-9a-f]{8}", urlsplit(database_url()).path):
            self.skipTest("Requires scripts/test_env.py")
        super().setUp()
        with connect() as db:
            self.assertRegex(db.info.dbname, r"^audit_t_[0-9a-f]{8}$")
            insert_case(db, "pending", fx.LOCAL_ID)
        self.addCleanup(self.cleanup_db)

    def cleanup_db(self):
        with connect() as db:
            self.assertRegex(db.info.dbname, r"^audit_t_[0-9a-f]{8}$")
            db.execute("DELETE FROM audit_ticket_observations")
            db.execute("DELETE FROM audit_ticket_facts")
            db.execute("DELETE FROM tickets WHERE id=%s", (fx.LOCAL_ID,))

    def run_service(self, token=None, when=NOW):
        return reuse.get_or_process_ticket_facts(
            fx.LOCAL_ID, access_token=token or self.reviewer, evaluation_time=when
        )

    def change(self, value):
        with connect() as db:
            db.execute(
                "UPDATE tickets SET description=%s WHERE id=%s", (value, fx.LOCAL_ID)
            )

    def timeline(self):
        with connect() as db:
            return [
                r["artifact_id"]
                for r in db.execute(
                    "SELECT artifact_id FROM audit_ticket_observations ORDER BY captured_at,id"
                )
            ]

    def test_hit_and_heartbeat(self):
        a = self.run_service()
        self.assertEqual(a.outcome, "CREATED")
        with connect() as db:
            db.execute("UPDATE tickets SET synced_at=now() WHERE id=%s", (fx.LOCAL_ID,))
        with patch.object(
            reuse,
            "process_ticket_snapshot",
            side_effect=AssertionError("unexpected processing"),
        ):
            b = self.run_service(when=NOW + timedelta(hours=1))
        self.assertEqual(b.outcome, "REUSED")
        self.assertEqual(a.payload, b.payload)
        self.assertEqual(self.timeline(), [a.artifact_id])
        self.assertEqual(a.artifact_id, b.artifact_id)
        self.assertEqual(
            b.temporal.ticket_age_seconds, a.temporal.ticket_age_seconds + 3600
        )
        self.assertEqual(
            b.temporal.inactivity_seconds, a.temporal.inactivity_seconds + 3600
        )

    def test_a_b_a_and_version(self):
        a = self.run_service()
        self.change("edited")
        b = self.run_service()
        self.assertEqual(b.outcome, "REPROCESSED")
        self.change("Synthetic lab request")
        again = self.run_service()
        self.assertEqual(a.artifact_id, again.artifact_id)
        self.assertEqual(again.outcome, "REUSED")
        self.assertEqual(self.timeline(), [a.artifact_id, b.artifact_id, a.artifact_id])
        with patch.object(
            reuse,
            "_versions",
            return_value=a.compatibility.model_copy(
                update={"processed_version": "1.1"}
            ),
        ):
            c = self.run_service()
        self.assertEqual(c.outcome, "REPROCESSED")
        self.assertNotEqual(a.artifact_id, c.artifact_id)
        with connect() as db:
            self.assertEqual(
                db.execute("SELECT count(*) AS n FROM audit_ticket_facts").fetchone()[
                    "n"
                ],
                3,
            )

    def test_historical_evidence(self):
        first = self.run_service()
        with connect() as db:
            db.execute(
                """UPDATE ticket_logs SET entries=(SELECT jsonb_agg(value ORDER BY n DESC)
                FROM jsonb_array_elements(entries) WITH ORDINALITY x(value,n))
                WHERE ticket_id=%s AND kind='public'""",
                (fx.LOCAL_ID,),
            )
        second = self.run_service()
        self.assertNotEqual(first.artifact_id, second.artifact_id)
        with connect() as db:
            old = db.execute(
                "SELECT static_facts FROM audit_ticket_facts WHERE id=%s",
                (first.artifact_id,),
            ).fetchone()["static_facts"]
        self.assertEqual(
            old["evidence"]["first_public_message_at"],
            ["journals.public.entries[0].date"],
        )
        self.assertEqual(
            second.payload.static_facts.evidence["first_public_message_at"],
            ("journals.public.entries[5].date",),
        )

    def test_safe_columns_and_logs(self):
        secret = "synthetic" + "ExampleOnly"
        self.change(
            "<p>Password: "
            + secret
            + "</p><p>This email is confidential password="
            + secret
            + "</p>"
        )
        with self.assertNoLogs(level="DEBUG"):
            r = self.run_service()
        self.assertEqual(r.payload.sensitive_data.total_occurrences, 2)
        self.assertIn(
            "RAW", {d.detection_stage for d in r.payload.sensitive_data.detections}
        )
        with connect() as db:
            for table in ("audit_ticket_facts", "audit_ticket_observations"):
                value = db.execute(
                    f"SELECT to_jsonb(t)::text AS body FROM {table} t"
                ).fetchone()["body"]
                self.assertTrue(
                    secret not in value
                    and "<p>" not in value
                    and self.reviewer not in value
                )
        self.assertTrue(secret not in r.model_dump_json())
        self.change("password=syntheticBravo")
        b = self.run_service()
        self.change("password=syntheticAlpha")
        c = self.run_service()
        self.assertEqual(b.payload.masked_text, c.payload.masked_text)
        self.assertNotEqual(b.artifact_id, c.artifact_id)

    def test_authorization_both_orders_and_revocation(self):
        self.change("public")
        with connect() as db:
            db.execute(
                """UPDATE ticket_logs SET entries='[{"message":"password=syntheticOnly"}]'
                WHERE ticket_id=%s AND kind='private'""",
                (fx.LOCAL_ID,),
            )
        reader = self.run_service(self.reader)
        reviewer = self.run_service()
        self.assertEqual((reader.outcome, reviewer.outcome), ("CREATED", "CREATED"))
        self.assertEqual(reviewer.payload.sensitive_data.total_occurrences, 1)
        self.assertNotEqual(reviewer.artifact_id, reader.artifact_id)
        self.assertEqual(self.run_service(self.reader).artifact_id, reader.artifact_id)
        with patch.dict(os.environ, TICKET_PRIVATE_LOG_USERS=""):
            denied = self.run_service()
        self.assertEqual(denied.artifact_id, reader.artifact_id)
        self.assertEqual(
            denied.payload.static_facts.data_quality.private, Availability.ACCESS_DENIED
        )
        self.assertIsNone(denied.payload.masked_text.private_journals)
        self.assertIsNone(denied.payload.static_facts.journals.total_journal_count)
        self.assertEqual(denied.payload.stats.journal_entries_processed, 6)
        self.assertNotIn("journals.private", denied.payload.model_dump_json())
        self.assertEqual(denied.payload.sensitive_data.total_occurrences, 0)
        self.assertEqual(self.run_service().artifact_id, reviewer.artifact_id)
        self.assertEqual(len(self.timeline()), 2)
        with connect() as db:
            db.execute(
                "UPDATE ticket_logs SET entries='[]' WHERE kind='private' AND ticket_id=%s",
                (fx.LOCAL_ID,),
            )
        self.assertEqual(
            self.run_service().payload.static_facts.data_quality.private,
            Availability.EMPTY,
        )
        self.assertEqual(self.run_service(self.reader).artifact_id, reader.artifact_id)
        self.assertEqual(len(self.timeline()), 3)

    def test_revoked_during_processing_fails_closed(self):
        def revoke(*args):
            os.environ["TICKET_PRIVATE_LOG_USERS"] = ""
            return process_ticket_snapshot(*args)

        with (
            patch.object(reuse, "process_ticket_snapshot", side_effect=revoke),
            self.assertRaises(TokenError),
        ):
            self.run_service()
        self.assertEqual(self.timeline(), [])

    def test_bare_jwt_and_secondary_fields(self):
        self.change("Synthetic note " + self.reviewer)
        r = self.run_service()
        self.assertTrue(self.reviewer not in r.model_dump_json())
        with connect() as db:
            db.execute(
                "UPDATE tickets SET status='password=syntheticOnly' WHERE id=%s",
                (fx.LOCAL_ID,),
            )
        with self.assertRaises(reuse.FactStorageError) as exc:
            self.run_service()
        self.assertTrue("syntheticOnly" not in str(exc.exception))
        self.assertEqual(self.timeline(), [r.artifact_id])

    def test_concurrent_cpu_and_atomic_publication(self):
        gate = Barrier(2)

        def simultaneous(*args):
            gate.wait(timeout=12)
            return process_ticket_snapshot(*args)

        with (
            patch.object(reuse, "process_ticket_snapshot", side_effect=simultaneous),
            ThreadPoolExecutor(2) as pool,
        ):
            results = list(pool.map(lambda _: self.run_service(), range(2)))
        self.assertEqual({r.outcome for r in results}, {"CREATED", "REUSED"})
        self.assertEqual(results[0].artifact_id, results[1].artifact_id)
        self.assertEqual(len(self.timeline()), 1)

    def test_delayed_completion(self):
        old = self.read()
        self.change("later")
        newer = self.run_service()
        with patch.object(reuse, "get_ticket_snapshot", return_value=old):
            earlier = self.run_service()
        self.assertEqual(self.timeline(), [earlier.artifact_id, newer.artifact_id])
        self.assertEqual(self.run_service().artifact_id, newer.artifact_id)

    def test_late_middle_of_interval(self):
        a = self.run_service()
        self.change("late")
        mid = self.read()
        self.change("Synthetic lab request")
        self.run_service()
        with patch.object(reuse, "get_ticket_snapshot", return_value=mid):
            b = self.run_service()
        self.assertEqual(self.timeline(), [a.artifact_id, b.artifact_id, a.artifact_id])

    def test_rollback_and_safe_errors(self):
        for target in ("connect", "_insert", "_observe"):
            with (
                patch.object(
                    reuse, target, side_effect=psycopg.Error("synthetic marker")
                ),
                self.assertRaises(reuse.FactStorageError) as err,
            ):
                self.run_service()
            self.assertNotIn("marker", str(err.exception))
            self.assertEqual(self.timeline(), [])
        self.assertEqual(self.run_service().outcome, "CREATED")

    def test_corrupt_payload_and_immutability(self):
        r = self.run_service()
        with self.assertRaises(psycopg.Error), connect() as db:
            db.execute(
                "UPDATE audit_ticket_facts SET stats='{}' WHERE id=%s", (r.artifact_id,)
            )
        with connect() as db:
            db.execute(
                "ALTER TABLE audit_ticket_facts DISABLE TRIGGER immutable_ticket_artifact"
            )
            db.execute(
                "UPDATE audit_ticket_facts SET stats='{}' WHERE id=%s", (r.artifact_id,)
            )
            db.execute(
                "ALTER TABLE audit_ticket_facts ENABLE TRIGGER immutable_ticket_artifact"
            )
        with self.assertRaises(reuse.FactStorageError):
            self.run_service()

    def test_bad_requests(self):
        with self.assertRaises(TokenError):
            self.run_service("not-a-token")
        with (
            patch("app.auth.tokens.time.time", return_value=9999999999),
            self.assertRaises(TokenError),
        ):
            self.run_service()
        with self.assertRaises(ValueError):
            self.run_service(when=NOW.replace(tzinfo=None))
        for number, error in (
            (0, ValueError),
            (True, ValueError),
            (777777, TicketNotFound),
        ):
            with self.assertRaises(error):
                reuse.get_or_process_ticket_facts(
                    number, access_token=self.reviewer, evaluation_time=NOW
                )

    def test_detach_retains_history(self):
        result = self.run_service()
        with connect() as db:
            db.execute("DELETE FROM tickets WHERE id=%s", (fx.LOCAL_ID,))
            item = db.execute(
                "SELECT ticket_id,original_ticket_id FROM audit_ticket_facts WHERE id=%s",
                (result.artifact_id,),
            ).fetchone()
        self.assertEqual(item, {"ticket_id": None, "original_ticket_id": fx.LOCAL_ID})
        self.assertEqual(self.timeline(), [result.artifact_id])

    def test_migration_cycle(self):
        before = self.read()
        config = Config("alembic.ini")
        engine = create_engine(
            database_url().replace("postgresql://", "postgresql+psycopg://", 1),
            poolclass=NullPool,
        )
        with engine.connect() as connection:
            config.attributes["connection"] = connection
            command.downgrade(config, "0010_tickets_only")
            try:
                with connect() as db:
                    self.assertIsNone(
                        db.execute(
                            "SELECT to_regclass('audit_ticket_facts') AS t"
                        ).fetchone()["t"]
                    )
            finally:
                command.upgrade(config, "head")
        after = self.read()
        self.assertEqual(digest(before), digest(after))
        self.assertEqual(self.run_service().outcome, "CREATED")
