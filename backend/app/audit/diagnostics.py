"""Read-only local diagnostics. Never return source strings, author IDs or hashes."""

import json
from collections import Counter, defaultdict

from app.auth import TokenError, verify_access_token
from app.fetch_tickets.inventory import private_access

from .image_urls import inspect_images
from .processing import EMPTY_REASONS, _select, empty_reason, process_ticket_snapshot
from .schemas import Availability
from .snapshot import get_ticket_snapshot


def _exact(value):
    # Canonical JSON distinguishes null, empty string, false and zero. In memory only.
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _subset(entry, names):
    return _exact({name: entry[name] for name in names if name in entry})


def _counts(values):
    groups = Counter(values)
    return {
        "unique": len(groups),
        "repeated_groups": sum(n > 1 for n in groups.values()),
        "occurrences_in_repeated_groups": sum(n for n in groups.values() if n > 1),
        "extra_occurrences": sum(n - 1 for n in groups.values()),
        "largest_group": max(groups.values(), default=0),
    }


def _group(indices, columns):
    distinct = {
        name: len({values[i] for i in indices}) for name, values in columns.items()
    }
    return {
        "positions": indices,
        "occurrences": len(indices),
        "distinct": distinct,
        "identical_source_entries": distinct["source_entry"] == 1,
        "different_representations_same_normalized": distinct["raw_pair"]
        > distinct["normalized"],
        "different_normalized_same_masked": distinct["normalized"] > 1,
    }


def _journal(journal, normalized, masked, state):
    report = {"availability": state.value}
    if state not in (Availability.AVAILABLE, Availability.EMPTY):
        return report
    entries = journal.entries
    columns = {
        "source_entry": [_exact(e) for e in entries],
        "raw_plain": [_subset(e, ("message",)) for e in entries],
        "raw_html": [_subset(e, ("message_html",)) for e in entries],
        "raw_pair": [_subset(e, ("message", "message_html")) for e in entries],
        "timestamp": [_subset(e, ("date",)) for e in entries],
        "author": [_subset(e, ("user_id", "user_login")) for e in entries],
        "other_metadata": [
            _exact(
                {
                    k: v
                    for k, v in e.items()
                    if k
                    not in ("message", "message_html", "date", "user_id", "user_login")
                }
            )
            for e in entries
        ],
        "normalized": [e.text for e in normalized],
        "masked": [e.text for e in masked],
    }
    groups = defaultdict(list)
    reasons = Counter()
    images = Counter()
    for i, entry in enumerate(entries):
        groups[masked[i].text].append(i)
        if not normalized[i].text:
            reasons[empty_reason(entry, _select(entry)[2])] += 1
        for field in ("message", "message_html"):
            value = entry.get(field)
            if isinstance(value, str):
                images.update(inspect_images(value)[1])
    report.update(
        raw_message_count=len(entries),
        normalized_message_count=len(normalized),
        masked_message_count=len(masked),
        raw_plain_strings=sum(isinstance(e.get("message"), str) for e in entries),
        raw_html_strings=sum(isinstance(e.get("message_html"), str) for e in entries),
        missing_author=sum(not (e.user_id or e.user_login) for e in normalized),
        missing_timestamp=sum(e.original_timestamp is None for e in normalized),
        exact_equality={name: _counts(values) for name, values in columns.items()},
        repeated_masked_groups=[
            _group(indices, columns) for indices in groups.values() if len(indices) > 1
        ],
        empty_reasons={name: reasons[name] for name in EMPTY_REASONS},
        image_context=dict(images),
    )
    return report


def get_journal_diagnostics(ticket_id, *, access_token, evaluation_time):
    snapshot = get_ticket_snapshot(ticket_id, access_token=access_token)
    result = process_ticket_snapshot(snapshot, evaluation_time)
    journals = {}
    for kind in ("public", "private"):
        journals[kind] = _journal(
            getattr(snapshot.journals, kind),
            getattr(result.normalized, kind + "_journals"),
            getattr(result.masked_normalized, kind + "_journals"),
            getattr(result.facts.data_quality, kind),
        )
    # Use only fixed field labels, never dynamic source paths or matching fragments.
    urls = Counter()
    for detection in result.sensitive_data.detections:
        if detection.type == "URL_SECRET":
            label = (
                f"{detection.journal_kind}.{detection.source_field}"
                if detection.journal_kind
                else "details.change_data"
                if detection.source_field.startswith("details.change_data")
                else detection.source_field
            )
            urls[label] += detection.occurrences
    user = verify_access_token(access_token)["sub"]
    if private_access(user) != (
        snapshot.journals.private.availability != Availability.ACCESS_DENIED
    ):
        raise TokenError("Izin berubah, ulangi permintaan")
    return {
        "ticket_id": ticket_id,
        "read_only": True,
        "normalizer_version": result.metadata.normalizer_version,
        "journals": journals,
        "normalization_stats": result.normalization_stats.model_dump(),
        "description_image_context": dict(
            inspect_images(snapshot.ticket.description or "")[1]
        ),
        "url_secret_occurrences_by_primary_field": dict(urls),
    }
