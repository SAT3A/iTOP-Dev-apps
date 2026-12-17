"""Policy compiler contract v1.0 (draft for review).

Single source of truth for: status/flag/type values, allowed lifecycle transitions,
the JSON the extractors must return (CompileOutput, DocumentMap, OmissionReport)
and the stored rule (CompiledRule). Pure Python + pydantic: no database, network or LLM access.

Field ownership (see docs/policy-compiler-contract.md):
  LLM proposes  -> DocumentMap, ProposedRule / Proposal, OmissionReport
  Python sets   -> section split, rule_id, line range, flags, validation results
  Admin decides -> RuleReview (final severity / mandatory / weight, approve / reject)
"""
from datetime import datetime
from enum import StrEnum
from typing import Any, Literal, NamedTuple

from pydantic import BaseModel, ConfigDict, Field, ValidationInfo, model_validator


SCHEMA_VERSION = "1.0"

KEY_PATTERN = r"^[a-z][a-z0-9_]{0,59}$"
SECTION_ID_PATTERN = r"^[a-z0-9][a-z0-9._-]{0,63}$"
RULE_ID_PATTERN = r"^[A-Z][A-Z0-9]*-\d{3,}$"


# ---------------------------------------------------------------- statuses

class PolicyVersionStatus(StrEnum):
    DRAFT = "DRAFT"
    COMPILING = "COMPILING"
    IN_REVIEW = "IN_REVIEW"
    ACTIVE = "ACTIVE"
    DEACTIVATED = "DEACTIVATED"
    DISCARDED = "DISCARDED"


class CompileRunStatus(StrEnum):
    QUEUED = "QUEUED"
    RUNNING = "RUNNING"
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


class CompileStage(StrEnum):
    """Where a RUNNING compile run currently is (order = execution order)."""

    SPLIT = "SPLIT"                    # code: sections, ids, line ranges
    MAP = "MAP"                        # LLM, whole document: DocumentMap
    EXTRACT = "EXTRACT"                # LLM, per section: ProposedRule
    VALIDATE = "VALIDATE"              # Python: schema, quotes, coverage
    OMISSION_CHECK = "OMISSION_CHECK"  # second LLM: OmissionReport


class RuleReviewStatus(StrEnum):
    PROPOSED = "PROPOSED"
    APPROVED = "APPROVED"
    EDITED = "EDITED"
    REJECTED = "REJECTED"


# ------------------------------------------------------------------- flags

class FlagType(StrEnum):
    UNRESOLVED_ITEMS = "UNRESOLVED_ITEMS"
    COVERAGE_INCOMPLETE = "COVERAGE_INCOMPLETE"
    NEEDS_VALIDATOR = "NEEDS_VALIDATOR"
    RULES_PENDING_REVIEW = "RULES_PENDING_REVIEW"
    SEVERITY_MISSING = "SEVERITY_MISSING"
    SOURCE_CHANGED = "SOURCE_CHANGED"


FLAG_BLOCKS_ACTIVATION = {
    FlagType.UNRESOLVED_ITEMS: True,
    FlagType.COVERAGE_INCOMPLETE: True,
    FlagType.NEEDS_VALIDATOR: True,
    FlagType.RULES_PENDING_REVIEW: True,
    FlagType.SEVERITY_MISSING: True,
    FlagType.SOURCE_CHANGED: False,
}


# ------------------------------------------------------------------- types

class EvaluationType(StrEnum):
    DETERMINISTIC = "DETERMINISTIC"
    SEMANTIC = "SEMANTIC"
    HYBRID = "HYBRID"


class Obligation(StrEnum):
    MUST = "MUST"
    MUST_NOT = "MUST_NOT"
    SHOULD = "SHOULD"
    MAY = "MAY"


class Severity(StrEnum):
    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"
    CRITICAL = "CRITICAL"


class RuleSubject(StrEnum):
    """What a rule judges."""

    TICKET_STATE = "TICKET_STATE"              # the ticket as a whole, at audit time
    JOURNAL_ENTRY = "JOURNAL_ENTRY"            # each update/entry in the ticket history
    STATUS_TRANSITION = "STATUS_TRANSITION"    # what must hold when the ticket changes status


class ConditionKind(StrEnum):
    FIELD = "FIELD"          # checkable on a ticket field (catalogued)
    SEMANTIC = "SEMANTIC"    # situation described in words; judged at audit time, may be UNCERTAIN


class ConditionOp(StrEnum):
    IN = "IN"
    NOT_IN = "NOT_IN"


class ExampleLabel(StrEnum):
    GOOD = "GOOD"
    BAD = "BAD"


class SectionDisposition(StrEnum):
    HAS_RULES = "HAS_RULES"
    NOT_REQUIREMENT = "NOT_REQUIREMENT"


class NotRequirementReason(StrEnum):
    INTRODUCTION = "INTRODUCTION"
    EXAMPLE = "EXAMPLE"
    DEFINITION = "DEFINITION"
    NOT_AUDITABLE = "NOT_AUDITABLE"  # a real requirement, but not checkable from a ticket
    DUPLICATE = "DUPLICATE"          # restates another rule; points to it via duplicate_of
    OTHER = "OTHER"


class SectionClass(StrEnum):
    """Classification in the DocumentMap (a hint for the extractor, not a decision)."""

    REQUIREMENT = "REQUIREMENT"
    MIXED = "MIXED"
    TEMPLATE = "TEMPLATE"
    EXAMPLE = "EXAMPLE"
    DEFINITION = "DEFINITION"
    INTRODUCTION = "INTRODUCTION"
    NOT_AUDITABLE = "NOT_AUDITABLE"
    OTHER = "OTHER"


class UnresolvedKind(StrEnum):
    AMBIGUITY = "AMBIGUITY"
    CONFLICT = "CONFLICT"
    UNREADABLE_ASSET = "UNREADABLE_ASSET"
    UNRESOLVED_REFERENCE = "UNRESOLVED_REFERENCE"


class DeactivationReason(StrEnum):
    SUPERSEDED = "SUPERSEDED"
    MANUAL = "MANUAL"


class SourceType(StrEnum):
    OUTLINE = "OUTLINE"


# One reference table per group (stand-alone tables, decided 2026-12-16).
REFERENCE_TABLES = {
    "ref_policy_version_status": PolicyVersionStatus,
    "ref_compile_run_status": CompileRunStatus,
    "ref_compile_stage": CompileStage,
    "ref_rule_review_status": RuleReviewStatus,
    "ref_flag_type": FlagType,
    "ref_evaluation_type": EvaluationType,
    "ref_obligation": Obligation,
    "ref_severity": Severity,
    "ref_rule_subject": RuleSubject,
    "ref_condition_kind": ConditionKind,
    "ref_example_label": ExampleLabel,
    "ref_section_disposition": SectionDisposition,
    "ref_not_requirement_reason": NotRequirementReason,
    "ref_section_class": SectionClass,
    "ref_unresolved_kind": UnresolvedKind,
    "ref_deactivation_reason": DeactivationReason,
    "ref_source_type": SourceType,
}


# ------------------------------------------------------------- transitions

_V = PolicyVersionStatus

VERSION_TRANSITIONS = {
    _V.DRAFT: frozenset({_V.COMPILING, _V.DISCARDED}),
    _V.COMPILING: frozenset({_V.IN_REVIEW, _V.DRAFT}),
    _V.IN_REVIEW: frozenset({_V.DRAFT, _V.ACTIVE, _V.DISCARDED}),
    _V.ACTIVE: frozenset({_V.DEACTIVATED}),
    _V.DEACTIVATED: frozenset(),
    _V.DISCARDED: frozenset(),
}


def can_transition(source, target):
    return PolicyVersionStatus(target) in VERSION_TRANSITIONS[PolicyVersionStatus(source)]


def blocking_flags(active_flags):
    """Flags that currently prevent activation, in declaration order."""
    active = {FlagType(flag) for flag in active_flags}
    return [flag for flag in FlagType if flag in active and FLAG_BLOCKS_ACTIVATION[flag]]


# ------------------------------------------------------------------ models

class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


QUOTE = {"min_length": 3, "max_length": 2000}


class Condition(_Model):
    """When a rule applies. FIELD: checkable on a catalogued ticket field. SEMANTIC: a situation in words."""

    kind: ConditionKind = ConditionKind.FIELD
    field: str | None = Field(default=None, min_length=1, max_length=100)
    op: ConditionOp | None = None
    values: list[str] = Field(default_factory=list, max_length=50)
    description: str | None = Field(default=None, min_length=3, max_length=500)
    quote: str | None = Field(default=None, **QUOTE)

    @model_validator(mode="after")
    def check_kind(self):
        if self.kind == ConditionKind.FIELD:
            if not self.field or self.op is None or not self.values:
                raise ValueError("FIELD condition needs field, op and values")
            if self.description or self.quote:
                raise ValueError("FIELD condition must not carry description/quote")
        else:
            if not self.description or not self.quote:
                raise ValueError("SEMANTIC condition needs description and quote")
            if self.field or self.op is not None or self.values:
                raise ValueError("SEMANTIC condition must not carry field/op/values")
        return self


class PolicyException(_Model):
    description: str = Field(min_length=3, max_length=500)
    quote: str = Field(**QUOTE)


class Applicability(_Model):
    conditions: list[Condition] = Field(default_factory=list)
    unmapped_scope: list[str] = Field(default_factory=list)
    exceptions: list[PolicyException] = Field(default_factory=list)


class RuleSource(_Model):
    section_id: str = Field(pattern=SECTION_ID_PATTERN)
    quote: str = Field(**QUOTE)


class RuleExample(_Model):
    """A GOOD/BAD example taken from the policy itself (feeds the golden dataset)."""

    label: ExampleLabel
    text: str = Field(min_length=3, max_length=1000)
    quote: str = Field(**QUOTE)


class ValidatorRef(_Model):
    name: str = Field(pattern=KEY_PATTERN)
    params: dict[str, Any] = Field(default_factory=dict)


class Evaluation(_Model):
    type: EvaluationType
    validator: ValidatorRef | None = None
    needs_validator: bool = False

    @model_validator(mode="after")
    def check_validator(self):
        if self.type == EvaluationType.SEMANTIC:
            if self.validator is not None or self.needs_validator:
                raise ValueError("SEMANTIC rule must not have a validator")
        elif (self.validator is not None) == self.needs_validator:
            raise ValueError("DETERMINISTIC/HYBRID rule needs exactly one of: validator, needs_validator=true")
        return self


class Criteria(_Model):
    pass_when: list[str] = Field(min_length=1, max_length=20)
    fail_when: list[str] = Field(min_length=1, max_length=20)
    unknown_when: list[str] = Field(default_factory=list, max_length=20)


class Proposal(_Model):
    """Values the LLM may suggest. Any value requires the policy sentence it comes from."""

    severity: Severity | None = None
    mandatory: bool | None = None
    weight: int | None = Field(default=None, ge=1)
    basis_quote: str | None = Field(default=None, **QUOTE)

    @model_validator(mode="after")
    def check_basis(self):
        suggested = self.severity is not None or self.mandatory is not None or self.weight is not None
        if suggested and not self.basis_quote:
            raise ValueError("proposal values need basis_quote from the policy; leave empty if the policy is silent")
        return self


class RuleBody(_Model):
    source: RuleSource
    additional_sources: list[RuleSource] = Field(default_factory=list, max_length=20)
    requirement: str = Field(min_length=3, max_length=500)
    obligation: Obligation
    subject: RuleSubject
    applicability: Applicability = Field(default_factory=Applicability)
    evaluation: Evaluation
    evidence_sources: list[str] = Field(min_length=1, max_length=30)
    criteria: Criteria
    examples: list[RuleExample] = Field(default_factory=list, max_length=20)
    depends_on: list[str] = Field(default_factory=list, max_length=20)
    ambiguities: list[str] = Field(default_factory=list, max_length=20)


class ProposedRule(RuleBody):
    local_key: str = Field(pattern=KEY_PATTERN)
    proposal: Proposal = Field(default_factory=Proposal)


class NotRequirementItem(_Model):
    """A passage that is not an auditable requirement, with the reason."""

    reason: NotRequirementReason
    quote: str = Field(**QUOTE)
    duplicate_of: str | None = Field(default=None, pattern=KEY_PATTERN)

    @model_validator(mode="after")
    def check_duplicate(self):
        if self.reason == NotRequirementReason.DUPLICATE and not self.duplicate_of:
            raise ValueError("DUPLICATE needs duplicate_of (local_key of the rule it restates)")
        if self.reason != NotRequirementReason.DUPLICATE and self.duplicate_of:
            raise ValueError("duplicate_of is only allowed with reason DUPLICATE")
        return self


class SectionResult(_Model):
    section_id: str = Field(pattern=SECTION_ID_PATTERN)
    disposition: SectionDisposition
    rules: list[ProposedRule] = Field(default_factory=list)
    not_requirements: list[NotRequirementItem] = Field(default_factory=list)

    @model_validator(mode="after")
    def check_disposition(self):
        if self.disposition == SectionDisposition.HAS_RULES:
            if not self.rules:
                raise ValueError("HAS_RULES section needs at least one rule")
        else:
            if self.rules:
                raise ValueError("NOT_REQUIREMENT section must not have rules")
            if not self.not_requirements:
                raise ValueError("NOT_REQUIREMENT section needs at least one not_requirements item")
        for rule in self.rules:
            if rule.source.section_id != self.section_id:
                raise ValueError(f"rule {rule.local_key} cites another section than {self.section_id}")
        return self


class UnresolvedItem(_Model):
    kind: UnresolvedKind
    description: str = Field(min_length=3, max_length=1000)
    section_id: str | None = Field(default=None, pattern=SECTION_ID_PATTERN)
    quote: str | None = Field(default=None, **QUOTE)


def _has_cycle(graph):
    state = {}

    def visit(node):
        if state.get(node) == "done":
            return False
        if state.get(node) == "active":
            return True
        state[node] = "active"
        if any(visit(child) for child in graph[node]):
            return True
        state[node] = "done"
        return False

    return any(visit(node) for node in graph)


class CompileOutput(_Model):
    """What the extractor (LLM or mock) returns for one policy version."""

    schema_version: Literal["1.0"]
    sections: list[SectionResult] = Field(min_length=1)
    unresolved: list[UnresolvedItem] = Field(default_factory=list)

    @model_validator(mode="after")
    def check_cross_references(self, info: ValidationInfo):
        """Cross references must resolve inside this output, or inside context["external_keys"] (rules from earlier
        batches of the same compile run, supplied by the Bedrock extractor)."""
        external = set((info.context or {}).get("external_keys", ())) if info is not None else set()
        section_ids = [section.section_id for section in self.sections]
        if len(set(section_ids)) != len(section_ids):
            raise ValueError("duplicate section_id")
        rules = [rule for section in self.sections for rule in section.rules]
        keys = [rule.local_key for rule in rules]
        if len(set(keys)) != len(keys):
            raise ValueError("duplicate local_key")
        graph = {rule.local_key: rule.depends_on for rule in rules}
        for key, depends in graph.items():
            for target in depends:
                if target not in graph and target not in external:
                    raise ValueError(f"rule {key} depends on unknown rule {target}")
                if target == key:
                    raise ValueError(f"rule {key} depends on itself")
        if _has_cycle({key: [t for t in depends if t in graph] for key, depends in graph.items()}):
            raise ValueError("circular depends_on")
        for section in self.sections:
            for item in section.not_requirements:
                if item.duplicate_of is not None and item.duplicate_of not in graph and item.duplicate_of not in external:
                    raise ValueError(f"duplicate_of points to unknown rule {item.duplicate_of}")
        for rule in rules:
            for source in rule.additional_sources:
                if source.section_id not in section_ids:
                    raise ValueError(f"rule {rule.local_key} cites unknown section {source.section_id}")
        for item in self.unresolved:
            if item.section_id is not None and item.section_id not in section_ids:
                raise ValueError(f"unresolved item cites unknown section {item.section_id}")
        return self


class LabeledQuote(NamedTuple):
    section_id: str | None   # section the quote must come from; None = anywhere in the document
    quote: str
    role: str                # rule_source, additional_source, example, condition, exception, basis, not_requirement, unresolved
    owner: str | None        # local_key of the rule the quote belongs to, if any


def collect_labeled_quotes(output):
    """Every quote in a CompileOutput, with where it must be found and what it supports."""
    found = []
    for section in output.sections:
        for item in section.not_requirements:
            found.append(LabeledQuote(section.section_id, item.quote, "not_requirement", None))
        for rule in section.rules:
            key = rule.local_key
            found.append(LabeledQuote(rule.source.section_id, rule.source.quote, "rule_source", key))
            for source in rule.additional_sources:
                found.append(LabeledQuote(source.section_id, source.quote, "additional_source", key))
            for example in rule.examples:
                found.append(LabeledQuote(None, example.quote, "example", key))
            for exception in rule.applicability.exceptions:
                found.append(LabeledQuote(None, exception.quote, "exception", key))
            for condition in rule.applicability.conditions:
                if condition.quote:
                    found.append(LabeledQuote(None, condition.quote, "condition", key))
            if rule.proposal.basis_quote:
                found.append(LabeledQuote(None, rule.proposal.basis_quote, "basis", key))
    for item in output.unresolved:
        if item.quote:
            found.append(LabeledQuote(item.section_id, item.quote, "unresolved", None))
    return found


def collect_quotes(output):
    """Every quote as (section_id or None, quote). None means anywhere in the document."""
    return [(item.section_id, item.quote) for item in collect_labeled_quotes(output)]


# -------------------------------------------------- global pass (DocumentMap)

class MapSection(_Model):
    section_id: str = Field(pattern=SECTION_ID_PATTERN)
    classification: SectionClass
    note: str | None = Field(default=None, min_length=3, max_length=300)


class MapDuplicate(_Model):
    section_ids: list[str] = Field(min_length=2, max_length=10)
    description: str = Field(min_length=3, max_length=500)


class MapConflict(_Model):
    description: str = Field(min_length=3, max_length=500)
    sources: list[RuleSource] = Field(min_length=2, max_length=10)


class MapReference(_Model):
    from_section_id: str = Field(pattern=SECTION_ID_PATTERN)
    to_section_id: str = Field(pattern=SECTION_ID_PATTERN)
    quote: str = Field(**QUOTE)


class DocumentMap(_Model):
    """Result of the global LLM pass over the whole document. A hint for extraction and review, never a source of truth."""

    schema_version: Literal["1.0"]
    sections: list[MapSection] = Field(min_length=1)
    duplicates: list[MapDuplicate] = Field(default_factory=list)
    conflicts: list[MapConflict] = Field(default_factory=list)
    references: list[MapReference] = Field(default_factory=list)

    @model_validator(mode="after")
    def check_references(self):
        ids = [section.section_id for section in self.sections]
        if len(set(ids)) != len(ids):
            raise ValueError("duplicate section_id")
        known = set(ids)
        cited = [sid for dup in self.duplicates for sid in dup.section_ids]
        cited += [src.section_id for conflict in self.conflicts for src in conflict.sources]
        cited += [ref.from_section_id for ref in self.references] + [ref.to_section_id for ref in self.references]
        unknown = sorted(set(cited) - known)
        if unknown:
            raise ValueError(f"map cites unknown sections: {unknown}")
        return self


def map_quotes(document_map):
    found = [(src.section_id, src.quote) for conflict in document_map.conflicts for src in conflict.sources]
    found.extend((ref.from_section_id, ref.quote) for ref in document_map.references)
    return found


# ------------------------------------------------ omission check (second LLM)

class OmissionFinding(_Model):
    section_id: str = Field(pattern=SECTION_ID_PATTERN)
    quote: str = Field(**QUOTE)
    description: str = Field(min_length=3, max_length=500)


class OmissionReport(_Model):
    """Passages the second LLM believes are requirements but no rule or not_requirements item covers."""

    schema_version: Literal["1.0"]
    findings: list[OmissionFinding] = Field(default_factory=list)


# ------------------------------------------------------------ stored rule

class RuleReview(_Model):
    status: RuleReviewStatus = RuleReviewStatus.PROPOSED
    severity: Severity | None = None
    mandatory: bool | None = None
    weight: int = Field(default=1, ge=1)
    reviewed_by: str | None = Field(default=None, min_length=1, max_length=200)
    reviewed_at: datetime | None = None

    @model_validator(mode="after")
    def check_reviewer(self):
        decided = self.status != RuleReviewStatus.PROPOSED
        if decided and (not self.reviewed_by or self.reviewed_at is None):
            raise ValueError("a reviewed rule needs reviewed_by and reviewed_at")
        if not decided and (self.reviewed_by or self.reviewed_at):
            raise ValueError("a PROPOSED rule has no reviewer yet")
        return self


class CompiledRule(RuleBody):
    """Stored rule: the admin's final values plus a frozen copy of what the LLM proposed."""

    rule_id: str = Field(pattern=RULE_ID_PATTERN)
    local_key: str = Field(pattern=KEY_PATTERN)
    line_start: int = Field(ge=1)
    line_end: int = Field(ge=1)
    review: RuleReview = Field(default_factory=RuleReview)
    llm_proposal: dict[str, Any]

    @model_validator(mode="after")
    def check_lines(self):
        if self.line_end < self.line_start:
            raise ValueError("line_end before line_start")
        return self


# ------------------------------------------------------------------- flags

def compute_flags_from_facts(*, open_unresolved, coverage_incomplete, needs_validator, pending_review,
                             severity_missing, source_changed=False):
    """Flag set from already-counted facts (used when the facts come from SQL instead of model objects)."""
    flags = set()
    if open_unresolved > 0:
        flags.add(FlagType.UNRESOLVED_ITEMS)
    if coverage_incomplete:
        flags.add(FlagType.COVERAGE_INCOMPLETE)
    if needs_validator:
        flags.add(FlagType.NEEDS_VALIDATOR)
    if pending_review:
        flags.add(FlagType.RULES_PENDING_REVIEW)
    if severity_missing:
        flags.add(FlagType.SEVERITY_MISSING)
    if source_changed:
        flags.add(FlagType.SOURCE_CHANGED)
    return flags


def compute_flags(rules, *, open_unresolved, coverage_incomplete, source_changed=False):
    """Which flags are on for one policy version. Pure function: same input, same flags."""
    live = [rule for rule in rules if rule.review.status != RuleReviewStatus.REJECTED]
    return compute_flags_from_facts(
        open_unresolved=open_unresolved,
        coverage_incomplete=coverage_incomplete,
        needs_validator=any(rule.evaluation.needs_validator for rule in live),
        pending_review=any(rule.review.status == RuleReviewStatus.PROPOSED for rule in rules),
        severity_missing=any(rule.review.severity is None or rule.review.mandatory is None for rule in live),
        source_changed=source_changed,
    )
