"""Synthetic Task 04.1 cases. Avoid printing credentials in assertion failures."""

import json
import unittest
from unittest.mock import patch

import ticket_fixtures as fx
from test_audit_processing import NOW, process, process_ticket_snapshot, sample

from app.audit.processing import build_masked_normalized_text
from app.audit.schemas import Availability

A = "example" + "Alpha123!"
B = "example" + "Beta456!"
PASSWORD = "Database Password: " + A


def check_counts(test, result, expected):
    stats = result.normalization_stats
    test.assertEqual(
        (
            stats.raw_sensitive_detections,
            stats.normalized_sensitive_detections,
            stats.reconciled_sensitive_occurrences,
            stats.sensitive_patterns_masked,
        ),
        expected,
    )
    summary = result.sensitive_data
    test.assertEqual(summary.total_occurrences, expected[2])
    test.assertEqual(sum(d.occurrences for d in summary.detections), expected[2])
    test.assertEqual(summary.sensitive_data_detected, bool(expected[2]))
    for payload in (summary, build_masked_normalized_text(result)):
        serialized = payload.model_dump_json()
        test.assertTrue(A not in serialized and B not in serialized)
        json.loads(serialized)


class DetectionTests(unittest.TestCase):
    def test_ticket_and_details(self):
        r = process(
            title="api_key=" + A,
            description=PASSWORD,
            pending_reason="Password=" + A,
            solution="Password=" + B,
        )
        check_counts(self, r, (4, 4, 4, 4))
        self.assertEqual(
            [d.source_field for d in r.sensitive_data.detections],
            [
                "ticket.title",
                "ticket.description",
                "ticket.pending_reason",
                "details.solution",
            ],
        )
        self.assertTrue(
            all(d.detection_stage == "BOTH" for d in r.sensitive_data.detections)
        )

    def test_signature_attribute_and_disclaimer_removed(self):
        for footer in (
            f'<p>Regards,</p><p>Demo User</p><a title="password={A}">demo@example.invalid</a>',
            "This email is confidential password=" + A,
            "Email ini bersifat rahasia password=" + B,
        ):
            r = process(description="Body\n" + footer)
            self.assertTrue(r.normalized.description == "Body")
            check_counts(self, r, (1, 0, 1, 0))
            self.assertEqual(r.sensitive_data.detections[0].detection_stage, "RAW")

    def test_link_and_unselected_html(self):
        html = f'<a href="https://lab.invalid/?port=443&amp;token={A}">Help</a>'
        r = process(public=[fx.entry("Already populated", html)])
        check_counts(self, r, (1, 0, 1, 0))
        d = r.sensitive_data.detections[0]
        self.assertEqual(
            (d.type, d.source_field, d.source_references),
            (
                "URL_SECRET",
                "message_html",
                ("journals.public.entries[0].message_html",),
            ),
        )

    def test_bare_echo_of_a_link_secret(self):
        r = process(description=f'<a href="https://lab.invalid/?token={A}">{A}</a>')
        self.assertTrue(r.normalized.description == A)
        check_counts(self, r, (1, 0, 1, 1))

    def test_nested_json_and_arbitrary_keys(self):
        s = sample()
        data = {"steps": [None, 42, {"notes": [PASSWORD], A: {"password": B}}]}
        s = s.model_copy(
            update={"details": s.details.model_copy(update={"change_data": data})}
        )
        before = s.model_dump_json()
        r = process_ticket_snapshot(s, NOW)
        self.assertTrue(before == s.model_dump_json())
        check_counts(self, r, (2, 0, 2, 0))
        self.assertEqual(
            [d.source_field for d in r.sensitive_data.detections],
            [
                "details.change_data.steps[2].notes[0]",
                "details.change_data.steps[2]{1}{0}",
            ],
        )
        self.assertEqual(
            r.sensitive_data.coverage.unsupported["details.change_data"], 1
        )

    def test_html_entities_and_combined_fragments(self):
        r = process(description="<p>Password&#58;&nbsp;" + A + "</p>")
        check_counts(self, r, (1, 1, 1, 1))
        r = process(description="<p>Pass<b>word</b>: " + A + "</p>")
        check_counts(self, r, (0, 1, 1, 1))
        self.assertEqual(r.sensitive_data.detections[0].detection_stage, "NORMALIZED")

    def test_reconcile_same_occurrence_and_preserve_journals(self):
        e = fx.entry(PASSWORD, "<p>" + PASSWORD + "</p>")
        r = process(public=[e], private=[fx.entry("ok"), e, e])
        check_counts(self, r, (6, 3, 3, 3))
        self.assertEqual(
            [
                (d.journal_kind, d.source_position, d.detection_stage)
                for d in r.sensitive_data.detections
            ],
            [("public", 0, "BOTH"), ("private", 1, "BOTH"), ("private", 2, "BOTH")],
        )
        last = r.sensitive_data.detections[-1]
        self.assertEqual(
            last.source_references,
            (
                "journals.private.entries[2].message",
                "journals.private.entries[2].message_html",
            ),
        )
        self.assertEqual(
            build_masked_normalized_text(r).private_journals[-1].source_position, 2
        )

    def test_multiplicity_and_different_values(self):
        e = fx.entry(
            PASSWORD + "\n" + PASSWORD + "\nDatabase Password: " + B,
            "<p>" + PASSWORD + "</p>",
        )
        check_counts(self, process(public=[e]), (4, 3, 3, 3))
        e = fx.entry(PASSWORD, "<p>Database Password: " + B + "</p>")
        r = process(public=[e])
        check_counts(self, r, (2, 1, 2, 1))
        self.assertEqual(
            [d.detection_stage for d in r.sensitive_data.detections], ["BOTH", "RAW"]
        )

    def test_uncertain_fragments_not_discarded(self):
        r = process(description="password=" + A + "<b>tail</b>")
        check_counts(self, r, (1, 1, 2, 1))
        self.assertTrue(all(d.uncertain_match for d in r.sensitive_data.detections))

    def test_no_raw_text_or_author_in_projection(self):
        e = fx.entry("private note " + PASSWORD)
        e["user_login"] = "demo.engineer"
        s = sample(private=[e])
        before = s.model_dump_json()
        r = process_ticket_snapshot(s, NOW)
        internal = r.normalized.model_dump_json()
        safe = build_masked_normalized_text(r)
        self.assertTrue(A in internal and internal == r.normalized.model_dump_json())
        self.assertTrue(before == s.model_dump_json())
        self.assertNotIn("user_login", safe.private_journals[0].model_dump())
        self.assertTrue("private note" not in r.sensitive_data.model_dump_json())
        self.assertTrue("normalized" not in safe.model_dump())
        check_counts(self, r, (1, 1, 1, 1))

    def test_errors_do_not_echo_input(self):
        with self.assertRaises(ValueError) as caught:
            process_ticket_snapshot(sample(title=PASSWORD), NOW.replace(tzinfo=None))
        self.assertTrue(A not in str(caught.exception))

    def test_denied_unknown_and_missing_never_inspected(self):
        from app.audit.detection import Detector

        original = Detector.raw

        def guard(obj, field, value, **kwargs):
            self.assertFalse(kwargs.get("group", "").startswith("journals.private"))
            return original(obj, field, value, **kwargs)

        for state in (
            Availability.ACCESS_DENIED,
            Availability.UNKNOWN,
            Availability.MISSING,
        ):
            s = sample(private=[fx.entry(PASSWORD)])
            blocked = s.journals.private.model_copy(update={"availability": state})
            s = s.model_copy(
                update={"journals": s.journals.model_copy(update={"private": blocked})}
            )
            with patch.object(Detector, "raw", guard):
                r = process_ticket_snapshot(s, NOW)
            check_counts(self, r, (0, 0, 0, 0))
            self.assertEqual(r.sensitive_data.coverage.journals["private"], state)
            self.assertIsNone(build_masked_normalized_text(r).private_journals)

    def test_empty_missing_unsupported(self):
        r = process(
            public=[{}, {"message": " ", "message_html": 23}],
            private=[],
            no_details=True,
        )
        check_counts(self, r, (0, 0, 0, 0))
        c = r.sensitive_data.coverage
        self.assertEqual(c.empty["journals.public.message"], 1)
        self.assertEqual(c.unavailable["details.solution"], 1)
        self.assertEqual(c.unsupported["journals.public.message_html"], 1)
        self.assertEqual(c.journals["private"], Availability.EMPTY)

    def test_technical_identifiers_and_no_pseudonyms(self):
        text = "Demo Engineer, host lab.invalid 192.0.2.4 port 443 i-0123456789abcdef0 R-036724"
        r = process(description=text)
        check_counts(self, r, (0, 0, 0, 0))
        self.assertEqual(build_masked_normalized_text(r).description, text)

    def test_offline_402(self):
        s = sample("event")
        with (
            patch("psycopg.connect", side_effect=AssertionError("db")),
            patch("socket.socket.connect", side_effect=AssertionError("network")),
        ):
            r = process_ticket_snapshot(s, NOW)
            self.assertEqual(r, process_ticket_snapshot(s, NOW))
            self.assertEqual(len(build_masked_normalized_text(r).public_journals), 402)
            self.assertEqual(
                r.sensitive_data.coverage.scanned["journals.public.message"], 402
            )
