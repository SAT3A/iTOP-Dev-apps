"""Source verification for FULL_DOCUMENT_V3 candidates; offsets and quotes come only from Markdown."""
import hashlib
import re
from dataclasses import dataclass, field, replace

from app.policy.shared.anchors import resolve_anchor
from app.policy.shared.assemble import quote_hash as assemble_quote_hash
from app.policy.shared.splitter import split_markdown
from app.policy.shared.units import build_inventory

_ELLIPSIS = re.compile(r"(?:\.\.\.|…)")
_ALNUM = re.compile(r"[\w\d]", re.UNICODE)
MAX_QUOTE_CHARS = 2000


@dataclass(frozen=True)
class GroundingIssue:
    candidate_key: str
    kind: str
    issue_code: str
    section_id: str
    description: str


@dataclass(frozen=True)
class GroundedRule:
    candidate_key: str
    source_refs: list[dict]
    primary: dict
    warnings: list[str] = field(default_factory=list)
    section_headings: dict = field(default_factory=dict, repr=False, compare=False)


@dataclass(frozen=True)
class GroundingResult:
    grounded: list[GroundedRule]
    issues: list[GroundingIssue]
    stats: dict


def _get(item, key, default=None):
    return item.get(key, default) if isinstance(item, dict) else getattr(item, key, default)


def _fragments(anchor_hint):
    return [fragment.strip() for fragment in _ELLIPSIS.split(anchor_hint or "") if fragment.strip()]


def _valid_fragments(parts):
    return bool(parts) and all(len(_ALNUM.findall(part)) >= 8 for part in parts)


def _section_units(inventory, section_id):
    return [unit for unit in inventory.units if unit.section_id == section_id and not unit.structural]


def _matches(parts, section_id, inventory):
    """Return unique anchor positions; refuse local ambiguity rather than choosing first occurrence."""
    units = _section_units(inventory, section_id)
    fragment_matches = []
    for fragment in parts:
        found = []
        local_ambiguous = False
        for unit in units:
            result = resolve_anchor(fragment, unit, inventory)
            if result.ok:
                found.append((unit, result.abs_start, result.abs_end, result.mode))
            elif result.code == "ANCHOR_AMBIGUOUS":
                # Let other ellipsis fragments narrow repeated literal occurrences in this unit.
                # Each candidate slice is still verified by the Markdown-aware resolver.
                offset = unit.text.find(fragment)
                expanded = False
                while offset >= 0:
                    window = replace(unit, text=fragment, start_offset=unit.start_offset + offset,
                                     end_offset=unit.start_offset + offset + len(fragment))
                    narrowed = resolve_anchor(fragment, window, inventory)
                    if narrowed.ok:
                        found.append((unit, narrowed.abs_start, narrowed.abs_end, narrowed.mode))
                        expanded = True
                    offset = unit.text.find(fragment, offset + 1)
                if not expanded:
                    local_ambiguous = True
        # An ambiguous fragment might still be narrowed by a different fragment, so it is retained as a
        # non-positioned ambiguity only when no other fragment can resolve the sequence.
        fragment_matches.append((found, local_ambiguous))
    if any(not found and not ambiguous for found, ambiguous in fragment_matches):
        return [], False
    if len(parts) == 1:
        return fragment_matches[0][0], fragment_matches[0][1]
    combinations = [([], -1)]
    for found, ambiguous in fragment_matches:
        if not found:
            return [], True
        next_combinations = []
        for chain, _ in combinations:
            for match in found:
                if not chain:
                    next_combinations.append((chain + [match], match[2]))
                    continue
                previous = chain[-1]
                if match[1] >= previous[2] and abs(match[0].ordinal - previous[0].ordinal) <= 1:
                    next_combinations.append((chain + [match], match[2]))
        combinations = next_combinations
        if not combinations:
            return [], False
    unique = {}
    for chain, _ in combinations:
        key = tuple((match[0].unit_key, match[1], match[2]) for match in chain)
        unique[key] = chain
    found_chains = list(unique.values())
    if any(ambiguous for _, ambiguous in fragment_matches) and len(found_chains) != 1:
        return [], True
    if len(found_chains) != 1:
        return [], len(found_chains) > 1
    return [found_chains[0][0]], False


def _find(parts, section_id, inventory):
    matches, ambiguous = _matches(parts, section_id, inventory)
    if ambiguous:
        return None, "SOURCE_AMBIGUOUS"
    if len(matches) == 1:
        return matches[0], None
    if len(matches) > 1:
        return None, "SOURCE_AMBIGUOUS"
    return None, "SOURCE_UNVERIFIED"


def _quote_for(unit, anchor_start, markdown):
    """Extract an exact source slice (Python code-point offsets), max 2000 chars, on source line boundaries.

    The quote hash intentionally uses app.policy.shared.assemble.quote_hash: SHA-256 of lower-cased, whitespace-collapsed
    quote text, matching the existing database-ready quote convention (not a hash of model-provided text).
    """
    text = markdown[unit.start_offset:unit.end_offset]
    if markdown[unit.start_offset:unit.end_offset] != unit.text:
        raise ValueError("offset unit tidak sama dengan sumber kanonik")
    starts = [0]
    for match in re.finditer("\n", text):
        starts.append(match.end())
    line_index = max(index for index, start in enumerate(starts) if start <= anchor_start - unit.start_offset)
    first = last = line_index

    def bounds(left, right):
        start = starts[left]
        end = starts[right + 1] - 1 if right + 1 < len(starts) else len(text)
        return start, end

    start, end = bounds(first, last)
    if end - start > MAX_QUOTE_CHARS:
        return None
    while True:
        choices = []
        if first > 0:
            left_start, left_end = bounds(first - 1, last)
            if left_end - left_start <= MAX_QUOTE_CHARS:
                choices.append((left_end - left_start, first - 1, last))
        if last + 1 < len(starts):
            right_start, right_end = bounds(first, last + 1)
            if right_end - right_start <= MAX_QUOTE_CHARS:
                choices.append((right_end - right_start, first, last + 1))
        if not choices:
            break
        _, first, last = max(choices)
        start, end = bounds(first, last)
    absolute_start, absolute_end = unit.start_offset + start, unit.start_offset + end
    quote = markdown[absolute_start:absolute_end]
    if markdown[absolute_start:absolute_end] != quote or not quote or len(quote) > MAX_QUOTE_CHARS:
        return None
    return {"line_start": markdown.count("\n", 0, absolute_start) + 1,
            "line_end": markdown.count("\n", 0, absolute_end) + 1,
            "exact_quote": quote, "quote_hash": assemble_quote_hash(quote),
            "start_offset": absolute_start, "end_offset": absolute_end}


def _issue(candidate_key, code, section_id, description):
    return GroundingIssue(candidate_key, "AMBIGUITY" if code == "SOURCE_AMBIGUOUS" else "UNRESOLVED_REFERENCE",
                          code, section_id or "", description)


def _reference_row(role, unit, quote, source_hash, anchor, grounding=""):
    row = {"role": role, "section_id": unit.section_id, "line_start": quote["line_start"],
           "line_end": quote["line_end"], "exact_quote": quote["exact_quote"],
           "quote_hash": quote["quote_hash"], "source_hash": source_hash}
    if anchor:
        row["anchor"] = anchor
    if grounding:
        row["grounding"] = grounding
    return row


def _inheritance_refs(inventory, unit, markdown, source_hash, already):
    refs, headings = [], {}
    for inherited in inventory.inheritance(unit):
        parent = inventory.get(inherited["unit"])
        if parent.unit_key in already or parent.structural or not parent.text.strip():
            continue
        quoted = _quote_for(parent, parent.start_offset, markdown)
        if not quoted:
            continue
        refs.append(_reference_row("CONTEXT", parent, quoted, source_hash, parent.text[:200]))
        already.add(parent.unit_key)
    return refs


def ground_candidates(candidates, markdown, source_hash):
    """Ground each candidate independently, using complete section indexes and verified source offsets."""
    inventory = build_inventory(markdown)
    split = inventory.src
    canonical = split.text
    sections = {section.section_id: section for section in split.sections}
    headings = {section.section_id: section.heading or "" for section in split.sections}
    grounded, issues = [], []

    for candidate in candidates:
        candidate_key = str(_get(candidate, "candidate_key", "") or "")
        references = _get(candidate, "source_refs", [])
        if not isinstance(references, (list, tuple)):
            references = []
        resolved, warnings = [], []
        for index, reference in enumerate(references):
            section_id = str(_get(reference, "section_id", "") or "")
            hint = str(_get(reference, "anchor_hint", "") or "")
            parts = _fragments(hint)
            if not _valid_fragments(parts):
                issues.append(_issue(candidate_key, "SOURCE_UNVERIFIED", section_id,
                                      "Petunjuk sumber terlalu pendek atau kosong."))
                warnings.append("SOURCE_UNVERIFIED")
                resolved.append(None)
                continue
            if section_id not in sections:
                issues.append(_issue(candidate_key, "SOURCE_UNVERIFIED", section_id,
                                      "Section sumber tidak ditemukan di dokumen."))
                warnings.append("SOURCE_UNVERIFIED")
                resolved.append(None)
                continue
            match, failure = _find(parts, section_id, inventory)
            corrected = False
            if failure == "SOURCE_UNVERIFIED":
                all_matches = []
                ambiguous_any = False
                for other_section in sections:
                    found, other_failure = _find(parts, other_section, inventory)
                    if found:
                        all_matches.append(found)
                    elif other_failure == "SOURCE_AMBIGUOUS":
                        ambiguous_any = True
                if len(all_matches) == 1 and not ambiguous_any:
                    match, failure, corrected = all_matches[0], None, True
                elif len(all_matches) > 1 or ambiguous_any:
                    failure = "SOURCE_AMBIGUOUS"
            if failure:
                description = "Petunjuk sumber cocok di lebih dari satu posisi." if failure == "SOURCE_AMBIGUOUS" \
                    else "Petunjuk sumber tidak ditemukan secara unik."
                issues.append(_issue(candidate_key, failure, section_id, description))
                warnings.append(failure)
                resolved.append(None)
                continue
            unit, start, end, mode = match
            quote = _quote_for(unit, start, canonical)
            if not quote:
                issues.append(_issue(candidate_key, "SOURCE_UNVERIFIED", unit.section_id,
                                      "Kutipan sumber tidak dapat dibatasi hingga 2000 karakter."))
                warnings.append("SOURCE_UNVERIFIED")
                resolved.append(None)
                continue
            mode = "SECTION_CORRECTED" if corrected else mode
            if corrected:
                warnings.append("SECTION_CORRECTED")
            resolved.append({"unit": unit, "quote": quote, "anchor": " ... ".join(parts), "mode": mode,
                             "role": "PRIMARY" if index == 0 else "SUPPORT"})

        chosen_primary = next((item for item in resolved if item is not None), None)
        if chosen_primary is None:
            if not references:
                issues.append(_issue(candidate_key, "SOURCE_UNVERIFIED", "", "Kandidat tidak memiliki petunjuk sumber."))
            continue

        # The earliest successful reference is PRIMARY; all other successful references are SUPPORT.
        rows, used_units, section_heading_map = [], set(), {}
        for item in resolved:
            if item is None:
                continue
            role = "PRIMARY" if item is chosen_primary else "SUPPORT"
            unit = item["unit"]
            rows.append(_reference_row(role, unit, item["quote"], source_hash, item["anchor"], item["mode"]))
            used_units.add(unit.unit_key)
            section_heading_map[unit.section_id] = headings.get(unit.section_id, "")
        primary_unit = chosen_primary["unit"]
        rows.extend(_inheritance_refs(inventory, primary_unit, canonical, source_hash, used_units))
        primary_ref = next(row for row in rows if row["role"] == "PRIMARY")
        primary = {"section_id": primary_ref["section_id"], "line_start": primary_ref["line_start"],
                   "line_end": primary_ref["line_end"], "source_quote": primary_ref["exact_quote"],
                   "quote_hash": primary_ref["quote_hash"]}
        grounded.append(GroundedRule(candidate_key, rows, primary, list(dict.fromkeys(warnings)), section_heading_map))

    return GroundingResult(grounded, issues, {
        "candidates": len(candidates), "grounded": len(grounded),
        "source_unverified": sum(issue.issue_code == "SOURCE_UNVERIFIED" for issue in issues),
        "ambiguous": sum(issue.issue_code == "SOURCE_AMBIGUOUS" for issue in issues),
    })
