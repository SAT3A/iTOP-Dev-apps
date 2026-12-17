"""Compiler V2: unit ledger and the translation of accepted V2 items into the existing domain objects.

Ledger: one state per unit (UNCLASSIFIED, PENDING_REVIEW, RULE_LINKED, NON_REQUIREMENT_PROPOSED, CONTEXT_LINKED, STRUCTURAL,
UNRESOLVED). Rules for the states (the owner's decisions):
  - context-only links never close an obligation; a SUPPORT link does not change the state of a unit that carries one;
  - NON_REQUIREMENT_PROPOSED is a proposal, not a clearance; a unit with an obligation cue that was not classified as
    REQUIREMENT/MIXED is queued for the independent check, and if that check did not cover it, it becomes UNRESOLVED;
  - resolving an unresolved item with a note does not change any state here (that is a later stage; nothing is closed by a note);
  - a unit proposed as REQUIREMENT/MIXED/UNCERTAIN that ends without an accepted rule is UNRESOLVED, never silently dropped.

Materialization: the quote of every link is copied from the unit text by the backend and handed to the existing contract
(RuleSource, additional_sources, not_requirements, unresolved) so build_plan/insert_plan and the review UI keep working.
The compatibility quote of a rule is its FIRST primary unit, not a join of several.
"""
from dataclasses import dataclass, field

from app.policy.shared.assemble import squash
from app.policy.shared.contract import CompileOutput
from app.policy.shared.registry import CONDITION_FIELDS
from app.policy.shared.units import MAX_UNIT_CHARS

UNCLASSIFIED = "UNCLASSIFIED"
PENDING_REVIEW = "PENDING_REVIEW"
RULE_LINKED = "RULE_LINKED"
NON_REQUIREMENT_PROPOSED = "NON_REQUIREMENT_PROPOSED"
CONTEXT_LINKED = "CONTEXT_LINKED"
STRUCTURAL = "STRUCTURAL"
UNRESOLVED = "UNRESOLVED"
STATES = (UNCLASSIFIED, PENDING_REVIEW, RULE_LINKED, NON_REQUIREMENT_PROPOSED, CONTEXT_LINKED, STRUCTURAL, UNRESOLVED)

TO_EXTRACT = ("REQUIREMENT", "MIXED", "UNCERTAIN")
OBLIGATION_REASONS = ("OBLIGATION", "PROHIBITION", "CONDITIONAL")
# V2 reason -> the reason of contract v1 / ref_not_requirement_reason (no DB change). The original reason stays in the ledger and
# in validation_report.v2.units[].r. SCOPE/PURPOSE never exempt a unit; they only name what a NON_REQUIREMENT/CONTEXT unit is.
NOT_REQUIREMENT_REASON = {"INTRODUCTION": "INTRODUCTION", "DEFINITION": "DEFINITION", "EXAMPLE": "EXAMPLE",
                          "TEMPLATE": "EXAMPLE", "REFERENCE": "OTHER", "SCOPE": "OTHER", "PURPOSE": "INTRODUCTION", "OTHER": "OTHER"}
PLACEHOLDER_NOTE = ("ENRICH belum berhasil untuk rule ini: evaluasi SEMANTIC, evidence dan kriteria di bawah dibuat backend "
                    "dari teks rule dan wajib dilengkapi admin")


def quote_of(unit):
    """Compatibility quote: the unit text, at most MAX_UNIT_CHARS (a prefix, so it stays a substring). None if too short."""
    text = unit.text[:MAX_UNIT_CHARS]
    return text if len(text.strip()) >= 3 else None


@dataclass
class Entry:
    state: str
    label: str | None = None
    reason: str | None = None
    rules: list = field(default_factory=list)          # keys of rules that use the unit as PRIMARY
    support_of: list = field(default_factory=list)     # keys of rules that use the unit as SUPPORT/context
    why: str | None = None                             # why the unit is UNRESOLVED (a short code)
    note: str | None = None
    independent_check: bool = False                    # has an obligation cue but is not REQUIREMENT/MIXED
    checked: bool = False                              # the independent (OMISSION) pass answered for this unit
    findings: list = field(default_factory=list)


class Ledger:
    def __init__(self, inventory):
        self.inventory = inventory
        self.entries = {}
        for unit in inventory.units:
            if unit.structural:
                self.entries[unit.unit_key] = Entry(STRUCTURAL, why=unit.structural_reason)
            elif unit.context_default:
                self.entries[unit.unit_key] = Entry(CONTEXT_LINKED, reason="CONTEXT_DEFAULT")
            else:
                self.entries[unit.unit_key] = Entry(UNCLASSIFIED)

    # ------------------------------------------------------------- updates
    def classify(self, accepted, conflicts=()):
        for key, (label, reason) in accepted.items():
            entry, unit = self.entries[key], self.inventory.get(key)
            entry.label, entry.reason = label.value, reason.value
            if key in conflicts:
                entry.note = "CONFLICTING_DUPLICATE"
            if label.value in TO_EXTRACT:
                entry.state = PENDING_REVIEW
            elif reason.value in OBLIGATION_REASONS:
                entry.state, entry.why = UNRESOLVED, "label_reason_conflict"
            else:
                entry.state = CONTEXT_LINKED if label.value == "CONTEXT" else NON_REQUIREMENT_PROPOSED
            if unit.cue and label.value not in ("REQUIREMENT", "MIXED"):
                entry.independent_check = True

    def link_rules(self, rules, unresolved):
        for rule in rules:
            for key in rule.primary_keys:
                entry = self.entries[key]
                entry.rules.append(rule.key)
                entry.state, entry.why = RULE_LINKED, None
            for key in rule.support:
                self.entries[key].support_of.append(rule.key)
        for item in unresolved:
            for key in item.unit_keys:
                entry = self.entries[key]
                entry.note = item.description[:200]
                if not entry.rules:
                    entry.state, entry.why = UNRESOLVED, "model_unresolved"

    def mark_checked(self, keys):
        for key in keys:
            self.entries[key].checked = True

    def add_findings(self, findings):
        for finding in findings:
            entry = self.entries[finding.unit_key]
            entry.findings.append(finding.kind)
            if entry.state in (NON_REQUIREMENT_PROPOSED, CONTEXT_LINKED) and entry.reason != "CONTEXT_DEFAULT":
                entry.state, entry.why = UNRESOLVED, "omission_finding"

    def unresolve(self, key, why, force=False):
        entry = self.entries[key]
        if force or entry.state not in (STRUCTURAL, RULE_LINKED):
            entry.state, entry.why = UNRESOLVED, why

    def finalize(self, omission_complete):
        """Close the run: nothing stays PENDING_REVIEW; a cue unit the independent pass did not see becomes UNRESOLVED."""
        for key, entry in self.entries.items():
            if entry.state == PENDING_REVIEW and not entry.rules:
                entry.state, entry.why = UNRESOLVED, "requirement_without_rule"
            if (entry.independent_check and not entry.checked and entry.state in (NON_REQUIREMENT_PROPOSED, CONTEXT_LINKED)
                    and not omission_complete):
                entry.state, entry.why = UNRESOLVED, "independent_check_incomplete"

    # -------------------------------------------------------------- reports
    def open_units(self):
        """Units that still need a human: UNRESOLVED, and UNCLASSIFIED targets."""
        return [key for key, e in self.entries.items() if e.state in (UNRESOLVED, UNCLASSIFIED)]

    def counts(self):
        by_state = {state: 0 for state in STATES}
        for entry in self.entries.values():
            by_state[entry.state] += 1
        meaningful = len(self.entries) - by_state[STRUCTURAL]
        classified = sum(1 for e in self.entries.values() if e.label is not None)
        return {
            "inventory": len(self.entries), "meaningful": meaningful, "classified": classified,
            "linked": by_state[RULE_LINKED], "unresolved": by_state[UNRESOLVED] + by_state[UNCLASSIFIED],
            "by_state": by_state,
            "cue_units_not_requirement": sum(1 for e in self.entries.values() if e.independent_check),
            "omission_findings": sum(len(e.findings) for e in self.entries.values()),
        }

    def to_report(self):
        return [{"u": key, "s": self.inventory.get(key).section_id, "st": e.state, "l": e.label, "r": e.reason,
                 "rules": e.rules, "support_of": e.support_of, "why": e.why, "f": e.findings}
                for key, e in self.entries.items()]


# ------------------------------------------------------------- materialization

def _grounded(values, unit_text):
    haystack = squash(unit_text)
    return all(squash(value) and squash(value) in haystack for value in values)


def _applicability(rule, enriched, inventory, notes):
    conditions, unmapped = [], []
    for cond in (enriched.conditions if enriched else ()):
        basis = inventory.get(cond.basis_unit)
        if cond.kind == "FIELD":
            if cond.field not in CONDITION_FIELDS:
                unmapped.append(f"{cond.field} {cond.op} {', '.join(cond.values)}")
                notes.append({"code": "UNKNOWN_CONDITION_FIELD", "rule": rule.key, "message": cond.field})
            elif not _grounded(cond.values, basis.text):
                unmapped.append(f"{cond.field} {cond.op} {', '.join(cond.values)} (nilai tidak disebut di unit dasar {basis.unit_key})")
                notes.append({"code": "UNGROUNDED_CONDITION_VALUE", "rule": rule.key, "message": ", ".join(cond.values)})
            else:
                conditions.append({"kind": "FIELD", "field": cond.field, "op": cond.op, "values": list(cond.values)})
        else:
            quote = quote_of(basis)
            if quote is None:
                unmapped.append(cond.description)
            else:
                conditions.append({"kind": "SEMANTIC", "description": cond.description[:500], "quote": quote})
    if rule.scope_text.strip():
        unmapped.append("Cakupan: " + rule.scope_text.strip())
    if rule.exception_text.strip():
        unmapped.append("Pengecualian: " + rule.exception_text.strip())
    return {"conditions": conditions, "unmapped_scope": unmapped, "exceptions": []}


def proposed_rule(rule, enriched, inventory, notes):
    """Dict for contract.ProposedRule from an accepted rule and its (optional) accepted enrichment."""
    units = [inventory.get(key) for key in rule.primary_keys]
    first = units[0]
    additional, seen = [], {first.unit_key}
    for unit in units[1:]:
        quote = quote_of(unit)
        if unit.unit_key not in seen and quote and len(additional) < 20:
            additional.append({"section_id": unit.section_id, "quote": quote})
        seen.add(unit.unit_key)
    ambiguities = []
    if "REQUIREMENT_FRAGMENT" in rule.flags:
        ambiguities.append("requirement tampak potongan kalimat (berakhir ':' atau kurang dari 3 kata); periksa apakah mandiri")
    if enriched is None:
        evaluation = {"type": "SEMANTIC", "validator": None, "needs_validator": False}
        evidence = ["public_log", "private_log"]
        text = rule.requirement[:200]
        criteria = {"pass_when": [f"Ticket memenuhi ketentuan: {text}"], "fail_when": [f"Ticket tidak memenuhi ketentuan: {text}"],
                    "unknown_when": ["Isi ticket tidak dapat dibaca atau tidak lengkap"]}
        ambiguities.append(PLACEHOLDER_NOTE)
        proposal = {}
    else:
        validator = {"name": enriched.validator_name, "params": enriched.validator_params} if enriched.validator_name else None
        evaluation = {"type": enriched.evaluation_type, "validator": validator, "needs_validator": enriched.needs_validator}
        evidence = list(enriched.evidence_keys)
        criteria = {"pass_when": list(enriched.pass_when), "fail_when": list(enriched.fail_when),
                    "unknown_when": list(enriched.unknown_when)}
        proposal = {}
        if enriched.severity or enriched.mandatory is not None or enriched.weight:
            proposal = {"severity": enriched.severity, "mandatory": enriched.mandatory, "weight": enriched.weight,
                        "basis_quote": quote_of(inventory.get(enriched.basis_unit))}
        notes.extend(enriched.notes)
    return {
        "local_key": rule.key, "source": {"section_id": first.section_id, "quote": quote_of(first)},
        "additional_sources": additional, "requirement": rule.requirement, "obligation": rule.obligation,
        "subject": rule.subject, "applicability": _applicability(rule, enriched, inventory, notes),
        "evaluation": evaluation, "evidence_sources": evidence, "criteria": criteria, "examples": [],
        "depends_on": [], "ambiguities": ambiguities, "proposal": proposal,
    }


@dataclass
class Materialized:
    output: CompileOutput
    notes: list
    sections_without_output: list
    unresolved_units: list          # unit keys that became unresolved items here


def _unresolved_item(kind, description, unit):
    """The unit coordinates go into the description: the section/quote may have to be dropped when the section has no result."""
    if unit is not None and unit.unit_key not in description:
        description = f"{unit.unit_key} ({unit.section_id}, baris {unit.start_line}): {description}"
    return {"kind": kind, "description": description[:1000], "section_id": unit.section_id if unit else None,
            "quote": quote_of(unit) if unit else None}


def build_output(inventory, ledger, rules, enrichments, model_unresolved, enrich_failed, budget_note=None):
    """CompileOutput (contract v1.0) from the V2 results.

    rules: [AcceptedRule]; enrichments: {rule key: AcceptedEnrich}; model_unresolved: [AcceptedUnresolved];
    enrich_failed: [rule key]. A rule whose first primary unit cannot be quoted (shorter than 3 characters) is not
    materialized: its units become unresolved.
    """
    notes, sections, unresolved, unresolved_units = [], {}, [], []
    kept_rules = []
    for rule in rules:
        if quote_of(inventory.get(rule.primary_keys[0])) is None:
            for key in rule.primary_keys:
                ledger.unresolve(key, "quote_too_short", force=True)
            continue
        kept_rules.append(rule)

    for rule in kept_rules:
        first = inventory.get(rule.primary_keys[0])
        body = proposed_rule(rule, enrichments.get(rule.key), inventory, notes)
        sections.setdefault(first.section_id, {"rules": [], "not_requirements": []})["rules"].append(body)
        if rule.key in enrich_failed:
            unresolved.append(_unresolved_item("AMBIGUITY", f"Rule {rule.key} belum diperkaya (ENRICH gagal): evaluasi, evidence dan "
                                               f"kriteria masih placeholder. Rule: {rule.requirement}", first))

    for key, entry in ledger.entries.items():
        unit = inventory.get(key)
        if entry.state in (NON_REQUIREMENT_PROPOSED, CONTEXT_LINKED) and entry.reason != "CONTEXT_DEFAULT":
            quote = quote_of(unit)
            if quote is None:
                ledger.unresolve(key, "quote_too_short")
                continue
            reason = NOT_REQUIREMENT_REASON.get(entry.reason or "OTHER", "OTHER")
            sections.setdefault(unit.section_id, {"rules": [], "not_requirements": []})["not_requirements"].append(
                {"reason": reason, "quote": quote})

    for item in model_unresolved:
        first = inventory.get(item.unit_keys[0])
        extra = f" (unit lain: {', '.join(item.unit_keys[1:])})" if len(item.unit_keys) > 1 else ""
        unresolved.append(_unresolved_item(item.kind, item.description + extra, first))

    why_text = {
        "requirement_without_rule": "Diusulkan sebagai requirement tetapi tidak menjadi rule yang diterima",
        "label_reason_conflict": "Label dan reason_code saling bertentangan (bukan requirement tetapi alasannya kewajiban)",
        "model_unresolved": None, "omission_finding": "Pemeriksaan independen menemukan kewajiban pada unit yang diusulkan bukan requirement",
        "independent_check_incomplete": "Memuat kata kewajiban tetapi tidak diklasifikasikan requirement, dan pemeriksaan independen tidak menjangkaunya",
        "quote_too_short": "Teks unit terlalu pendek untuk dijadikan kutipan",
    }
    for key, entry in ledger.entries.items():
        if entry.state == UNCLASSIFIED:
            text = "Unit tidak mendapat klasifikasi dari model (target tidak boleh hilang)"
        elif entry.state == UNRESOLVED and why_text.get(entry.why):
            text = why_text[entry.why]
        else:
            continue
        unit = inventory.get(key)
        unresolved.append(_unresolved_item("AMBIGUITY", f"{unit.unit_key} ({unit.section_id}, baris {unit.start_line}): {text}", unit))
        unresolved_units.append(key)
    if budget_note:
        unresolved.append(_unresolved_item("AMBIGUITY", budget_note, None))

    by_section = {s.section_id: s for s in inventory.src.sections}
    results, without = [], []
    for section in inventory.src.sections:
        data = sections.get(section.section_id)
        if not data or not (data["rules"] or data["not_requirements"]):
            if any(u.is_target for u in inventory.section_units(section.section_id)):
                without.append(section.section_id)
            continue
        results.append({"section_id": section.section_id, "disposition": "HAS_RULES" if data["rules"] else "NOT_REQUIREMENT",
                        "rules": data["rules"], "not_requirements": data["not_requirements"]})
    present = {r["section_id"] for r in results}
    for result in results:
        for body in result["rules"]:
            kept = [s for s in body["additional_sources"] if s["section_id"] in present]
            if len(kept) != len(body["additional_sources"]):
                notes.append({"code": "ADDITIONAL_SOURCE_DROPPED", "rule": body["local_key"],
                              "message": "sumber tambahan di section tanpa hasil tidak disimpan"})
            body["additional_sources"] = kept
    unresolved = [u for u in unresolved if u["section_id"] is None or u["section_id"] in by_section]
    for item in unresolved:
        if item["section_id"] is not None and item["section_id"] not in present:
            item["section_id"], item["quote"] = None, None      # CompileOutput only accepts sections that have a result
    output = CompileOutput.model_validate({"schema_version": "1.0", "sections": results, "unresolved": unresolved})
    return Materialized(output, notes, without, unresolved_units)
