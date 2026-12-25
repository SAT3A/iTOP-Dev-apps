"""CLI checks. Only the disposable DB receives synthetic inventory rows."""

import io
import json
import re
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import patch
from urllib.parse import urlsplit

import ticket_fixtures as fx
from test_ticket_snapshot import SnapshotAccess, insert_case

from app.audit import reuse
from app.db import connect, database_url
from scripts import inspect_ticket_facts as cli

BASE = ["--ticket-id", str(fx.LOCAL_ID)]
WHEN = "2026-12-25T10:00:00+07:00"


def invoke(token, *args):
    out, err = io.StringIO(), io.StringIO()
    with (
        redirect_stdout(out),
        redirect_stderr(err),
        patch.object(cli.getpass, "getpass", return_value=token) as prompt,
    ):
        code = cli.main([*BASE, *args])
    prompt.assert_called_once()
    return code, out.getvalue(), err.getvalue()


class Arguments(unittest.TestCase):
    def test_defaults_and_offset(self):
        options = cli.parse_args(BASE)
        self.assertEqual(
            (options.ticket_id, options.repeat, options.view),
            (fx.LOCAL_ID, 1, "summary"),
        )
        self.assertIsNone(options.evaluation_time)
        parsed = cli.parse_args([*BASE, "--evaluation-time", WHEN])
        self.assertEqual(cli.display(parsed.evaluation_time), WHEN)

    def test_invalid_arguments_never_echo(self):
        for args in (
            [],
            ["--ticket-id", "-1"],
            ["--ticket-id", "0"],
            ["--ticket-id", str(2**63)],
            [*BASE, "--repeat", "0"],
            [*BASE, "--view", "raw"],
            [*BASE, "--token", "syntheticMarker"],
            [*BASE, "--evaluation-time", "2026-12-25T10:00:00"],
        ):
            err = io.StringIO()
            with redirect_stderr(err), self.assertRaises(SystemExit) as raised:
                cli.parse_args(args)
            self.assertEqual(raised.exception.code, 2)
            self.assertNotIn("syntheticMarker", err.getvalue())

    def test_missing_migration(self):
        err = io.StringIO()
        with (
            redirect_stderr(err),
            patch.object(cli, "connect") as connect_mock,
            patch.object(cli.getpass, "getpass") as prompt,
        ):
            db = connect_mock.return_value.__enter__.return_value
            db.execute.return_value.fetchone.return_value = {"ready": False}
            self.assertEqual(cli.main(BASE), 3)
            prompt.assert_not_called()
        self.assertIn("0011_ticket_facts", err.getvalue())

    @patch.object(cli, "ready", return_value=True)
    def test_empty_token_and_unsafe_terminal(self, _):
        with patch.object(reuse, "get_or_process_ticket_facts") as service:
            self.assertEqual(invoke("  ")[0], 5)
            with (
                redirect_stderr(io.StringIO()),
                patch.object(
                    cli.getpass, "getpass", side_effect=cli.getpass.GetPassWarning
                ),
            ):
                self.assertEqual(cli.main(BASE), 6)
            service.assert_not_called()

    def test_sanitized_failures(self):
        with (
            patch.object(cli, "ready", return_value=True),
            patch.object(
                reuse,
                "get_or_process_ticket_facts",
                side_effect=RuntimeError("syntheticMarker"),
            ),
        ):
            code, out, err = invoke("syntheticMarker")
        self.assertEqual((code, out), (1, ""))
        self.assertTrue("syntheticMarker" not in err)


class Inspection(SnapshotAccess):
    def setUp(self):
        if not re.fullmatch(r"/audit_t_[0-9a-f]{8}", urlsplit(database_url()).path):
            self.skipTest("Requires scripts/test_env.py")
        super().setUp()
        with connect() as db:
            self.assertRegex(db.info.dbname, r"^audit_t_[0-9a-f]{8}$")
            insert_case(db, "pending", fx.LOCAL_ID)
            db.execute(
                "UPDATE tickets SET description=%s WHERE id=%s",
                ("<p>Password: syntheticMarker</p>", fx.LOCAL_ID),
            )
        self.addCleanup(self.cleanup)

    def cleanup(self):
        with connect() as db:
            self.assertRegex(db.info.dbname, r"^audit_t_[0-9a-f]{8}$")
            db.execute(
                """DELETE FROM audit_ticket_observations WHERE artifact_id IN
                        (SELECT id FROM audit_ticket_facts WHERE ticket_id=%s)""",
                (fx.LOCAL_ID,),
            )
            db.execute(
                "DELETE FROM audit_ticket_facts WHERE ticket_id=%s", (fx.LOCAL_ID,)
            )
            db.execute("DELETE FROM tickets WHERE id=%s", (fx.LOCAL_ID,))

    def run_cli(self, *args, token=None):
        code, out, err = invoke(token or self.reviewer, *args)
        self.assertEqual(code, 0)
        for value in (
            self.reader,
            self.reviewer,
            "syntheticMarker",
            "source_fingerprint",
            "<p>",
            "user_login",
        ):
            self.assertTrue(value not in out + err)
        return out, err

    def test_real_invalid_jwt(self):
        code, out, err = invoke("syntheticInvalid")
        self.assertEqual((code, out), (5, ""))
        self.assertTrue("syntheticInvalid" not in err)

    def test_summary_repeat_measures_pipeline(self):
        out, err = self.run_cli("--repeat", "3", "--evaluation-time", WHEN)
        self.assertIn(fx.REF, out)
        self.assertIn(WHEN, out)
        self.assertIn("Total inspeksi setelah input", err)
        self.assertNotIn("Inspected staging", out)
        self.assertNotIn("REDACTED", out)
        self.assertIn("Jurnal private AVAILABLE (4 entri)", out)
        rows = [line.split(" | ") for line in err.splitlines() if line[0].isdigit()]
        self.assertEqual([r[1] for r in rows], ["CREATED", "REUSED", "REUSED"])
        self.assertEqual([r[-1] for r in rows], ["1", "0", "0"])
        self.assertEqual(len({r[2] for r in rows}), 1)
        self.assertEqual([r[-2] for r in rows], ["-", "False", "False"])

    def test_repeat_detailed_json_and_missing_ticket(self):
        out, err = self.run_cli("--view", "static", "--repeat", "2")
        first, second = json.loads(out)
        self.assertEqual(first, second)
        self.assertIn("ID berubah", err)
        code, out, err = invoke(self.reviewer, "--ticket-id", "999999")
        self.assertEqual((code, out), (4, ""))
        self.assertIn("tidak ditemukan", err)

    def test_detailed_views(self):
        def view(name):
            return json.loads(
                self.run_cli("--view", name, "--evaluation-time", WHEN)[0]
            )

        full = view("all")
        self.assertEqual(set(full), set(reuse.TicketFactResult.model_fields))
        self.assertEqual(full["temporal"]["evaluation_time"], WHEN)
        self.assertTrue(full["created_at"].endswith("+07:00"))
        self.assertEqual(
            full["payload"]["masked_text"]["description"],
            "Password: [REDACTED_PASSWORD]",
        )
        for name, key in (
            ("static", "static_facts"),
            ("masked", "masked_text"),
            ("stats", "stats"),
            ("sensitive", "sensitive_data"),
        ):
            self.assertEqual(view(name), full["payload"][key])
        self.assertEqual(view("temporal"), full["temporal"])
        evidence = view("evidence")
        self.assertEqual(
            evidence["payload"]["static_facts"]["evidence"],
            full["payload"]["static_facts"]["evidence"],
        )
        self.assertEqual(evidence["temporal"]["evidence"], full["temporal"]["evidence"])

    def test_denied_after_authorized_read(self):
        self.run_cli()
        summary, _ = self.run_cli(token=self.reader)
        self.assertIn("Jurnal private ACCESS_DENIED\n", summary)
        out, _ = self.run_cli("--view", "all", token=self.reader)
        self.assertTrue(
            "Inspected staging" not in out and "journals.private" not in out
        )
        payload = json.loads(out)["payload"]
        self.assertIsNone(payload["masked_text"]["private_journals"])
        self.assertIsNone(payload["static_facts"]["journals"]["total_journal_count"])
        self.assertEqual(payload["stats"]["journal_entries_processed"], 6)

    def test_time_only_reuses_same_artifact(self):
        a, b = [
            json.loads(self.run_cli("--view", "all", "--evaluation-time", t)[0])
            for t in (WHEN, "2026-12-25T11:00:00+07:00")
        ]
        self.assertEqual(a["artifact_id"], b["artifact_id"])
        self.assertEqual(a["payload"], b["payload"])
        for k in ("ticket_age_seconds", "inactivity_seconds"):
            self.assertEqual(b["temporal"][k] - a["temporal"][k], 3600)
