"""Pure assembly: turn a validated CompileOutput into database-ready rows. No database, no LLM.

normalize_output   enforce the catalogs (unknown validator -> needs_validator, unknown field -> unmapped_scope)
assign_rule_ids    stable rule ids across recompiles and new versions of one policy
rule_only_ranges   source ranges covered by RULES only (used to judge omission findings)
build_plan         sections, rules, not-requirements and unresolved items with line numbers taken from the source
"""
import hashlib
import re
from dataclasses import dataclass, field

from app.policy.shared.contract import CompileOutput, collect_labeled_quotes
from app.policy.shared.registry import CONDITION_FIELDS, EVIDENCE_SOURCES, validate_validator
from app.policy.shared.splitter import locate, split_markdown


OBLIGATION_WORDS = re.compile(
    r"\b(wajib|harus|diwajibkan|hanya boleh|tidak boleh|tidak diperbolehkan|dilarang|jangan|sebaiknya|disarankan|"
    r"must|shall|required|should)\b", re.IGNORECASE)
GUARDED_REASONS = {"INTRODUCTION", "DEFINITION", "OTHER"}
GUARD_LIMIT = 40


def norm_text(text):
    return " ".join(text.split()).lower()


def sha(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def quote_hash(quote):
    return sha(norm_text(quote))


# ------------------------------------------------------------- normalization

def squash(text):
    return re.sub(r"[^a-z0-9]", "", (text or "").lower())


def normalize_output(output, source_text=None):
    """Apply the catalogs. Returns (new CompileOutput, notes). The LLM never gets to invent a validator or a field.

    With source_text, a FIELD condition is kept only if EVERY value it names appears in the document (ignoring case, spaces and
    punctuation). Values from general knowledge are not policy: such a condition moves to unmapped_scope, so the rule stays
    applicable until a human decides, instead of being silently narrowed to classes the policy never mentioned.
    """
    haystack = squash(source_text) if source_text else None
    data = output.model_dump(mode="json")
    notes = []
    for section in data["sections"]:
        for rule in section["rules"]:
            key, evaluation = rule["local_key"], rule["evaluation"]
            validator = evaluation.get("validator")
            if validator:
                errors = validate_validator(validator["name"], validator.get("params"))
                if errors:
                    notes.append({"code": "VALIDATOR_REJECTED", "rule": key, "message": "; ".join(errors)})
                    evaluation["validator"], evaluation["needs_validator"] = None, True
            applicability, kept = rule["applicability"], []
            for condition in applicability["conditions"]:
                if condition["kind"] == "FIELD" and condition["field"] not in CONDITION_FIELDS:
                    applicability["unmapped_scope"].append(
                        f'{condition["field"]} {condition["op"]} {", ".join(condition["values"])}')
                    notes.append({"code": "UNKNOWN_CONDITION_FIELD", "rule": key, "message": condition["field"]})
                elif condition["kind"] == "FIELD" and haystack is not None and any(
                        not squash(value) or squash(value) not in haystack for value in condition["values"]):
                    missing = [value for value in condition["values"] if not squash(value) or squash(value) not in haystack]
                    applicability["unmapped_scope"].append(
                        f'{condition["field"]} {condition["op"]} {", ".join(condition["values"])} '
                        f'(nilai tidak disebut di dokumen: {", ".join(missing)})')
                    notes.append({"code": "UNGROUNDED_CONDITION_VALUE", "rule": key, "message": ", ".join(missing)})
                else:
                    kept.append(condition)
            applicability["conditions"] = kept
            for source in rule["evidence_sources"]:
                if source not in EVIDENCE_SOURCES:
                    notes.append({"code": "UNKNOWN_EVIDENCE_SOURCE", "rule": key, "message": source})
    return CompileOutput.model_validate(data), notes


# ------------------------------------------------------------------ rule ids

def rule_prefix(slug):
    words = [word for word in re.split(r"[^a-z0-9]+", (slug or "").lower()) if word and word[0].isalpha()]
    letters = "".join(word[0] for word in words[:4]).upper()
    if len(letters) < 2:
        letters = (words[0][:3].upper() if words and len(words[0]) >= 2 else "POL")
    return letters


def _number(rule_id):
    try:
        return int(rule_id.rsplit("-", 1)[1])
    except (IndexError, ValueError):
        return 0


def next_rule_number(existing_ids):
    return max((_number(rule_id) for rule_id in existing_ids), default=0) + 1


def assign_rule_ids(prefix, new_rules, existing):
    """new_rules: [(local_key, quote, requirement)]; existing: [(rule_id, quote_hash, requirement_norm)].

    A rule that was seen before (same quote and requirement) keeps its id. If only the wording of the requirement
    changed, the id is kept when the quote identifies exactly one old and one new rule. Anything else gets the next
    free number for the policy.
    """
    old = sorted({(rule_id, qhash, req) for rule_id, qhash, req in existing})
    used, result = set(), {}
    new = [(key, quote_hash(quote), norm_text(req)) for key, quote, req in new_rules]
    for key, qhash, req in new:
        for rule_id, old_qhash, old_req in old:
            if rule_id not in used and old_qhash == qhash and old_req == req:
                result[key] = rule_id
                used.add(rule_id)
                break
    pending = [item for item in new if item[0] not in result]
    for key, qhash, _ in pending:
        same_new = [item for item in pending if item[1] == qhash]
        same_old = [item for item in old if item[1] == qhash and item[0] not in used]
        if len(same_new) == 1 and len({item[0] for item in same_old}) == 1:
            result[key] = same_old[0][0]
            used.add(same_old[0][0])
    number = next_rule_number([item[0] for item in old])
    for key, _, _ in new:
        if key not in result:
            result[key] = f"{prefix}-{number:03d}"
            number += 1
    return result


# ------------------------------------------------------------ source ranges

def rule_only_ranges(src, output, invalid_keys):
    """Ranges covered by the primary and additional sources of valid rules."""
    by_id = {section.section_id: section for section in src.sections}
    ranges = []
    for item in collect_labeled_quotes(output):
        if item.role not in ("rule_source", "additional_source") or item.owner in invalid_keys:
            continue
        section = by_id.get(item.section_id)
        match = locate(src.text, item.quote, section.start_offset, section.end_offset) if section else None
        if match:
            ranges.append((match.start, match.end))
    return ranges


# ---------------------------------------------------------------------- plan

@dataclass
class Plan:
    sections: list = field(default_factory=list)
    rules: list = field(default_factory=list)
    not_requirements: list = field(default_factory=list)
    unresolved: list = field(default_factory=list)
    dropped: list = field(default_factory=list)


def _located(src, by_id, section_id, quote):
    section = by_id.get(section_id)
    if section is None:
        return None
    match = locate(src.text, quote, section.start_offset, section.end_offset)
    if match is None:
        return None
    return {"text": src.text[match.start:match.end], "line_start": src.line_of(match.start),
            "line_end": src.line_of(match.end - 1)}


def build_plan(markdown, output, check, prefix, existing, document_map=None, omission=None):
    """check: SourceCheck of the same output; omission: accepted findings that no rule covers yet."""
    src = split_markdown(markdown)
    by_id = {section.section_id: section for section in src.sections}
    plan = Plan(sections=[{
        "section_id": s.section_id, "position": s.position, "level": s.level, "heading": s.heading,
        "anchor": s.anchor, "start_line": s.start_line, "end_line": s.end_line,
        "content_hash": s.content_hash, "text": s.text} for s in src.sections])

    valid = []
    for result in output.sections:
        for rule in result.rules:
            if rule.local_key in check.invalid_rule_keys or rule.local_key not in check.rule_lines:
                plan.dropped.append({"kind": "rule", "key": rule.local_key, "reason": "kutipan tidak valid"})
            else:
                valid.append(rule)
    ids = assign_rule_ids(prefix, [(r.local_key, r.source.quote, r.requirement) for r in valid], existing)

    for rule in valid:
        primary = _located(src, by_id, rule.source.section_id, rule.source.quote)
        if primary is None:
            plan.dropped.append({"kind": "rule", "key": rule.local_key, "reason": "kutipan tidak ditemukan"})
            continue
        evaluation, proposal = rule.evaluation, rule.proposal
        additional = []
        for source in rule.additional_sources:
            found = _located(src, by_id, source.section_id, source.quote)
            if found:
                additional.append({"section_id": source.section_id, "quote": found["text"],
                                   "line_start": found["line_start"], "line_end": found["line_end"]})
        plan.rules.append({
            "rule_id": ids[rule.local_key], "local_key": rule.local_key, "section_id": rule.source.section_id,
            "line_start": primary["line_start"], "line_end": primary["line_end"],
            "source_quote": primary["text"], "quote_hash": quote_hash(rule.source.quote),
            "requirement": rule.requirement, "obligation": rule.obligation.value, "subject": rule.subject.value,
            "evaluation_type": evaluation.type.value,
            "validator_name": evaluation.validator.name if evaluation.validator else None,
            "validator_params": evaluation.validator.params if evaluation.validator else {},
            "needs_validator": evaluation.needs_validator,
            "applicability": rule.applicability.model_dump(mode="json"),
            "evidence_sources": list(rule.evidence_sources),
            "criteria": rule.criteria.model_dump(mode="json"),
            "depends_on": [ids[key] for key in rule.depends_on if key in ids],
            "ambiguities": list(rule.ambiguities),
            "llm_proposal": rule.model_dump(mode="json"),
            "severity": proposal.severity.value if proposal.severity else None,
            "mandatory": proposal.mandatory, "weight": proposal.weight or 1,
            "additional_sources": additional,
            "examples": [{"label": e.label.value, "text": e.text, "quote": e.quote} for e in rule.examples],
        })

    kept = {rule["local_key"] for rule in plan.rules}
    for result in output.sections:
        for item in result.not_requirements:
            found = _located(src, by_id, result.section_id, item.quote)
            if found is None:
                plan.dropped.append({"kind": "not_requirement", "key": result.section_id, "reason": "kutipan tidak ditemukan"})
                continue
            reason, duplicate_of = item.reason.value, item.duplicate_of
            if reason == "DUPLICATE" and duplicate_of not in kept:
                reason, duplicate_of = "OTHER", None
            plan.not_requirements.append({
                "section_id": result.section_id, "reason": reason, "quote": found["text"],
                "line_start": found["line_start"], "line_end": found["line_end"], "duplicate_of_key": duplicate_of})

    def unresolved(origin, kind, description, section_id, quote):
        found = _located(src, by_id, section_id, quote) if section_id and quote else None
        plan.unresolved.append({"origin": origin, "kind": kind, "description": description[:1000],
                                "section_id": section_id if section_id in by_id else None,
                                "quote": found["text"] if found else None})

    for item in output.unresolved:
        unresolved("EXTRACT", item.kind.value, item.description, item.section_id, item.quote)
    # Obligation guard: a passage that uses an obligation word but was declared "not a requirement" is sent to a human.
    # Deterministic, independent of the model. Bad half of an example (EXAMPLE) and deliberate NOT_AUDITABLE are not flagged.
    flagged = 0
    for item in plan.not_requirements:
        if item["reason"] in GUARDED_REASONS and OBLIGATION_WORDS.search(item["quote"]):
            if flagged < GUARD_LIMIT:
                unresolved("VALIDATE", "AMBIGUITY",
                           f'Kalimat memuat kata kewajiban tetapi dinyatakan bukan requirement ({item["reason"]}). '
                           f"Periksa: jadikan rule, atau tandai bukan requirement.",
                           item["section_id"], item["quote"])
            flagged += 1
    if flagged > GUARD_LIMIT:
        unresolved("VALIDATE", "AMBIGUITY", f"{flagged - GUARD_LIMIT} kalimat berkata kewajiban lagi tidak ditampilkan di sini; "
                   "periksa tab Bukan requirement.", None, None)
    for conflict in (document_map.conflicts if document_map else []):
        first = conflict.sources[0]
        unresolved("MAP", "CONFLICT", conflict.description, first.section_id, first.quote)
    for finding in omission or []:
        unresolved("OMISSION_CHECK", "AMBIGUITY", "Kemungkinan requirement terlewat: " + finding["description"],
                   finding["section_id"], finding["quote"])
    return plan
