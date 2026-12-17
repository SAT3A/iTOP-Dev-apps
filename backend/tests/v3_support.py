"""Synthetic, offline support for FULL_DOCUMENT_V3 tests. Does not import database or AWS SDK modules."""
import json
import re
from dataclasses import dataclass

from app.policy.bedrock.extractor import BedrockCallError


@dataclass
class FakeConfig:
    models: tuple = ("fake-primary", "fake-fallback")

    def chain(self, role):
        return list(self.models)


@dataclass
class FakeSettings:
    max_calls: int = 100
    deadline_seconds: int = 0
    max_output_tokens: int = 16000
    context_window_tokens: int = 100000
    max_feedback_retries: int = 2
    max_transient_attempts: int = 2
    backoff_base: float = 0
    backoff_cap: float = 0
    circuit_breaker: bool = False


def reply_json(value, stop_reason="end_turn", input_tokens=7, output_tokens=5):
    return {"text": json.dumps(value, ensure_ascii=False), "stop_reason": stop_reason,
            "input_tokens": input_tokens, "output_tokens": output_tokens}


def scan_answer(candidates=(), summary="Dokumen sintetis."):
    return {"schema_version": "3.0", "document_summary": summary, "scope_notes": [],
            "rules": list(candidates), "review_questions": []}


def candidate(key, requirement, anchor, section="sec-0", *, obligation="MUST", subject="TICKET_STATE", scope="", exception=""):
    return {"candidate_key": key, "requirement": requirement, "obligation": obligation, "subject_hint": subject,
            "source_refs": [{"section_id": section, "anchor_hint": anchor}], "scope_text": scope,
            "exception_text": exception, "notes_for_admin": ""}


def enrich_item(key, *, criteria=True, condition=None, evaluation="SEMANTIC", validator="", params="", needs=False):
    item = {"candidate_key": key, "subject": "TICKET_STATE", "evaluation_type": evaluation,
        "validator_name": validator, "params_json": params, "needs_validator": needs,
        "conditions": [condition] if condition else [], "evidence_keys": ["public_log"],
        "pass_when": ["Catatan memuat status yang ditetapkan."] if criteria else [],
        "fail_when": ["Catatan tidak memuat status yang ditetapkan."] if criteria else [],
        "unknown_when": ["Catatan tidak tersedia."] if criteria else []}
    return item


def enrich_answer(items):
    return {"schema_version": "3.0", "items": list(items)}


def completeness_answer(findings=()):
    return {"schema_version": "3.0", "findings": list(findings)}


class FakeBedrockClient:
    """Each script element can be a reply, exception or callable(call_record) -> reply."""

    def __init__(self, script=(), defaults=None):
        self.script = list(script)
        self.defaults = dict(defaults or {})
        self.calls = []

    def converse(self, model_id, system, messages, schema_text, schema_name, description, max_tokens=None):
        record = {"model": model_id, "system": system, "prompt": messages[0]["text"], "schema": schema_text,
                  "schema_name": schema_name, "description": description, "max_tokens": max_tokens}
        self.calls.append(record)
        item = self.script.pop(0) if self.script else self.defaults.get(schema_name)
        if isinstance(item, Exception):
            raise item
        if callable(item):
            item = item(record)
        if isinstance(item, dict) and "text" in item:
            return item
        if item is None:
            item = self.default(record)
        return reply_json(item)

    @staticmethod
    def default(record):
        name = record["schema_name"]
        if name == "full_document_v3_scan":
            return scan_answer()
        if name == "full_document_v3_enrich":
            match = re.search(r"<candidates>(.*?)</candidates>", record["prompt"], re.S)
            rows = json.loads(match.group(1)) if match else []
            return enrich_answer(enrich_item(row["candidate_key"]) for row in rows)
        if name == "full_document_v3_completeness":
            return completeness_answer()
        raise AssertionError("schema tak dikenal: " + name)


def bedrock_error(kind="transient", code="ThrottlingException", message="synthetic failure"):
    return BedrockCallError(kind, code, message)


def db_source_refs_valid(refs, section, line_start, line_end, source_quote):
    """Python analogue of migration 0006 policy_source_refs_valid for tests."""
    if not isinstance(refs, list):
        return False
    if not refs:
        return True
    primaries = 0
    for row in refs:
        if not isinstance(row, dict) or row.get("role") not in {"PRIMARY", "SUPPORT", "CONTEXT"}:
            return False
        if any(not str(row.get(k, "")).strip() for k in ("section_id", "exact_quote", "quote_hash", "source_hash")):
            return False
        if type(row.get("line_start")) is not int or type(row.get("line_end")) is not int:
            return False
        if row["line_start"] < 1 or row["line_end"] < row["line_start"]:
            return False
        if row["role"] == "PRIMARY":
            primaries += 1
            if (row["section_id"], row["line_start"], row["line_end"], row["exact_quote"]) != (
                    section, line_start, line_end, source_quote):
                return False
    return primaries == 1
