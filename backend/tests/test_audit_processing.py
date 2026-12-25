"""In-memory Task 02 source fixtures assembled through Task 03's actual models."""

import json
import os
import unittest
from datetime import UTC, datetime, timedelta
from unittest.mock import patch
from zoneinfo import ZoneInfo

import ticket_fixtures as fx

from app.audit.facts import calculate_temporal_facts, configured_zone, source_utc
from app.audit.processed import ProcessedTicket
from app.audit.processing import process_ticket_snapshot
from app.audit.schemas import Availability
from app.audit.snapshot import _assemble
from app.fetch_tickets import sync

NOW = datetime(2026, 10, 15, 8, 0, tzinfo=UTC)


def sample(case="pending", *, public=None, private=None, no_details=False, **overrides):
    kind, source = fx.ticket_cases()[case]
    source.update(overrides)
    values = sync.normalize(kind, source)
    row = dict(zip(sync.COLUMNS, values))
    resolution, code, solution, change, _, _ = values[len(sync.COLUMNS) :]
    row.update(
        id=fx.LOCAL_ID,
        synced_at=NOW,
        captured_at=NOW,
        has_attachment=case == "pending",
        detail_id=None if no_details else fx.LOCAL_ID,
        resolution_date=resolution,
        resolution_code=code,
        solution=solution,
        change_data=change.obj if change else None,
    )
    states, journals = {}, {}
    for key, override in (("public", public), ("private", private)):
        field = key + "_log"
        if isinstance(override, Availability):
            states[key] = override
        elif override is not None:
            journals[key] = override
        elif field not in source:
            states[key] = Availability.NOT_APPLICABLE
        elif source[field] is not None:
            journals[key] = source[field]["entries"]
    return _assemble(row, states, journals, [])


def process(*args, **kwargs):
    return process_ticket_snapshot(sample(*args, **kwargs), NOW)


class TimeTests(unittest.TestCase):
    def test_zone_and_aware_instant(self):
        jakarta = ZoneInfo("Asia/Jakarta")
        canonical = datetime(2026, 10, 15, 4, 12, 41, tzinfo=UTC)
        self.assertEqual(source_utc(fx.CREATED, jakarta), canonical)
        self.assertEqual(
            source_utc(datetime.fromisoformat(fx.CREATED), jakarta), canonical
        )
        self.assertEqual(source_utc("2026-10-15T12:12:41+08:00", jakarta), canonical)
        self.assertEqual(source_utc(canonical, jakarta), canonical)
        self.assertEqual(canonical.astimezone(jakarta).hour, 11)
        self.assertEqual(source_utc(None), None)
        self.assertEqual(source_utc("2026-10-15"), None)

    def test_configuration(self):
        with patch.dict(os.environ, ITOP_SOURCE_TIMEZONE="UTC"):
            self.assertEqual(configured_zone().key, "UTC")
        with (
            patch.dict(os.environ, ITOP_SOURCE_TIMEZONE="Invalid/NotAZone"),
            self.assertRaisesRegex(ValueError, "ITOP_SOURCE_TIMEZONE"),
        ):
            configured_zone()

    def test_known_delay_and_chronological_evidence(self):
        facts = process().facts
        self.assertEqual(facts.durations.first_public_message_delay_seconds, 96)
        self.assertEqual(
            facts.evidence["first_public_message_delay_seconds"],
            ("ticket.start_date", "journals.public.entries[0].date"),
        )
        entries = list(reversed(fx.public_entries()))
        result = process(public=entries)
        self.assertEqual(
            result.facts.timestamps.first_public_message_at,
            facts.timestamps.first_public_message_at,
        )
        self.assertEqual(
            result.facts.timestamps.last_public_message_at,
            facts.timestamps.last_public_message_at,
        )
        self.assertEqual(
            result.facts.evidence["first_public_message_delay_seconds"][-1],
            "journals.public.entries[5].date",
        )
        self.assertEqual(
            result.facts.evidence["latest_journal_at"],
            ("journals.private.entries[3].date",),
        )
        self.assertEqual(
            result.normalized.public_journals[0].original_timestamp, entries[0]["date"]
        )

    def test_incomplete_timestamp_cannot_prove_first_or_latest(self):
        entries = fx.public_entries()
        entries[1]["date"] = "not a timestamp"
        del entries[2]["date"]
        facts = process(public=entries).facts
        self.assertIsNone(facts.timestamps.first_public_message_at)
        self.assertIsNone(facts.timestamps.last_public_message_at)
        self.assertIsNone(facts.timestamps.latest_journal_at)
        self.assertIsNone(facts.durations.first_public_message_delay_seconds)
        self.assertEqual(
            facts.data_quality.invalid_dates, ("journals.public.entries[1].date",)
        )
        self.assertEqual(
            facts.data_quality.missing_dates, ("journals.public.entries[2].date",)
        )
        self.assertEqual(facts.journals.public_journal_count, 6)

    def test_null_start_and_negative_durations(self):
        result = process("problem")
        self.assertIsNone(result.temporal.ticket_age_seconds)
        self.assertEqual(
            result.temporal.reasons["ticket_age_seconds"], "MISSING_START_DATE"
        )
        result = process(
            "closed",
            start_date="2026-10-16 10:00:00",
            last_update="2026-10-16 10:01:00",
            public=fx.public_entries(),
        )
        self.assertIsNone(result.temporal.ticket_age_seconds)
        self.assertIsNone(result.temporal.inactivity_seconds)
        self.assertTrue(
            all(v is None for v in result.facts.durations.model_dump().values())
        )
        self.assertEqual(
            result.facts.data_quality.reasons["closure_duration_seconds"],
            "INVALID_CHRONOLOGY",
        )

    def test_age_changes_independently_from_lifecycle(self):
        snapshot = sample("closed")
        a = process_ticket_snapshot(snapshot, NOW)
        b = process_ticket_snapshot(snapshot, NOW + timedelta(hours=1))
        self.assertEqual(a.facts, b.facts)
        self.assertEqual(a.normalized, b.normalized)
        self.assertEqual(
            a.temporal.ticket_age_seconds + 3600, b.temporal.ticket_age_seconds
        )
        self.assertEqual(
            a.temporal.inactivity_seconds + 3600, b.temporal.inactivity_seconds
        )
        self.assertEqual(a.facts.durations.resolution_duration_seconds, 4639)
        self.assertEqual(a.facts.durations.closure_duration_seconds, 6439)
        self.assertEqual(
            calculate_temporal_facts(a.facts, b.temporal.evaluation_time), b.temporal
        )
        with self.assertRaises(ValueError):
            process_ticket_snapshot(snapshot, NOW.replace(tzinfo=None))


class ProcessingTests(unittest.TestCase):
    def test_all_classes_and_optional_fields(self):
        for name, (kind, _) in fx.ticket_cases().items():
            with self.subTest(case=name):
                result = process(name)
                ticket = result.facts.ticket
                self.assertEqual(ticket.ticket_class, kind)
                self.assertTrue(ticket.has_assigned_team)
                self.assertEqual(ticket.organization_id, 501)
                self.assertEqual(ticket.has_assigned_agent, name != "assigned")
                self.assertEqual(ticket.has_attachment, name == "pending")
                if kind not in ("UserRequest", "Incident"):
                    self.assertIsNone(ticket.has_solution)
                    self.assertIsNone(ticket.has_pending_reason)
                    self.assertEqual(
                        result.facts.data_quality.reasons["has_solution"],
                        "NOT_APPLICABLE",
                    )
                if kind.endswith("Change"):
                    self.assertTrue(ticket.has_change_data)
                    self.assertIsNone(ticket.has_resolution_date)
        self.assertTrue(process("closed").facts.ticket.has_solution)
        self.assertFalse(process("resolved").facts.ticket.has_solution)
        self.assertIsNone(
            process("resolved", no_details=True).facts.ticket.has_solution
        )
        self.assertEqual(
            process("resolved", no_details=True).facts.data_quality.reasons[
                "has_solution"
            ],
            "MISSING_DETAIL_ROW",
        )

    def test_exact_placeholder(self):
        for text in ("Pending", " pending ", "PENDING", "<p>Pending</p>"):
            self.assertTrue(
                process(pending_reason=text).facts.ticket.pending_reason_is_placeholder
            )
        detailed = "Pending customer approval for production restart."
        result = process(pending_reason=detailed)
        self.assertEqual(result.normalized.pending_reason, detailed)
        self.assertFalse(result.facts.ticket.pending_reason_is_placeholder)

    def test_aggregate_counts_and_duplicate_occurrences(self):
        result = process()
        stats = result.facts.journals
        self.assertEqual(
            (
                stats.public_journal_count,
                stats.private_journal_count,
                stats.total_journal_count,
            ),
            (6, 4, 10),
        )
        self.assertEqual(stats.empty_message_count, 2)
        self.assertEqual(stats.html_fallback_count, 1)
        self.assertEqual(stats.distinct_author_count, 1)
        public = result.normalized.public_journals
        self.assertEqual(public[2].text_source, "MESSAGE_HTML")
        self.assertEqual(public[2].text, "Rehearsal moved to room B.")
        self.assertEqual(public[3].text_source, "EMPTY")
        private = result.normalized.private_journals
        self.assertEqual(private[1].text, private[2].text)
        self.assertEqual(
            (private[1].source_position, private[2].source_position), (1, 2)
        )

    def test_missing_empty_unknown_and_non_applicable(self):
        empty = process("assigned").facts
        self.assertEqual(empty.journals.total_journal_count, 0)
        self.assertEqual(empty.data_quality.public, "EMPTY")
        self.assertEqual(process("generic").facts.data_quality.public, "MISSING")
        for state in (Availability.MISSING, Availability.UNKNOWN):
            facts = process(public=state).facts
            self.assertIsNone(facts.journals.public_journal_count)
            self.assertIsNone(facts.journals.total_journal_count)
            self.assertIsNone(facts.timestamps.latest_journal_at)
            self.assertFalse(facts.data_quality.aggregate_complete)
        problem = process("problem", private=fx.private_entries()).facts
        self.assertEqual(problem.data_quality.public, "NOT_APPLICABLE")
        self.assertEqual(problem.journals.total_journal_count, 4)
        self.assertIsNone(problem.journals.public_journal_count)
        self.assertEqual(
            problem.timestamps.latest_journal_at,
            problem.timestamps.last_private_message_at,
        )

    def test_denied_exposes_no_contents_or_aggregate(self):
        s = sample(private=Availability.ACCESS_DENIED)
        result = process_ticket_snapshot(s, NOW)
        self.assertEqual(result.facts.data_quality.private, "ACCESS_DENIED")
        self.assertIsNone(result.normalized.private_journals)
        self.assertIsNone(result.facts.journals.total_journal_count)
        self.assertIsNone(result.facts.journals.distinct_author_count)
        self.assertIsNone(result.facts.timestamps.latest_journal_at)
        self.assertEqual(result.normalization_stats.journal_entries_processed, 6)
        # Even inconsistent input cannot override denial.
        denied = s.journals.private.model_copy(
            update={"entries": tuple(fx.private_entries()), "count": 4}
        )
        poisoned = s.model_copy(
            update={"journals": s.journals.model_copy(update={"private": denied})}
        )
        self.assertEqual(result, process_ticket_snapshot(poisoned, NOW))

    def test_unknown_author_and_login_fallback(self):
        row = fx.entry("one")
        del row["user_id"]
        self.assertEqual(
            process(public=[row], private=[]).facts.journals.distinct_author_count, 1
        )
        del row["user_login"]
        result = process(public=[row], private=[])
        self.assertIsNone(result.facts.journals.distinct_author_count)
        self.assertEqual(result.facts.data_quality.missing_author_count, 1)

    def test_sensitive_evidence_and_original_snapshot(self):
        value = "synthetic" * 3
        private = fx.private_entries()
        private[2]["message"] = "Database Password: " + value
        s = sample(private=private, title="api_key=" + value)
        before = s.model_dump_json()
        result = process_ticket_snapshot(s, NOW)
        self.assertTrue(before == s.model_dump_json())
        self.assertTrue(value in result.normalized.private_journals[2].text)
        summary = result.sensitive_data
        self.assertTrue(summary.sensitive_data_detected)
        self.assertEqual(summary.total_occurrences, 2)
        self.assertTrue(value not in summary.model_dump_json())
        finding = summary.detections[1]
        self.assertEqual(
            (
                finding.type,
                finding.journal_kind,
                finding.source_field,
                finding.source_position,
            ),
            ("DATABASE_PASSWORD", "private", "message", 2),
        )
        self.assertEqual(result.normalization_stats.sensitive_patterns_masked, 2)

    def test_stats_count_one_representation_and_zero(self):
        base = {"title": "", "description": "", "pending_reason": "", "private": []}
        stats = process(public=[], **base).normalization_stats
        self.assertEqual((stats.original_characters, stats.reduction_percent), (0, 0))
        stats = process(
            public=[fx.entry("ok", "<p>ok</p>")], **base
        ).normalization_stats
        self.assertEqual(
            (stats.original_characters, stats.normalized_characters), (2, 2)
        )
        result = process(public=[fx.entry("", "<p>ok</p>")], **base)
        self.assertEqual(result.normalization_stats.original_characters, 9)
        self.assertEqual(result.normalization_stats.html_fallback_count, 1)

    def test_large_repeatable_serializable_offline(self):
        s = sample("event")
        before = s.model_dump_json()
        with (
            patch("psycopg.connect", side_effect=AssertionError("database")),
            patch("socket.socket.connect", side_effect=AssertionError("network")),
            patch("builtins.open", side_effect=AssertionError("filesystem")),
        ):
            a = process_ticket_snapshot(s, NOW)
            b = process_ticket_snapshot(s, NOW)
        self.assertEqual(a, b)
        self.assertEqual(s.model_dump_json(), before)
        self.assertEqual(a.facts.journals.total_journal_count, 402)
        self.assertEqual(a.normalized.public_journals[-1].source_position, 401)
        self.assertEqual(a.normalization_stats.journal_entries_processed, 402)
        self.assertEqual(ProcessedTicket.model_validate_json(a.model_dump_json()), a)
        self.assertEqual(
            json.loads(a.model_dump_json())["metadata"]["ticket_id"], 30144
        )
