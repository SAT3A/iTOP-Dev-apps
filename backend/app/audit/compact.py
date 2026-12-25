"""Pure projection of a freshly authorized Task 05 result. No storage or provider calls."""

from collections import Counter, defaultdict

from .compact_cleanup import cleanup_text, quote_candidate
from .compact_schemas import (
    CandidatePayload,
    CompactStats,
    CompactTicketInput,
    Definition,
    EvidenceGroup,
    EvidenceMap,
    Journals,
    JournalStats,
    JournalText,
    Occurrence,
    Projection,
    SequenceItem,
    Size,
    TicketText,
    Unavailable,
)
from .facts import SOURCE_ZONE
from .reuse import TicketFactResult
from .storage import StoragePayload


def _checked(result):
    if (
        type(result) is not TicketFactResult
        or type(result.payload) is not StoragePayload
    ):
        raise TypeError("Diperlukan TicketFactResult dari layanan Task 05")
    v = result.compatibility
    if (
        v.snapshot_version,
        v.processed_version,
        v.normalizer_version,
        v.extractor_version,
        v.source_timezone,
    ) != ("1.0", "1.2", "1.1", "1.0", SOURCE_ZONE.key):
        raise ValueError("Versi artefak tidak kompatibel")
    # Revalidate the complete restricted contract, including mutable nested mappings.
    try:
        return StoragePayload.model_validate_json(
            result.payload.model_dump_json(warnings="error"), strict=True
        )
    except (ValueError, TypeError, OverflowError):
        raise ValueError("Payload penyimpanan tidak valid") from None


def _size(model):
    text = model.model_dump_json()
    return Size(characters=len(text), utf8_bytes=len(text.encode("utf-8")))


def _pct(before, after):
    return round(100 * (before - after) / before, 2) if before else 0.0


def _ticket(data):
    t = data.static_facts.ticket
    m = data.masked_text
    return TicketText(
        ticket_class=t.ticket_class,
        status=t.status,
        title=m.title,
        description=m.description,
        pending_reason=m.pending_reason,
        solution=m.solution,
    )


def _ticket_chars(ticket):
    return sum(
        len(value or "")
        for value in (
            ticket.title,
            ticket.description,
            ticket.pending_reason,
            ticket.solution,
        )
    )


def _definitions(kind, texts, times, state, chronology, grouped):
    prefix = "PUB" if kind == "public" else "PRV"
    counts = Counter(t for t in texts if t)
    ids = {t: f"{prefix}-{i:03d}" for i, t in enumerate(counts, 1)}
    messages = tuple(
        Definition(id=ids[t], text=t, occurrences=counts[t] if grouped else None)
        for t in (counts if grouped else texts)
        if t
    )
    sequence = None
    if chronology:
        sequence = tuple(
            SequenceItem(id=ids.get(t), timestamp=times.get(i))
            for i, t in enumerate(texts)
        )
    return JournalText(
        availability=state,
        mode="grouped" if grouped else "inline",
        total_entries=len(texts),
        text_entries=counts.total(),
        unique_text_count=len(ids),
        messages=messages,
        source_order=sequence,
    ), ids


def _quotes(cleaned, ticket):
    candidates = [quote_candidate(t) for t in cleaned]
    # Only permanent anchors may be referenced. Never use another candidate.
    anchors = {}
    for field in ("description", "pending_reason", "solution", "title"):
        value = getattr(ticket, field)
        if value:
            anchors.setdefault(value, "ticket." + field)
    for i, (text, candidate) in enumerate(zip(cleaned, candidates, strict=True)):
        if text and candidate is None:
            anchors.setdefault(text, i)
    projected = list(cleaned)
    links = {}
    for i, candidate in enumerate(candidates):
        if not candidate:
            continue
        prefix, body = candidate
        if body in anchors:
            projected[i] = prefix
            links[i] = anchors[body]
    return projected, links


def _timing(facts, kind, refs):
    times = {}
    for edge in ("first", "last"):
        key = f"{edge}_{kind}_message_at"
        value = getattr(facts.timestamps, key)
        paths = facts.evidence.get(key, ())
        if value is None or len(paths) != 1:
            continue
        path = paths[0]
        if path.startswith(f"journals.{kind}.entries[") and path.endswith("].date"):
            position = int(path.split("[")[1].split("]")[0])
            times[position] = value
            refs[key] = path
    return times


def _journal(kind, data, ticket, scope, mapping, without, refs):
    state = getattr(data.static_facts.data_quality, kind)
    entries = getattr(data.masked_text, kind + "_journals")
    if entries is None:
        unavailable = Unavailable(availability=state)
        return unavailable, unavailable, unavailable, unavailable
    original = [e.text for e in entries]
    parts = [cleanup_text(t) if scope.cleanup else (t, 0, 0) for t in original]
    cleaned = [p[0] for p in parts]
    texts, links = _quotes(cleaned, ticket) if scope.omit_quotes else (cleaned, {})
    times = _timing(data.static_facts, kind, refs)
    args = (times, state, scope.include_chronology)
    baseline, _ = _definitions(kind, original, *args, False)
    grouped, ids = _definitions(kind, texts, *args, True)
    selected = grouped
    if not scope.force_grouped:
        inline = (
            baseline
            if texts == original
            else _definitions(kind, texts, *args, False)[0]
        )
        if _size(grouped).utf8_bytes > _size(inline).utf8_bytes:
            selected = inline

    detections = defaultdict(list)
    for index, d in enumerate(data.sensitive_data.detections):
        if d.journal_kind == kind:
            detections[d.source_position].append(index)
    groups = defaultdict(list)
    for i, entry in enumerate(entries):
        link = links.get(i)
        if isinstance(link, int):
            link = ids[texts[link]]
        reason = None
        if not original[i]:
            reason = "NO_STORED_TEXT"
        elif not cleaned[i]:
            reason = "FOOTER_ONLY"
        elif not texts[i]:
            reason = "VERIFIED_QUOTE"
        groups[ids.get(texts[i])].append(
            Occurrence(
                source_position=entry.source_position,
                text_source=entry.text_source,
                timestamp=times.get(i),
                detection_indices=detections[i],
                omitted=reason,
                quoted_from=link,
                signature_blocks=parts[i][1],
                disclaimer_blocks=parts[i][2],
            )
        )
    without[kind] = tuple(groups.pop(None, ()))
    for mid, items in groups.items():
        mapping[mid] = EvidenceGroup(journal_kind=kind, occurrences=items)
    stats = JournalStats(
        mode=selected.mode,
        total_entries=len(original),
        original_text_entries=sum(map(bool, original)),
        empty_entries=original.count(""),
        projected_text_entries=grouped.text_entries,
        unique_text_count=len(ids),
        repeats_beyond_first=grouped.text_entries - len(ids),
        largest_repeated_group=max(
            (len(g) for g in groups.values() if len(g) > 1), default=0
        ),
        original_chars=sum(map(len, original)),
        after_cleanup_chars=sum(map(len, cleaned)),
        after_quotes_chars=sum(map(len, texts)),
        after_grouping_chars=sum(map(len, ids)),
        signature_blocks_removed=sum(p[1] for p in parts),
        disclaimer_blocks_removed=sum(p[2] for p in parts),
        verified_quotes_omitted=len(links),
    )
    return baseline, grouped, selected, stats


def build_compact_input(
    ticket_facts: TicketFactResult,
    *,
    include_chronology: bool = False,
    cleanup: bool = False,
    omit_quotes: bool = False,
    force_grouped: bool = False,
) -> CompactTicketInput:
    """Caller must obtain a fresh authorized result. No implicit reauthorization or I/O."""
    data = _checked(ticket_facts)
    scope = Projection(
        artifact_id=ticket_facts.artifact_id,
        include_chronology=include_chronology,
        cleanup=cleanup,
        omit_quotes=omit_quotes,
        force_grouped=force_grouped,
    )
    original = _ticket(data)
    ticket = original
    changes = {}
    if cleanup:
        updates = {}
        for field in ("description", "solution"):
            updates[field], sig, legal = cleanup_text(getattr(original, field))
            if sig or legal:
                changes[field] = (sig, legal)
        ticket = original.model_copy(update=updates)

    mapping, without, refs = {}, {}, {}
    base, grouped, selected, per_kind = {}, {}, {}, {}
    for kind in ("public", "private"):
        base[kind], grouped[kind], selected[kind], per_kind[kind] = _journal(
            kind, data, ticket, scope, mapping, without, refs
        )
    baseline = CandidatePayload(ticket=original, journals=Journals(**base))
    grouped_payload = CandidatePayload(ticket=ticket, journals=Journals(**grouped))
    payload = CandidatePayload(ticket=ticket, journals=Journals(**selected))
    reasons = {
        name: getattr(data.stats, name)
        for name in (
            "empty_source_messages",
            "image_only_messages",
            "markup_only_messages",
            "attachment_only_messages",
            "empty_after_normalization_messages",
            "unknown_empty_messages",
        )
    }
    available = [s for s in per_kind.values() if isinstance(s, JournalStats)]

    def total(field):
        return sum(getattr(s, field) for s in available)

    if any(n < 0 for n in reasons.values()) or sum(reasons.values()) != total(
        "empty_entries"
    ):
        raise ValueError("Jumlah pesan kosong tidak konsisten")
    evidence = EvidenceMap(
        scope=scope,
        messages=mapping,
        without_text=without,
        ticket_cleanup=changes,
        empty_reasons=reasons,
        timestamp_references=refs,
    )
    before, after = _size(baseline), _size(payload)
    kept = sum(len(group.occurrences) for group in mapping.values()) + sum(
        map(len, without.values())
    )
    if kept != total("total_entries"):
        raise ValueError("Jumlah bukti tidak konsisten")
    fields = _ticket_chars(ticket)
    stats = CompactStats(
        journals=per_kind,
        authorized_entries=kept,
        empty_reasons=reasons,
        original_text_entries=total("original_text_entries"),
        empty_entries=total("empty_entries"),
        unique_text_count=total("unique_text_count"),
        repeats_beyond_first=total("repeats_beyond_first"),
        largest_repeated_group=max(
            (s.largest_repeated_group for s in available), default=0
        ),
        original_chars=_ticket_chars(original) + total("original_chars"),
        after_cleanup_chars=fields + total("after_cleanup_chars"),
        after_quotes_chars=fields + total("after_quotes_chars"),
        after_grouping_chars=fields + total("after_grouping_chars"),
        projected_chars=fields
        + sum(
            s.after_grouping_chars if s.mode == "grouped" else s.after_quotes_chars
            for s in available
        ),
        grouping_reduction_percent=_pct(
            total("after_quotes_chars"), total("after_grouping_chars")
        ),
        signature_blocks_removed=total("signature_blocks_removed")
        + sum(c[0] for c in changes.values()),
        disclaimer_blocks_removed=total("disclaimer_blocks_removed")
        + sum(c[1] for c in changes.values()),
        verified_quotes_omitted=total("verified_quotes_omitted"),
        baseline=before,
        grouped=_size(grouped_payload),
        compact=after,
        mapping=_size(evidence),
        serialized_character_reduction_percent=_pct(
            before.characters, after.characters
        ),
        serialized_byte_reduction_percent=_pct(before.utf8_bytes, after.utf8_bytes),
        evidence_occurrences=kept,
    )
    return CompactTicketInput(payload=payload, evidence=evidence, stats=stats)


def resolve_message(
    compact: CompactTicketInput, message_id: str, *, scope: Projection
) -> EvidenceGroup:
    """Use the request's server-side scope and matching original compact result."""
    if compact.evidence.scope != scope or type(message_id) is not str:
        raise ValueError("Lingkup bukti tidak sesuai")
    group = compact.evidence.messages.get(message_id)
    if not group:
        raise ValueError("ID bukti tidak dikenal")
    return group
