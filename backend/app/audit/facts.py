"""Deterministic facts for one authorized, already normalized snapshot."""

import os
from datetime import UTC, datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.fetch_tickets.sync import CLASS_FIELDS

from .processed import (
    Durations,
    JournalFacts,
    Normalized,
    Quality,
    StaticFacts,
    TemporalFacts,
    TicketFacts,
    Timestamps,
)
from .schemas import Availability, TicketSnapshot


def configured_zone() -> ZoneInfo:
    try:
        return ZoneInfo(os.environ.get("ITOP_SOURCE_TIMEZONE", "Asia/Jakarta"))
    except (ValueError, ZoneInfoNotFoundError, OSError):
        raise ValueError("ITOP_SOURCE_TIMEZONE tidak valid") from None


# Resolve configuration at module startup, not during ticket processing.
SOURCE_ZONE = configured_zone()


def source_utc(value, zone: ZoneInfo = SOURCE_ZONE) -> datetime | None:
    try:
        if isinstance(value, str):
            text = value.strip()
            if len(text) < 16 or text[10] not in ("T", " "):
                return None
            value = datetime.fromisoformat(text)
        if not isinstance(value, datetime):
            return None
        if value.utcoffset() is None:
            value = value.replace(tzinfo=zone)
        return value.astimezone(UTC)
    except (ValueError, OverflowError):
        return None


def _seconds(end, start, name, reasons, missing):
    if start is None or end is None:
        reasons[name] = missing
        return None
    if end < start:
        reasons[name] = "INVALID_CHRONOLOGY"
        return None
    return (end - start).total_seconds()


def calculate_temporal_facts(
    static_facts: StaticFacts, evaluation_time: datetime
) -> TemporalFacts:
    if not isinstance(evaluation_time, datetime) or evaluation_time.utcoffset() is None:
        raise ValueError("evaluation_time harus memiliki zona waktu")
    now = evaluation_time.astimezone(UTC)
    times = static_facts.timestamps
    reasons = {}
    return TemporalFacts(
        evaluation_time=now,
        ticket_age_seconds=_seconds(
            now,
            times.created_at,
            "ticket_age_seconds",
            reasons,
            static_facts.data_quality.reasons.get("created_at", "MISSING_START_DATE"),
        ),
        inactivity_seconds=_seconds(
            now,
            times.last_updated_at,
            "inactivity_seconds",
            reasons,
            static_facts.data_quality.reasons.get(
                "last_updated_at", "MISSING_LAST_UPDATE"
            ),
        ),
        reasons=reasons,
        evidence={
            "ticket_age_seconds": ("ticket.start_date", "evaluation_time"),
            "inactivity_seconds": ("ticket.last_update", "evaluation_time"),
        },
    )


def _ticket(snapshot, text, reasons):
    ticket = snapshot.ticket
    details = snapshot.details
    extra = CLASS_FIELDS.get(ticket.ticket_class)
    fields = snapshot.data_quality.applicable_detail_fields

    def present(key, value):
        name = "has_" + key
        if fields is None:
            reasons[name] = "UNKNOWN_CLASS"
        elif key not in fields:
            reasons[name] = "NOT_APPLICABLE"
        elif details is None:
            reasons[name] = "MISSING_DETAIL_ROW"
        else:
            return bool(value.strip() if isinstance(value, str) else value)
        return None

    pending = placeholder = None
    if extra is not None and "pending_reason" in extra:
        pending = bool(text.pending_reason)
        placeholder = (text.pending_reason or "").strip().casefold() == "pending"
    else:
        reasons["pending_reason_is_placeholder"] = reasons["has_pending_reason"] = (
            "UNKNOWN_CLASS" if extra is None else "NOT_APPLICABLE"
        )
    if extra is None or "priority" not in extra:
        reasons["priority"] = "UNKNOWN_CLASS" if extra is None else "NOT_APPLICABLE"
    return TicketFacts(
        ticket_class=ticket.ticket_class,
        status=ticket.status,
        operational_status=ticket.operational_status,
        priority=ticket.priority,
        organization_id=ticket.itop_org_id,
        assigned_team_id=ticket.itop_team_id,
        assigned_agent_id=ticket.itop_agent_id,
        has_assigned_agent=bool(ticket.itop_agent_id),
        has_assigned_team=bool(ticket.itop_team_id),
        has_attachment=ticket.has_attachment,
        has_title=bool(text.title),
        has_description=bool(text.description),
        has_pending_reason=pending,
        pending_reason_is_placeholder=placeholder,
        has_solution=present("solution", text.solution),
        has_resolution_date=present(
            "resolution_date", details and details.resolution_date
        ),
        has_resolution_code=present(
            "resolution_code", details and details.resolution_code
        ),
        has_change_data=present("change_data", details and details.change_data),
    )


def extract_static_facts(
    snapshot: TicketSnapshot,
    normalized: Normalized,
    states: dict[str, Availability],
    zone: ZoneInfo = SOURCE_ZONE,
) -> StaticFacts:
    reasons = {}
    ticket = _ticket(snapshot, normalized, reasons)
    evidence = {
        "created_at": ("ticket.start_date",),
        "last_updated_at": ("ticket.last_update",),
        "resolution_at": ("details.resolution_date",),
        "closed_at": ("ticket.close_date",),
        "pending_reason_is_placeholder": ("ticket.pending_reason",),
    }
    times = {}
    for name, raw, missing in (
        ("created_at", snapshot.ticket.start_date, "MISSING_START_DATE"),
        ("last_updated_at", snapshot.ticket.last_update, "MISSING_LAST_UPDATE"),
        (
            "resolution_at",
            snapshot.details.resolution_date if ticket.has_resolution_date else None,
            reasons.get("has_resolution_date", "MISSING_RESOLUTION_DATE"),
        ),
        ("closed_at", snapshot.ticket.close_date, "MISSING_CLOSE_DATE"),
    ):
        times[name] = source_utc(raw, zone)
        if times[name] is None:
            reasons[name] = missing if raw is None else "INVALID_TIMESTAMP"

    groups = {
        "public": normalized.public_journals,
        "private": normalized.private_journals,
    }
    applicable = [
        k for k, state in states.items() if state != Availability.NOT_APPLICABLE
    ]
    complete = bool(applicable) and all(groups[k] is not None for k in applicable)
    authors = set()
    unknown_authors = 0
    missing_dates, invalid_dates = [], []
    counts = {}
    last_keys = []
    for kind, entries in groups.items():
        evidence[f"{kind}_journal_count"] = (f"journals.{kind}.entries",)
        counts[f"{kind}_journal_count"] = len(entries) if entries is not None else None
        counts[f"{kind}_empty_message_count"] = (
            sum(not e.text for e in entries) if entries is not None else None
        )
        counts[f"{kind}_html_fallback_count"] = (
            sum(e.text_source == "MESSAGE_HTML" for e in entries)
            if entries is not None
            else None
        )
        first = last = None
        invalid = False
        for entry in entries or ():
            if entry.user_id:
                authors.add(("id", entry.user_id))
            elif entry.user_login:
                authors.add(("login", entry.user_login))
            else:
                unknown_authors += 1
            if entry.timestamp is None:
                invalid = True
                paths = (
                    missing_dates if entry.original_timestamp is None else invalid_dates
                )
                paths.append(f"journals.{kind}.entries[{entry.source_position}].date")
                continue
            if first is None or entry.timestamp < first.timestamp:
                first = entry
            if last is None or entry.timestamp > last.timestamp:
                last = entry
        for which, selected in (("first", first), ("last", last)):
            key = f"{which}_{kind}_message_at"
            if invalid or selected is None:
                times[key] = None
                reasons[key] = (
                    "INCOMPLETE_TIMESTAMPS" if invalid else states[kind].value
                )
            else:
                times[key] = selected.timestamp
                evidence[key] = (
                    f"journals.{kind}.entries[{selected.source_position}].date",
                )
                if which == "last":
                    last_keys.append(key)

    for metric in ("journal_count", "empty_message_count", "html_fallback_count"):
        key = "total_journal_count" if metric == "journal_count" else metric
        counts[key] = (
            sum(counts[f"{k}_{metric}"] for k in applicable) if complete else None
        )
    counts["distinct_author_count"] = (
        len(authors) if complete and not unknown_authors else None
    )
    if not complete:
        reasons["journal_aggregates"] = "INCOMPLETE_JOURNALS"
    if unknown_authors or not complete:
        reasons["distinct_author_count"] = (
            "MISSING_AUTHOR" if complete else "INCOMPLETE_JOURNALS"
        )
    times["latest_journal_at"] = None
    if not complete:
        reasons["latest_journal_at"] = "INCOMPLETE_JOURNALS"
    elif invalid_dates or missing_dates:
        reasons["latest_journal_at"] = "INCOMPLETE_TIMESTAMPS"
    elif last_keys:
        key = max(last_keys, key=times.get)
        times["latest_journal_at"] = times[key]
        evidence["latest_journal_at"] = evidence[key]
    else:
        reasons["latest_journal_at"] = "EMPTY"

    durations = {}
    for name, key in (
        ("first_public_message_delay_seconds", "first_public_message_at"),
        ("resolution_duration_seconds", "resolution_at"),
        ("closure_duration_seconds", "closed_at"),
    ):
        durations[name] = _seconds(
            times[key],
            times["created_at"],
            name,
            reasons,
            reasons.get(key) or reasons.get("created_at"),
        )
        if key in evidence:
            evidence[name] = evidence["created_at"] + evidence[key]

    return StaticFacts(
        ticket=ticket,
        journals=JournalFacts(**counts),
        timestamps=Timestamps(**times),
        durations=Durations(**durations),
        evidence=evidence,
        data_quality=Quality(
            **states,
            aggregate_complete=complete,
            reasons=reasons,
            missing_author_count=unknown_authors if complete else None,
            invalid_dates=invalid_dates,
            missing_dates=missing_dates,
        ),
    )
