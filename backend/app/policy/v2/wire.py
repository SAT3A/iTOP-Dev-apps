"""Wire DTOs of compiler V2 (schema_version "2.0"): one small contract per stage.

CLASSIFY  {"schema_version","items":[{unit_id,label,reason_code}]}
EXTRACT   {"schema_version","rules":[...],"unresolved":[...]}              atomic rules that point at unit ids
ENRICH    {"schema_version", local_key, evaluation..., conditions[], ...}   one accepted rule at a time
OMISSION  {"schema_version","findings":[{unit_id,finding_kind,candidate_keys,description}]}

The JSON schemas below are written by hand and are what Bedrock sees (structured output). They are NOT derived from the
domain models and they do not shrink the contract: every object is flat and closed (additionalProperties false), every
enum is small, "not applicable" is an empty array / empty string / a sentinel enum value, and there are no optional or
union-typed properties, so the schemas stay far below Bedrock's limits (12 optional properties, 16 unions).

The Pydantic models are the strict side. They validate ONE ITEM at a time, so one bad item never rejects its siblings:
bounds, enums and patterns here; references (unit ids, anchors, batch membership) in app/policy/v2/units_check.py.
"""
import json
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field, ValidationError

SCHEMA_VERSION_V2 = "2.0"
UNIT_ID_PATTERN = r"^U\d{6,}$"
KEY_MAX_CHARS = 200            # the model's local_key is only a handle: the backend normalises it (app.policy.v2.units_check.normalize_key)
ANCHOR_MAX_CHARS = 2000


class Label(StrEnum):
    REQUIREMENT = "REQUIREMENT"
    MIXED = "MIXED"
    CONTEXT = "CONTEXT"
    NON_REQUIREMENT = "NON_REQUIREMENT"
    UNCERTAIN = "UNCERTAIN"


class ReasonCode(StrEnum):
    OBLIGATION = "OBLIGATION"
    PROHIBITION = "PROHIBITION"
    CONDITIONAL = "CONDITIONAL"
    DEFINITION = "DEFINITION"
    EXAMPLE = "EXAMPLE"
    TEMPLATE = "TEMPLATE"
    INTRODUCTION = "INTRODUCTION"
    REFERENCE = "REFERENCE"
    SCOPE = "SCOPE"            # lists what the document/section covers; does not exempt a unit (see the prompt)
    PURPOSE = "PURPOSE"        # a statement of purpose/goal; does not exempt a unit
    OTHER = "OTHER"


class BasisKind(StrEnum):
    SELF = "SELF"
    PARENT_LIST_INTRO = "PARENT_LIST_INTRO"
    HEADING = "HEADING"
    SECTION_INTRO = "SECTION_INTRO"


class Obligation(StrEnum):
    MUST = "MUST"
    MUST_NOT = "MUST_NOT"
    SHOULD = "SHOULD"
    MAY = "MAY"


class Subject(StrEnum):
    TICKET_STATE = "TICKET_STATE"
    JOURNAL_ENTRY = "JOURNAL_ENTRY"
    STATUS_TRANSITION = "STATUS_TRANSITION"


class UnresolvedKind(StrEnum):
    AMBIGUITY = "AMBIGUITY"
    CONFLICT = "CONFLICT"
    UNRESOLVED_REFERENCE = "UNRESOLVED_REFERENCE"


class EvaluationType(StrEnum):
    DETERMINISTIC = "DETERMINISTIC"
    SEMANTIC = "SEMANTIC"
    HYBRID = "HYBRID"


class ConditionKind(StrEnum):
    FIELD = "FIELD"
    SEMANTIC = "SEMANTIC"


class ConditionOp(StrEnum):
    NONE = "NONE"
    IN = "IN"
    NOT_IN = "NOT_IN"


class SeverityProposal(StrEnum):
    NONE = "NONE"
    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"
    CRITICAL = "CRITICAL"


class MandatoryProposal(StrEnum):
    UNSPECIFIED = "UNSPECIFIED"
    TRUE = "TRUE"
    FALSE = "FALSE"


class FindingKind(StrEnum):
    MISSING_RULE = "MISSING_RULE"
    PARTIAL_RULE = "PARTIAL_RULE"
    WRONG_CLASSIFICATION = "WRONG_CLASSIFICATION"
    UNSUPPORTED_RULE = "UNSUPPORTED_RULE"
    CONFLICT = "CONFLICT"
    SCOPE_LOSS = "SCOPE_LOSS"


# ------------------------------------------------------------- item models

class _Item(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class ClassifyItem(_Item):
    unit_id: str = Field(pattern=UNIT_ID_PATTERN)
    label: Label
    reason_code: ReasonCode


class PrimaryLink(_Item):
    unit_id: str = Field(pattern=UNIT_ID_PATTERN)
    anchor: str = Field(min_length=3, max_length=ANCHOR_MAX_CHARS)


class ExtractRule(_Item):
    local_key: str = Field(min_length=1, max_length=KEY_MAX_CHARS)
    primary: list[PrimaryLink] = Field(min_length=1, max_length=5)
    support_unit_ids: list[str] = Field(max_length=10)
    requirement: str = Field(min_length=3, max_length=500)
    obligation: Obligation
    subject: Subject
    scope_text: str = Field(max_length=500)
    exception_text: str = Field(max_length=500)


class ExtractUnresolved(_Item):
    unit_ids: list[str] = Field(min_length=1, max_length=10)
    kind: UnresolvedKind
    description: str = Field(min_length=3, max_length=1000)


class EnrichCondition(_Item):
    kind: ConditionKind
    field: str = Field(max_length=100)
    op: ConditionOp
    values: list[str] = Field(max_length=50)
    description: str = Field(max_length=500)
    basis_unit_id: str = Field(pattern=UNIT_ID_PATTERN)


class EnrichResult(_Item):
    rule_ref: str = Field(pattern=r"^E[1-8]$")
    primary_unit_id: str = Field(pattern=UNIT_ID_PATTERN)
    local_key: str = Field(min_length=1, max_length=KEY_MAX_CHARS)
    evaluation_type: EvaluationType
    validator_name: str = Field(max_length=100)
    params_json: str = Field(max_length=2000)
    needs_validator: bool
    conditions: list[EnrichCondition] = Field(max_length=10)
    evidence_keys: list[str] = Field(min_length=1, max_length=10)
    pass_when: list[str] = Field(min_length=1, max_length=10)
    fail_when: list[str] = Field(min_length=1, max_length=10)
    unknown_when: list[str] = Field(max_length=10)
    severity: SeverityProposal
    mandatory: MandatoryProposal
    weight: int = Field(ge=0, le=100)
    proposal_basis_unit_id: str = Field(max_length=20)


class OmissionItem(_Item):
    unit_id: str = Field(pattern=UNIT_ID_PATTERN)
    finding_kind: FindingKind
    candidate_keys: list[str] = Field(max_length=10)
    description: str = Field(min_length=3, max_length=500)
    basis_unit_id: str = Field(pattern=UNIT_ID_PATTERN)         # where the obligation is written: the unit or its inherited chain
    basis_kind: BasisKind
    basis_anchor: str = Field(min_length=3, max_length=ANCHOR_MAX_CHARS)


# ----------------------------------------------------------- wire schemas

def _s(**extra):
    return {"type": "string", **extra}


def _enum(enum_cls):
    return {"type": "string", "enum": [member.value for member in enum_cls]}


def _arr(items, **extra):
    return {"type": "array", "items": items, **extra}


def _obj(properties):
    return {"type": "object", "properties": properties, "required": list(properties), "additionalProperties": False}


_VERSION = {"type": "string", "enum": [SCHEMA_VERSION_V2]}

CLASSIFY_SCHEMA = _obj({
    "schema_version": _VERSION,
    "items": _arr(_obj({"unit_id": _s(), "label": _enum(Label), "reason_code": _enum(ReasonCode)})),
})

EXTRACT_SCHEMA = _obj({
    "schema_version": _VERSION,
    "rules": _arr(_obj({
        "local_key": _s(),
        "primary": _arr(_obj({"unit_id": _s(), "anchor": _s()}), minItems=1),
        "support_unit_ids": _arr(_s()),
        "requirement": _s(),
        "obligation": _enum(Obligation),
        "subject": _enum(Subject),
        "scope_text": _s(),
        "exception_text": _s(),
    })),
    "unresolved": _arr(_obj({"unit_ids": _arr(_s(), minItems=1), "kind": _enum(UnresolvedKind), "description": _s()})),
})

ENRICH_SCHEMA = _obj({
    "schema_version": _VERSION,
    "items": _arr(_obj({
        "rule_ref": _s(), "primary_unit_id": _s(), "local_key": _s(), "evaluation_type": _enum(EvaluationType),
        "validator_name": _s(), "params_json": _s(), "needs_validator": {"type": "boolean"},
        "conditions": _arr(_obj({
            "kind": _enum(ConditionKind), "field": _s(), "op": _enum(ConditionOp), "values": _arr(_s()),
            "description": _s(), "basis_unit_id": _s()})),
        "evidence_keys": _arr(_s(), minItems=1), "pass_when": _arr(_s(), minItems=1),
        "fail_when": _arr(_s(), minItems=1), "unknown_when": _arr(_s()), "severity": _enum(SeverityProposal),
        "mandatory": _enum(MandatoryProposal), "weight": {"type": "integer"}, "proposal_basis_unit_id": _s(),
    })),
})

OMISSION_SCHEMA = _obj({
    "schema_version": _VERSION,
    "findings": _arr(_obj({"unit_id": _s(), "finding_kind": _enum(FindingKind), "candidate_keys": _arr(_s()),
                           "description": _s(), "basis_unit_id": _s(), "basis_kind": _enum(BasisKind), "basis_anchor": _s()})),
})

STAGES = {
    "CLASSIFY": {"schema": CLASSIFY_SCHEMA, "name": "ClassifyOutput", "root": "items", "item": ClassifyItem},
    "EXTRACT": {"schema": EXTRACT_SCHEMA, "name": "ExtractOutput", "root": "rules", "item": ExtractRule},
    "ENRICH": {"schema": ENRICH_SCHEMA, "name": "EnrichOutput", "root": "items", "item": EnrichResult},
    "OMISSION": {"schema": OMISSION_SCHEMA, "name": "OmissionOutput", "root": "findings", "item": OmissionItem},
}


def schema_text(stage):
    return json.dumps(STAGES[stage]["schema"], separators=(",", ":"), ensure_ascii=False)


# --------------------------------------------------------------- parsing

class EnvelopeError(Exception):
    """The answer as a whole is unusable (not JSON, wrong shape, wrong version). Never salvaged."""


def parse_envelope(text):
    """JSON object of a model answer. Raises EnvelopeError. A fenced ```json block is unwrapped; nothing else is repaired."""
    body = (text or "").strip()
    if body.startswith("```"):
        body = body.strip("`")
        if body[:4].lower() == "json":
            body = body[4:]
    try:
        data = json.loads(body)
    except ValueError as error:
        raise EnvelopeError("bukan JSON yang valid: " + str(error)[:100]) from None
    if not isinstance(data, dict):
        raise EnvelopeError("bukan objek JSON")
    if data.get("schema_version") != SCHEMA_VERSION_V2:
        raise EnvelopeError(f"schema_version harus {SCHEMA_VERSION_V2}")
    return data


def validate_item(model, raw, label):
    """(item, None) or (None, short error). Pydantic detail is cut to the first problems."""
    try:
        return model.model_validate(raw), None
    except ValidationError as error:
        parts = [f"{'.'.join(str(p) for p in item['loc'])}: {item['msg']}" for item in error.errors()[:3]]
        return None, f"{label}: " + "; ".join(parts)


def split_items(data, key):
    """The raw items under `key`. Raises EnvelopeError when the key is missing or not a list."""
    items = data.get(key)
    if not isinstance(items, list):
        raise EnvelopeError(f"'{key}' harus berupa array")
    return items


EXAMPLES = {
    "CLASSIFY": {"schema_version": "2.0", "items": [
        {"unit_id": "U000042", "label": "REQUIREMENT", "reason_code": "OBLIGATION"}]},
    "EXTRACT": {"schema_version": "2.0", "rules": [{
        "local_key": "r1", "primary": [{"unit_id": "U000042", "anchor": "wajib dicatat di tiket"}],
        "support_unit_ids": ["U000041"], "requirement": "Aktivitas wajib dicatat pada tiket", "obligation": "MUST",
        "subject": "JOURNAL_ENTRY", "scope_text": "", "exception_text": ""}],
        "unresolved": [{"unit_ids": ["U000043"], "kind": "AMBIGUITY", "description": "Batas waktu tidak disebut"}]},
    "ENRICH": {"schema_version": "2.0", "items": [{"rule_ref": "E1", "primary_unit_id": "U000042",
                "local_key": "r1", "evaluation_type": "SEMANTIC", "validator_name": "",
                "params_json": "", "needs_validator": False,
               "conditions": [{"kind": "FIELD", "field": "status", "op": "IN", "values": ["pending"],
                               "description": "", "basis_unit_id": "U000041"}],
               "evidence_keys": ["public_log", "private_log"], "pass_when": ["Aktivitas tercatat sesuai ketentuan"],
               "fail_when": ["Aktivitas wajib terbukti tidak tercatat"],
               "unknown_when": ["Journal tidak tersedia atau tidak lengkap"], "severity": "NONE",
                "mandatory": "UNSPECIFIED", "weight": 0, "proposal_basis_unit_id": ""}]},
    "OMISSION": {"schema_version": "2.0", "findings": [
        {"unit_id": "U000042", "finding_kind": "PARTIAL_RULE", "candidate_keys": ["sec3_r1"],
         "description": "Kalimat memuat kewajiban kedua (siapa pelaku) yang tidak ada di rule",
         "basis_unit_id": "U000042", "basis_kind": "SELF", "basis_anchor": "siapa pelakunya"}]},
}
