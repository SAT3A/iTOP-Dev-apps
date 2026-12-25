"""Task 03. Only synthetic rows in the disposable database created by test_env.py."""

import json
import os
import re
import secrets
import unittest
from datetime import datetime
from unittest.mock import patch
from urllib.parse import urlsplit

import psycopg
import ticket_fixtures as fx
from psycopg.types.json import Jsonb

from app.audit import snapshot
from app.audit.schemas import TicketSnapshot
from app.auth import TokenError, create_access_token
from app.db import connect, database_url
from app.fetch_tickets import sync


class SnapshotAccess(unittest.TestCase):
    def setUp(self):
        self.enterContext(
            patch.dict(
                os.environ,
                {
                    "AUTH_JWT_SECRET": secrets.token_urlsafe(40),
                    "AUTH_TOKEN_EXPIRE_MINUTES": "60",
                    "TICKET_PRIVATE_LOG_USERS": "synthetic.reviewer",
                },
            )
        )
        self.reviewer = create_access_token("synthetic.reviewer")[0]
        self.reader = create_access_token("synthetic.reader")[0]

    def read(self, ticket_id=fx.LOCAL_ID, token=None):
        return snapshot.get_ticket_snapshot(
            ticket_id, access_token=token or self.reviewer
        )


class SnapshotErrors(SnapshotAccess):
    @patch.object(snapshot, "connect")
    def test_untrusted_identity_rejected_before_connection(self, connection):
        for token in ("", None, "synthetic.reviewer", {"sub": "synthetic.reviewer"}):
            with self.subTest(token=token), self.assertRaises(TokenError):
                snapshot.get_ticket_snapshot(fx.LOCAL_ID, access_token=token)
        connection.assert_not_called()

    @patch.object(snapshot, "connect")
    def test_invalid_inventory_id(self, connection):
        for invalid in (0, -1, True, 2**63, None, fx.REF, "30144", 1.5):
            with self.subTest(value=invalid), self.assertRaises(ValueError):
                self.read(invalid)
        connection.assert_not_called()

    @patch.object(snapshot, "connect")
    def test_query_failure_is_sanitized_and_closes_transaction(self, connection):
        db = connection.return_value.__enter__.return_value
        db.execute.return_value.fetchone.return_value = {"ticket_class": "UserRequest"}
        with (
            patch.object(
                snapshot,
                "_read_journals",
                side_effect=psycopg.OperationalError("private marker"),
            ),
            self.assertRaises(snapshot.SnapshotReadError) as err,
        ):
            self.read()
        self.assertNotIn("private marker", str(err.exception))
        connection.return_value.__exit__.assert_called_once()

    @patch.object(
        snapshot, "connect", side_effect=psycopg.OperationalError("secret marker")
    )
    def test_connection_failure_is_not_empty_data(self, _):
        with self.assertRaises(snapshot.SnapshotReadError) as err:
            self.read()
        self.assertNotIn("secret marker", str(err.exception))


def insert_case(db, name, local_id):
    kind, source = fx.ticket_cases()[name]
    values = sync.normalize(kind, source)
    fields = sync.COLUMNS
    db.execute(
        f"""INSERT INTO tickets (id, {", ".join(fields)}, has_attachment)
            VALUES (%s, {", ".join(["%s"] * len(fields))}, %s)""",
        (local_id, *values[: len(fields)], name == "pending"),
    )
    db.execute(
        """INSERT INTO ticket_details
           (ticket_id, resolution_date, resolution_code, solution, change_data)
           VALUES (%s,%s,%s,%s,%s)""",
        (local_id, *values[len(fields) : -2]),
    )
    for journal_kind, entries in zip(("public", "private"), values[-2:]):
        if entries is not None:
            db.execute(
                "INSERT INTO ticket_logs(ticket_id,kind,entries) VALUES (%s,%s,%s)",
                (local_id, journal_kind, entries),
            )
    if name == "closed":
        for observation in fx.OBSERVATIONS:
            db.execute(
                """INSERT INTO ticket_status_history
                   (ticket_id,previous_status,new_status,source_last_update,observed_at)
                   VALUES (%s,%s,%s,%s,%s)""",
                (local_id, *observation),
            )


class LocalSnapshot(SnapshotAccess):
    def setUp(self):
        if not re.fullmatch(r"/audit_t_[0-9a-f]{8}", urlsplit(database_url()).path):
            self.skipTest("Run scripts/test_env.py with a disposable database")
        super().setUp()
        self.ids = {name: fx.LOCAL_ID + i for i, name in enumerate(fx.ticket_cases())}
        with connect() as writer:
            self.assertRegex(writer.info.dbname, r"^audit_t_[0-9a-f]{8}$")
            for name, local_id in self.ids.items():
                insert_case(writer, name, local_id)
        # Only after successful commit. A real second connection must see the seed.
        self.addCleanup(self.remove_cases)

    def remove_cases(self):
        with connect() as writer:
            self.assertRegex(writer.info.dbname, r"^audit_t_[0-9a-f]{8}$")
            writer.execute(
                "DELETE FROM tickets WHERE id=ANY(%s)", (list(self.ids.values()),)
            )

    def test_identity_metadata_and_complete_local_fields(self):
        result = self.read()
        meta = result.snapshot_metadata
        self.assertEqual(
            (meta.ticket_id, meta.itop_ticket_id, meta.ticket_ref),
            (30144, 36678, "R-036724"),
        )
        self.assertEqual(meta.schema_version, "1.0")
        self.assertIsNotNone(meta.captured_at.utcoffset())
        self.assertIsNotNone(meta.synced_at.utcoffset())
        self.assertEqual(meta.synced_at, result.ticket.synced_at)
        self.assertEqual(result.ticket.start_date, datetime.fromisoformat(fx.CREATED))
        self.assertIsNone(result.ticket.last_update.tzinfo)
        self.assertTrue(result.ticket.has_attachment)
        self.assertEqual(result.ticket.itop_agent_id, 504)
        self.assertEqual(result.data_quality.upstream_completeness, "UNKNOWN")
        with connect() as db:
            actual = db.execute(
                "SELECT * FROM tickets WHERE id=%s", (fx.LOCAL_ID,)
            ).fetchone()
        self.assertEqual(result.ticket.model_dump(), actual)

    def test_missing_ticket_and_wrong_identifier(self):
        for ident in (fx.SOURCE_ID, 9999999):
            with self.assertRaises(snapshot.TicketNotFound):
                self.read(ident)

    def test_authorized_public_and_private_exact_order_and_duplicates(self):
        journals = self.read().journals
        for journal, source in [
            (journals.public, fx.public_entries()),
            (journals.private, fx.private_entries()),
        ]:
            self.assertEqual(journal.availability, "AVAILABLE")
            self.assertEqual(journal.count, len(source))
            self.assertEqual(list(journal.entries), source)
        self.assertEqual(journals.private.entries[1], journals.private.entries[2])
        self.assertNotEqual(
            journals.private.entries[0]["message"],
            journals.private.entries[1]["message"],
        )
        self.assertGreater(
            journals.public.entries[1]["date"], journals.public.entries[2]["date"]
        )
        self.assertEqual(journals.public.entries[2]["message"], "")
        self.assertTrue(journals.public.entries[2]["message_html"])

    def test_reader_sql_excludes_private_and_does_not_reveal_existence(self):
        with patch.object(
            psycopg.Connection,
            "execute",
            autospec=True,
            side_effect=psycopg.Connection.execute,
        ) as execute:
            result = self.read(token=self.reader)
        journal_queries = [
            c.args for c in execute.call_args_list if "ticket_logs" in c.args[1]
        ]
        self.assertEqual(len(journal_queries), 1)
        self.assertIn("kind=ANY", journal_queries[0][1])
        self.assertEqual(journal_queries[0][2], (fx.LOCAL_ID, ["public"]))
        self.assertEqual(result.journals.public.count, 6)
        denied = result.journals.private
        self.assertEqual(
            denied.model_dump(exclude_none=True), {"availability": "ACCESS_DENIED"}
        )
        self.assertNotIn("Restarted test consumer", result.model_dump_json())
        with connect() as db:
            db.execute(
                "DELETE FROM ticket_logs WHERE ticket_id=%s AND kind='private'",
                (fx.LOCAL_ID,),
            )
        self.assertEqual(self.read(token=self.reader).journals.private, denied)
        self.assertEqual(self.read().journals.private.availability, "MISSING")

    def test_empty_missing_and_not_applicable(self):
        empty = self.read(self.ids["assigned"]).journals.public
        self.assertEqual(
            (empty.availability, empty.count, empty.entries), ("EMPTY", 0, ())
        )
        missing = self.read(self.ids["generic"]).journals.public
        self.assertEqual(
            (missing.availability, missing.count, missing.entries),
            ("MISSING", None, None),
        )
        for name in ("problem", "routine", "emergency", "normal"):
            result = self.read(self.ids[name])
            self.assertEqual(result.journals.public.availability, "NOT_APPLICABLE")
            self.assertIsNone(result.journals.public.count)
            self.assertEqual(result.journals.private.availability, "EMPTY")

    def test_detail_applicability_nulls_and_all_classes(self):
        for name, (kind, source) in fx.ticket_cases().items():
            with self.subTest(case=name):
                result = self.read(self.ids[name])
                self.assertEqual(result.ticket.ticket_class, kind)
                self.assertEqual(result.data_quality.detail_row, "PRESENT")
                if kind.endswith("Change"):
                    self.assertEqual(
                        result.data_quality.applicable_detail_fields, ("change_data",)
                    )
                    self.assertEqual(
                        result.details.change_data,
                        {k: source[k] for k in sync.CLASS_FIELDS[kind]},
                    )
                elif kind == "Problem":
                    self.assertEqual(
                        result.data_quality.applicable_detail_fields,
                        ("resolution_date",),
                    )
                    self.assertIsNone(result.ticket.start_date)
                else:
                    self.assertEqual(
                        result.data_quality.applicable_detail_fields,
                        ("resolution_date", "resolution_code", "solution"),
                    )
        self.assertIsNone(self.read(self.ids["resolved"]).details.solution)
        self.assertEqual(self.read(self.ids["closed"]).details.resolution_code, "fixed")

    def test_missing_detail_row_differs_from_null_fields(self):
        self.assertTrue(
            all(v is None for v in self.read().details.model_dump().values())
        )
        with connect() as db:
            db.execute("DELETE FROM ticket_details WHERE ticket_id=%s", (fx.LOCAL_ID,))
        result = self.read()
        self.assertIsNone(result.details)
        self.assertEqual(result.data_quality.detail_row, "MISSING")
        self.assertIn("solution", result.data_quality.applicable_detail_fields)

    def test_complete_402_and_serialization(self):
        result = self.read(self.ids["event"])
        payload = json.loads(result.model_dump_json())
        self.assertEqual(payload["ticket"]["description"], fx.EVENT_HTML)
        self.assertEqual(payload["journals"]["public"]["count"], 402)
        self.assertEqual(payload["journals"]["public"]["entries"], fx.long_entries())
        self.assertEqual(
            TicketSnapshot.model_validate_json(result.model_dump_json()), result
        )

    def test_extra_source_fields_and_invalid_shape(self):
        extra = {"other": {"tags": ["lab", None]}, "message": "Original"}
        with connect() as db:
            db.execute(
                "UPDATE ticket_logs SET entries=%s WHERE ticket_id=%s AND kind='public'",
                (Jsonb([extra]), fx.LOCAL_ID),
            )
            db.execute(
                "UPDATE ticket_logs SET entries=%s WHERE ticket_id=%s AND kind='private'",
                (Jsonb([None, "invalid"]), fx.LOCAL_ID),
            )
        result = self.read()
        self.assertEqual(result.journals.public.entries, (extra,))
        self.assertEqual(
            result.journals.private.model_dump(exclude_none=True),
            {"availability": "UNKNOWN"},
        )

    def test_unknown_class_and_denial_precedence(self):
        with connect() as db:
            db.execute(
                "UPDATE tickets SET ticket_class='SyntheticFutureClass' WHERE id=%s",
                (fx.LOCAL_ID,),
            )
        result = self.read()
        self.assertIsNone(result.data_quality.applicable_detail_fields)
        self.assertEqual(result.journals.public.availability, "UNKNOWN")
        self.assertEqual(result.journals.private.availability, "UNKNOWN")
        self.assertEqual(
            self.read(token=self.reader).journals.private.availability, "ACCESS_DENIED"
        )

    def test_observations_in_increasing_id_order(self):
        self.assertEqual(self.read().status_history, ())
        history = self.read(self.ids["closed"]).status_history
        self.assertEqual(len(history), 3)
        self.assertLess(history[0].id, history[1].id)
        self.assertLess(history[1].id, history[2].id)
        for item, (old, new, updated, observed) in zip(history, fx.OBSERVATIONS):
            self.assertEqual((item.previous_status, item.new_status), (old, new))
            self.assertEqual(item.source_last_update, datetime.fromisoformat(updated))
            self.assertEqual(item.observed_at, datetime.fromisoformat(observed))

    def test_concurrent_commit_between_ticket_and_journal_reads(self):
        read_journals = snapshot._read_journals

        def commit_update(reader, ticket_id, *args):
            self.assertEqual(
                reader.execute("SHOW transaction_read_only").fetchone()[
                    "transaction_read_only"
                ],
                "on",
            )
            self.assertEqual(
                reader.execute("SHOW transaction_isolation").fetchone()[
                    "transaction_isolation"
                ],
                "repeatable read",
            )
            with connect() as writer:
                self.assertNotEqual(writer.info.backend_pid, reader.info.backend_pid)
                writer.execute(
                    "UPDATE tickets SET status='resolved' WHERE id=%s", (ticket_id,)
                )
                writer.execute(
                    "UPDATE ticket_details SET solution='Updated' WHERE ticket_id=%s",
                    (ticket_id,),
                )
                writer.execute(
                    "UPDATE ticket_logs SET entries='[]' WHERE ticket_id=%s",
                    (ticket_id,),
                )
                writer.execute(
                    """INSERT INTO ticket_status_history(ticket_id,previous_status,new_status)
                                  VALUES (%s,'pending','resolved')""",
                    (ticket_id,),
                )
            return read_journals(reader, ticket_id, *args)

        with patch.object(snapshot, "_read_journals", side_effect=commit_update):
            before = self.read()
        after = self.read()
        self.assertEqual(
            (before.ticket.status, before.details.solution), ("pending", None)
        )
        self.assertEqual(
            (before.journals.public.count, before.journals.private.count), (6, 4)
        )
        self.assertEqual(before.status_history, ())
        self.assertEqual(
            (after.ticket.status, after.details.solution), ("resolved", "Updated")
        )
        self.assertEqual(
            (after.journals.public.count, after.journals.private.count), (0, 0)
        )
        self.assertEqual(after.status_history[0].new_status, "resolved")
