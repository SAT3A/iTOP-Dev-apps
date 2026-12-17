"""Per-item validation of V2 model answers against the unit inventory and the batch that was sent.

One bad item rejects only itself. A rule whose primary link points at an unknown unit, a unit outside the batch, a unit that
was not a target, or carries an anchor that is not found in that unit's text, is rejected alone; its siblings are kept.
Nothing here asks the model to retype source text: quotes are copied from the units by the backend (app/policy/v2/assemble.py).
"""
import json
import re
from dataclasses import dataclass, field

from app.policy.shared.anchors import MAX_CHARS as ANCHOR_MAX_CHARS, resolve_anchor, verify_anchor
from app.policy.shared.registry import EVIDENCE_SOURCES
from app.policy.shared.obligations import added_obligation
from app.policy.v2.wire import (
    ClassifyItem, ConditionKind, ConditionOp, EnrichResult, EvaluationType, ExtractRule, ExtractUnresolved, Label,
    MandatoryProposal, OmissionItem, ReasonCode, SeverityProposal, UNIT_ID_PATTERN, validate_item,
)

UNIT_ID = re.compile(UNIT_ID_PATTERN)
KEY_LIMIT = 40


def normalize_key(raw, taken=()):
    """Safe handle from whatever the model wrote as local_key: lowercase [a-z0-9_], starts with a letter, at most KEY_LIMIT
    characters, unique against `taken` (a numeric suffix is added, still within the limit). Never a reason to reject a rule."""
    base = re.sub(r"[^a-z0-9]+", "_", (raw or "").lower()).strip("_") or "r"
    if not base[0].isalpha():
        base = "r" + base
    base = base[:KEY_LIMIT].rstrip("_") or "r"
    key, number = base, 2
    while key in taken:
        suffix = f"_{number}"
        key = base[:KEY_LIMIT - len(suffix)] + suffix
        number += 1
    return key
MAX_ERRORS_IN_PROMPT = 12


@dataclass(frozen=True)
class ItemError:
    code: str                  # INVALID_ITEM, UNKNOWN_UNIT, OUT_OF_BATCH, NOT_A_TARGET, DUPLICATE_*, ANCHOR_*, ...
    ref: str                   # unit id or local key the error is about
    message: str               # short, safe to feed back to the model
    units: tuple = ()          # target units this error is about (used for the repeated-failure signature)

    def to_dict(self):
        return {"code": self.code, "ref": self.ref, "message": self.message}


def feedback_lines(errors):
    lines = [f"- {error.message}" for error in errors[:MAX_ERRORS_IN_PROMPT]]
    if len(errors) > MAX_ERRORS_IN_PROMPT:
        lines.append(f"- (+{len(errors) - MAX_ERRORS_IN_PROMPT} masalah lain)")
    return lines


# ----------------------------------------------------------------- anchors

def anchor_error(anchor, unit, inventory=None):
    """(match mode, None) when the anchor is found exactly once in the unit, else (None, message). See app/policy/shared/anchors.py."""
    match = resolve_anchor(anchor, unit, inventory)
    return (match.mode, None) if match.ok else (None, match.message)


def _unit_problem(unit_id, batch, inventory, *, must_be_target):
    """None when the id may be used here, else (code, message)."""
    if not isinstance(unit_id, str) or not UNIT_ID.match(unit_id) or unit_id not in inventory.by_key:
        return "UNKNOWN_UNIT", f"unit_id {str(unit_id)[:20]!r} tidak dikenal"
    if unit_id not in batch.known_keys:
        return "OUT_OF_BATCH", f"unit_id {unit_id} bukan bagian batch ini"
    if must_be_target and unit_id not in batch.target_keys:
        return "NOT_A_TARGET", f"{unit_id} hanya konteks di batch ini; rule hanya boleh menunjuk unit target"
    return None


# ---------------------------------------------------------------- CLASSIFY

@dataclass
class ClassifyCheck:
    accepted: dict = field(default_factory=dict)        # unit_key -> (Label, ReasonCode)
    errors: list = field(default_factory=list)
    conflicts: list = field(default_factory=list)       # unit keys given two different labels (stored as UNCERTAIN)
    missing: list = field(default_factory=list)         # target keys without an answer: they stay UNCLASSIFIED

    @property
    def retry_keys(self):
        """Every target without a valid answer (rejected items never reach `accepted`, so they are missing too)."""
        return list(self.missing)


def check_classify(raw_items, batch, inventory):
    result, seen = ClassifyCheck(), {}
    for position, raw in enumerate(raw_items):
        item, error = validate_item(ClassifyItem, raw, f"item {position + 1}")
        if error:
            result.errors.append(ItemError("INVALID_ITEM", f"item {position + 1}", error))
            continue
        problem = _unit_problem(item.unit_id, batch, inventory, must_be_target=True)
        if problem:
            result.errors.append(ItemError(problem[0], item.unit_id, problem[1]))
            continue
        if item.unit_id in seen:
            if seen[item.unit_id] != (item.label, item.reason_code):
                seen[item.unit_id] = (Label.UNCERTAIN, ReasonCode.OTHER)
                result.conflicts.append(item.unit_id)
            continue
        seen[item.unit_id] = (item.label, item.reason_code)
    result.accepted = seen
    result.missing = [key for key in batch.target_keys if key not in seen]
    return result


# ----------------------------------------------------------------- EXTRACT

@dataclass(frozen=True)
class AnchorLink:
    """A PRIMARY link as the backend resolved it: offsets come from the source, never from the model."""
    unit: str
    anchor: str                # what the model wrote (kept for diagnostics only)
    mode: str                  # exact, whitespace or markdown
    rel_start: int
    rel_end: int
    abs_start: int
    abs_end: int
    matched: str               # the slice of the unit text that was matched

    def to_dict(self):
        return {"unit": self.unit, "mode": self.mode, "rel": [self.rel_start, self.rel_end], "abs": [self.abs_start, self.abs_end],
                "matched": self.matched}


@dataclass(frozen=True)
class AcceptedRule:
    key: str                   # global candidate key made by the backend (the model's local_key is only a handle)
    model_key: str
    batch_label: str
    primary: tuple             # (AnchorLink, ...)
    support: tuple             # unit keys
    requirement: str
    obligation: str
    subject: str
    scope_text: str
    exception_text: str
    flags: tuple = ()          # e.g. REQUIREMENT_FRAGMENT: noted on the rule, never a rejection

    @property
    def primary_keys(self):
        return tuple(link.unit for link in self.primary)


@dataclass(frozen=True)
class AcceptedUnresolved:
    unit_keys: tuple
    kind: str
    description: str


@dataclass
class ExtractCheck:
    rules: list = field(default_factory=list)
    unresolved: list = field(default_factory=list)
    errors: list = field(default_factory=list)
    anchors_rejected: int = 0
    rejected_rules: int = 0
    retry_keys: list = field(default_factory=list)       # targets whose rule was rejected, or that nothing refers to
    unreferenced: list = field(default_factory=list)


def _fragment(requirement):
    """A requirement that is plainly cut off: ends with ':' or has fewer than 3 words. Deliberately minimal (semantic
    independence of a requirement cannot be tested deterministically)."""
    text = requirement.strip()
    return text.endswith(":") or len(text.split()) < 3


def global_key(model_key, section_id, taken):
    base = f"{section_id.replace('-', '')}_{model_key}"[:56]
    key, number = base, 2
    while key in taken:
        key = f"{base}_{number}"
        number += 1
    return key


def check_extract(raw_rules, raw_unresolved, batch, inventory, taken_keys):
    """taken_keys: candidate keys already used by earlier batches (updated in place with the accepted ones)."""
    result, seen_model_keys, normalized_keys, failed_targets = ExtractCheck(), set(), set(), set()
    for position, raw in enumerate(raw_rules):
        label = f"rule {position + 1}"
        item, error = validate_item(ExtractRule, raw, label)
        if error:
            hinted = [p.get("unit_id") for p in (raw.get("primary") if isinstance(raw, dict) and isinstance(raw.get("primary"), list) else [])
                      if isinstance(p, dict)]
            hinted = tuple(k for k in hinted if k in batch.target_keys)
            result.errors.append(ItemError("INVALID_ITEM", label, error, hinted))
            result.rejected_rules += 1
            failed_targets.update(hinted)
            continue
        raw_key = item.local_key.strip()
        label = f"rule {normalize_key(raw_key)}"
        problems, anchors_bad = [], 0
        if raw_key in seen_model_keys:
            problems.append(ItemError("DUPLICATE_KEY", normalize_key(raw_key), f"local_key {normalize_key(raw_key)} dipakai dua kali",
                                      tuple(link.unit_id for link in item.primary if link.unit_id in batch.target_keys)))
        primary, primary_ids = [], []
        for link in item.primary:
            if link.unit_id in primary_ids:
                problems.append(ItemError("DUPLICATE_UNIT", link.unit_id, f"{label}: {link.unit_id} muncul dua kali di primary"))
                continue
            primary_ids.append(link.unit_id)
            issue = _unit_problem(link.unit_id, batch, inventory, must_be_target=True)
            if issue:
                problems.append(ItemError(issue[0], link.unit_id, f"{label}: {issue[1]}"))
                continue
            unit = inventory.get(link.unit_id)
            match = resolve_anchor(link.anchor, unit, inventory)
            problem = None if match.ok else match.message
            if match.ok:
                problem = verify_anchor(inventory, unit, match)
            if problem:
                anchors_bad += 1
                problems.append(ItemError(match.code or "ANCHOR_OFFSET_INVALID", link.unit_id, f"{label}: {problem}", (link.unit_id,)))
            else:
                primary.append(AnchorLink(link.unit_id, link.anchor.strip(), match.mode, match.rel_start, match.rel_end,
                                          match.abs_start, match.abs_end, unit.text[match.rel_start:match.rel_end]))
        support = []
        for unit_id in item.support_unit_ids:
            if unit_id in primary_ids or unit_id in support:
                continue
            issue = _unit_problem(unit_id, batch, inventory, must_be_target=False)
            if issue:
                problems.append(ItemError(issue[0], unit_id, f"{label}: {issue[1]}"))
            else:
                support.append(unit_id)
        # An obligation the MODEL ADDS must not exceed its sources (primary, support, everything inherited). Classes of equivalent
        # words, polarity and strength are defined in app/policy/shared/obligations.py; this is not the pipeline's obligation-word safeguard.
        if primary:
            source_keys = set(primary_ids) | set(support)
            for link in primary:
                source_keys.update(entry["unit"] for entry in inventory.inheritance(inventory.get(link.unit)))
            problem = added_obligation(item.requirement, [inventory.get(key).text for key in source_keys])
            if problem:
                problems.append(ItemError("UNSUPPORTED_OBLIGATION", primary[0].unit, f"{label}: {problem[1]}",
                                          tuple(link.unit for link in primary)))
        seen_model_keys.add(raw_key)
        if problems:
            result.errors.extend(problems)
            result.rejected_rules += 1
            result.anchors_rejected += anchors_bad
            failed_targets.update(k for k in primary_ids if k in batch.target_keys)
            continue
        first = inventory.get(primary[0].unit)
        model_key = normalize_key(raw_key, normalized_keys)           # the handle the ENRICH call will echo back
        normalized_keys.add(model_key)
        key = global_key(model_key, first.section_id, taken_keys)
        taken_keys.add(key)
        result.rules.append(AcceptedRule(
            key=key, model_key=model_key, batch_label=batch.label, primary=tuple(primary), support=tuple(support),
            requirement=" ".join(item.requirement.split()), obligation=item.obligation.value, subject=item.subject.value,
            scope_text=item.scope_text, exception_text=item.exception_text,
            flags=("REQUIREMENT_FRAGMENT",) if _fragment(item.requirement) else ()))
    for position, raw in enumerate(raw_unresolved):
        label = f"unresolved {position + 1}"
        item, error = validate_item(ExtractUnresolved, raw, label)
        if error:
            result.errors.append(ItemError("INVALID_ITEM", label, error))
            continue
        bad = next((p for p in (_unit_problem(u, batch, inventory, must_be_target=False) for u in item.unit_ids) if p), None)
        if bad:
            result.errors.append(ItemError(bad[0], label, f"{label}: {bad[1]}"))
            continue
        result.unresolved.append(AcceptedUnresolved(tuple(dict.fromkeys(item.unit_ids)), item.kind.value,
                                                    " ".join(item.description.split())))
    referenced = {k for rule in result.rules for k in rule.primary_keys}
    referenced |= {k for item in result.unresolved for k in item.unit_keys}
    result.unreferenced = [k for k in batch.target_keys if k not in referenced]
    # A rejected rule is retried even when another accepted rule already points at the same unit (one unit may hold two duties).
    result.retry_keys = sorted(failed_targets | set(result.unreferenced))
    return result


# ------------------------------------------------------------------ ENRICH

@dataclass(frozen=True)
class EnrichedCondition:
    kind: str
    field: str
    op: str
    values: tuple
    description: str
    basis_unit: str


@dataclass(frozen=True)
class AcceptedEnrich:
    evaluation_type: str
    validator_name: str | None
    validator_params: dict
    needs_validator: bool
    conditions: tuple
    evidence_keys: tuple
    pass_when: tuple
    fail_when: tuple
    unknown_when: tuple
    severity: str | None
    mandatory: bool | None
    weight: int | None
    basis_unit: str | None
    notes: tuple = ()


def check_enrich(raw, rule, allowed_keys, inventory, expected_ref=None, expected_primary=None):
    """(AcceptedEnrich, []) or (None, [ItemError]). allowed_keys: the units the model was shown for this rule."""
    body = {key: value for key, value in raw.items() if key != "schema_version"} if isinstance(raw, dict) else raw
    item, error = validate_item(EnrichResult, body, rule.key)
    if error:
        return None, [ItemError("INVALID_ITEM", rule.key, error)]
    errors, notes = [], []
    if expected_ref is not None and item.rule_ref != expected_ref:
        errors.append(ItemError("WRONG_REF", rule.key, f"rule_ref harus {expected_ref}, bukan {item.rule_ref}", (rule.key,)))
    if expected_primary is not None and item.primary_unit_id != expected_primary:
        errors.append(ItemError("WRONG_PRIMARY", rule.key,
                                f"primary_unit_id harus {expected_primary}, bukan {item.primary_unit_id}", (rule.key,)))

    def known(unit_id):
        return unit_id in inventory.by_key and unit_id in allowed_keys

    echoed = normalize_key(item.local_key)
    if echoed != rule.model_key and not re.fullmatch(re.escape(echoed) + r"_\d+", rule.model_key):
        errors.append(ItemError("WRONG_KEY", rule.key, f"local_key harus {rule.model_key}, bukan {item.local_key}"))
    semantic = item.evaluation_type == EvaluationType.SEMANTIC
    if semantic and (item.validator_name or item.needs_validator):
        errors.append(ItemError("EVALUATION", rule.key, "SEMANTIC tidak boleh punya validator_name atau needs_validator=true"))
    if not semantic and bool(item.validator_name) == item.needs_validator:
        errors.append(ItemError("EVALUATION", rule.key, "DETERMINISTIC/HYBRID butuh tepat satu: validator_name atau needs_validator=true"))
    params = {}
    if item.validator_name:
        try:
            params = json.loads(item.params_json or "{}")
            if not isinstance(params, dict):
                raise ValueError
        except ValueError:
            errors.append(ItemError("PARAMS", rule.key, "params_json harus berupa objek JSON (string)"))
            params = {}
    conditions = []
    for position, cond in enumerate(item.conditions, 1):
        label = f"{rule.key} kondisi {position}"
        if not known(cond.basis_unit_id):
            errors.append(ItemError("CONDITION_BASIS", rule.key, f"{label}: basis_unit_id {cond.basis_unit_id} tidak dikenal atau di luar unit rule ini"))
            continue
        if cond.kind == ConditionKind.FIELD:
            if not cond.field.strip() or cond.op == ConditionOp.NONE or not [v for v in cond.values if v.strip()]:
                errors.append(ItemError("CONDITION", rule.key, f"{label}: kondisi FIELD butuh field, op (IN/NOT_IN) dan values"))
                continue
            conditions.append(EnrichedCondition("FIELD", cond.field.strip(), cond.op.value,
                                                tuple(v.strip() for v in cond.values if v.strip()), "", cond.basis_unit_id))
        else:
            if len(cond.description.strip()) < 3:
                errors.append(ItemError("CONDITION", rule.key, f"{label}: kondisi SEMANTIC butuh description"))
                continue
            if cond.field.strip() or cond.values or cond.op != ConditionOp.NONE:
                notes.append({"code": "CONDITION_EXTRAS_DROPPED", "rule": rule.key, "message": label})
            conditions.append(EnrichedCondition("SEMANTIC", "", "NONE", (), cond.description.strip(), cond.basis_unit_id))
    for name in item.evidence_keys:
        if name not in EVIDENCE_SOURCES:
            notes.append({"code": "UNKNOWN_EVIDENCE_KEY", "rule": rule.key, "message": name})
    severity = None if item.severity == SeverityProposal.NONE else item.severity.value
    mandatory = {MandatoryProposal.UNSPECIFIED: None, MandatoryProposal.TRUE: True, MandatoryProposal.FALSE: False}[item.mandatory]
    weight = item.weight or None
    basis = item.proposal_basis_unit_id.strip() or None
    if (severity or mandatory is not None or weight) and not (basis and known(basis)):
        notes.append({"code": "PROPOSAL_WITHOUT_BASIS", "rule": rule.key,
                      "message": "usulan severity/mandatory/weight dibuang: tidak ada unit dasar yang valid"})
        severity, mandatory, weight, basis = None, None, None, None
    elif not (severity or mandatory is not None or weight):
        basis = None
    if errors:
        return None, errors
    return AcceptedEnrich(
        evaluation_type=item.evaluation_type.value, validator_name=item.validator_name or None, validator_params=params,
        needs_validator=item.needs_validator, conditions=tuple(conditions), evidence_keys=tuple(dict.fromkeys(item.evidence_keys)),
        pass_when=tuple(item.pass_when), fail_when=tuple(item.fail_when), unknown_when=tuple(item.unknown_when),
        severity=severity, mandatory=mandatory, weight=weight, basis_unit=basis, notes=tuple(notes)), []


# ---------------------------------------------------------------- OMISSION

BASIS_RELATIONS = {"PARENT_LIST_INTRO": ("parent_list_intro", "parent_item"), "HEADING": ("heading",), "SECTION_INTRO": ("section_intro",)}
UNSUPPORTED_CODES = {"INVALID_ITEM", "UNKNOWN_UNIT", "OUT_OF_BATCH", "NOT_A_TARGET", "BASIS_UNKNOWN", "BASIS_NOT_INHERITED",
                     "BASIS_KIND_MISMATCH", "NO_OBLIGATION_BASIS", "ANCHOR_TOO_SHORT", "ANCHOR_TOO_LONG", "ANCHOR_NOT_FOUND",
                     "ANCHOR_AMBIGUOUS", "ANCHOR_WRONG_UNIT", "ANCHOR_OFFSET_INVALID"}


@dataclass(frozen=True)
class AcceptedFinding:
    unit_key: str
    kind: str
    candidate_keys: tuple
    description: str
    basis_unit: str = ""
    basis_kind: str = ""
    basis_text: str = ""       # the slice of the basis unit that the anchor matched (from the source, not from the model)
    basis_abs: tuple = ()


@dataclass
class OmissionCheck:
    findings: list = field(default_factory=list)
    errors: list = field(default_factory=list)
    unsupported: list = field(default_factory=list)       # [{"unit", "code"}]: findings dropped for lack of a verifiable basis
    answered: bool = True


def check_omission_items(raw_items, batch, inventory, obligation_free=frozenset()):
    """Keep only findings whose basis can be verified.

    A finding names the unit that carries the obligation (basis_unit_id): the target itself (SELF) or a unit it inherits
    (PARENT_LIST_INTRO, HEADING, SECTION_INTRO). The anchor must match exactly one position of that unit (same rules as rule
    anchors). `obligation_free`: targets labelled SCOPE/PURPOSE; for them the basis unit must carry an obligation word, so a
    list of fields or a purpose statement is never a finding on a guess. Everything dropped is counted per unit.
    """
    result = OmissionCheck()

    def drop(code, ref, message, unit=None):
        result.errors.append(ItemError(code, ref, message, (unit,) if unit else ()))
        result.unsupported.append({"unit": unit, "code": code})

    for position, raw in enumerate(raw_items):
        label = f"temuan {position + 1}"
        hinted = raw.get("unit_id") if isinstance(raw, dict) and isinstance(raw.get("unit_id"), str) else None
        item, error = validate_item(OmissionItem, raw, label)
        if error:
            drop("INVALID_ITEM", label, error, hinted if hinted in batch.target_keys else None)
            continue
        problem = _unit_problem(item.unit_id, batch, inventory, must_be_target=True)
        if problem:
            drop(problem[0], item.unit_id, problem[1])
            continue
        target = inventory.get(item.unit_id)
        kind = item.basis_kind.value
        if item.basis_unit_id not in inventory.by_key:
            drop("BASIS_UNKNOWN", item.unit_id, f"{label}: basis_unit_id {item.basis_unit_id} tidak dikenal", item.unit_id)
            continue
        if kind == "SELF":
            if item.basis_unit_id != item.unit_id:
                drop("BASIS_KIND_MISMATCH", item.unit_id, f"{label}: basis SELF harus unit itu sendiri", item.unit_id)
                continue
        else:
            chain = {link["unit"]: link["relation"] for link in inventory.inheritance(target)}
            if item.basis_unit_id not in chain:
                drop("BASIS_NOT_INHERITED", item.unit_id,
                     f"{label}: {item.basis_unit_id} bukan unit yang diwariskan {item.unit_id}; dasar harus unit itu sendiri atau "
                     "pengantar/heading dalam daftar inherits", item.unit_id)
                continue
            if chain[item.basis_unit_id] not in BASIS_RELATIONS[kind]:
                drop("BASIS_KIND_MISMATCH", item.unit_id,
                     f"{label}: {item.basis_unit_id} adalah {chain[item.basis_unit_id]}, bukan {kind}", item.unit_id)
                continue
        basis = inventory.get(item.basis_unit_id)
        match = resolve_anchor(item.basis_anchor, basis, inventory)
        problem_text = None if match.ok else match.message
        if match.ok:
            problem_text = verify_anchor(inventory, basis, match)
        if problem_text:
            drop(match.code or "ANCHOR_OFFSET_INVALID", item.unit_id, f"{label}: dasar: {problem_text}", item.unit_id)
            continue
        if item.unit_id in obligation_free and not basis.cue:
            drop("NO_OBLIGATION_BASIS", item.unit_id,
                 f"{label}: unit SCOPE/PURPOSE hanya jadi temuan bila dasarnya memuat kewajiban tertulis", item.unit_id)
            continue
        result.findings.append(AcceptedFinding(item.unit_id, item.finding_kind.value, tuple(item.candidate_keys),
                                               " ".join(item.description.split()), basis.unit_key, kind,
                                               basis.text[match.rel_start:match.rel_end], (match.abs_start, match.abs_end)))
    return result
