"""Task 05.T.1. Only synthetic inputs and the existing disposable PostgreSQL runner."""

import json
import re
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit

import ticket_fixtures as fx
from benchmark_journal_diagnostics import FOOTER, LOGO, representative
from test_audit_processing import NOW, process, process_ticket_snapshot, sample
from test_inspect_ticket_facts import invoke
from test_ticket_snapshot import SnapshotAccess, insert_case

from app.audit import reuse
from app.audit.diagnostics import get_journal_diagnostics
from app.audit.fingerprint import source_fingerprint
from app.audit.normalization import normalize_text
from app.audit.processing import EMPTY_REASONS
from app.audit.storage import storage_payload
from app.db import connect, database_url


class Boilerplate(unittest.TestCase):
    def test_multilingual_repeated_and_followup(self):
        for footer in (
            FOOTER,
            FOOTER.replace("Best regards", "Salam hormat")
            .replace("123 Demo Street", "Jl. Simulasi No. 12")
            .replace("Example Labs Ltd", "PT Demo Teknologi"),
        ):
            value = normalize_text(
                "Deploy approved"
                + footer
                + footer
                + "\nPS: Please contact user@example.invalid at 09:00.\nFrom: Forwarded\nRestore the host."
            )
            self.assertEqual((value.signatures, value.disclaimers), (2, 4))
            self.assertEqual(
                value.text,
                "Deploy approved\nPS: Please contact user@example.invalid at 09:00.\nFrom: Forwarded\nRestore the host.",
            )

    def test_address_and_table(self):
        value = normalize_text(
            "<p>Keep</p><table><tr><td></td><td></td></tr>"
            "<tr><td>Host</td><td>lab.invalid</td></tr></table><br>"
            "Hormat saya,<br>Demo User<br>PT Example<br>Jl. Demo 7<br>"
            "Telepon: +62 000 00000<br>Fax: 00000000"
        )
        self.assertGreater(value.artifacts, 0)
        self.assertEqual(value.signatures, 1)
        self.assertEqual(value.text, "Keep\n\nHost | lab.invalid")

    def test_protect_audit_lines_and_ambiguous_content(self):
        pending = (
            "[PENDING]\nReason: approved\nWaiting For: Owner\nRequired: restart\n"
            "Request Received: 2026-12-25 10:00\nNext Follow-up: tomorrow\nOwner: Ops\n"
            "Finding: HTTP 503\nAction: rollback\nResult: failed\nNext Action: escalate"
        )
        self.assertTrue(
            normalize_text("Body" + FOOTER + "\n" + pending).text.endswith(pending)
        )
        for raw in (
            "Regards,\nDemo User",
            "Thank you",
            "Terima kasih",
            "Best regards,\nApproved\nuser@example.invalid",
            "Call user@example.invalid on 00000000",
            "Please open https://lab.invalid/path?a=10",
            "ERROR  PT Example  returned HTTP 503",
            "Address: Jakarta",
            "PT Example",
            "This email is confidential. Escalate immediately.",
            "This email is confidential and reboot the node",
            "Regards,\nRestore Database\nuser@example.invalid",
            pending,
        ):
            self.assertEqual(normalize_text(raw).text, raw)
        pre = "Regards,\nDemo User\nEmail: demo@example.invalid\n    echo  value"
        self.assertEqual(normalize_text("<pre>" + pre + "</pre>").text, pre)

    def test_only_exact_static_asset(self):
        sig = LOGO.replace("logo.png?key=logo", "signature.png?key=signature").replace(
            "Company logo", "Email signature"
        )
        with patch("socket.socket.connect", side_effect=AssertionError("network")):
            r = process(description=LOGO + sig)
        self.assertEqual(r.normalization_stats.decorative_image_url_exclusions, 2)
        self.assertEqual(r.sensitive_data.total_occurrences, 0)
        self.assertEqual(r.normalized.description, "")

    def test_ambiguous_and_signed_image_urls(self):
        for text in (
            LOGO.replace("gmail_signature", "other"),
            LOGO.replace("Company logo", "unrelated"),
            LOGO.replace("/static", "https://external.invalid/static"),
            LOGO.replace("key=logo", "key=syntheticOnly"),
            LOGO.replace("key=logo", "token=syntheticOnly"),
            LOGO.replace("key=logo", "key=logo&amp;signature=syntheticOnly"),
            LOGO.replace("key=logo", "X-Amz-Signature=syntheticOnly"),
            LOGO.replace("img", "a"),
            LOGO.replace("img ", 'img title="password=syntheticOnly" '),
        ):
            r = process(description=text)
            self.assertEqual(r.normalization_stats.decorative_image_url_exclusions, 0)
            self.assertIn("URL_SECRET", {d.type for d in r.sensitive_data.detections})
            self.assertTrue("syntheticOnly" not in storage_payload(r).model_dump_json())

    def test_precise_exclusion_and_credential_reconciliation(self):
        raw = LOGO + '<a href="https://lab.invalid/?key=logo">Help</a>'
        r = process(description=raw)
        self.assertEqual(r.normalization_stats.decorative_image_url_exclusions, 1)
        self.assertEqual(r.sensitive_data.total_occurrences, 1)
        r = process(
            description='Body<br>Regards,<br>Demo User<br><a title="api_key=syntheticOnly">demo@example.invalid</a>'
            "<br>This email is confidential password=syntheticOnly",
            public=[
                fx.entry("Pass<b>word</b>: syntheticOnly"),
                fx.entry("password=syntheticOnly", "<b>password=syntheticOnly</b>"),
            ],
        )
        self.assertEqual(r.normalized.description, "Body")
        self.assertEqual(r.sensitive_data.total_occurrences, 4)
        self.assertEqual(
            [d.detection_stage for d in r.sensitive_data.detections],
            ["RAW", "RAW", "NORMALIZED", "BOTH"],
        )
        self.assertTrue("syntheticOnly" not in storage_payload(r).model_dump_json())


class JournalQuality(SnapshotAccess):
    def diagnose(self, s):
        with (
            patch("app.audit.diagnostics.get_ticket_snapshot", return_value=s),
            patch("psycopg.connect", side_effect=AssertionError("db")),
            self.assertNoLogs(level="DEBUG"),
        ):
            return get_journal_diagnostics(
                fx.LOCAL_ID, access_token=self.reviewer, evaluation_time=NOW
            )

    def test_reason_precedence_and_fingerprint(self):
        rows = [
            fx.entry(""),
            fx.entry("  \t"),
            fx.entry("", '<img src="cid:demo">'),
            fx.entry("", "<div><br></div>"),
            dict(fx.entry("", LOGO), attachment_id=2),
            dict(fx.entry(""), attachments=[{"id": "8"}]),
            dict(fx.entry(""), has_attachment=True),
            fx.entry(FOOTER),
            {},
            {"message": 42},
        ]
        s = sample(private=rows)
        self.assertTrue(s.ticket.has_attachment)
        r = self.diagnose(s)
        counts = r["journals"]["private"]["empty_reasons"]
        self.assertEqual(
            counts,
            {
                "SOURCE_EMPTY": 2,
                "IMAGE_ONLY": 1,
                "MARKUP_ONLY": 1,
                "ATTACHMENT_ONLY": 3,
                "EMPTY_AFTER_NORMALIZATION": 1,
                "UNKNOWN": 2,
            },
        )
        stats = r["normalization_stats"]
        self.assertEqual(
            sum(stats[k] for k in EMPTY_REASONS.values()), stats["empty_message_count"]
        )
        self.assertNotEqual(
            source_fingerprint(sample(private=[fx.entry("")])),
            source_fingerprint(
                sample(private=[dict(fx.entry(""), has_attachment=True)])
            ),
        )

    def test_402_and_evidence_integrity(self):
        s = representative()
        before = s.model_dump_json()
        r = self.diagnose(s)
        self.assertTrue(before == s.model_dump_json())
        pub = r["journals"]["public"]
        self.assertEqual(pub["raw_message_count"], 402)
        self.assertEqual(pub["exact_equality"]["masked"]["unique"], 3)
        repeated, masked = pub["repeated_masked_groups"]
        self.assertEqual(repeated["positions"], list(range(399)))
        self.assertTrue(repeated["identical_source_entries"])
        self.assertEqual(masked["positions"], [399, 400])
        self.assertTrue(masked["different_normalized_same_masked"])
        self.assertEqual(
            r["normalization_stats"]["decorative_image_url_exclusions"], 399
        )
        stored = storage_payload(process_ticket_snapshot(s, NOW))
        self.assertEqual(
            [e.source_position for e in stored.masked_text.public_journals],
            list(range(402)),
        )
        self.assertEqual(
            [e.source_position for e in stored.masked_text.private_journals],
            list(range(5)),
        )
        self.assertEqual(
            stored.static_facts.evidence["first_public_message_at"],
            ("journals.public.entries[0].date",),
        )
        for value in (
            "syntheticAlpha",
            "syntheticBravo",
            "syntheticOnly",
            "https://",
            "<img",
            "Demo Engineer",
            "synthetic.writer",
        ):
            self.assertTrue(value not in json.dumps(r))

    def test_metadata_and_normalization_collisions(self):
        first = fx.entry("Ready")
        r = self.diagnose(
            sample(
                public=[
                    first,
                    dict(first, date="2026-10-16 10:00:00"),
                    dict(first, user_login="other", user_id=81, extra="different"),
                    fx.entry("Ready" + FOOTER),
                ]
            )
        )
        group = r["journals"]["public"]["repeated_masked_groups"][0]
        self.assertEqual(group["positions"], [0, 1, 2, 3])
        self.assertFalse(group["identical_source_entries"])
        self.assertTrue(group["different_representations_same_normalized"])
        for k in ("timestamp", "author", "other_metadata", "raw_plain"):
            self.assertEqual(group["distinct"][k], 2)


class JournalIntegration(SnapshotAccess):
    def setUp(self):
        if not re.fullmatch(r"/audit_t_[0-9a-f]{8}", urlsplit(database_url()).path):
            self.skipTest("Requires disposable database")
        super().setUp()
        with connect() as db:
            self.assertRegex(db.info.dbname, r"^audit_t_[0-9a-f]{8}$")
            insert_case(db, "pending", fx.LOCAL_ID)
        self.addCleanup(self.cleanup)

    def cleanup(self):
        with connect() as db:
            self.assertRegex(db.info.dbname, r"^audit_t_[0-9a-f]{8}$")
            db.execute(
                "DELETE FROM audit_ticket_observations WHERE artifact_id IN (SELECT id FROM audit_ticket_facts WHERE ticket_id=%s)",
                (fx.LOCAL_ID,),
            )
            db.execute(
                "DELETE FROM audit_ticket_facts WHERE ticket_id=%s", (fx.LOCAL_ID,)
            )
            db.execute("DELETE FROM tickets WHERE id=%s", (fx.LOCAL_ID,))

    def test_readonly_cli_and_authorization(self):
        before = self.read()
        with (
            patch.object(
                reuse,
                "get_or_process_ticket_facts",
                side_effect=AssertionError("storage"),
            ),
            patch(
                "scripts.inspect_ticket_facts.ready",
                side_effect=AssertionError("preflight"),
            ),
        ):
            for token, count in ((self.reader, 6), (self.reviewer, 10)):
                code, out, err = invoke(token, "--view", "diagnostics")
                self.assertEqual(code, 0)
                self.assertTrue("staging" not in out + err and token not in out + err)
                report = json.loads(out)
                self.assertEqual(
                    report["normalization_stats"]["journal_entries_processed"], count
                )
                if token == self.reader:
                    self.assertEqual(
                        report["journals"]["private"], {"availability": "ACCESS_DENIED"}
                    )
            self.assertEqual(invoke("invalid", "--view", "diagnostics")[0], 5)
        with connect() as db:
            self.assertIsNone(
                db.execute(
                    "SELECT id FROM audit_ticket_facts WHERE ticket_id=%s",
                    (fx.LOCAL_ID,),
                ).fetchone()
            )
        self.assertEqual(source_fingerprint(before), source_fingerprint(self.read()))

    def test_version_change_reuse_and_history(self):
        def read():
            return reuse.get_or_process_ticket_facts(
                fx.LOCAL_ID, access_token=self.reviewer, evaluation_time=NOW
            )

        current = reuse._versions(self.read())
        self.assertEqual(
            (
                current.snapshot_version,
                current.processed_version,
                current.normalizer_version,
                current.extractor_version,
            ),
            ("1.0", "1.2", "1.1", "1.0"),
        )
        # Simulate old compatibility keys without modifying immutable historical rows.
        with patch.object(
            reuse,
            "_versions",
            return_value=current.model_copy(
                update={"normalizer_version": "1.0", "processed_version": "1.1"}
            ),
        ):
            old = read()
        new = read()
        self.assertEqual(new.outcome, "REPROCESSED")
        self.assertNotEqual(new.artifact_id, old.artifact_id)
        self.assertEqual(read().artifact_id, new.artifact_id)
        with connect() as db:
            row = db.execute(
                "SELECT normalizer_version,stats FROM audit_ticket_facts WHERE id=%s",
                (old.artifact_id,),
            ).fetchone()
        self.assertEqual(row["normalizer_version"], "1.0")
        self.assertEqual(row["stats"], old.payload.stats.model_dump())
