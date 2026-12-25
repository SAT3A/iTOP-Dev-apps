import json
import re
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit
from uuid import UUID

import ticket_fixtures as fx
from compact_fixtures import PENDING, SIGNATURE, many_images, repeated, result
from test_audit_processing import process, sample
from test_inspect_ticket_facts import invoke
from test_ticket_snapshot import SnapshotAccess, insert_case

from app.audit.compact import build_compact_input as build
from app.audit.compact import resolve_message
from app.audit.compact_schemas import CompactTicketInput
from app.audit.schemas import Availability
from app.db import connect, database_url


class Grouping(unittest.TestCase):
    def test_five_identical_with_distinct_metadata(self):
        rows = [
            dict(fx.entry("Checked"), user_id=str(i), date=f"2026-10-15 12:0{i}:00")
            for i in range(5)
        ]
        c = build(result(rows), include_chronology=True)
        group = resolve_message(c, "PUB-001", scope=c.evidence.scope)
        self.assertEqual([e.source_position for e in group.occurrences], list(range(5)))
        self.assertEqual(c.payload.journals.public.messages[0].occurrences, 5)
        self.assertEqual(c.stats.repeats_beyond_first, 4)
        self.assertEqual(c.stats.largest_repeated_group, 5)
        self.assertEqual(
            [e.timestamp is None for e in group.occurrences],
            [False, True, True, True, False],
        )
        self.assertNotIn("user_id", c.model_dump_json())

    def test_mixed_and_resolution_scope(self):
        a = result(["A", "B", "A", "C", "A"], ["A"])
        c = build(a, include_chronology=True, force_grouped=True)
        self.assertEqual(
            [e.id for e in c.payload.journals.public.source_order],
            ["PUB-001", "PUB-002", "PUB-001", "PUB-003", "PUB-001"],
        )
        self.assertEqual(
            [e.source_position for e in c.evidence.messages["PUB-001"].occurrences],
            [0, 2, 4],
        )
        self.assertEqual(c.payload.journals.private.messages[0].id, "PRV-001")
        self.assertEqual(c.stats.unique_text_count, 4)
        self.assertNotIn("source_order", build(a).payload.model_dump_json())
        for mid in ("", "pub-001", "PUB-001 ", "PUB-004", None):
            with self.assertRaises(ValueError):
                resolve_message(c, mid, scope=c.evidence.scope)
        for scope in (
            build(a).evidence.scope,
            c.evidence.scope.model_copy(update={"artifact_id": UUID(int=2)}),
        ):
            with self.assertRaises(ValueError):
                resolve_message(c, "PUB-001", scope=scope)

    def test_technical_differences(self):
        texts = [
            "CPU 90%",
            "CPU 95%",
            "cpu 95%",
            "HTTP 503",
            "HTTP 504",
            "i-001",
            "i-002",
            "Approved",
            "Rejected",
            "192.0.2.1",
            "192.0.2.2",
            "lab.invalid",
            "db.invalid",
            "R-001",
            "R-002",
            "2026-10-15",
            "2026-10-16",
            "10:00",
            "11:00",
            "git show",
            "git log",
        ]
        c = build(result(texts), force_grouped=True)
        self.assertEqual([e.text for e in c.payload.journals.public.messages], texts)
        self.assertEqual(c.stats.unique_text_count, len(texts))
        self.assertEqual(c.stats.repeats_beyond_first, 0)

    def test_unordered_tied_and_invalid_time(self):
        times = ["2026-10-15 14:00:00", "2026-10-15 12:00:00", "2026-10-15 12:00:00"]
        rows = [fx.entry("A", date=t) for t in times]
        seq = build(
            result(rows), include_chronology=True
        ).payload.journals.public.source_order
        self.assertGreater(seq[0].timestamp, seq[1].timestamp)
        self.assertIsNone(seq[2].timestamp)
        rows[1]["date"] = None
        seq = build(
            result(rows), include_chronology=True
        ).payload.journals.public.source_order
        self.assertTrue(all(e.timestamp is None for e in seq))

    def test_development_scale_repeated(self):
        a = repeated()
        before = a.model_dump_json()
        with (
            patch("psycopg.connect", side_effect=AssertionError("db")),
            patch("socket.socket.connect", side_effect=AssertionError("network")),
            patch(
                "app.audit.reuse.process_ticket_snapshot",
                side_effect=AssertionError("processing"),
            ),
        ):
            c = build(a)
            self.assertEqual(c, build(a))
        self.assertEqual(before, a.model_dump_json())
        self.assertEqual(CompactTicketInput.model_validate_json(c.model_dump_json()), c)
        pub = c.payload.journals.public
        self.assertEqual(pub.total_entries, 402)
        self.assertEqual([e.occurrences for e in pub.messages], [399, 2, 1])
        self.assertEqual(c.stats.evidence_occurrences, 407)
        self.assertEqual(c.evidence.empty_reasons["image_only_messages"], 3)
        self.assertEqual(
            [e.source_position for e in c.evidence.without_text["private"]], [0, 1, 2]
        )
        self.assertNotIn(str(a.artifact_id), c.payload.model_dump_json())
        self.assertNotIn("source_position", c.payload.model_dump_json())

    def test_many_images_preserved(self):
        c = build(many_images(), include_chronology=True)
        p = c.payload.journals.private
        self.assertEqual(
            (p.total_entries, p.text_entries, p.unique_text_count), (54, 26, 18)
        )
        self.assertEqual(c.stats.empty_reasons["image_only_messages"], 28)
        self.assertEqual(len(c.evidence.without_text["private"]), 28)
        self.assertEqual(sum(e.id is None for e in p.source_order), 28)
        self.assertTrue(
            all(
                e.omitted == "NO_STORED_TEXT"
                for e in c.evidence.without_text["private"]
            )
        )
        self.assertEqual(c.stats.evidence_occurrences, 58)

    def test_empty_public_private_32(self):
        c = build(result([], [f"Status {i % 21}" for i in range(32)]))
        self.assertEqual(c.payload.journals.public.availability, "EMPTY")
        self.assertEqual(c.payload.journals.public.total_entries, 0)
        self.assertEqual(c.payload.journals.private.unique_text_count, 21)
        self.assertEqual(c.stats.authorized_entries, 32)

    def test_different_secrets_same_mask(self):
        secrets = ["demoValueOne", "demoValueTwo"]
        rows = [f"Activity {i % 15}" for i in range(25)]
        rows[19:21] = ["Password: " + v for v in secrets]
        a = result(rows, ["Private"] * 4)
        before = a.payload.sensitive_data.model_dump_json()
        c = build(a, force_grouped=True)
        group = c.evidence.messages["PUB-016"]
        self.assertEqual(
            [(e.source_position, e.detection_indices) for e in group.occurrences],
            [(19, (0,)), (20, (1,))],
        )
        self.assertEqual(a.payload.sensitive_data.model_dump_json(), before)
        for value in secrets:
            self.assertTrue(value not in c.model_dump_json())
        self.assertNotIn("REDACTED", c.evidence.model_dump_json())
        self.assertNotIn("Activity", c.stats.model_dump_json())

    def test_input_contract(self):
        a = result(["authorized"])
        for invalid in (
            sample(),
            process(),
            a.model_dump(),
            a.payload,
            fx.entry("untrusted"),
            "token",
        ):
            with self.assertRaises(TypeError):
                build(invalid)
        bad = a.compatibility.model_copy(update={"normalizer_version": "1.0"})
        with self.assertRaises(ValueError):
            build(a.model_copy(update={"compatibility": bad}))
        text = a.payload.masked_text.model_copy(
            update={"description": "password=syntheticMarker"}
        )
        with self.assertRaises(ValueError) as err:
            build(
                a.model_copy(
                    update={
                        "payload": a.payload.model_copy(update={"masked_text": text})
                    }
                )
            )
        self.assertTrue("syntheticMarker" not in str(err.exception))

    def test_unavailable_and_no_disclosure(self):
        for state in (
            Availability.MISSING,
            Availability.UNKNOWN,
            Availability.ACCESS_DENIED,
            Availability.NOT_APPLICABLE,
        ):
            c = build(result(["OK"], state))
            self.assertEqual(
                c.payload.journals.private.model_dump(mode="json"),
                {"availability": state.value},
            )
            self.assertEqual(
                c.stats.journals["private"].model_dump(mode="json"),
                {"availability": state.value},
            )
            self.assertNotIn("PRV-", c.model_dump_json())
            self.assertNotIn("private", c.evidence.without_text)
            self.assertEqual(c.stats.authorized_entries, 1)

    def test_zero_and_serialized_overhead(self):
        c = build(result(title="", description="", pending_reason=""))
        self.assertEqual(c.stats.original_chars, 0)
        self.assertEqual(c.stats.grouping_reduction_percent, 0)
        a = result(["é", "∑"])
        c = build(a)
        s = c.stats
        self.assertEqual(c.payload.journals.public.mode, "inline")
        self.assertEqual(s.baseline, s.compact)
        self.assertGreater(s.grouped.utf8_bytes, s.baseline.utf8_bytes)
        self.assertEqual(
            s.compact.utf8_bytes, len(c.payload.model_dump_json().encode())
        )
        self.assertEqual(s.compact.characters, len(c.payload.model_dump_json()))
        self.assertGreater(s.compact.utf8_bytes, s.compact.characters)
        self.assertEqual(
            s.mapping.utf8_bytes, len(c.evidence.model_dump_json().encode())
        )
        self.assertLess(
            build(a, force_grouped=True).stats.serialized_byte_reduction_percent, 0
        )


class Email(unittest.TestCase):
    def test_residual_footer(self):
        for greeting in ("Best regards,", "Salam hormat,"):
            footer = SIGNATURE.replace("Best regards,", greeting)
            raw = (
                "Investigating\n"
                + footer
                + "\nPS: Approved. Call Demo at 15:30.\n"
                + PENDING
            )
            a = result([raw], [PENDING], description=raw)
            self.assertIn("Demo Engineer", build(a).payload.ticket.description)
            c = build(a, cleanup=True)
            self.assertEqual(c.stats.signature_blocks_removed, 2)
            self.assertEqual(c.stats.disclaimer_blocks_removed, 4)
            self.assertNotIn("Demo Engineer", c.payload.ticket.description)
            self.assertIn("PS: Approved", c.payload.ticket.description)
            self.assertIn(PENDING, c.payload.ticket.description)
            self.assertEqual(c.payload.journals.private.messages[0].text, PENDING)
            self.assertLess(c.stats.after_cleanup_chars, c.stats.original_chars)

    def test_ambiguous_and_logs(self):
        for value in (
            "Regards,\nDemo User",
            "Best regards,\nERROR HTTP 503 at 14:00",
            "Owner: Support\nNext Action: curl http://lab.invalid",
            "Call +620000000 now",
            "Thank you\nPlease contact demo@example.invalid",
            PENDING,
        ):
            a = result([value])
            self.assertEqual(
                build(a, cleanup=True).payload.journals.public.messages[0].text, value
            )

    def test_verified_quotes_and_disabled(self):
        original = "Confirmed restart\nWindow 11:00"
        reply = "Noted\nOn Monday Demo wrote:\n> Confirmed restart\n> Window 11:00"
        a = result([reply, original, reply])
        self.assertIn("> Window", build(a).payload.journals.public.messages[0].text)
        c = build(a, omit_quotes=True, force_grouped=True)
        self.assertEqual(c.stats.verified_quotes_omitted, 2)
        self.assertEqual(
            c.payload.journals.public.messages[0].text, "Noted\nOn Monday Demo wrote:"
        )
        refs = c.evidence.messages["PUB-001"].occurrences
        self.assertEqual([r.quoted_from for r in refs], ["PUB-002", "PUB-002"])
        self.assertEqual(
            c.stats.after_quotes_chars - c.stats.after_grouping_chars,
            len("Noted\nOn Monday Demo wrote:"),
        )

    def test_ticket_anchor_and_quote_only(self):
        a = result(
            ["> First\n> Second", "Dari: Demo\nFirst\nSecond"],
            description="First\nSecond",
        )
        c = build(a, omit_quotes=True, include_chronology=True)
        self.assertEqual(c.stats.verified_quotes_omitted, 2)
        e = c.evidence.without_text["public"][0]
        self.assertEqual(
            (e.quoted_from, e.omitted), ("ticket.description", "VERIFIED_QUOTE")
        )
        self.assertIsNone(c.payload.journals.public.source_order[0].id)
        self.assertEqual(c.stats.empty_entries, 0)

    def test_keep_unverified_interleaved_nested_and_cross_kind(self):
        rows = [
            "Forwarded Message\nUnique request",
            "On Sunday Demo wrote:\n> Approved",
            "> First\nInline reply\n> Second",
            "> First\n>> Second",
            "From: Demo\nFirst\nSecond\nAdditional evidence",
            "On Tuesday Demo wrote:\n> Private only",
            "> A\n> B",
            "> B\n> A",
            "First\nSecond",
        ]
        a = result(rows, ["Private only"])
        c = build(a, omit_quotes=True)
        self.assertEqual(c.stats.verified_quotes_omitted, 0)
        self.assertEqual([m.text for m in c.payload.journals.public.messages], rows)


class CLI(SnapshotAccess):
    def setUp(self):
        if not re.fullmatch(r"/audit_t_[0-9a-f]{8}", urlsplit(database_url()).path):
            self.skipTest("Requires scripts/test_env.py")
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

    def test_authorized_views_and_denied_reuse(self):
        def view(token, name):
            code, out, err = invoke(
                token,
                "--view",
                name,
                "--include-chronology",
                "--cleanup",
                "--omit-quotes",
            )
            self.assertEqual(code, 0)
            self.assertTrue(token not in out + err)
            return json.loads(out)

        payload = view(self.reviewer, "compact")
        self.assertEqual(set(payload), {"ticket", "journals"})
        self.assertEqual(payload["journals"]["private"]["total_entries"], 4)
        evidence = view(self.reviewer, "compact-evidence")
        self.assertTrue(any(k.startswith("PRV-") for k in evidence["messages"]))
        stats = view(self.reviewer, "compact-stats")
        self.assertEqual(stats["authorized_entries"], 10)
        self.assertNotIn("Inspected staging", json.dumps([stats, evidence]))
        for name in ("compact", "compact-evidence", "compact-stats"):
            data = view(self.reader, name)
            self.assertNotIn("PRV-", json.dumps(data))
            self.assertNotIn("Inspected staging", json.dumps(data))
            if name != "compact-evidence":
                self.assertEqual(
                    data["journals"]["private"], {"availability": "ACCESS_DENIED"}
                )
        with connect() as db:
            self.assertEqual(
                db.execute(
                    "SELECT count(*) AS n FROM audit_ticket_facts WHERE ticket_id=%s",
                    (fx.LOCAL_ID,),
                ).fetchone()["n"],
                2,
            )
