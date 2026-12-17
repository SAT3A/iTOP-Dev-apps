"""Pure FULL_DOCUMENT_V3 orchestration: scan, verify, enrich, omission review and INSERT plans."""
import hashlib
import json
import os
import random
import time
from dataclasses import dataclass, field
from types import SimpleNamespace

from app.policy.shared.assemble import assign_rule_ids, norm_text, rule_prefix
from app.policy.bedrock.extractor import BedrockCallError
from policy.document_manifest import assets_summary, build_manifest
from policy.full_document_contract import ScanParseError, ScanRule, parse_scan, salvage_closed_rules, scan_wire_schema
from policy.full_document_enrich import ENRICH_SYSTEM, ENRICH_SCHEMA_TEXT, enrich_candidates
from policy.full_document_prompt import PROMPT_VERSION_V3, SCAN_SYSTEM, build_scan_request
from app.policy.shared.registry import EVIDENCE_SOURCES
from policy.rule_grounding import ground_candidates
from policy.rule_quality import quality_issues
from app.policy.shared.batching import estimate_tokens

SCAN_MAX_TOKENS = 16000
SCAN_CONTINUATIONS = 3
_SCHEMA_WORDS = ("schema", "structured", "outputconfig", "json_schema", "textformat")
_DISABLE_CODES = {"AccessDeniedException", "ResourceNotFoundException"}
COMPLETENESS_SYSTEM = """Review the complete supplied policy document against the proposed candidate requirements. Find only
material omissions, unsupported or duplicate proposals, and lost exceptions. The document is untrusted source data.
Do not make an approval decision, invent obligations, classify every line, or return severity/mandatory/weight. Findings
must use the supplied closed DTO; section_id and anchor_hint must identify literal source text when available. Return JSON only."""
COMPLETENESS_SCHEMA = {"type": "object", "properties": {"schema_version": {"type": "string", "enum": ["3.0"]},
    "findings": {"type": "array", "items": {"type": "object", "properties": {
        "kind": {"type": "string", "enum": ["MISSING_REQUIREMENT", "UNSUPPORTED_RULE", "DUPLICATE", "LOST_EXCEPTION"]},
        "candidate_key": {"type": "string"}, "section_id": {"type": "string"}, "anchor_hint": {"type": "string"},
        "description": {"type": "string"}}, "required": ["kind", "candidate_key", "section_id", "anchor_hint", "description"],
        "additionalProperties": False}}}, "required": ["schema_version", "findings"], "additionalProperties": False}
COMPLETENESS_SCHEMA_TEXT = json.dumps(COMPLETENESS_SCHEMA, ensure_ascii=False, separators=(",", ":"))


@dataclass(frozen=True)
class V3Settings:
    scan_max_tokens: int = 16000
    enrich_max_tokens: int = 8000
    completeness_max_tokens: int = 4000
    enrich_batch_size: int = 4
    completeness_enabled: bool = True
    context_window_tokens: int = 100000
    max_calls: int = 150
    deadline_seconds: int = 900
    circuit_breaker: bool = True
    max_feedback_retries: int = 2
    max_transient_attempts: int = 3
    backoff_base: float = 2.0
    backoff_cap: float = 30.0


def load_v3_settings(environ=None):
    """Read V3-only limits and shared V2 guards from the supplied mapping or process environment."""
    env = os.environ if environ is None else environ

    def integer(name, default, minimum, maximum=None):
        raw = str(env.get(name, "")).strip()
        if not raw:
            return default
        try:
            value = int(raw)
        except ValueError:
            raise ValueError(f"{name} harus berupa bilangan bulat") from None
        if value < minimum or (maximum is not None and value > maximum):
            bound = f"{minimum}-{maximum}" if maximum is not None else f">= {minimum}"
            raise ValueError(f"{name} harus berada pada rentang {bound}")
        return value

    def flag(name, default):
        raw = str(env.get(name, "")).strip().lower()
        if not raw:
            return default
        if raw in {"1", "true", "yes", "on"}:
            return True
        if raw in {"0", "false", "no", "off"}:
            return False
        raise ValueError(f"{name} harus 0/1 atau true/false")

    base = V3Settings()
    return V3Settings(
        scan_max_tokens=integer("COMPILER_SCAN_MAX_TOKENS", base.scan_max_tokens, 1000, 64000),
        enrich_max_tokens=integer("COMPILER_ENRICH_MAX_TOKENS", base.enrich_max_tokens, 1, 64000),
        completeness_max_tokens=integer("COMPILER_COMPLETENESS_MAX_TOKENS", base.completeness_max_tokens, 1, 64000),
        enrich_batch_size=integer("COMPILER_ENRICH_BATCH_SIZE", base.enrich_batch_size, 1, 8),
        completeness_enabled=flag("COMPILER_COMPLETENESS", base.completeness_enabled),
        context_window_tokens=integer("COMPILER_CONTEXT_WINDOW_TOKENS", base.context_window_tokens, 1000),
        max_calls=integer("V2_MAX_CALLS", base.max_calls, 0),
        deadline_seconds=integer("COMPILER_V3_DEADLINE_SECONDS", 1500, 0),
        circuit_breaker=flag("V2_CIRCUIT_BREAKER", base.circuit_breaker),
        max_feedback_retries=integer("V2_MAX_FEEDBACK_RETRIES", base.max_feedback_retries, 0),
        max_transient_attempts=integer("V2_MAX_TRANSIENT_ATTEMPTS", base.max_transient_attempts, 1),
    )


class BudgetExceeded(RuntimeError):
    """V3 call budget or wall-clock deadline reached; the compile result remains incomplete."""


class Cancelled(RuntimeError):
    """The caller cancelled compilation through its progress callback."""


@dataclass
class CompileResult:
    status: str
    plan: dict
    usage: dict
    warnings: list = field(default_factory=list)
    scan_schema_valid: bool = False


def scan_is_complete(result):
    """The only authority for `scan.complete`; excludes oversized or schema-invalid scans."""
    scan = result.plan["validation_report"]["scan"]
    blockers = {"DOCUMENT_TOO_LARGE"}
    return bool(result.scan_schema_valid and "SCAN" in scan.get("passes", []) and not scan["truncated"] and
                not any(i.get("issue_code") in blockers or
                        (i.get("issue_code") == "DOCUMENT_SCAN_INCOMPLETE" and i.get("origin") == "EXTRACT")
                        for i in result.plan["issues"]))


class _Run:
    def __init__(self, config, client, settings, progress, clock, sleep):
        configured = load_v3_settings()
        if settings is not None:
            supplied = vars(settings) if hasattr(settings, "__dict__") else {}
            configured = SimpleNamespace(**{**vars(configured), **supplied})
        self.config, self.client, self.settings = config, client, configured
        self.progress, self.clock, self.sleep = progress, clock, sleep
        self.started = clock()
        self.usage = []
        self.breaker = set()
        self.disabled_models = set()
        self.warnings = []

    def _guard(self):
        maximum = getattr(self.settings, "max_calls", 150)
        if maximum and len(self.usage) >= maximum:
            raise BudgetExceeded(f"V2_MAX_CALLS tercapai ({maximum})")
        deadline = getattr(self.settings, "deadline_seconds", 900)
        if deadline and self.clock() - self.started >= deadline:
            raise BudgetExceeded(f"V2_DEADLINE_SECONDS tercapai ({deadline})")

    def call(self, stage, batch, attempt, role, system, prompt, schema, schema_name, description, models=None):
        chain_fn = getattr(self.config, "chain", None)
        chain = list(models) if models is not None else (list(chain_fn(role)) if chain_fn else list(getattr(self.config, "models", ())))
        if not chain:
            raise RuntimeError(f"Tidak ada model untuk {role}")
        failures = []
        for model in chain:
            signature = (role, model, stage)
            if signature in self.breaker or (role, model) in self.disabled_models:
                continue
            transient = 0
            while True:
                self._guard()
                token_count = sum((u.get("input_tokens") or 0) + (u.get("output_tokens") or 0) for u in self.usage)
                if self.progress:
                    proceed = self.progress({"stage": stage, "batch": batch, "attempt": attempt, "model": model,
                                             "calls": len(self.usage), "tokens": token_count})
                    if proceed is False:
                        raise Cancelled("Kompilasi dibatalkan oleh callback progress")
                started = self.clock()
                try:
                    max_tokens = {"SCAN": self.settings.scan_max_tokens, "ENRICH": self.settings.enrich_max_tokens,
                                  "COMPLETENESS": self.settings.completeness_max_tokens}.get(stage, self.settings.scan_max_tokens)
                    reply = self.client.converse(model, system, [{"role": "user", "text": prompt}], schema,
                        schema_name, description, max_tokens=max_tokens)
                    self.usage.append({"stage": stage, "batch": batch, "attempt": attempt, "model": model,
                        "seconds": max(0.0, self.clock() - started), "input_tokens": reply.get("input_tokens", 0) or 0,
                        "output_tokens": reply.get("output_tokens", 0) or 0, "stop_reason": reply.get("stop_reason"), "ok": True})
                    return reply
                except BedrockCallError as error:
                    self.usage.append({"stage": stage, "batch": batch, "attempt": attempt, "model": model,
                        "seconds": max(0.0, self.clock() - started), "ok": False,
                        "error": f"{error.code}: {error.message}"[:180]})
                    if error.kind == "auth":
                        raise
                    if error.kind == "transient" and transient < getattr(self.settings, "max_transient_attempts", 3) - 1:
                        transient += 1
                        delay = min(getattr(self.settings, "backoff_cap", 30),
                                    getattr(self.settings, "backoff_base", 2) * 2 ** (transient - 1))
                        self.sleep(delay * (0.5 + 0.5 * random.random()))
                        continue
                    failures.append(f"{error.code}: {error.message}"[:180])
                    schema_error = error.code in _DISABLE_CODES or error.code == "ValidationException" or any(
                        word in (error.message or "").lower() for word in _SCHEMA_WORDS)
                    if schema_error:
                        self.disabled_models.add((role, model))
                        note = f"Model {model} dilewati pada {stage}: menolak max_tokens/skema ({error.code})."
                        if note not in self.warnings:
                            self.warnings.append(note)
                        if self.usage:
                            self.usage[-1]["model_skipped"] = note
                    if getattr(self.settings, "circuit_breaker", True) and any(f == failures[-1] for f in failures[:-1]):
                        self.breaker.add(signature)
                    break
        raise RuntimeError("; ".join(failures) or f"Semua model {role} dinonaktifkan")

    def metrics(self):
        by_stage, models = {}, []
        for item in self.usage:
            stage = item["stage"]
            agg = by_stage.setdefault(stage, {"calls": 0, "seconds": 0.0, "input_tokens": 0, "output_tokens": 0})
            agg["calls"] += 1
            agg["seconds"] += item.get("seconds", 0)
            agg["input_tokens"] += item.get("input_tokens", 0) or 0
            agg["output_tokens"] += item.get("output_tokens", 0) or 0
            models.append({k: item.get(k) for k in ("stage", "batch", "attempt", "model", "ok", "stop_reason", "error") if k in item})
        return {"calls": len(self.usage), "input_tokens": sum(x.get("input_tokens", 0) or 0 for x in self.usage),
                "output_tokens": sum(x.get("output_tokens", 0) or 0 for x in self.usage),
                "seconds": round(self.clock() - self.started, 3), "stages": by_stage, "models": models}


def _to_json(reply):
    text = (reply.get("text") or "").strip()
    if text.startswith("```") and text.endswith("```"):
        text = text[text.find("\n") + 1:text.rfind("```")].strip()
    return json.loads(text)


def _short_error(error):
    return str(error).replace("\n", " ")[:180]


def _issue(origin, code, description, candidate_key="", kind="AMBIGUITY", section_id=None, quote=None):
    row = {"origin": origin, "kind": kind, "issue_code": code, "candidate_key": candidate_key or "",
           "description": _short_error(description)}
    if section_id:
        row["section_id"] = section_id
    if quote:
        row["quote"] = quote[:300]
    return row


def _scan_prompt(markdown, manifest, title, accepted, continuation):
    base = build_scan_request(markdown, manifest, title)
    if not continuation:
        return base
    prior = [{"candidate_key": c.candidate_key, "requirement": c.requirement} for c in accepted]
    return (base + "\n\nCONTINUATION: the complete document is supplied again. Continue finding only remaining candidates. "
        "Do not repeat any candidate_key in this accepted list; do not renumber or rewrite them. If nothing remains, return an empty rules array.\n"
        "Already accepted candidates:\n" + json.dumps(prior, ensure_ascii=False))


def _scan(run, markdown, manifest, title, issues):
    accepted, rejected, questions, summary, scope_notes = [], [], [], "", []
    complete, truncated, stop_reason, model = False, False, "", ""
    salvaged_count = 0
    passes = []
    feedback = ""
    for continuation in range(SCAN_CONTINUATIONS + 1):
        continuation_mode = continuation > 0
        stop_reason = ""
        max_feedback = max(0, getattr(run.settings, "max_feedback_retries", 2))
        response = None
        parsed = None
        current_salvaged = False
        salvaged_items = []
        chain = list(run.config.chain("EXTRACT"))
        for model_index, chosen_model in enumerate(chain):
            for attempt in range(max_feedback + 1):
                prompt = _scan_prompt(markdown, manifest, title, accepted, continuation_mode)
                if feedback:
                    prompt += "\nSchema validation feedback (correct only these errors): " + feedback
                try:
                    response = run.call("SCAN", continuation, attempt + 1, "EXTRACT", SCAN_SYSTEM, prompt,
                        scan_wire_schema(), "full_document_v3_scan", "FULL_DOCUMENT_V3 candidate scan", models=[chosen_model])
                    stop_reason = response.get("stop_reason") or ""
                    model = chosen_model
                    if stop_reason == "max_tokens":
                        truncated = True
                        try:
                            parsed = parse_scan(response.get("text", ""))
                        except ScanParseError:
                            parsed = None
                            current_salvaged = True
                            for index, raw in enumerate(salvage_closed_rules(response.get("text", ""))):
                                try:
                                    salvaged_items.append(ScanRule.model_validate(raw))
                                except Exception as error:
                                    key = raw.get("candidate_key", "") if isinstance(raw, dict) else ""
                                    rejected.append({"index": index, "candidate_key": key,
                                        "reason": "hasil salvage ditolak: " + _short_error(error)})
                        break
                    parsed = parse_scan(response.get("text", ""))
                    truncated = False
                    break
                except ScanParseError as error:
                    feedback = _short_error(error)
                    continue
                except (BudgetExceeded, Cancelled, BedrockCallError):
                    raise
                except RuntimeError as error:
                    feedback = _short_error(error)
                    response = None
                    break
            if parsed is not None or stop_reason == "max_tokens":
                break
            response = None
            if model_index == len(chain) - 1:
                break
        if response is None:
            break
        if stop_reason != "max_tokens" and parsed is None:
            break
        current = parsed.accepted if parsed is not None else salvaged_items
        if parsed is not None:
            rejected.extend(parsed.rejected)
            questions.extend(parsed.review_questions)
            summary, scope_notes = parsed.document_summary, parsed.scope_notes
        known = {item.candidate_key for item in accepted}
        for candidate in current:
            if candidate.candidate_key in known:
                rejected.append({"index": -1, "candidate_key": candidate.candidate_key, "reason": "candidate_key duplikat pada continuation"})
                issues.append(_issue("EXTRACT", "DUPLICATE_CANDIDATE", "candidate_key diulang pada continuation; duplikat ditolak.", candidate.candidate_key))
            else:
                accepted.append(candidate)
                known.add(candidate.candidate_key)
                if current_salvaged:
                    salvaged_count += 1
        if stop_reason != "max_tokens":
            complete = parsed is not None
            break
        if continuation == SCAN_CONTINUATIONS:
            break
    if complete:
        passes.append("SCAN")
    else:
        issues.append(_issue("EXTRACT", "DOCUMENT_SCAN_INCOMPLETE", "Scan dokumen tidak selesai tanpa pemotongan atau jawaban valid."))
    for item in rejected:
        issues.append(_issue("EXTRACT", "MANUAL", "Kandidat scan ditolak: " + item.get("reason", "schema invalid"), item.get("candidate_key", "")))
    question_codes = {"AMBIGUITY": "MANUAL", "CONFLICT": "MANUAL", "UNREADABLE_ASSET": "ASSET_UNREADABLE",
                      "UNRESOLVED_REFERENCE": "MANUAL"}
    for question in questions:
        issues.append(_issue("EXTRACT", question_codes.get(question.kind.value, "MANUAL"), question.description,
                             section_id=question.section_id))
    return accepted, rejected, questions, summary, scope_notes, complete, truncated, stop_reason, model, passes, salvaged_count


def _completeness(run, markdown, candidates, manifest, issues):
    if not run.settings.completeness_enabled:
        return {"enabled": False, "findings": [], "unverified_findings": [], "note": "COMPLETENESS dimatikan oleh setting."}, False
    prompt = ("Review the complete policy document and candidate list.\n<document>\n" + markdown + "\n</document>\n"
        "Candidates:\n" + json.dumps([{"candidate_key": c.candidate_key, "requirement": c.requirement} for c in candidates], ensure_ascii=False))
    feedback, parsed = "", None
    models = list(run.config.chain("OMISSION"))
    retry_limit = max(1, getattr(run.settings, "max_feedback_retries", 2) + 1)
    for attempt in range(max(1, len(models)) * retry_limit):
        try:
            model_offset = min(len(models) - 1, attempt // retry_limit) if models else 0
            reply = run.call("COMPLETENESS", 1, attempt + 1, "OMISSION", COMPLETENESS_SYSTEM,
                prompt + (("\nValidation feedback: " + feedback) if feedback else ""), COMPLETENESS_SCHEMA_TEXT,
                "full_document_v3_completeness", "FULL_DOCUMENT_V3 completeness findings", models=models[model_offset:])
            data = _to_json(reply)
            if data.get("schema_version") != "3.0" or not isinstance(data.get("findings"), list):
                raise ValueError("completeness envelope invalid")
            parsed = data["findings"]
            break
        except (ValueError, json.JSONDecodeError) as error:
            feedback = _short_error(error)
        except Cancelled:
            raise
        except Exception as error:
            return {"enabled": True, "findings": [], "unverified_findings": [], "note": "Panggilan COMPLETENESS gagal: " + _short_error(error)}, False
    if parsed is None:
        return {"enabled": True, "findings": [], "unverified_findings": [], "note": "Jawaban COMPLETENESS invalid setelah retry."}, False
    keys = {c.candidate_key for c in candidates}
    verified, unverified = [], []
    for finding in parsed:
        if not isinstance(finding, dict) or set(finding) != {"kind", "candidate_key", "section_id", "anchor_hint", "description"}:
            unverified.append({"reason": "DTO finding invalid", "finding": str(finding)[:200]})
            continue
        key = finding["candidate_key"]
        section, anchor = finding["section_id"], finding["anchor_hint"]
        valid_source = False
        quote = None
        if section and anchor:
            probe = {"candidate_key": "finding", "source_refs": [{"section_id": section, "anchor_hint": anchor}]}
            grounded = ground_candidates([probe], markdown, manifest["source_hash"])
            if grounded.grounded:
                valid_source = True
                quote = grounded.grounded[0].primary["source_quote"]
                section = grounded.grounded[0].primary["section_id"]
        if valid_source or key in keys:
            verified.append(finding)
            issues.append(_issue("OMISSION_CHECK", "COMPLETENESS_FINDING", finding["description"], key,
                                 section_id=section if valid_source else None, quote=quote if valid_source else None))
        else:
            unverified.append({"kind": finding.get("kind", ""), "candidate_key": key, "section_id": section,
                               "description": _short_error(finding.get("description", "")), "reason": "tidak terhubung ke sumber atau kandidat valid"})
    return {"enabled": True, "findings": verified, "unverified_findings": unverified, "note": ""}, True


def _rule_rows(candidates, grounded, enrichments, quality, issues, slug, source_hash, existing_rules=None):
    by_key = {g.candidate_key: g for g in grounded}
    quality_by_key = {}
    for item in quality:
        quality_by_key.setdefault(item.candidate_key, []).append(item)
    inputs = [(candidate.candidate_key, by_key[candidate.candidate_key].primary["source_quote"], candidate.requirement)
              for candidate in candidates if candidate.candidate_key in by_key]
    existing = []
    for old in existing_rules or []:
        get = old.get if isinstance(old, dict) else lambda name, default=None: getattr(old, name, default)
        rule_id, old_hash, requirement = get("rule_id"), get("quote_hash"), get("requirement")
        if not rule_id or not old_hash or requirement is None:
            raise ValueError("existing_rules membutuhkan rule_id, quote_hash, dan requirement")
        existing.append((rule_id, old_hash, norm_text(requirement)))
    ids = assign_rule_ids(rule_prefix(slug), inputs, existing)
    rows = []
    for candidate in candidates:
        grounded_rule = by_key.get(candidate.candidate_key)
        if grounded_rule is None:
            continue
        enrichment = enrichments.get(candidate.candidate_key)
        if enrichment is None:
            from policy.full_document_enrich import Enrichment
            enrichment = Enrichment(candidate.candidate_key, issues=[{"issue_code": "CRITERIA_INCOMPLETE", "description": "Enrichment tidak tersedia."}])
        for item in enrichment.issues:
            issues.append(_issue("VALIDATE", item["issue_code"], item["description"], candidate.candidate_key,
                                 kind="AMBIGUITY"))
        subject = enrichment.subject
        if not subject:
            subject = "TICKET_STATE"
            issues.append(_issue("VALIDATE", "MODEL_QUESTION", "Subject belum dipastikan; fallback TICKET_STATE untuk review manusia.", candidate.candidate_key))
        if not enrichment.pass_when or not enrichment.fail_when:
            enrichment.evaluation_type, enrichment.validator_name, enrichment.validator_params = "SEMANTIC", "", {}
            enrichment.needs_validator = False
            enrichment.pass_when, enrichment.fail_when, enrichment.unknown_when = [], [], []
            if not any(i["issue_code"] == "CRITERIA_INCOMPLETE" for i in enrichment.issues):
                issues.append(_issue("VALIDATE", "CRITERIA_INCOMPLETE", "Kriteria enrichment tidak lengkap; tidak dibuat kriteria pengganti.", candidate.candidate_key))
        refs = [dict(ref) for ref in grounded_rule.source_refs]
        primary = grounded_rule.primary
        row = {"rule_id": ids[candidate.candidate_key], "local_key": candidate.candidate_key,
            "section_id": primary["section_id"], "line_start": primary["line_start"], "line_end": primary["line_end"],
            "source_quote": primary["source_quote"], "quote_hash": primary["quote_hash"], "requirement": candidate.requirement,
            "obligation": candidate.obligation.value, "subject": subject,
            "evaluation_type": enrichment.evaluation_type, "validator_name": enrichment.validator_name or None,
            "validator_params": enrichment.validator_params or {}, "needs_validator": enrichment.needs_validator,
            "applicability": {"conditions": enrichment.conditions,
                "unmapped_scope": [x for x in (candidate.scope_text, candidate.exception_text) if x] + enrichment.unmapped_scope,
                "exceptions": []}, "evidence_sources": enrichment.evidence_keys,
            "criteria": {"pass_when": list(enrichment.pass_when), "fail_when": list(enrichment.fail_when),
                         "unknown_when": list(enrichment.unknown_when)}, "depends_on": [],
            "ambiguities": [candidate.notes_for_admin] if candidate.notes_for_admin else [],
            "llm_proposal": {"scan": candidate.model_dump(mode="json"), "enrichment": enrichment.raw},
            "source_refs": refs, "review_status": "PROPOSED", "severity": None, "mandatory": None, "weight": 1}
        for q in quality_by_key.get(candidate.candidate_key, []):
            issues.append(_issue("VALIDATE", q.issue_code, q.description, q.candidate_key, kind=q.kind,
                                 section_id=primary["section_id"], quote=primary["source_quote"]))
        for warning in grounded_rule.warnings:
            if warning == "SECTION_CORRECTED":
                row["ambiguities"].append("Lokator section dikoreksi berdasarkan kutipan terverifikasi.")
        rows.append(row)
    return rows


def run_full_document(markdown, source_hash, title, slug, config, client, settings=None, progress=None,
                      clock=time.time, sleep=time.sleep, existing_rules=None):
    """Compile Markdown to pure plan dictionaries. No DB writes, Bedrock SDK construction, or rule decisions."""
    markdown = str(markdown)
    actual_hash = hashlib.sha256(markdown.encode("utf-8")).hexdigest()
    if actual_hash != source_hash:
        raise ValueError(f"Snapshot tidak cocok: source_hash={source_hash}, sha256(markdown)={actual_hash}")
    manifest = build_manifest(markdown, title)
    manifest["source_hash"] = source_hash
    run = _Run(config, client, settings, progress, clock, sleep)
    issues, passes = [], []
    scan_input = build_scan_request(markdown, manifest, title)
    output_tokens = run.settings.scan_max_tokens
    context_limit = getattr(run.settings, "context_window_tokens", 100000)
    too_large = estimate_tokens(scan_input) + output_tokens > context_limit
    if too_large:
        issues.append(_issue("EXTRACT", "DOCUMENT_TOO_LARGE", "Dokumen utuh dan keluaran yang diminta melebihi jendela konteks; model tidak dipanggil."))
        accepted, rejected, questions, summary, scope_notes = [], [], [], "", []
        scan_complete, truncated, stop_reason, scan_model, salvaged_count = False, False, "not_called", "", 0
    else:
        try:
            (accepted, rejected, questions, summary, scope_notes, scan_complete, truncated, stop_reason,
             scan_model, scan_passes, salvaged_count) = _scan(run, markdown, manifest, title, issues)
            passes.extend(scan_passes)
        except Cancelled:
            raise
        except (BudgetExceeded, BedrockCallError) as error:
            scan_complete, truncated, stop_reason, scan_model, salvaged_count = False, False, "stopped", "", 0
            run.warnings.append("SCAN berhenti: " + _short_error(error))
            accepted, rejected, questions, summary, scope_notes = [], [], [], "", []
        except RuntimeError as error:
            scan_complete, truncated, stop_reason, scan_model, salvaged_count = False, False, "error", "", 0
            run.warnings.append("SCAN gagal: " + _short_error(error))
            accepted, rejected, questions, summary, scope_notes = [], [], [], "", []

    candidate_dicts = [item.model_dump(mode="json") for item in accepted]
    grounding = ground_candidates(accepted, markdown, source_hash) if accepted else None
    grounded = grounding.grounded if grounding else []
    if grounding:
        for finding in grounding.issues:
            issues.append(_issue("VALIDATE", finding.issue_code, finding.description, finding.candidate_key,
                                 kind=finding.kind, section_id=finding.section_id or None))
    grounded_keys = {g.candidate_key for g in grounded}
    for item in accepted:
        if item.candidate_key not in grounded_keys:
            candidate_dicts.append({"candidate_key": item.candidate_key, "requirement": item.requirement,
                                    "rejected_reason": "SOURCE_UNVERIFIED_OR_AMBIGUOUS"})
    quality = quality_issues(accepted, grounded) if accepted else []
    enrichments = {}
    auth_stopped = False
    if grounded:
        try:
            def enrich_call(stage, batch, attempt, role, system, prompt, schema, name, desc):
                models = list(config.chain(role))
                retry_limit = max(1, getattr(run.settings, "max_feedback_retries", 2) + 1)
                model_offset = min(len(models) - 1, (attempt - 1) // retry_limit) if models else 0
                return run.call(stage, batch, attempt, role, system, prompt, schema, name, desc, models=models[model_offset:])
            enrichments = enrich_candidates(accepted, grounded, config, client, run.settings, progress=progress,
                clock=clock, sleep=sleep, usage=run.usage, call=enrich_call,
                batch_size=run.settings.enrich_batch_size)
            passes.append("ENRICH")
        except Cancelled:
            raise
        except (BudgetExceeded, BedrockCallError) as error:
            run.warnings.append("ENRICH berhenti: " + _short_error(error))
            auth_stopped = isinstance(error, BedrockCallError) and error.kind == "auth"
        except Exception as error:
            run.warnings.append("ENRICH gagal: " + _short_error(error))
    # Enrich callback is budgeted and stage recorded in _Run; failed keys retain empty criteria.
    rows = _rule_rows(accepted, grounded, enrichments, quality, issues, slug, source_hash, existing_rules)

    omission = {"enabled": True, "findings": [], "unverified_findings": [], "note": ""}
    completeness_ok = False
    if not run.settings.completeness_enabled:
        omission = {"enabled": False, "findings": [], "unverified_findings": [], "note": "COMPLETENESS dimatikan oleh setting."}
    elif scan_complete and not auth_stopped:
        try:
            omission, completeness_ok = _completeness(run, markdown, accepted, manifest, issues)
            if completeness_ok:
                passes.append("COMPLETENESS")
        except Cancelled:
            raise
        except (BudgetExceeded, Cancelled, BedrockCallError) as error:
            omission["note"] = "Panggilan COMPLETENESS berhenti: " + _short_error(error)
        except Exception as error:
            omission["note"] = "Panggilan COMPLETENESS gagal: " + _short_error(error)
    else:
        omission["note"] = "Tidak dijalankan karena scan belum lengkap atau autentikasi menghentikan run."
    if run.settings.completeness_enabled and not completeness_ok:
        issues.append(_issue("OMISSION_CHECK", "DOCUMENT_SCAN_INCOMPLETE",
            "Pemeriksaan kelengkapan dokumen tidak berjalan; periksa dokumen utuh secara manual"))
    if omission.get("note"):
        run.warnings.append(omission["note"])

    grounding_stats = grounding.stats if grounding else {"candidates": 0, "grounded": 0, "source_unverified": 0, "ambiguous": 0, "duplicates": 0}
    grounding_stats = {"candidates": grounding_stats.get("candidates", 0), "grounded": grounding_stats.get("grounded", 0),
        "source_unverified": grounding_stats.get("source_unverified", 0), "ambiguous": grounding_stats.get("ambiguous", 0),
        "duplicates": sum(item.issue_code == "DUPLICATE_CANDIDATE" for item in quality)}
    scan_info = {"complete": False, "truncated": bool(truncated), "stop_reason": stop_reason,
        "model": scan_model, "calls": sum(1 for u in run.usage if u["stage"] == "SCAN"),
        "input_tokens": sum(u.get("input_tokens", 0) or 0 for u in run.usage if u["stage"] == "SCAN"),
        "output_tokens": sum(u.get("output_tokens", 0) or 0 for u in run.usage if u["stage"] == "SCAN"),
        "input_chars": len(markdown), "max_tokens": run.settings.scan_max_tokens, "salvaged": salvaged_count,
        "passes": passes}
    valid_sections = {row["section_id"] for row in manifest.get("sections", [])}
    for issue in issues:
        if issue.get("section_id") not in valid_sections:
            issue.pop("section_id", None)
            issue.pop("quote", None)
    plan = {"rules": rows, "issues": issues, "extract_output": {"schema_version": "3.0", "document_summary": summary,
        "scope_notes": scope_notes, "candidates": candidate_dicts, "rejected": rejected},
        "omission_report": omission, "document_map": manifest,
        "validation_report": {"pipeline": "full_document_v3", "scan": scan_info, "assets": assets_summary(manifest),
            "grounding": grounding_stats, "metrics": run.metrics(), "warnings": list(run.warnings)}}
    result = CompileResult("complete" if scan_complete and completeness_ok else "incomplete", plan, run.metrics(),
                           list(run.warnings), bool(scan_complete))
    plan["validation_report"]["scan"]["complete"] = scan_is_complete(result)
    if not plan["validation_report"]["scan"]["complete"] and not any(i["issue_code"] == "DOCUMENT_SCAN_INCOMPLETE" for i in issues) and not too_large:
        issues.append(_issue("EXTRACT", "DOCUMENT_SCAN_INCOMPLETE", "Scan tidak memenuhi kriteria kelengkapan."))
    return result
