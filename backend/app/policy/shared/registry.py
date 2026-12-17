"""Validator registry and PROVISIONAL catalogs.

A rule never carries code. A DETERMINISTIC or HYBRID rule names a validator from this registry and fills its
parameters; the parameters are checked against the validator's schema. An LLM cannot invent a validator: an unknown
name or invalid parameters make the rule NEEDS_VALIDATOR instead (see policy/assemble.normalize_output).

The registry lists what the compiler may reference. The audit engine (a later step) provides the implementation of
each validator. Catalog contents come from what the pilot code already reads; they are replaced by the live iTop schema
(MCP iTop-get-class-schema) once that integration exists. Do not extend them by guessing.
"""
from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.policy.shared.contract import RuleSubject


class _Params(BaseModel):
    model_config = ConfigDict(extra="forbid")


class FieldPresentParams(_Params):
    field: str = Field(min_length=1, max_length=100)


class FieldInSetParams(_Params):
    field: str = Field(min_length=1, max_length=100)
    values: list[str] = Field(min_length=1, max_length=50)


class DateOrTimeParams(_Params):
    fields: list[str] = Field(min_length=1, max_length=10)
    near_keywords: list[str] = Field(default_factory=list, max_length=20)


class JournalFieldsParams(_Params):
    marker: str = Field(min_length=1, max_length=100)
    fields: list[str] = Field(min_length=1, max_length=30)


class TimestampFormatParams(_Params):
    format: str = Field(min_length=3, max_length=100)


class PatternAbsentParams(_Params):
    pattern_set: Literal["credential"]


class ApprovalByParams(_Params):
    group: str = Field(min_length=1, max_length=200)


class AttachmentExistsParams(_Params):
    kind: str | None = Field(default=None, max_length=100)
    min_count: int = Field(default=1, ge=1, le=50)


@dataclass(frozen=True)
class ValidatorSpec:
    name: str
    description: str
    params_model: type
    subjects: tuple


_ALL = tuple(RuleSubject)
_JOURNAL = (RuleSubject.JOURNAL_ENTRY,)

VALIDATORS = {spec.name: spec for spec in (
    ValidatorSpec("field_present", "Field ticket terisi", FieldPresentParams, _ALL),
    ValidatorSpec("field_in_set", "Nilai field termasuk himpunan yang diizinkan", FieldInSetParams, _ALL),
    ValidatorSpec("date_or_time_mentioned",
                  "Tanggal atau jam tercantum eksplisit dekat kata kunci tertentu", DateOrTimeParams, _ALL),
    ValidatorSpec("journal_contains_fields",
                  "Entri journal dengan penanda tertentu memuat semua field wajib", JournalFieldsParams, _JOURNAL),
    ValidatorSpec("timestamp_format", "Penanda waktu entri memakai format yang ditetapkan",
                  TimestampFormatParams, _JOURNAL),
    ValidatorSpec("pattern_absent", "Tidak ada pola terlarang (mis. credential) pada teks", PatternAbsentParams, _ALL),
    ValidatorSpec("approval_by", "Persetujuan dari grup tertentu tercatat", ApprovalByParams, _ALL),
    ValidatorSpec("attachment_exists", "Lampiran tersedia", AttachmentExistsParams, (RuleSubject.TICKET_STATE,)),
)}

# PROVISIONAL: only what the pilot already reads from iTop.
CONDITION_FIELDS = {
    "finalclass": "Kelas ticket iTop (mis. UserRequest)",
    "status": "Status ticket: new, assigned, pending, resolved, closed",
}
EVIDENCE_SOURCES = {
    "title": "Judul ticket",
    "pending_reason": "Alasan pending",
    "public_log": "Journal publik",
    "private_log": "Journal privat",
}
TICKET_STATUSES = ("new", "assigned", "pending", "resolved", "closed")


def validate_validator(name, params):
    """Error messages (empty list = valid)."""
    spec = VALIDATORS.get(name)
    if spec is None:
        return [f"Validator '{name}' tidak terdaftar"]
    try:
        spec.params_model.model_validate(params or {})
    except ValidationError as error:
        return [f"{'.'.join(str(part) for part in item['loc'])}: {item['msg']}" for item in error.errors()]
    return []


def catalog():
    """Everything the UI needs to offer valid choices."""
    return {
        "validators": [{
            "name": spec.name, "description": spec.description,
            "subjects": [subject.value for subject in spec.subjects],
            "params_schema": spec.params_model.model_json_schema(),
        } for spec in VALIDATORS.values()],
        "condition_fields": CONDITION_FIELDS,
        "evidence_sources": EVIDENCE_SOURCES,
        "provisional": True,
    }
