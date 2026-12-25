import os
import unittest
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.auth import current_user
from app.db import connect
from app.fetch_tickets import routes, sync
from app.fetch_tickets.itop_rest import ItopApi, ItopError


class Paging(unittest.TestCase):
    @patch("app.fetch_tickets.itop_rest.sleep")
    def test_split_on_500_keeps_page_offset(self, sleep):
        calls = []

        def read(oql, fields, size, page):
            calls.append((size, page))
            if size == 4 and page == 2:
                raise ItopError("iTop HTTP 500")
            start = (page - 1) * size
            return 7, [{"id": i} for i in range(start, min(7, start + size))]

        with ItopApi(token="dummy") as api, patch.object(api, "get", side_effect=read):
            self.assertEqual([r["id"] for r in api.get_all("SELECT Ticket", "ref", 4)], list(range(7)))
        self.assertEqual(calls, [(4, 1), (4, 2), (4, 2), (2, 3), (2, 4)])

    def test_incomplete_and_duplicate(self):
        for second in [(2, []), (2, [{"id": 1}]), (3, [{"id": 2}])]:
            with (
                self.subTest(second=second),
                ItopApi(token="dummy") as api,
                patch.object(api, "get", side_effect=[(2, [{"id": 1}]), second]),
                self.assertRaises(ItopError),
            ):
                list(api.get_all("SELECT Ticket", "ref", 1))


class RestInventory(unittest.TestCase):
    def test_rest_sync(self):
        with connect() as db:
            if not db.info.dbname.startswith("audit_t_"):
                self.skipTest("Use scripts/test_env.py with a disposable DB")
        app = FastAPI()
        app.include_router(routes.router)
        client = TestClient(app)
        root = "/v2/tickets"
        url = root + "/inventory"
        self.assertEqual(client.get(url).status_code, 401)
        self.assertEqual(client.get(url + "/by-ref/R-1").status_code, 401)
        self.assertEqual(client.post(root + "/sync").status_code, 401)
        app.dependency_overrides[current_user] = lambda: "reader"

        rows = {}
        for i, (kind, extra) in enumerate(sync.CLASS_FIELDS.items(), start=1):
            row = dict.fromkeys(sync.COMMON + extra, "")
            row.update(
                id=i,
                ref=f"R-{i}",
                title="Ticket",
                status="closed",
                operational_status="inactive",
                private_log={"entries": [{"message": "private"}]},
                start_date="2026-01-01 10:00:00",
                last_update="2026-01-02 11:00:00",
            )
            if "public_log" in row:
                row.update(public_log={"entries": [{"message": "a"}, {"message": "b"}]}, solution="Done")
            if "reason" in row:
                row.update(reason="Scheduled")
            rows[kind] = row
        rows["UserRequest"]["status"] = "pending"
        rows["NormalChange"]["status"] = "monitored"
        files = [
            {"id": 71, "item_id": "1", "item_class": "UserRequest"},
            {"id": 72, "item_id": "2", "item_class": "Person"},
        ]
        queries = []

        def fetch(oql, fields, limit=100, page=1):
            queries.append(oql)
            kind = oql.split()[1]
            if kind == "Attachment":
                self.assertNotIn("contents", fields)
                return len(files), files
            if kind == "Ticket":
                return len(rows), []
            if "last_update >=" in oql and kind != "UserRequest":
                return 0, []
            return 1, [rows[kind]]

        with (
            patch.dict(os.environ, {"ITOP_REST_TOKEN": "test", "TICKET_PRIVATE_LOG_USERS": ""}),
            patch.object(ItopApi, "get", side_effect=fetch),
        ):

            def run():
                response = client.post(root + "/sync")
                self.assertEqual(response.status_code, 202)
                return client.get(root + "/sync/" + str(response.json()["id"])).json()

            job = run()
            self.assertEqual((job["status"], job["ticket_count"]), ("completed", 6))
            self.assertEqual(client.get(root + "/sync/latest").json()["id"], job["id"])
            self.assertEqual(client.get(url + "?limit=2&page=2").json()["items"][0]["itop_ticket_id"], 4)
            self.assertEqual(client.get(url + "?status=monitored").json()["total"], 1)
            self.assertEqual(client.get(url + "?has_attachment=true").json()["total"], 1)
            row = client.get(url + "?ref=R-1").json()["items"][0]
            self.assertNotIn("description", row)
            self.assertNotIn("private_log", row)
            self.assertEqual(row["operational_status"], "inactive")
            endpoint = url + "/" + str(row["id"])
            self.assertEqual(client.get(endpoint).json()["solution"], "Done")
            self.assertEqual(client.get(url + "/by-ref/R-1").json(), client.get(endpoint).json())
            self.assertEqual(client.get(url + "/by-ref/R-999").status_code, 404)
            self.assertEqual(
                client.get(endpoint + "/logs/public?page=2&limit=1").json()["items"][0]["message"], "b"
            )
            self.assertEqual(client.get(endpoint + "/logs/private").status_code, 403)
            with patch.dict(os.environ, {"TICKET_PRIVATE_LOG_USERS": "reader"}):
                self.assertEqual(client.get(endpoint + "/logs/private").json()["total"], 1)
            change = client.get(url + "?ticket_class=NormalChange").json()["items"][0]
            self.assertEqual(
                client.get(url + "/" + str(change["id"])).json()["change_data"]["reason"], "Scheduled"
            )

            files.clear()
            rows["UserRequest"]["status"] = "resolved"
            queries.clear()
            job = run()
            self.assertIsNotNone(job["since"])
            self.assertEqual(job["ticket_count"], 1)
            self.assertTrue(all("last_update >=" in q for q in queries if "Attachment" not in q))
            self.assertEqual(run()["status"], "completed")
            detail = client.get(endpoint).json()
            self.assertFalse(detail["has_attachment"])
            self.assertEqual([x["new_status"] for x in detail["history"]], ["resolved", "pending"])
            del rows["UserRequest"]["title"]
            self.assertEqual(run()["status"], "failed")
            self.assertEqual(client.get(url).json()["total"], 6)
            db, job = sync.reserve()
            try:
                self.assertEqual(client.post(root + "/sync").status_code, 409)
            finally:
                db.close()
            self.assertTrue(client.get(root + "/sync/latest").json()["interrupted"])
            rows["UserRequest"]["title"] = "Ok"
            self.assertEqual(run()["status"], "completed")
            with connect() as db:
                db.execute("UPDATE tickets SET ticket_ref='R-1' WHERE itop_ticket_id=2")
            self.assertEqual(client.get(url + "/by-ref/R-1").status_code, 409)
