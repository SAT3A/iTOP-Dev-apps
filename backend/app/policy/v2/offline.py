"""Offline stand-in for the Bedrock client in compiler V2. NOT an LLM: a deterministic, keyword based "model".

It reads the same prompts the real model would get (the JSON inside <units> / <rule>), answers with valid V2 wire JSON that
refers to unit ids, and records every call. Used by python -m app.cli.diagnose_compile (default mode, no network) and by the tests, which
override single stages to simulate bad answers. Nothing here calls AWS.
"""
import json
import re

from app.policy.shared.units import has_obligation_cue
from app.policy.shared.batching import estimate_tokens

PROHIBITION = re.compile(r"\b(dilarang|tidak boleh|tidak diperbolehkan|jangan|must not|shall not|prohibited)\b", re.I)
SHOULD = re.compile(r"\b(sebaiknya|disarankan|should)\b", re.I)
JOURNAL = re.compile(r"\b(journal|catatan|log)\b", re.I)
TAG = re.compile(r"<(units|rule|rules|recorded_rules)>\n(.*?)\n</\1>", re.S)


def sections_of(prompt):
    return {name: json.loads(body) for name, body in TAG.findall(prompt)}


def anchor_of(text, words=6):
    return " ".join(text.split()[:words])


def default_classify(payload, rule=None):
    items = []
    for unit in payload["units"]["targets"]:
        text = unit["text"]
        if has_obligation_cue(text):
            code = "PROHIBITION" if PROHIBITION.search(text) else "OBLIGATION"
            items.append({"unit_id": unit["unit_id"], "label": "REQUIREMENT", "reason_code": code})
        elif unit["kind"] in ("code", "html"):
            items.append({"unit_id": unit["unit_id"], "label": "NON_REQUIREMENT", "reason_code": "EXAMPLE"})
        elif text.rstrip().endswith(":"):
            items.append({"unit_id": unit["unit_id"], "label": "CONTEXT", "reason_code": "INTRODUCTION"})
        else:
            items.append({"unit_id": unit["unit_id"], "label": "NON_REQUIREMENT", "reason_code": "OTHER"})
    return {"schema_version": "2.0", "items": items}


def default_extract(payload, rule=None):
    rules = []
    for number, unit in enumerate(payload["units"]["targets"], 1):
        text = " ".join(unit["text"].split())
        obligation = "MUST_NOT" if PROHIBITION.search(text) else "SHOULD" if SHOULD.search(text) else "MUST"
        rules.append({
            "local_key": f"r{number}", "primary": [{"unit_id": unit["unit_id"], "anchor": anchor_of(text)}],
            "support_unit_ids": [], "requirement": text[:200], "obligation": obligation,
            "subject": "JOURNAL_ENTRY" if JOURNAL.search(text) else "TICKET_STATE", "scope_text": "", "exception_text": ""})
    return {"schema_version": "2.0", "rules": rules, "unresolved": []}


def default_enrich(payload, rule=None):
    return {"schema_version": "2.0", "items": [{
        "rule_ref": info["rule_ref"], "primary_unit_id": info["primary_unit_id"],
        "local_key": info["local_key"], "evaluation_type": "SEMANTIC", "validator_name": "",
        "params_json": "", "needs_validator": False, "conditions": [], "evidence_keys": ["public_log", "private_log"],
        "pass_when": [f"Ticket memenuhi: {info['requirement'][:150]}"],
        "fail_when": [f"Ticket tidak memenuhi: {info['requirement'][:150]}"],
        "unknown_when": ["Journal tidak tersedia atau tidak lengkap"], "severity": "NONE", "mandatory": "UNSPECIFIED",
        "weight": 0, "proposal_basis_unit_id": ""} for info in payload["rules"]]}


def default_omission(payload, rule=None):
    findings = []
    for unit in payload["units"]["targets"]:
        if unit.get("state") in ("NON_REQUIREMENT_PROPOSED", "CONTEXT_LINKED") and has_obligation_cue(unit["text"]):
            findings.append({"unit_id": unit["unit_id"], "finding_kind": "WRONG_CLASSIFICATION", "candidate_keys": [],
                             "description": "Memuat kata kewajiban tetapi diusulkan bukan requirement",
                             "basis_unit_id": unit["unit_id"], "basis_kind": "SELF", "basis_anchor": anchor_of(unit["text"], 8)})
    return {"schema_version": "2.0", "findings": findings}


DEFAULTS = {"ClassifyOutput": default_classify, "ExtractOutput": default_extract, "EnrichOutput": default_enrich,
            "OmissionOutput": default_omission}


def reply(text, stop="end_turn", tokens=None):
    return {"text": text, "input_tokens": tokens[0] if tokens else 0, "output_tokens": tokens[1] if tokens else 0,
            "stop_reason": stop}


class OfflineV2Client:
    """converse() like BedrockRuntimeClient. `script`: optional list of items consumed one per call; an item is a ready reply
    dict, an Exception to raise, a callable(payload) -> answer dict, or None for the default answer.
    `overrides`: {schema_name: callable(payload) -> answer dict} replacing a stage for every call."""

    def __init__(self, overrides=None, script=None):
        self.overrides, self.script, self.calls = dict(overrides or {}), list(script or []), []

    def converse(self, model_id, system, messages, schema_text, schema_name, description, max_tokens=None):
        prompt = messages[0]["text"]
        self.calls.append({"model": model_id, "system": system, "prompt": prompt, "schema": schema_text,
                           "schema_name": schema_name, "max_tokens": max_tokens})
        item = self.script.pop(0) if self.script else None
        if isinstance(item, Exception):
            raise item
        if isinstance(item, dict) and "text" in item:
            return item
        payload = sections_of(prompt)
        payload["units"] = payload.get("units", {"targets": [], "context": []})
        maker = item if callable(item) else self.overrides.get(schema_name) or DEFAULTS[schema_name]
        answer = maker(payload)
        text = answer if isinstance(answer, str) else json.dumps(answer, ensure_ascii=False)
        return reply(text, tokens=(estimate_tokens(prompt), estimate_tokens(text)))
