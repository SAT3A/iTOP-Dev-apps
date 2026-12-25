"""Deterministic, in-memory processing of an already authorized TicketSnapshot."""

from collections import Counter
from dataclasses import replace
from datetime import datetime

from .detection import Detector
from .facts import (
    SOURCE_ZONE,
    calculate_temporal_facts,
    extract_static_facts,
    source_utc,
)
from .normalization import normalize_text
from .processed import (
    MaskedNormalized,
    Message,
    Metadata,
    Normalized,
    ProcessedTicket,
    Stats,
)
from .schemas import Availability, TicketSnapshot


def _select(entry):
    raw = entry.get("message")
    raw = raw if isinstance(raw, str) else ""
    clean = normalize_text(raw)
    if clean.text:
        return "MESSAGE", raw, clean
    html = entry.get("message_html")
    if isinstance(html, str) and html and html != raw:
        fallback = normalize_text(html)
        if fallback.text:
            return "MESSAGE_HTML", html, fallback
        chosen = clean if raw.strip() else fallback
        return (
            "EMPTY",
            raw if raw.strip() else html,
            replace(
                chosen,
                image=clean.image or fallback.image,
                markup=clean.markup or fallback.markup,
                invalid=clean.invalid or fallback.invalid,
                removed_footer=clean.removed_footer or fallback.removed_footer,
                signatures=max(clean.signatures, fallback.signatures),
                disclaimers=max(clean.disclaimers, fallback.disclaimers),
                artifacts=max(clean.artifacts, fallback.artifacts),
            ),
        )
    return "EMPTY", raw, clean


EMPTY_REASONS = {
    "SOURCE_EMPTY": "empty_source_messages",
    "IMAGE_ONLY": "image_only_messages",
    "ATTACHMENT_ONLY": "attachment_only_messages",
    "MARKUP_ONLY": "markup_only_messages",
    "EMPTY_AFTER_NORMALIZATION": "empty_after_normalization_messages",
    "UNKNOWN": "unknown_empty_messages",
}


def empty_reason(entry, clean):
    """For an already empty journal message. Never consult the ticket attachment flag."""
    if clean.removed_footer:
        return "EMPTY_AFTER_NORMALIZATION"
    if clean.invalid or any(
        entry.get(k) is not None and not isinstance(entry[k], str)
        for k in ("message", "message_html")
    ):
        return "UNKNOWN"

    def valid_id(value):
        return (type(value) is int and value > 0) or (
            isinstance(value, str) and value.isdecimal() and bool(value.strip("0"))
        )

    attachments = entry.get("attachments")
    if (
        entry.get("has_attachment") is True
        or valid_id(entry.get("attachment_id"))
        or (
            isinstance(attachments, list)
            and any(isinstance(a, dict) and valid_id(a.get("id")) for a in attachments)
        )
    ):
        return "ATTACHMENT_ONLY"
    if clean.image:
        return "IMAGE_ONLY"
    if clean.markup:
        return "MARKUP_ONLY"
    if "message" in entry or "message_html" in entry:
        return "SOURCE_EMPTY"
    return "UNKNOWN"


def _identifier(value):
    if isinstance(value, (str, int)) and not isinstance(value, bool):
        return str(value).strip() or None
    return None


def process_ticket_snapshot(
    snapshot: TicketSnapshot, evaluation_time: datetime
) -> ProcessedTicket:
    """Keep internal normalized text separate from the output of mask_sensitive()."""
    original = normalized = removed = processed = fallback = empty = 0
    detector = Detector()
    counters = Counter()

    def record(raw, clean):
        nonlocal original, normalized, removed
        original += len(raw or "")
        normalized += len(clean.text or "")
        removed += int(clean.removed_footer)
        counters["signature_blocks_removed"] += clean.signatures
        counters["disclaimer_blocks_removed"] += clean.disclaimers
        counters["formatting_artifacts_removed"] += clean.artifacts
        return clean.text

    ticket = snapshot.ticket
    fields = {}
    for key, value in (
        ("title", ticket.title),
        ("description", ticket.description),
        ("pending_reason", ticket.pending_reason),
        ("solution", snapshot.details.solution if snapshot.details else None),
    ):
        path = "details.solution" if key == "solution" else f"ticket.{key}"
        hits = detector.raw(path, value)
        fields[key] = record(value, normalize_text(value))
        detector.finish({path: hits}, path, fields[key])

    detector.change_data(snapshot.details.change_data if snapshot.details else None)

    states = {}
    for kind in ("public", "private"):
        journal = getattr(snapshot.journals, kind)
        state = journal.availability
        states[kind] = state
        fields[kind + "_journals"] = None
        if state not in (Availability.AVAILABLE, Availability.EMPTY):
            continue
        entries = journal.entries
        if (
            entries is None
            or journal.count != len(entries)
            or bool(entries) != (state == Availability.AVAILABLE)
        ):
            states[kind] = Availability.UNKNOWN
            continue
        messages = []
        for index, item in enumerate(entries):
            hits = {
                name: detector.raw(
                    name, item.get(name), group=f"journals.{kind}.{name}"
                )
                for name in ("message", "message_html")
            }
            selected, raw, clean = _select(item)
            value = record(raw, clean)
            detector.finish(hits, selected.lower(), value, kind, index)
            processed += 1
            fallback += selected == "MESSAGE_HTML"
            empty += not value
            if not value:
                counters[EMPTY_REASONS[empty_reason(item, clean)]] += 1
            date = item.get("date")
            messages.append(
                Message(
                    journal_kind=kind,
                    source_position=index,
                    text_source=selected,
                    text=value,
                    boilerplate_removed=clean.removed_footer,
                    original_timestamp=None if date is None else str(date),
                    timestamp=source_utc(date),
                    user_id=_identifier(item.get("user_id")),
                    user_login=_identifier(item.get("user_login")),
                )
            )
        fields[kind + "_journals"] = tuple(messages)

    text = Normalized(**fields)
    facts = extract_static_facts(snapshot, text, states)
    temporal = calculate_temporal_facts(facts, evaluation_time)
    sensitive = detector.summary(states)
    masked = detector.prepare(text)
    return ProcessedTicket(
        metadata=Metadata(
            ticket_id=ticket.id,
            ticket_ref=ticket.ticket_ref,
            captured_at=snapshot.snapshot_metadata.captured_at,
            evaluation_time=temporal.evaluation_time,
            source_timezone=SOURCE_ZONE.key,
        ),
        normalized=text,
        facts=facts,
        temporal=temporal,
        sensitive_data=sensitive,
        masked_normalized=masked,
        normalization_stats=Stats(
            original_characters=original,
            normalized_characters=normalized,
            reduction_percent=round(100 * (original - normalized) / original, 2)
            if original
            else 0.0,
            journal_entries_processed=processed,
            html_fallback_count=fallback,
            empty_message_count=empty,
            boilerplate_removals=removed,
            sensitive_patterns_masked=detector.replacements,
            raw_sensitive_detections=detector.raw_count,
            normalized_sensitive_detections=detector.normalized_count,
            reconciled_sensitive_occurrences=sensitive.total_occurrences,
            signature_blocks_removed=counters["signature_blocks_removed"],
            disclaimer_blocks_removed=counters["disclaimer_blocks_removed"],
            decorative_image_url_exclusions=detector.image_exclusions,
            formatting_artifacts_removed=counters["formatting_artifacts_removed"],
            **{name: counters[name] for name in EMPTY_REASONS.values()},
        ),
    )


def build_masked_normalized_text(processed_ticket: ProcessedTicket) -> MaskedNormalized:
    """Return only the immutable masked projection. Never serialize the whole ticket for export."""
    return processed_ticket.masked_normalized
