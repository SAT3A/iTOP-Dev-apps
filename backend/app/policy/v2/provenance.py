"""Inherited-obligation provenance for the review package, read from what a V2 compile already stored. No new table or column.

A V2 run keeps, in compile_runs.validation_report -> v2, the manifest of its unit inventory and, per rule candidate key
(= policy_rules.local_key), the PRIMARY units (with the matched anchor and its offsets in the canonical source) and the SUPPORT /
INHERITED units (relation, distance, whether the model cited it). Unit TEXT is not stored there, and it is never taken from
model output: it is cut here, by Python, from the version's own source_markdown after the inventory is rebuilt and checked against
the stored manifest hash. If the source or the parser changed, the units are listed without text (status "source_changed").

All text is data from the policy source and must be shown as plain text.
"""
from app.policy.shared.units import build_inventory

TEXT_LIMIT = 300

STATUS_OK = "ok"
STATUS_NONE = "none"                       # no V2 provenance for this rule (v1 run, manual rule, no links, key not found)
STATUS_SOURCE_CHANGED = "source_changed"   # the stored manifest does not match the source any more: no text is shown


def _cut(text):
    if len(text) <= TEXT_LIMIT:
        return text, False
    return text[:TEXT_LIMIT].rstrip(), True


def _entry(inventory, key, role, relation=None, distance=None, cited=None, verified=False, anchor=None):
    unit = inventory.by_key.get(key) if inventory is not None else None
    entry = {"role": role, "unit": key, "relation": relation, "distance": distance, "cited": cited,
             "section_id": None, "line_start": None, "line_end": None, "text": None, "text_truncated": False, "anchor": None}
    if unit is not None and verified:
        entry["section_id"], entry["line_start"], entry["line_end"] = unit.section_id, unit.start_line, unit.end_line
        entry["text"], entry["text_truncated"] = _cut(unit.text)
        entry["anchor"] = anchor
    return entry


def _anchor_text(inventory, unit_key, primary):
    """The matched anchor, re-cut from the canonical source and checked: inside the unit and equal to what was stored."""
    unit = inventory.by_key.get(unit_key)
    try:
        start, end = primary["abs"]
    except (KeyError, TypeError, ValueError):
        return None
    if unit is None or not (unit.start_offset <= start < end <= unit.end_offset):
        return None
    text = inventory.src.text[start:end]
    if primary.get("matched") is not None and primary["matched"] != text:
        return None
    return _cut(text)[0]


def build_basis(markdown, v2_report):
    """({rule key: [entries]}, status). status is ok / none / source_changed for the report as a whole.

    Entries come PRIMARY first, then INHERITED nearest first, then SUPPORT. Never raises on a malformed report: it returns
    what can be trusted (possibly nothing).
    """
    links = (v2_report or {}).get("links") if isinstance(v2_report, dict) else None
    if not isinstance(links, list) or not links or not markdown:
        return {}, STATUS_NONE
    inventory = build_inventory(markdown)
    stored = ((v2_report.get("manifest") or {}).get("manifest_hash") if isinstance(v2_report.get("manifest"), dict) else None)
    verified = bool(stored) and stored == inventory.manifest_hash
    result = {}
    for link in links:
        if not isinstance(link, dict) or not isinstance(link.get("rule"), str):
            continue
        entries = []
        for primary in link.get("primary") or []:
            key = primary.get("unit") if isinstance(primary, dict) else None
            if isinstance(key, str):
                anchor = _anchor_text(inventory, key, primary) if verified else None
                entries.append(_entry(inventory, key, "PRIMARY", verified=verified, anchor=anchor))
        support = [s for s in (link.get("support") or []) if isinstance(s, dict) and isinstance(s.get("unit"), str)]
        inherited = sorted((s for s in support if s.get("role") == "INHERITED"), key=lambda s: (s.get("distance") or 0, s["unit"]))
        for item in inherited:
            entries.append(_entry(inventory, item["unit"], "INHERITED", item.get("relation"), item.get("distance"), item.get("cited"), verified))
        for item in support:
            if item.get("role") != "INHERITED":
                entries.append(_entry(inventory, item["unit"], "SUPPORT", None, None, True, verified))
        result[link["rule"]] = entries
    if not result:
        return {}, STATUS_NONE
    return result, STATUS_OK if verified else STATUS_SOURCE_CHANGED
