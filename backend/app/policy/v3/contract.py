"""Pure wire and domain contract for a FULL_DOCUMENT_V3 scan."""
import json
import re
from dataclasses import dataclass
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

SCHEMA_VERSION_V3 = "3.0"
REQUIREMENT_MIN_CHARS = 3
REQUIREMENT_MAX_CHARS = 500


class Obligation(StrEnum):
    MUST = "MUST"
    MUST_NOT = "MUST_NOT"
    SHOULD = "SHOULD"
    MAY = "MAY"


class SubjectHint(StrEnum):
    TICKET_STATE = "TICKET_STATE"
    JOURNAL_ENTRY = "JOURNAL_ENTRY"
    STATUS_TRANSITION = "STATUS_TRANSITION"
    EMPTY = ""


class QuestionKind(StrEnum):
    AMBIGUITY = "AMBIGUITY"
    CONFLICT = "CONFLICT"
    UNREADABLE_ASSET = "UNREADABLE_ASSET"
    UNRESOLVED_REFERENCE = "UNRESOLVED_REFERENCE"


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class SourceRefHint(_StrictModel):
    section_id: str = Field(min_length=1, max_length=80)
    anchor_hint: str = Field(min_length=1, max_length=2000)


class ScanRule(_StrictModel):
    candidate_key: str = Field(min_length=1, max_length=100)
    requirement: str = Field(min_length=REQUIREMENT_MIN_CHARS, max_length=REQUIREMENT_MAX_CHARS)
    obligation: Obligation
    subject_hint: SubjectHint
    source_refs: list[SourceRefHint]
    scope_text: str = Field(max_length=1000)
    exception_text: str = Field(max_length=1000)
    notes_for_admin: str = Field(max_length=1000)


class ReviewQuestion(_StrictModel):
    kind: QuestionKind
    section_id: str
    description: str = Field(min_length=1, max_length=1000)


class ScanOutput(_StrictModel):
    schema_version: str
    document_summary: str = Field(max_length=2000)
    scope_notes: list[str]
    rules: list[ScanRule]
    review_questions: list[ReviewQuestion]

    @field_validator("schema_version")
    @classmethod
    def validate_version(cls, value):
        if value != SCHEMA_VERSION_V3:
            raise ValueError(f"schema_version harus {SCHEMA_VERSION_V3}")
        return value

    @model_validator(mode="after")
    def candidate_keys_are_unique(self):
        keys = [rule.candidate_key for rule in self.rules]
        if len(keys) != len(set(keys)):
            raise ValueError("candidate_key harus unik")
        return self


def _s():
    return {"type": "string"}


def _arr(items):
    return {"type": "array", "items": items}


def _obj(properties):
    return {"type": "object", "properties": properties, "required": list(properties),
            "additionalProperties": False}


def _enum(*values):
    return {"type": "string", "enum": list(values)}


_SOURCE_REF_SCHEMA = _obj({"section_id": _s(), "anchor_hint": _s()})
_RULE_SCHEMA = _obj({
    "candidate_key": _s(), "requirement": _s(), "obligation": _enum("MUST", "MUST_NOT", "SHOULD", "MAY"),
    "subject_hint": _enum("TICKET_STATE", "JOURNAL_ENTRY", "STATUS_TRANSITION", ""),
    "source_refs": _arr(_SOURCE_REF_SCHEMA), "scope_text": _s(), "exception_text": _s(), "notes_for_admin": _s(),
})
_QUESTION_SCHEMA = _obj({"kind": _enum("AMBIGUITY", "CONFLICT", "UNREADABLE_ASSET", "UNRESOLVED_REFERENCE"),
                          "section_id": _s(), "description": _s()})
_SCAN_SCHEMA = _obj({"schema_version": _enum(SCHEMA_VERSION_V3), "document_summary": _s(), "scope_notes": _arr(_s()),
                     "rules": _arr(_RULE_SCHEMA), "review_questions": _arr(_QUESTION_SCHEMA)})


def scan_wire_schema():
    """Return Bedrock-shaped JSON schema (all required, closed, no domain constraints)."""
    return json.dumps(_SCAN_SCHEMA, ensure_ascii=False, separators=(",", ":"))


class ScanParseError(ValueError):
    """The response envelope is not complete, valid JSON, or has an unusable top-level shape."""


@dataclass(frozen=True)
class ScanParseResult:
    schema_version: str
    document_summary: str
    scope_notes: list[str]
    accepted: list[ScanRule]
    rejected: list[dict]
    review_questions: list[ReviewQuestion]
    rejected_questions: list[dict]


_FENCE = re.compile(r"^```(?:json)?\s*\r?\n(.*?)\r?\n```\s*$", re.IGNORECASE | re.DOTALL)


def _unwrap(text):
    body = (text or "").strip()
    match = _FENCE.fullmatch(body)
    return match.group(1) if match else body


def _short_validation_error(error):
    details = error.errors()[:3]
    return "; ".join(f"{'.'.join(str(part) for part in item['loc'])}: {item['msg']}" for item in details)


def parse_scan(text):
    """Parse a complete response; invalid rules/questions are isolated in their respective rejection lists."""
    try:
        data = json.loads(_unwrap(text))
    except (TypeError, json.JSONDecodeError) as error:
        detail = str(error)[:140]
        raise ScanParseError("JSON scan tidak valid atau terpotong: " + detail) from None
    if not isinstance(data, dict):
        raise ScanParseError("hasil scan harus berupa objek JSON")

    # Validate the shared envelope without rules, then validate each rule on its own.
    envelope = dict(data)
    raw_rules = envelope.pop("rules", None)
    raw_questions = envelope.pop("review_questions", None)
    try:
        if not isinstance(raw_rules, list):
            raise ScanParseError("'rules' harus berupa array")
        if not isinstance(raw_questions, list):
            raise ScanParseError("'review_questions' harus berupa array")
        base = ScanOutput.model_validate({**envelope, "rules": [], "review_questions": []})
    except ValidationError as error:
        raise ScanParseError("envelope scan tidak valid: " + _short_validation_error(error)) from None
    accepted, rejected, seen = [], [], set()
    for index, raw in enumerate(raw_rules):
        key = raw.get("candidate_key", "") if isinstance(raw, dict) else ""
        try:
            item = ScanRule.model_validate(raw)
            if item.candidate_key in seen:
                raise ValueError("candidate_key duplikat")
            seen.add(item.candidate_key)
            accepted.append(item)
        except (ValidationError, ValueError) as error:
            reason = _short_validation_error(error) if isinstance(error, ValidationError) else str(error)
            rejected.append({"index": index, "candidate_key": key if isinstance(key, str) else "", "reason": reason[:300]})
    review_questions, rejected_questions = [], []
    for index, raw in enumerate(raw_questions):
        try:
            review_questions.append(ReviewQuestion.model_validate(raw))
        except ValidationError as error:
            rejected_questions.append({"index": index, "reason": _short_validation_error(error)[:300]})
    return ScanParseResult(base.schema_version, base.document_summary, base.scope_notes, accepted, rejected,
                           review_questions, rejected_questions)


def salvage_closed_rules(text):
    """Extract only syntactically complete JSON objects directly inside a `rules` array.

    This is intentionally not a general JSON repairer: it never closes an object, guesses a delimiter, or inspects rules
    inside strings/nested properties. Callers must restrict use to a Bedrock `max_tokens` response and validate each item
    against ``ScanRule`` before using it.
    """
    body = (text or "").strip()
    if body.startswith("```json"):
        body = body[len("```json"):].lstrip("\r\n")
    elif body.startswith("```"):
        body = body[3:].lstrip("\r\n")
    decoder = json.JSONDecoder()

    def whitespace(index):
        while index < len(body) and body[index].isspace():
            index += 1
        return index

    def value_end(index):
        index = whitespace(index)
        if index >= len(body):
            return None
        if body[index] == '"':
            try:
                _, end = decoder.raw_decode(body, index)
                return end
            except json.JSONDecodeError:
                return None
        if body[index] in "[{":
            opening = body[index]
            closing = "]" if opening == "[" else "}"
            stack = [closing]
            in_string = escaped = False
            cursor = index + 1
            while cursor < len(body):
                char = body[cursor]
                if in_string:
                    if escaped:
                        escaped = False
                    elif char == "\\":
                        escaped = True
                    elif char == '"':
                        in_string = False
                elif char == '"':
                    in_string = True
                elif char == "[":
                    stack.append("]")
                elif char == "{":
                    stack.append("}")
                elif char in "]}":
                    if not stack or char != stack[-1]:
                        return None
                    stack.pop()
                    if not stack:
                        return cursor + 1
                cursor += 1
            return None
        cursor = index
        while cursor < len(body) and body[cursor] not in ",}]":
            cursor += 1
        return cursor if cursor > index else None

    # Walk only root object properties, so a "rules" string in summary/source data is not mistaken for the array.
    cursor = whitespace(0)
    if cursor >= len(body) or body[cursor] != "{":
        return []
    cursor = whitespace(cursor + 1)
    rules_start = None
    while cursor < len(body):
        if body[cursor] == "}":
            break
        try:
            key, after_key = decoder.raw_decode(body, cursor)
        except json.JSONDecodeError:
            return []
        if not isinstance(key, str):
            return []
        cursor = whitespace(after_key)
        if cursor >= len(body) or body[cursor] != ":":
            return []
        cursor = whitespace(cursor + 1)
        if key == "rules":
            if cursor < len(body) and body[cursor] == "[":
                rules_start = cursor + 1
            break
        end = value_end(cursor)
        if end is None:
            return []
        cursor = whitespace(end)
        if cursor < len(body) and body[cursor] == ",":
            cursor = whitespace(cursor + 1)
            continue
        return []
    if rules_start is None:
        return []

    rules, cursor = [], rules_start
    while cursor < len(body):
        cursor = whitespace(cursor)
        if cursor >= len(body) or body[cursor] == "]":
            break
        if body[cursor] == ",":
            cursor += 1
            continue
        if body[cursor] == "{":
            start, depth = cursor, 0
            in_string = escaped = False
            while cursor < len(body):
                char = body[cursor]
                if in_string:
                    if escaped:
                        escaped = False
                    elif char == "\\":
                        escaped = True
                    elif char == '"':
                        in_string = False
                elif char == '"':
                    in_string = True
                elif char == "{":
                    depth += 1
                elif char == "}":
                    depth -= 1
                    if depth == 0:
                        cursor += 1
                        try:
                            value = json.loads(body[start:cursor])
                        except (TypeError, json.JSONDecodeError):
                            value = None
                        if isinstance(value, dict):
                            rules.append(value)
                        break
                cursor += 1
            if depth != 0 or in_string:
                break
            continue
        end = value_end(cursor)
        if end is None or end <= cursor:
            break
        cursor = end
        cursor = whitespace(cursor)
        if cursor < len(body) and body[cursor] not in ",]":
            break
    return rules
