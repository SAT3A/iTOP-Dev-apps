"""Compiler V2 orchestration: inventory -> CLASSIFY -> EXTRACT -> ENRICH -> OMISSION -> ledger -> CompileOutput (contract 1.0).

The model only refers to unit ids. Everything it says is validated per item (app/policy/v2/units_check.py); an item that fails is
retried alone with a short error message, valid items are kept. An answer that is not valid JSON, or was cut by the token limit,
is never salvaged: the batch is split into smaller batches and asked again.

Call policy (unchanged decisions): at most 2 feedback retries per model per batch, then the next model of the role's chain; transient
errors (throttling, timeouts) retried separately with exponential backoff and jitter; authentication errors stop the run.
New and OFF by default (they need the owner's approval): circuit breaker, call budget, wall-clock deadline (see V2Settings).
"""
import collections
import logging
import random
import re
import time
from dataclasses import dataclass, field

from app.policy.bedrock.config import V2Settings
from app.policy.bedrock.extractors import ExtractorError
from app.policy.legacy.prompts import (
    PROMPT_VERSION_V2, classify_prompt, classify_system, enrich_prompt, enrich_system, extract_prompt_v2, extract_system_v2,
    omission_prompt_v2, omission_system_v2,
)
from app.policy.shared.units import build_inventory, verify_inventory
from app.policy.v2.units_check import (
    AcceptedUnresolved, ItemError, check_classify, check_enrich, check_extract, check_omission_items, feedback_lines,
)
from app.policy.v2.assemble import PENDING_REVIEW, Ledger, build_output
from app.policy.shared.batching import estimate_tokens, make_batches, restrict_batch, split_batch
from app.policy.v2.wire import EnvelopeError, STAGES, SCHEMA_VERSION_V2, parse_envelope, schema_text, split_items

logger = logging.getLogger(__name__)

MAX_SPLIT_DEPTH = 6
MAP_MAX_TOKENS = 30000        # the advisory whole-document MAP call is skipped for a document that does not fit
SCHEMA_WORDS = ("schema", "structured", "outputconfig", "json_schema", "textformat")
DISABLE_CODES = {"AccessDeniedException", "ResourceNotFoundException"}


class BudgetExceeded(Exception):
    pass


class ModelError(Exception):
    """A model-level failure of one call: try the next model. `disable` = deterministic for the whole role."""

    def __init__(self, code, message, disable=False):
        super().__init__(message)
        self.code, self.message, self.disable = code, message, disable


def _norm(text):
    return " ".join(text.lower().split())


@dataclass
class Outcome:
    satisfied: set
    errors: list = field(default_factory=list)
    accepted: int = 0
    rejected: int = 0
    failure_class: str | None = None


# ------------------------------------------------------------------ stage ops

class _Ops:
    role = ""
    stage = ""
    splittable = True

    def __init__(self, pipeline):
        self.p, self.inventory = pipeline, pipeline.inventory
        self.failed = {}                                 # target key -> short reason, after all attempts

    @property
    def system(self):
        raise NotImplementedError

    @property
    def schema(self):
        return schema_text(self.stage)

    @property
    def schema_name(self):
        return STAGES[self.stage]["name"]

    def on_failure(self, remaining, errors):
        reason = errors[0].message if errors else "tidak dijawab"
        for key in remaining:
            self.failed[key] = reason

    def restrict_batch(self, batch, keys):
        return restrict_batch(self.inventory, batch, keys)

    def split_batch(self, batch):
        return split_batch(self.inventory, batch)


class _Classify(_Ops):
    role, stage = "CLASSIFY", "CLASSIFY"

    def __init__(self, pipeline):
        super().__init__(pipeline)
        self.accepted, self.conflicts = {}, []

    @property
    def system(self):
        return classify_system()

    def prompt(self, batch, error_lines):
        return classify_prompt(batch, error_lines)

    def evaluate(self, batch, data):
        check = check_classify(split_items(data, "items"), batch, self.inventory)
        self.accepted.update(check.accepted)
        self.conflicts.extend(check.conflicts)
        errors = list(check.errors)
        if check.missing:
            errors.append(ItemError("MISSING", "", "Unit target belum dijawab: " + ", ".join(check.missing[:15]), tuple(check.missing)))
        cls = None if not (errors) else ("missing" if not check.errors else "rejected:" + check.errors[0].code)
        return Outcome(set(check.accepted), errors, len(check.accepted), len(check.errors), cls)


class _Extract(_Ops):
    role, stage = "EXTRACT", "EXTRACT"

    def __init__(self, pipeline):
        super().__init__(pipeline)
        self.rules, self.unresolved, self.signatures = [], [], set()
        self.anchors_rejected = self.rejected_rules = 0
        self.rejected_log = []

    @property
    def system(self):
        return extract_system_v2()

    def prompt(self, batch, error_lines):
        lines = list(error_lines)
        if lines:
            for rule in self.rules:
                if set(rule.primary_keys) & set(batch.target_keys):
                    lines.append(f"Sudah diterima, jangan diulang: [{', '.join(rule.primary_keys)}] {rule.requirement[:120]}")
        return extract_prompt_v2(batch, lines)

    def evaluate(self, batch, data):
        check = check_extract(split_items(data, "rules"), split_items(data, "unresolved"), batch, self.inventory,
                              self.p.taken_keys)
        fresh = 0
        for rule in check.rules:
            signature = (tuple(sorted(rule.primary_keys)), _norm(rule.requirement))
            if signature in self.signatures:
                continue
            self.signatures.add(signature)
            self.rules.append(rule)
            fresh += 1
        self.unresolved.extend(check.unresolved)
        self.anchors_rejected += check.anchors_rejected
        self.rejected_rules += check.rejected_rules
        self.rejected_log.extend(error.to_dict() for error in check.errors)
        satisfied = set(batch.target_keys) - set(check.retry_keys)
        cls = None if not check.retry_keys else ("rejected:" + check.errors[0].code if check.errors else "missing")
        errors = list(check.errors)
        if check.unreferenced:
            errors.append(ItemError("UNREFERENCED", "", "Unit target belum dirujuk sebagai primary maupun unresolved: "
                                    + ", ".join(check.unreferenced[:15]), tuple(check.unreferenced)))
        return Outcome(satisfied, errors, fresh, check.rejected_rules, cls)


@dataclass(frozen=True)
class EnrichTarget:
    ref: str
    rule: object
    primary: tuple
    allowed_keys: frozenset

    @property
    def unit_key(self):
        return self.rule.key


@dataclass(frozen=True)
class EnrichBatch:
    stage: str
    index: int
    targets: tuple
    context: tuple
    estimated_tokens: int = 0
    oversize: bool = False

    @property
    def target_keys(self):
        return tuple(item.rule.key for item in self.targets)

    @property
    def label(self):
        return f"{self.stage}#{self.index}"


class _Enrich(_Ops):
    role, stage, splittable = "ENRICH", "ENRICH", True
    max_split_depth = 2

    def __init__(self, pipeline):
        super().__init__(pipeline)
        self.accepted, self.notes = {}, []
        self.invalid_by_code = collections.Counter()
        self.missing_rules = set()
        self.attempted = set()
        self.retry_items = 0
        self.splits = 0
        self.batch_sizes = collections.Counter()

    @property
    def system(self):
        return enrich_system()

    def prompt(self, batch, error_lines):
        rules = [{"rule_ref": target.ref, "primary_unit_id": target.rule.primary_keys[0],
                  "local_key": target.rule.model_key, "requirement": target.rule.requirement,
                  "obligation": target.rule.obligation, "subject": target.rule.subject,
                  "scope_text": target.rule.scope_text, "exception_text": target.rule.exception_text,
                  "primary_unit_ids": list(target.rule.primary_keys), "support_unit_ids": list(target.rule.support),
                  "basis_unit_ids": sorted(target.allowed_keys)} for target in batch.targets]
        primary_ids = {key for target in batch.targets for key in target.rule.primary_keys}
        units = [{"unit_id": unit.unit_key, "section_id": unit.section_id, "kind": unit.kind, "text": unit.text}
                 for unit in batch.context]
        targets = [unit for unit in units if unit["unit_id"] in primary_ids]
        context = [unit for unit in units if unit["unit_id"] not in primary_ids]
        unit_block = {"targets": targets, "context": context,
                      "context_only_ids": [unit["unit_id"] for unit in context]}
        return enrich_prompt(rules, unit_block, error_lines)

    def evaluate(self, batch, data):
        items = split_items(data, "items")
        by_ref = {target.ref: target for target in batch.targets}
        grouped = collections.defaultdict(list)
        errors, satisfied = [], set()
        for raw in items:
            ref = raw.get("rule_ref") if isinstance(raw, dict) else None
            if ref not in by_ref:
                errors.append(ItemError("UNKNOWN_REF", str(ref or ""), "rule_ref tidak dikenal dalam batch"))
            else:
                grouped[ref].append(raw)
        for target in batch.targets:
            rows = grouped.get(target.ref, [])
            if not rows:
                self.missing_rules.add(target.rule.key)
                errors.append(ItemError("MISSING", target.rule.key, f"rule_ref {target.ref} tidak dijawab", (target.rule.key,)))
                continue
            if len(rows) != 1:
                errors.append(ItemError("DUPLICATE_REF", target.rule.key,
                                        f"rule_ref {target.ref} muncul {len(rows)} kali", (target.rule.key,)))
                continue
            accepted, item_errors = check_enrich(rows[0], target.rule, target.allowed_keys, self.inventory,
                                                 expected_ref=target.ref, expected_primary=target.rule.primary_keys[0])
            if accepted is None:
                errors.extend(ItemError(error.code, error.ref, error.message, (target.rule.key,)) for error in item_errors)
                continue
            self.accepted[target.rule.key] = accepted
            satisfied.add(target.rule.key)
        for error in errors:
            if error.code != "MISSING":
                self.invalid_by_code[error.code] += 1
        return Outcome(satisfied, errors, len(satisfied), len(errors),
                       None if not errors else "rejected:" + errors[0].code)

    def restrict_batch(self, batch, keys):
        selected = tuple(target for target in batch.targets if target.rule.key in set(keys))
        return self.p._enrich_batch(batch.index, selected)

    def split_batch(self, batch):
        middle = len(batch.targets) // 2
        self.splits += 1
        return [self.p._enrich_batch(batch.index, batch.targets[:middle]),
                self.p._enrich_batch(batch.index, batch.targets[middle:])]


class _Omission(_Ops):
    role, stage = "OMISSION", "OMISSION"

    def __init__(self, pipeline):
        super().__init__(pipeline)
        self.findings, self.checked, self.rejected = [], set(), []
        self.seen = set()
        self.unsupported = []                            # findings dropped for lack of a verifiable basis: {"unit", "code"}

    @property
    def system(self):
        return omission_system_v2()

    def prompt(self, batch, error_lines):
        ledger, keys = self.p.ledger, set(batch.target_keys)
        dispositions = {k: {"state": ledger.entries[k].state, "label": ledger.entries[k].label,
                            "rule_keys": ledger.entries[k].rules} for k in batch.target_keys}
        rules = [{"key": r.key, "requirement": r.requirement[:200], "primary": list(r.primary_keys)}
                 for r in self.p.extract.rules if keys & set(r.primary_keys)]
        return omission_prompt_v2(batch, dispositions, rules, error_lines)

    def evaluate(self, batch, data):
        free = {k for k, e in self.p.ledger.entries.items() if e.reason in ("SCOPE", "PURPOSE")}
        check = check_omission_items(split_items(data, "findings"), batch, self.inventory, free)
        self.unsupported.extend(check.unsupported)
        for finding in check.findings:
            signature = (finding.unit_key, finding.kind, _norm(finding.description))
            if signature not in self.seen:
                self.seen.add(signature)
                self.findings.append(finding)
        self.rejected.extend(error.to_dict() for error in check.errors)
        self.checked.update(batch.target_keys)
        return Outcome(set(batch.target_keys), [], len(check.findings), len(check.errors))


# ------------------------------------------------------------------- pipeline

@dataclass
class V2Result:
    output: object
    notes: list
    document_map: object
    omission_findings: list           # [{section_id, quote, description, line, unit, kind}]
    report: dict
    usage: dict
    sections_without_output: list


class V2Pipeline:
    def __init__(self, config, client, settings=None, *, sleep=time.sleep, clock=time.time, rng=random.random,
                 progress=None, map_fn=None, usage=None):
        self.config, self.client = config, client
        self.settings = settings or V2Settings()
        self._sleep, self._clock, self._rng = sleep, clock, rng
        self.progress, self.map_fn = progress, map_fn
        self.usage = usage if usage is not None else []
        self.notes, self.warnings = [], []
        self.disabled, self.requests = set(), 0
        self.started = None
        self.budget_hit = None
        self.taken_keys = set()
        self.inventory = self.ledger = self.extract = None
        self.batch_log = []
        self.breaker_trips = 0
        self.stopped_signatures = []
        self.restrict = None          # set of unit keys: diagnostics replay of a subset (never used by a real compile)

    def _wanted(self, unit):
        return self.restrict is None or unit.unit_key in self.restrict

    # ------------------------------------------------------------ physical call
    def _guard(self):
        if self.settings.max_calls and self.requests >= self.settings.max_calls:
            raise BudgetExceeded(f"jumlah panggilan mencapai batas V2_MAX_CALLS={self.settings.max_calls}")
        if self.settings.deadline_seconds and self._clock() - self.started > self.settings.deadline_seconds:
            raise BudgetExceeded(f"waktu mencapai batas V2_DEADLINE_SECONDS={self.settings.deadline_seconds}")

    def _backoff(self, number):
        delay = min(self.settings.backoff_cap, self.settings.backoff_base * (2 ** (number - 1)))
        return delay * (0.5 + 0.5 * self._rng())

    def _record(self, ops, batch, model, started, attempt, reply=None, error=None, note=None):
        entry = {"role": ops.role, "stage": ops.stage, "batch": batch.label, "model": model,
                 "seconds": round(self._clock() - started, 1), "attempt": attempt, "ok": reply is not None,
                 "targets": len(batch.targets), "effective_batch_size": len(batch.targets)}
        if hasattr(ops, "batch_sizes"):
            ops.batch_sizes[len(batch.targets)] += 1
        if reply:
            entry.update(input_tokens=reply.get("input_tokens"), output_tokens=reply.get("output_tokens"),
                         stop_reason=reply.get("stop_reason"))
        if error:
            entry["error"] = f"{error.code}: {error.message}"[:200]
        if note:
            entry["note"] = note
        self.usage.append(entry)
        return entry

    def _call(self, ops, model, prompt, batch, attempt):
        from app.policy.bedrock.extractor import BedrockCallError

        transient = 0
        while True:
            self._guard()
            self.requests += 1
            started = self._clock()
            try:
                reply = self.client.converse(model, ops.system, [{"role": "user", "text": prompt}], ops.schema,
                                             ops.schema_name, f"{ops.schema_name} for the policy compiler V2",
                                             max_tokens=self.settings.max_output_tokens)
            except BedrockCallError as error:
                self._record(ops, batch, model, started, attempt, error=error, note="transient" if error.kind == "transient" else None)
                if error.kind == "auth":
                    raise ExtractorError("Bedrock menolak kredensial atau key (" + error.code +
                                         "). Periksa AWS_BEARER_TOKEN_BEDROCK atau profil AWS, dan region-nya.") from None
                if error.kind == "transient" and transient < self.settings.max_transient_attempts - 1:
                    transient += 1
                    self._sleep(self._backoff(transient))
                    continue
                schema_problem = any(word in (error.message or "").lower() for word in SCHEMA_WORDS)
                disable = error.code in DISABLE_CODES or (error.code == "ValidationException" and schema_problem)
                raise ModelError(error.code, error.message, disable) from None
            entry = self._record(ops, batch, model, started, attempt, reply=reply)
            return reply, entry

    def _tick(self, ops, batch, model, attempt):
        if self.progress:
            ok = [e for e in self.usage if e["ok"]]
            self.progress({"v2_stage": ops.stage, "role": ops.role, "model": model, "attempt": attempt, "batch": batch.label,
                           "calls": len(self.usage), "input_tokens": sum(e.get("input_tokens") or 0 for e in ok),
                           "output_tokens": sum(e.get("output_tokens") or 0 for e in ok)})

    # ------------------------------------------------------------ batch engine
    @staticmethod
    def _signature_units(error, batch):
        """Target units an item error is about (explicit, or the error's ref when it is one of them)."""
        keys = set(batch.target_keys)
        units = [u for u in error.units if u in keys]
        if not units and error.ref in keys:
            units = [error.ref]
        return units

    def _process(self, ops, batch, depth=0):
        """Ask the models about one batch. Returns the target keys that are still not satisfied.

        Retries are per item: only the units that failed are asked again (restrict_batch), valid items stay stored. An error
        signature (stage, code, unit) that repeats `max_same_signature` times for one model stops that unit for that model
        and marks it failed; it never repeats the whole batch. Two models failing with an identical signature trip the
        circuit breaker for this batch. Truncated/invalid JSON is a batch-level failure and goes through batch splitting.
        """
        remaining = list(batch.target_keys)
        chain = [m for m in self.config.chain(ops.role) if (ops.role, m) not in self.disabled]
        model_signatures, errors = {}, []
        limit = max(1, self.settings.max_same_signature)
        if not chain:
            errors = [ItemError("NO_MODEL", "", "tidak ada model yang tersedia untuk peran " + ops.role)]
        for model in chain:
            attempt, signatures, counts, abandoned = 0, set(), {}, set()
            while attempt <= self.settings.max_feedback_retries:
                active = [key for key in remaining if key not in abandoned]
                if not active:
                    break
                attempt += 1
                if hasattr(ops, "attempted"):
                    ops.retry_items += sum(key in ops.attempted for key in active)
                    ops.attempted.update(active)
                sub = batch if len(active) == len(batch.targets) else ops.restrict_batch(batch, active)
                self._tick(ops, sub, model, attempt)
                try:
                    reply, entry = self._call(ops, model, ops.prompt(sub, feedback_lines(errors)), sub, attempt)
                except ModelError as error:
                    if error.disable:
                        self.disabled.add((ops.role, model))
                        self.notes.append({"code": "MODEL_DISABLED_FOR_ROLE", "role": ops.role, "message": f"{model}: {error.code}"})
                    errors = [ItemError("MODEL", "", f"{model}: {error.code}")]
                    break
                try:
                    if reply.get("stop_reason") == "max_tokens":
                        envelope_class = "truncated"
                        raise EnvelopeError("terpotong karena batas token")
                    envelope_class = "invalid_json"
                    data = parse_envelope(reply["text"])
                except EnvelopeError as error:
                    entry["note"], entry["problems"] = envelope_class, [str(error)[:120]]
                    if ops.splittable and self.settings.split_batches and len(sub.targets) > 1 and depth < getattr(ops, "max_split_depth", MAX_SPLIT_DEPTH):
                        halves = ops.split_batch(sub)
                        self.notes.append({"code": "BATCH_SPLIT", "batch": sub.label, "message":
                                           f"{len(sub.targets)} unit dipecah menjadi {len(halves[0].targets)} + {len(halves[1].targets)} ({envelope_class})"})
                        left = []
                        for half in halves:
                            left.extend(self._process(ops, half, depth + 1))
                        return [key for key in remaining if key in set(left)]
                    signatures.add(("batch", envelope_class))
                    errors = [ItemError(envelope_class, "", f"Jawaban sebelumnya {error}. Kembalikan satu objek JSON yang lengkap dan lebih ringkas.")]
                    continue
                try:
                    outcome = ops.evaluate(sub, data)
                except EnvelopeError as error:
                    entry["note"], entry["problems"] = "invalid_json", [str(error)[:120]]
                    signatures.add(("batch", "invalid_json"))
                    errors = [ItemError("invalid_json", "", f"Jawaban sebelumnya {error}.")]
                    continue
                entry["accepted"], entry["rejected"] = outcome.accepted, outcome.rejected
                if outcome.errors:
                    entry["note"], entry["problems"] = "ditolak sebagian", [e.message[:160] for e in outcome.errors[:5]]
                remaining = [key for key in remaining if key not in outcome.satisfied]
                errors = outcome.errors
                for error in outcome.errors:
                    units = self._signature_units(error, sub) or [None]
                    for unit in units:
                        signature = (error.code, unit or re.sub(r"\d+", "N", error.ref))
                        signatures.add(signature)
                        counts[signature] = counts.get(signature, 0) + 1
                        if counts[signature] >= limit:
                            if unit is None:
                                abandoned.update(remaining)
                            else:
                                abandoned.add(unit)
                            self.stopped_signatures.append({"stage": ops.stage, "model": model, "code": error.code, "ref": unit or error.ref})
            if not remaining:
                return []
            if signatures:
                model_signatures[model] = signatures
                repeated = [s for s in signatures if sum(1 for other in model_signatures.values() if s in other) >= 2]
                if self.settings.circuit_breaker and repeated:
                    self.breaker_trips += 1
                    self.notes.append({"code": "CIRCUIT_BREAKER", "batch": batch.label, "message":
                                       f"dua model gagal dengan signature yang sama ({repeated[0][0]}/{repeated[0][1]}); fallback dihentikan"})
                    break
        ops.on_failure(remaining, errors)
        return remaining

    def _run_batches(self, ops, batches):
        done = 0
        for batch in batches:
            if self.budget_hit:
                ops.on_failure(list(batch.target_keys), [])
                continue
            try:
                left = self._process(ops, batch)
            except BudgetExceeded as error:
                self.budget_hit = str(error)
                ops.on_failure(list(batch.target_keys), [])
                continue
            self.batch_log.append({"batch": batch.label, "targets": len(batch.targets), "context": len(batch.context),
                                   "est_tokens": batch.estimated_tokens, "oversize": batch.oversize, "failed": len(left)})
            done += 1 if not left else 0
        return done

    # ------------------------------------------------------------------ stages
    def _classify(self):
        ops = _Classify(self)
        targets = [u for u in self.inventory.units if u.is_target and self._wanted(u)]
        batches = make_batches(self.inventory, "CLASSIFY", targets, self.settings.classify_units, self.settings.input_budget_tokens)
        self._run_batches(ops, batches)
        if targets and not ops.accepted and not self.budget_hit:
            raise ExtractorError("Klasifikasi unit gagal untuk semua batch: " + (next(iter(ops.failed.values()), "tidak ada jawaban")))
        self.ledger.classify(ops.accepted, ops.conflicts)
        return ops

    def _extract(self):
        ops = self.extract = _Extract(self)
        targets = [self.inventory.get(k) for k, e in self.ledger.entries.items() if e.state == PENDING_REVIEW and self._wanted(self.inventory.get(k))]
        batches = make_batches(self.inventory, "EXTRACT", targets, self.settings.extract_units, self.settings.input_budget_tokens)
        self._run_batches(ops, batches)
        self.ledger.link_rules(ops.rules, ops.unresolved)
        return ops

    def _enrich(self, extract):
        ops = _Enrich(self)
        failed = set()
        if not self.settings.enrich:
            return ops, {rule.key for rule in extract.rules}
        size = self.settings.enrich_batch_size
        for index, start in enumerate(range(0, len(extract.rules), size), 1):
            chunk = extract.rules[start:start + size]
            targets = []
            for offset, rule in enumerate(chunk, 1):
                primary = tuple(self.inventory.get(k) for k in rule.primary_keys)
                allowed = {unit.unit_key for unit in primary}
                for unit in primary:
                    allowed.update(context.unit_key for context in self.inventory.context_of(unit))
                    if unit.cue:
                        allowed.update(context.unit_key for context in self.inventory.dependents_of(unit))
                allowed.update(rule.support)
                targets.append(EnrichTarget(f"E{offset}", rule, primary, frozenset(allowed)))
            batch = self._enrich_batch(index, tuple(targets))
            if self.budget_hit:
                failed.update(batch.target_keys)
                continue
            try:
                left = self._process(ops, batch)
            except BudgetExceeded as error:
                self.budget_hit = str(error)
                left = list(batch.target_keys)
            failed.update(left)
            failed.update(key for key in batch.target_keys if key not in ops.accepted)
        return ops, failed

    def _enrich_batch(self, index, targets):
        units = {}
        for target in targets:
            for key in target.allowed_keys:
                units[key] = self.inventory.get(key)
        context = tuple(sorted(units.values(), key=lambda unit: unit.ordinal))
        return EnrichBatch("ENRICH", index, tuple(targets), context)

    def _omission(self, classify):
        ops = _Omission(self)
        units = [u for u in self.inventory.units if not u.structural and self._wanted(u)]
        priority = [u for u in units if self.ledger.entries[u.unit_key].independent_check]
        rest = [u for u in units if not self.ledger.entries[u.unit_key].independent_check]
        batches = make_batches(self.inventory, "OMISSION", priority + rest, self.settings.omission_units,
                               self.settings.input_budget_tokens)
        self._run_batches(ops, batches)
        return ops

    # --------------------------------------------------------------------- run
    def execute(self, src, upto="all", restrict=None, document_map=None):
        """Run the stages up to `upto` (classify, extract, enrich or all). Returns the stage objects (for diagnostics)."""
        self.started = self._clock()
        inventory = self.inventory = build_inventory(src)
        problems = verify_inventory(inventory)
        if problems:
            raise ExtractorError("Inventaris unit tidak valid (" + str(len(problems)) + "): " + problems[0][:160])
        if not inventory.targets():
            raise ExtractorError("Dokumen tidak memuat teks yang bisa diproses")
        self.restrict = set(restrict) if restrict is not None else None
        self.ledger = Ledger(inventory)
        if self.settings.map_pass and self.map_fn is not None:
            if estimate_tokens(inventory.src.text) > MAP_MAX_TOKENS:
                self.warnings.append("MAP dilewati: dokumen terlalu besar untuk satu panggilan (advisory, bukan kesalahan)")
            else:
                try:
                    document_map = self.map_fn(inventory.src)
                except ExtractorError as error:
                    self.warnings.append("MAP gagal (non-fatal): " + str(error)[:160])
        stages = {"document_map": document_map, "classify": self._classify(), "extract": None, "enrich": None,
                  "enrich_failed": set(), "omission": None}
        if upto == "classify":
            return stages
        stages["extract"] = self._extract()
        if upto == "extract":
            return stages
        stages["enrich"], stages["enrich_failed"] = self._enrich(stages["extract"])
        if upto == "enrich":
            return stages
        stages["omission"] = self._omission(stages["classify"])
        return stages

    def run(self, src, document_map=None):
        stages = self.execute(src, "all", None, document_map)
        document_map, classify, extract = stages["document_map"], stages["classify"], stages["extract"]
        enrich, enrich_failed, omission = stages["enrich"], stages["enrich_failed"], stages["omission"]
        inventory = self.inventory
        omission_complete = not self.budget_hit and all(
            k in omission.checked for k, e in self.ledger.entries.items() if e.independent_check)
        self.ledger.mark_checked(omission.checked)
        self.ledger.add_findings(omission.findings)
        self.ledger.finalize(omission_complete)
        self._note_failures(classify, extract)
        budget_note = None
        # A run that hit its budget or deadline is a diagnostic, never a result: no CompileOutput is built from it.
        materialized = None if self.budget_hit else build_output(
            inventory, self.ledger, extract.rules, dict(enrich.accepted), extract.unresolved, enrich_failed, budget_note)
        findings = []
        for finding in omission.findings:
            unit = inventory.get(finding.unit_key)
            quote = unit.text[:2000]
            if len(quote.strip()) < 3:
                continue
            findings.append({"section_id": unit.section_id, "quote": quote, "line": unit.start_line, "unit": unit.unit_key,
                             "kind": finding.kind, "description": f"{finding.kind}: {finding.description}"})
        report = self._report(classify, extract, enrich, omission, enrich_failed, materialized, omission_complete)
        return V2Result(materialized.output if materialized else None, (materialized.notes if materialized else []) + enrich.notes,
                        document_map, findings, report, self.usage_summary(),
                        materialized.sections_without_output if materialized else [])

    def _note_failures(self, classify, extract):
        for key, reason in extract.failed.items():
            entry = self.ledger.entries[key]
            if entry.rules:
                # another rule of this unit was accepted, but one was rejected for good: a human must see it
                extract.unresolved.append(AcceptedUnresolved(
                    (key,), "AMBIGUITY", "Sebagian rule untuk unit ini ditolak validasi setelah beberapa percobaan: " + reason[:300]))
            else:
                self.ledger.unresolve(key, "requirement_without_rule")
            entry.note = ("Rule ditolak validasi: " + reason)[:200]
        for key in classify.failed:
            self.ledger.entries[key].note = ("Klasifikasi gagal: " + classify.failed[key])[:200]

    # ---------------------------------------------------------------- reporting
    def usage_summary(self):
        totals = {"calls": len(self.usage), "input_tokens": 0, "output_tokens": 0}
        by_stage = {}
        for item in self.usage:
            totals["input_tokens"] += item.get("input_tokens") or 0
            totals["output_tokens"] += item.get("output_tokens") or 0
            row = by_stage.setdefault(item.get("stage") or item["role"], {"calls": 0, "input_tokens": 0, "output_tokens": 0,
                                                                             "seconds": 0.0, "batch_size_total": 0,
                                                                             "batch_size_max": 0})
            row["calls"] += 1
            row["input_tokens"] += item.get("input_tokens") or 0
            row["output_tokens"] += item.get("output_tokens") or 0
            row["seconds"] = round(row["seconds"] + item.get("seconds", 0), 1)
            row["batch_size_total"] += item.get("effective_batch_size", item.get("targets", 0))
            row["batch_size_max"] = max(row["batch_size_max"], item.get("effective_batch_size", item.get("targets", 0)))
        for row in by_stage.values():
            row["effective_batch_size"] = round(row["batch_size_total"] / row["calls"], 2) if row["calls"] else 0
        return {"totals": totals, "by_stage": by_stage, "calls": self.usage, "notes": self.notes, "repairs": {},
                "config": self.config.describe()}

    def _links(self, rule):
        """Provenance of one rule. PRIMARY: the units that state it. INHERITED: what the primary units inherit (heading, list
        introduction, section introduction, parent item), when the model cited it or when it carries an obligation word; with the
        relation and the distance (1 = nearest). SUPPORT: cited by the model but not inherited."""
        inherited = {}
        for key in rule.primary_keys:
            for link in self.inventory.inheritance(self.inventory.get(key)):
                if link["unit"] not in inherited or link["distance"] < inherited[link["unit"]]["distance"]:
                    inherited[link["unit"]] = {**link, "from": key}
        support = []
        for key in rule.support:
            if key in inherited:
                support.append({"unit": key, "role": "INHERITED", "relation": inherited[key]["relation"],
                                "distance": inherited[key]["distance"], "cited": True})
            else:
                support.append({"unit": key, "role": "SUPPORT"})
        cited = set(rule.support)
        for key, link in inherited.items():
            if key not in cited and self.inventory.get(key).cue:
                support.append({"unit": key, "role": "INHERITED", "relation": link["relation"], "distance": link["distance"],
                                "cited": False, "basis": "obligation_cue"})
        return {"rule": rule.key, "primary": [link.to_dict() for link in rule.primary], "support": support}

    def _report(self, classify, extract, enrich, omission, enrich_failed, materialized, omission_complete):
        counts = self.ledger.counts()
        usage = self.usage_summary()
        rejected_codes = {}
        for item in extract.rejected_log:
            rejected_codes[item["code"]] = rejected_codes.get(item["code"], 0) + 1
        return {
            "pipeline": "v2", "prompt_version": PROMPT_VERSION_V2, "wire_schema_version": SCHEMA_VERSION_V2,
            "manifest": self.inventory.manifest(), "settings": self.settings.describe(),
            "counts": {k: counts[k] for k in ("inventory", "meaningful", "classified", "linked", "unresolved")},
            "ledger_counts": counts, "units": self.ledger.to_report(),
            "links": [self._links(r) for r in extract.rules],
            "metrics": {
                "calls": usage["totals"]["calls"], "input_tokens": usage["totals"]["input_tokens"],
                "output_tokens": usage["totals"]["output_tokens"], "by_stage": usage["by_stage"],
                "enrich_calls": usage["by_stage"].get("ENRICH", {}).get("calls", 0),
                "enrich_batch_size": self.settings.enrich_batch_size,
                "enrich_effective_batch_size": usage["by_stage"].get("ENRICH", {}).get("effective_batch_size", 0),
                "enrich_batch_sizes": dict(sorted(enrich.batch_sizes.items())),
                "enrich_invalid_by_code": dict(sorted(enrich.invalid_by_code.items())),
                "enrich_missing_rules": sorted(enrich.missing_rules), "enrich_item_retries": enrich.retry_items,
                "enrich_batch_splits": enrich.splits,
                "rules_accepted": len(extract.rules), "rules_rejected": extract.rejected_rules,
                "anchors_rejected": extract.anchors_rejected, "enrich_failed": sorted(enrich_failed),
                "classify_failed": len(classify.failed), "extract_failed_units": len(extract.failed),
                "omission_findings": len(omission.findings), "omission_complete": omission_complete,
                "omission_item_errors": len(omission.rejected),
                "omission_unsupported_findings": {
                    "count": len(omission.unsupported),
                    "by_code": dict(sorted(collections.Counter(item["code"] for item in omission.unsupported).items())),
                    "units": sorted({item["unit"] for item in omission.unsupported if item["unit"]}),
                    "without_unit": sum(1 for item in omission.unsupported if not item["unit"])}, "batch_splits": sum(1 for n in self.notes if n["code"] == "BATCH_SPLIT"),
                "circuit_breaker_trips": self.breaker_trips, "physical_requests": self.requests,
            },
            "rejections": {"by_code": rejected_codes, "first": extract.rejected_log[:30]},
            "batches": self.batch_log, "warnings": self.warnings, "budget_hit": self.budget_hit,
            "sections_without_output": materialized.sections_without_output if materialized else [],
            "notes": materialized.notes if materialized else [],
            "complete": not self.budget_hit,
            "anchor_rejections": {code: n for code, n in rejected_codes.items() if code.startswith("ANCHOR_")},
            "stopped_signatures": self.stopped_signatures[:50],
            "models": {role: self.config.chain(role)[0] for role in ("CLASSIFY", "EXTRACT", "ENRICH", "OMISSION")},
            "disclaimer": "Akuntansi unit 100% bukan recall semantik 100%: label NON_REQUIREMENT hanyalah usulan.",
        }
