"""Characterize REST inventory responses with real JWT checks and isolated PostgreSQL."""

import os
import re
import secrets
import unittest
from contextlib import nullcontext
from datetime import datetime
from unittest.mock import Mock, patch
from urllib.parse import urlsplit

import ticket_fixtures as fx
from fastapi.testclient import TestClient
from psycopg.types.json import Jsonb

from app.auth import create_access_token
from app.db import connect, database_url
from app.fetch_tickets import inventory, sync
from app.fetch_tickets.itop_rest import ItopApi, ItopError
from app.main import app

ROOT = "/v2/tickets/inventory"
DETAIL = f"{ROOT}/{fx.LOCAL_ID}"
PUBLIC = DETAIL + "/logs/public"
PRIVATE = DETAIL + "/logs/private"


class SourceContract(unittest.TestCase):
    def test_fields_by_class(self):
        cases = fx.ticket_cases()
        self.assertEqual({kind for kind, _ in cases.values()}, set(sync.CLASS_FIELDS))
        for name, (kind, row) in cases.items():
            with self.subTest(name=name):
                self.assertEqual(set(row), {"id", *sync.COMMON, *sync.CLASS_FIELDS[kind]})
                values = sync.normalize(kind, row)
                columns = dict(zip(sync.COLUMNS, values))
                self.assertEqual(columns["itop_ticket_id"], row["id"])
                self.assertEqual(columns["ticket_class"], kind)
                self.assertEqual(columns["pending_reason"], row.get("pending_reason") or None)

    def test_missing_key_is_different_from_empty_value(self):
        kind, row = fx.ticket_cases()["resolved"]
        for key in ("solution", "public_log", "start_date", "title"):
            with self.subTest(key=key), self.assertRaises(ItopError):
                sync.normalize(kind, {k: v for k, v in row.items() if k != key})
        for key in ("ref", "status"):
            with self.subTest(key=key), self.assertRaises(ItopError):
                sync.normalize(kind, dict(row, **{key: ""}))

    def test_journal_requires_array_or_null(self):
        self.assertIsNone(sync.journal({"public_log": None}, "public_log"))
        self.assertEqual(sync.journal({"public_log": {"entries": []}}, "public_log").obj, [])
        for invalid in ([], {}, {"entries": None}, {"entries": "text"}):
            with self.subTest(value=invalid), self.assertRaises(ItopError):
                sync.journal({"public_log": invalid}, "public_log")

    def test_change_fields_are_class_specific(self):
        for name in ("routine", "emergency", "normal"):
            kind, row = fx.ticket_cases()[name]
            with self.subTest(kind=kind):
                change, public, _ = sync.normalize(kind, row)[-3:]
                self.assertIsNone(public)
                self.assertEqual(change.obj, {key: row[key] for key in sync.CLASS_FIELDS[kind]})
                self.assertEqual("approval_comment" in change.obj, name != "routine")
                self.assertEqual("acceptance_comment" in change.obj, name == "normal")


class AuthenticatedClient(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {
            "AUTH_JWT_SECRET": secrets.token_urlsafe(40), "AUTH_TOKEN_EXPIRE_MINUTES": "60",
            "TICKET_PRIVATE_LOG_USERS": "synthetic.reviewer",
        }))
        self.client = self.enterContext(TestClient(app))
        self.reader = self.headers("synthetic.reader")
        self.reviewer = self.headers("synthetic.reviewer")

    @staticmethod
    def headers(username):
        token, _ = create_access_token(username)
        return {"Authorization": f"Bearer {token}"}


class JournalAccess(AuthenticatedClient):
    @patch.object(inventory, "logs")
    def test_unauthenticated_denied_before_read(self, read):
        for path in (PUBLIC, PRIVATE):
            self.assertEqual(self.client.get(path).status_code, 401)
        read.assert_not_called()

    @patch.object(inventory, "logs")
    def test_private_denied_before_read_even_for_unknown_ticket(self, read):
        for path in (PRIVATE, ROOT + "/999999/logs/private"):
            self.assertEqual(self.client.get(path, headers=self.reader).status_code, 403)
        read.assert_not_called()

    @patch.object(inventory, "logs")
    def test_invalid_parameters_rejected_before_read(self, read):
        for query in ("page=0", "page=-1", "page=10000001", "limit=0", "limit=101", "limit=x"):
            with self.subTest(query=query):
                self.assertEqual(self.client.get(PUBLIC + "?" + query, headers=self.reader).status_code, 422)
        self.assertEqual(self.client.get(DETAIL + "/logs/other", headers=self.reader).status_code, 422)
        read.assert_not_called()


def seed_inventory(db):
    """Exercise the actual COPY, normalization and publish code without an HTTP client."""
    cases = fx.ticket_cases()
    db.execute(
        """INSERT INTO tickets (id, itop_ticket_id, ticket_ref, ticket_class, title)
           VALUES (%s, %s, %s, 'UserRequest', 'Seed')""",
        (fx.LOCAL_ID, fx.SOURCE_ID, fx.REF),
    )
    job = db.execute("INSERT INTO ticket_syncs(status) VALUES ('running') RETURNING *").fetchone()

    def read_rows(oql, fields, page_size):
        kind = oql.split()[1]
        if kind == "Attachment":
            return fx.attachment_rows()
        return [row for cls, row in cases.values() if cls == kind]

    api = Mock(spec=ItopApi)
    api.get_all.side_effect = read_rows
    api.get.return_value = (len(cases), [])
    sync.collect(db, api, job)
    sync.publish(db, job["id"])


class InventoryContract(AuthenticatedClient):
    def setUp(self):
        if not re.fullmatch(r"/audit_t_[0-9a-f]{8}", urlsplit(database_url()).path):
            self.skipTest("Requires scripts/test_env.py disposable database")
        super().setUp()
        self.db = connect()
        self.addCleanup(self.db.close)
        self.assertRegex(self.db.info.dbname, r"^audit_t_[0-9a-f]{8}$")
        self.enterContext(self.db.transaction(force_rollback=True))
        # TestClient reads the same uncommitted rows. No changes survive this test.
        self.enterContext(patch.object(inventory, "connect", return_value=nullcontext(self.db)))
        seed_inventory(self.db)

    def get(self, path, *, reviewer=False):
        response = self.client.get(path, headers=self.reviewer if reviewer else self.reader)
        self.assertEqual(response.status_code, 200, path)
        return response.json()

    def by_case(self, name):
        _, row = fx.ticket_cases()[name]
        return self.get(ROOT + "/by-ref/" + row["ref"])

    def test_identity_and_detail_shape(self):
        ticket = self.get(DETAIL)
        self.assertEqual(self.get(ROOT + "/by-ref/" + fx.REF), ticket)
        self.assertEqual((ticket["id"], ticket["itop_ticket_id"], ticket["ticket_ref"]),
                         (30144, 36678, "R-036724"))
        self.assertEqual(set(ticket), {
            "id", "itop_ticket_id", "ticket_ref", "ticket_class", "title", "description",
            "status", "operational_status", "priority", "pending_reason", "has_attachment",
            "itop_org_id", "itop_caller_id", "itop_team_id", "itop_agent_id",
            "start_date", "last_update", "end_date", "close_date", "synced_at",
            "resolution_date", "resolution_code", "solution", "change_data",
            "logs", "history", "analysis",
        })
        self.assertIs(ticket["has_attachment"], True)
        self.assertIsNone(ticket["analysis"])
        self.assertEqual(ticket["itop_agent_id"], 504)
        self.assertEqual(self.get(PUBLIC)["items"], fx.public_entries())
        wrong = f"{ROOT}/{fx.SOURCE_ID}/logs/public"
        self.assertEqual(self.client.get(wrong, headers=self.reader).status_code, 404)

    def test_private_summary_visibility_and_contents(self):
        public = {"kind": "public", "count": 6}
        private = {"kind": "private", "count": 4}
        for path in (DETAIL, ROOT + "/by-ref/" + fx.REF):
            self.assertEqual(self.get(path)["logs"], [public])
            self.assertCountEqual(self.get(path, reviewer=True)["logs"], [public, private])
        self.assertEqual(self.get(PRIVATE, reviewer=True), {"total": 4, "items": fx.private_entries()})

    def test_duplicate_occurrences_across_page_boundary(self):
        items = self.get(PRIVATE + "?limit=2", reviewer=True)["items"]
        more = self.get(PRIVATE + "?page=2&limit=2", reviewer=True)["items"]
        self.assertNotEqual(items[0]["message"], items[1]["message"])
        self.assertEqual(items[1], more[0])
        self.assertEqual(items + more, fx.private_entries())

    def test_source_order_html_and_offset_free_timestamps(self):
        ticket = self.get(DETAIL)
        entries = self.get(PUBLIC)["items"]
        self.assertEqual(entries, fx.public_entries())
        self.assertGreater(entries[1]["date"], entries[2]["date"])
        self.assertEqual(entries[2]["message"], "")
        self.assertTrue(entries[2]["message_html"])
        self.assertEqual(entries[3]["message"], "   \t")
        self.assertEqual(entries[4]["message_html"], "<div><br></div>")
        self.assertEqual(ticket["start_date"], "2026-10-15T11:12:41")
        self.assertEqual(entries[0]["date"], "2026-10-15 11:14:17")
        start = datetime.fromisoformat(ticket["start_date"])
        first = datetime.fromisoformat(entries[0]["date"])
        self.assertIsNone(start.tzinfo)
        self.assertIsNone(first.tzinfo)
        self.assertEqual((first - start).total_seconds(), 96)

    def test_missing_ticket_missing_row_and_empty_array(self):
        for path in (ROOT + "/999999", ROOT + "/999999/logs/public"):
            self.assertEqual(self.client.get(path, headers=self.reader).status_code, 404)
        generic = self.by_case("generic")
        self.assertEqual(generic["pending_reason"], "Pending")
        self.assertNotEqual(self.get(DETAIL)["pending_reason"], "Pending")
        missing = f"{ROOT}/{generic['id']}/logs/public"
        self.assertEqual(self.client.get(missing, headers=self.reader).status_code, 404)
        self.assertEqual(generic["logs"], [])
        assigned = self.by_case("assigned")
        self.assertIsNone(assigned["itop_agent_id"])
        self.assertEqual(assigned["logs"], [{"kind": "public", "count": 0}])
        self.assertEqual(self.get(f"{ROOT}/{assigned['id']}/logs/public"), {"total": 0, "items": []})

    def test_optional_fields_and_resolution(self):
        self.assertIsNone(self.by_case("resolved")["solution"])
        closed = self.by_case("closed")
        self.assertEqual(closed["solution"], "Restored the lab configuration.")
        self.assertEqual(closed["resolution_code"], "fixed")
        self.assertEqual(closed["resolution_date"], "2026-10-15T12:30:00")
        self.assertIsNone(self.by_case("problem")["start_date"])
        for name in ("problem", "routine", "emergency", "normal"):
            with self.subTest(name=name):
                ticket = self.by_case(name)
                for field in ("solution", "resolution_code", "pending_reason"):
                    self.assertIsNone(ticket[field])
                self.assertEqual(ticket["logs"], [])
                if name != "problem":
                    self.assertEqual(ticket["change_data"]["fallback"], "Restore demo configuration")

    def test_402_entries_preserved_on_all_pages(self):
        event = self.by_case("event")
        self.assertEqual(event["description"], fx.EVENT_HTML)
        path = f"{ROOT}/{event['id']}/logs/public"
        expected = fx.long_entries()
        self.assertEqual(len(expected), 402)
        self.assertEqual(self.get(path), {"total": 402, "items": expected[:20]})
        self.assertEqual(self.get(path + "?limit=100"), {"total": 402, "items": expected[:100]})
        received = []
        for page in range(1, 22):
            result = self.get(f"{path}?page={page}&limit=20")
            self.assertEqual(result, {"total": 402, "items": expected[(page-1)*20:page*20]})
            received.extend(result["items"])
        self.assertEqual(received, expected)
        self.assertEqual(self.get(path + "?page=22"), {"total": 402, "items": []})

    def test_initial_and_sparse_observations(self):
        initial, = self.get(DETAIL)["history"]
        self.assertIsNone(initial["previous_status"])
        self.assertEqual(initial["new_status"], "pending")
        closed_id = self.by_case("closed")["id"]
        # Replace only the synthetic ticket's initial observation with a sparse timeline.
        self.db.execute("DELETE FROM ticket_status_history WHERE ticket_id=%s", (closed_id,))
        for observation in fx.OBSERVATIONS:
            self.db.execute(
                """INSERT INTO ticket_status_history
                   (ticket_id, previous_status, new_status, source_last_update, observed_at)
                   VALUES (%s,%s,%s,%s,%s)""", (closed_id, *observation),
            )
        history = self.by_case("closed")["history"]
        self.assertEqual(len(history), 3)
        for item, (old, new, updated, observed) in zip(history, reversed(fx.OBSERVATIONS)):
            self.assertEqual((item["previous_status"], item["new_status"]), (old, new))
            self.assertEqual(datetime.fromisoformat(item["source_last_update"]), datetime.fromisoformat(updated))
            self.assertEqual(datetime.fromisoformat(item["observed_at"]), datetime.fromisoformat(observed))

    def test_latest_optional_analysis_is_returned_as_stored(self):
        for version in (1, 2):
            self.db.execute(
                """INSERT INTO ticket_ai_results(ticket_id,model,source_last_update,result)
                   VALUES (%s,'synthetic-model',%s,%s)""",
                (fx.LOCAL_ID, fx.CREATED, Jsonb({"sample": version})),
            )
        detail = self.get(DETAIL)
        analysis = detail["analysis"]
        self.assertEqual(set(analysis), {"model", "source_last_update", "created_at", "result"})
        self.assertEqual(analysis["result"], {"sample": 2})
        self.assertNotEqual(analysis["source_last_update"], detail["last_update"])
