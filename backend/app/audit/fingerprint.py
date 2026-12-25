"""Hash the authorized inputs, never the masked output or an individual secret."""

import hashlib
import json
from datetime import UTC, datetime

from .schemas import Availability, TicketSnapshot


def _date(value):
    if not isinstance(value, datetime):
        raise TypeError
    if value.utcoffset() is not None:
        value = value.astimezone(UTC)
    return value.isoformat()


def _canonical(value, *, ordered=False):
    return json.dumps(
        value,
        sort_keys=not ordered,
        ensure_ascii=False,
        allow_nan=False,
        separators=(",", ":"),
        default=_date,
    )


def source_fingerprint(snapshot: TicketSnapshot) -> str:
    try:
        ticket = snapshot.ticket.model_dump(exclude={"synced_at"})
        details = None
        if snapshot.details is not None:
            details = snapshot.details.model_dump(exclude={"change_data"})
            # Task 04.1 uses object-member ordinals for untrusted change keys.
            # Encode this subtree separately to preserve order at every level.
            details["change_data"] = _canonical(
                snapshot.details.change_data, ordered=True
            )
        journals = {}
        for kind in ("public", "private"):
            journal = getattr(snapshot.journals, kind)
            item = {"availability": journal.availability}
            if journal.availability in (Availability.AVAILABLE, Availability.EMPTY):
                item["count"] = journal.count
                if journal.entries is None:
                    raise ValueError
                item["entries"] = [
                    {
                        k: entry[k]
                        for k in (
                            "message",
                            "message_html",
                            "date",
                            "user_id",
                            "user_login",
                            "attachment_id",
                            "has_attachment",
                            "attachments",
                        )
                        if k in entry
                    }
                    for entry in journal.entries
                ]
            journals[kind] = item
        data = {
            "ticket": ticket,
            "details": details,
            "journals": journals,
            "history": [event.model_dump() for event in snapshot.status_history],
            "quality": snapshot.data_quality.model_dump(),
        }
        return hashlib.sha256(_canonical(data).encode("utf-8")).hexdigest()
    except (ValueError, TypeError, AttributeError, RecursionError, OverflowError):
        raise ValueError("Input fingerprint tidak valid") from None
