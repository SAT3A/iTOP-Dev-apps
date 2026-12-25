"""Closed, versioned projection for persistence. Never serialize ProcessedTicket."""

import re

from pydantic import model_validator

from app.fetch_tickets.sync import CLASS_FIELDS

from .detection import _SAFE_KEYS
from .masking import _MARKS, SensitiveData
from .processed import (
    Durations,
    JournalFacts,
    MaskedNormalized,
    ProcessedTicket,
    StaticFacts,
    Stats,
    TicketFacts,
    Timestamps,
)
from .processing import build_masked_normalized_text
from .schemas import Availability, SnapshotModel

# New workflow codes require explicit review rather than persisting arbitrary text.
_STATUS = frozenset(
    [
        "new",
        "assigned",
        "pending",
        "resolved",
        "closed",
        "approved",
        "rejected",
        "monitored",
        "implemented",
        "escalated_tto",
        "escalated_ttr",
        "dispatched",
        "waiting_for_approval",
        "waiting_for_support",
        "waiting_for_assignment",
        "redispatched",
        "reopened",
        "accepted",
        "cancelled",
        "canceled",
        "ongoing",
        "planned",
        "scheduled",
        "validated",
        "analyzed",
        "completed",
        "registered",
        "in_progress",
    ]
)
_OPERATIONAL = {"ongoing", "closed", "resolved", "active", "inactive", "open"}
_PRIORITY = {"1", "2", "3", "4", "5", "critical", "high", "medium", "low", "normal"}
_FACT_KEYS = set().union(
    *(
        model.model_fields
        for model in (TicketFacts, JournalFacts, Timestamps, Durations)
    ),
    {"journal_aggregates"},
)
_REASONS = set(Availability) | {
    "INCOMPLETE_JOURNALS",
    "INCOMPLETE_TIMESTAMPS",
    "INVALID_CHRONOLOGY",
    "INVALID_TIMESTAMP",
    "MISSING_AUTHOR",
    "MISSING_CLOSE_DATE",
    "MISSING_DETAIL_ROW",
    "MISSING_LAST_UPDATE",
    "MISSING_RESOLUTION_DATE",
    "MISSING_START_DATE",
    "UNKNOWN_CLASS",
}
_KINDS = ("public", "private")
_FIELDS = {
    "ticket.title",
    "ticket.description",
    "ticket.pending_reason",
    "details.solution",
}
_GROUPS = (
    _FIELDS
    | {"details.change_data"}
    | {f"journals.{k}.{f}" for k in _KINDS for f in ("message", "message_html")}
)
_CHANGE = re.compile(
    r"details\.change_data(?:\.(?:"
    + "|".join(sorted(_SAFE_KEYS))
    + r")|\[\d+\]|\{\d+\})*"
)
_DATE = re.compile(r"journals\.(public|private)\.entries\[(\d+)\]\.date")
_BASE = {
    "ticket.start_date",
    "ticket.last_update",
    "ticket.close_date",
    "details.resolution_date",
    "ticket.pending_reason",
    "journals.public.entries",
    "journals.private.entries",
}
# Task 04 preserves technical angle notation. Do not copy residual tags into storage.
_MARKUP = re.compile(r"<!--[\s\S]*?-->|<[/!?a-zA-Z][^<>]*>")
_JWT = re.compile(r"\beyJ[A-Za-z0-9_-]*\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+")
_UNMASKED = re.compile(
    r"""(?:\b(?:password|passwd|pwd|api[_ -]?key|token|aws_secret_access_key)["']?\s*[:=]\s*["']?|\bBearer\s+)(?!\[REDACTED_)[^\s'"]+""",
    re.IGNORECASE,
)


def _require(ok):
    if not ok:
        raise ValueError("Payload fakta tidak sesuai kontrak")


def _safe_text(text):
    if text is None:
        return None
    return _JWT.sub("[REDACTED_TOKEN]", _MARKUP.sub("[MARKUP]", text))


def _validate_text(text):
    if text:
        _require(
            not (_MARKUP.search(text) or _JWT.search(text) or _UNMASKED.search(text))
        )


class StoragePayload(SnapshotModel):
    """Only these four restricted models cross the JSONB boundary."""

    masked_text: MaskedNormalized
    static_facts: StaticFacts
    sensitive_data: SensitiveData
    stats: Stats

    @model_validator(mode="after")
    def check_payload(self):
        facts = self.static_facts
        ticket = facts.ticket
        _require(ticket.ticket_class in CLASS_FIELDS)
        for value, allowed in (
            (ticket.status, _STATUS),
            (ticket.operational_status, _OPERATIONAL),
            (ticket.priority, _PRIORITY),
        ):
            _require(value is None or value in allowed)

        quality = facts.data_quality
        _require(
            quality.reasons.keys() <= _FACT_KEYS
            and all(reason in _REASONS for reason in quality.reasons.values())
        )
        _require(facts.evidence.keys() <= _FACT_KEYS)
        _require(
            all(
                value is None or value >= 0
                for value in facts.durations.model_dump().values()
            )
        )
        for date in facts.timestamps.model_dump().values():
            _require(date is None or date.utcoffset() is not None)
        for name in ("title", "description", "pending_reason", "solution"):
            _validate_text(getattr(self.masked_text, name))

        coverage = self.sensitive_data.coverage
        _require(coverage.journals == {k: getattr(quality, k) for k in _KINDS})
        for counts in (
            coverage.scanned,
            coverage.empty,
            coverage.unsupported,
            coverage.unavailable,
        ):
            _require(counts.keys() <= _GROUPS and all(n >= 0 for n in counts.values()))
            if quality.private == Availability.ACCESS_DENIED:
                _require(not any(key.startswith("journals.private.") for key in counts))

        lengths = {}
        for kind in _KINDS:
            entries = getattr(self.masked_text, kind + "_journals")
            state = getattr(quality, kind)
            count = getattr(facts.journals, kind + "_journal_count")
            if state in (Availability.AVAILABLE, Availability.EMPTY):
                _require(
                    entries is not None
                    and len(entries) == count
                    and bool(entries) == (state == Availability.AVAILABLE)
                )
            else:
                _require(entries is None and count is None)
            lengths[kind] = len(entries or ())
            for suffix in ("empty_message_count", "html_fallback_count"):
                value = getattr(facts.journals, kind + "_" + suffix)
                _require(
                    value is None
                    if entries is None
                    else value is not None and 0 <= value <= len(entries)
                )
            for i, entry in enumerate(entries or ()):
                _require(entry.journal_kind == kind and entry.source_position == i)
                _validate_text(entry.text)

        applicable = [
            s for s in coverage.journals.values() if s != Availability.NOT_APPLICABLE
        ]
        complete = bool(applicable) and all(
            s in (Availability.EMPTY, Availability.AVAILABLE) for s in applicable
        )
        _require(quality.aggregate_complete == complete)
        _require(
            facts.journals.total_journal_count
            == (sum(lengths.values()) if complete else None)
        )

        if quality.private == Availability.ACCESS_DENIED:
            j = facts.journals
            _require(
                not quality.aggregate_complete
                and all(
                    value is None
                    for value in (
                        j.private_empty_message_count,
                        j.private_html_fallback_count,
                        j.total_journal_count,
                        j.distinct_author_count,
                        j.empty_message_count,
                        j.html_fallback_count,
                        quality.missing_author_count,
                        facts.timestamps.first_private_message_at,
                        facts.timestamps.last_private_message_at,
                        facts.timestamps.latest_journal_at,
                    )
                )
            )

        def valid_date(path):
            match = _DATE.fullmatch(path)
            return match and int(match[2]) < lengths[match[1]]

        for path in (*quality.invalid_dates, *quality.missing_dates):
            _require(valid_date(path))
        for paths in facts.evidence.values():
            _require(all(path in _BASE or valid_date(path) for path in paths))
            if quality.private == Availability.ACCESS_DENIED:
                _require("journals.private.entries" not in paths)

        for detection in self.sensitive_data.detections:
            d = detection
            _require(
                d.type in _MARKS and d.masked_evidence == f"{d.type}: {_MARKS[d.type]}"
            )
            _require(d.occurrences > 0 and d.source_references)
            if d.journal_kind is None:
                _require(
                    d.source_position is None
                    and (d.source_field in _FIELDS or _CHANGE.fullmatch(d.source_field))
                )
                _require(d.source_references == (d.source_field,))
            else:
                _require(
                    d.journal_kind in _KINDS
                    and d.source_position is not None
                    and 0 <= d.source_position < lengths[d.journal_kind]
                )
                prefix = f"journals.{d.journal_kind}.entries[{d.source_position}]."
                _require(
                    d.source_field in ("message", "message_html")
                    and set(d.source_references)
                    <= {prefix + "message", prefix + "message_html"}
                    and prefix + d.source_field in d.source_references
                )
        total = sum(d.occurrences for d in self.sensitive_data.detections)
        _require(
            total
            == self.sensitive_data.total_occurrences
            == self.stats.reconciled_sensitive_occurrences
        )
        _require(self.sensitive_data.sensitive_data_detected == bool(total))
        _require(self.stats.journal_entries_processed == sum(lengths.values()))
        return self


def storage_payload(processed: ProcessedTicket) -> StoragePayload:
    masked = build_masked_normalized_text(processed)
    facts = processed.facts
    if facts.data_quality.private == Availability.ACCESS_DENIED:
        evidence = {
            k: v for k, v in facts.evidence.items() if k != "private_journal_count"
        }
        facts = facts.model_copy(update={"evidence": evidence})
    fields = {
        name: _safe_text(getattr(masked, name))
        for name in ("title", "description", "pending_reason", "solution")
    }
    for kind in _KINDS:
        key = kind + "_journals"
        messages = getattr(masked, key)
        fields[key] = (
            None
            if messages is None
            else tuple(
                e.model_copy(update={"text": _safe_text(e.text)}) for e in messages
            )
        )
    return StoragePayload(
        masked_text=MaskedNormalized(**fields),
        static_facts=facts,
        sensitive_data=processed.sensitive_data,
        stats=processed.normalization_stats,
    )
