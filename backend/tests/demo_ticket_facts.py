"""Opt-in synthetic demonstration, discovered only by the disposable demo runner."""

import json
from unittest.mock import patch

import ticket_fixtures as fx
from test_inspect_ticket_facts import BASE, WHEN, invoke
from test_ticket_snapshot import SnapshotAccess, insert_case

from app.db import connect
from scripts import inspect_ticket_facts as cli


class Demo(SnapshotAccess):
    def test_demo(self):
        with connect() as db:
            self.assertRegex(db.info.dbname, r"^audit_t_[0-9a-f]{8}$")
            insert_case(db, "pending", fx.LOCAL_ID)
        with patch.object(cli.getpass, "getpass", return_value=self.reviewer):
            self.assertEqual(
                cli.main([*BASE, "--evaluation-time", WHEN, "--repeat", "3"]), 0
            )

        def show(label, expected, when=WHEN, token=None):
            code, out, _ = invoke(
                token or self.reviewer, "--view", "all", "--evaluation-time", when
            )
            self.assertEqual(code, 0)
            data = json.loads(out)
            self.assertEqual(data["outcome"], expected)
            print(
                label,
                expected,
                data["artifact_id"],
                "umur detik",
                data["temporal"]["ticket_age_seconds"],
            )
            return data

        def update(query, *args):
            with connect() as db:
                db.execute(query, (*args, fx.LOCAL_ID))

        desc = "UPDATE tickets SET description=%s WHERE id=%s"
        a = show("A", "REUSED")
        later = show("Satu jam kemudian", "REUSED", "2026-12-25T11:00:00+07:00")
        self.assertEqual(a["payload"], later["payload"])
        self.assertEqual(
            later["temporal"]["ticket_age_seconds"]
            - a["temporal"]["ticket_age_seconds"],
            3600,
        )
        update(desc, "Password: syntheticDemoOnly")
        b = show("B - deskripsi berubah", "REPROCESSED")
        self.assertTrue("syntheticDemoOnly" not in json.dumps(b))
        print(
            "Bukti", b["payload"]["sensitive_data"]["detections"][0]["masked_evidence"]
        )
        update(desc, fx.ticket_cases()["pending"][1]["description"])
        self.assertEqual(
            show("Kembali ke A", "REUSED")["artifact_id"], a["artifact_id"]
        )
        for kind in ("public", "private"):
            update(
                """UPDATE ticket_logs SET entries=entries || '[{"message":"Synthetic update",
                    "date":"2026-10-16 12:00:00"}]'::jsonb WHERE kind=%s AND ticket_id=%s""",
                kind,
            )
            show("Jurnal " + kind + " berubah", "REPROCESSED")
        with connect() as db:
            rows = db.execute(
                """SELECT o.artifact_id FROM audit_ticket_observations o
                JOIN audit_ticket_facts f ON f.id=o.artifact_id WHERE f.ticket_id=%s
                ORDER BY o.captured_at,o.id""",
                (fx.LOCAL_ID,),
            ).fetchall()
        ids = [str(row["artifact_id"]) for row in rows]
        self.assertEqual(
            ids[:3], [a["artifact_id"], b["artifact_id"], a["artifact_id"]]
        )
        self.assertEqual((len(set(ids)), len(ids)), (4, 5))
        print("Riwayat reviewer", len(set(ids)), "artefak,", len(ids), "observasi")
        limited = show("Pembaca biasa", "CREATED", token=self.reader)["payload"]
        self.assertIsNone(limited["masked_text"]["private_journals"])
        facts = limited["static_facts"]
        self.assertIsNone(facts["journals"]["total_journal_count"])
        self.assertEqual(facts["data_quality"]["private"], "ACCESS_DENIED")
        print("Jurnal private", facts["data_quality"]["private"])
