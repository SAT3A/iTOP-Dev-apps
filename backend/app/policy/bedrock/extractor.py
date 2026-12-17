"""Amazon Bedrock extractor: the real implementation of the extractor interface (app/policy/bedrock/extractors.py).

Per call: pick the model chain of the role, send the prompt with a structured-output schema, validate the answer with the
FULL contract (the wire schema only shapes the output), feed validation errors back (at most 2 times per model), then fall
back to the next model of the chain. Transient errors (throttling, timeouts) are retried with a pause, separately.
Authentication errors stop the run at once. The API key is never read, logged or stored here: boto3 reads it from the
environment.
"""
import json
import logging
import os
import time

from pydantic import ValidationError

from app.policy.bedrock.config import BedrockConfigError, load_config, load_v2_settings, pipeline_name
from app.policy.bedrock.schema import to_wire_schema
from app.policy.shared.contract import CompileOutput, DocumentMap, OmissionReport
from app.policy.bedrock.extractors import ExtractorError, ExtractorUnavailable
from app.policy.legacy.repair import repair_compile_output
from app.policy.legacy.prompts import (
    MAP_SYSTEM, OMISSION_SYSTEM, PROMPT_VERSION, PROMPT_VERSION_V2, extract_prompt, extract_system, feedback_prompt, map_prompt,
    omission_prompt,
)
from app.policy.legacy.source_check import build_units, validate_compile_output, validate_document_map

logger = logging.getLogger(__name__)

MAX_FEEDBACK_RETRIES = 2
MAX_TRANSIENT_ATTEMPTS = 3
DEFAULT_MAX_TOKENS = 8000
DEFAULT_READ_TIMEOUT = 180
BATCH_CHARS = 6000
BATCH_SECTIONS = 6
KEYS_STRUCTURAL = {"MISSING_SECTION", "UNKNOWN_SECTION"}

TRANSIENT = {"ThrottlingException", "ServiceUnavailableException", "ModelTimeoutException", "InternalServerException",
             "ModelNotReadyException"}
AUTH = {"ExpiredTokenException", "UnrecognizedClientException", "InvalidSignatureException", "ExpiredTokenError"}
NEXT_MODEL = {"AccessDeniedException", "ResourceNotFoundException", "ValidationException", "ServiceQuotaExceededException",
              "ModelErrorException", "ModelStreamErrorException"}


class BedrockCallError(Exception):
    """kind: 'transient' (retry after a pause), 'auth' (stop the run) or 'model' (try the next model)."""

    def __init__(self, kind, code, message):
        super().__init__(message)
        self.kind, self.code, self.message = kind, code, message


class BedrockRuntimeClient:
    """Thin wrapper over boto3 bedrock-runtime Converse. boto3 is imported lazily."""

    def __init__(self, region, max_tokens=None, temperature=None, read_timeout=DEFAULT_READ_TIMEOUT, total_attempts=None):
        self.region, self.max_tokens, self.temperature, self.read_timeout = region, max_tokens, temperature, read_timeout
        self.total_attempts = total_attempts      # None keeps the old boto setting; 1 = exactly one physical request per call
        self._client = None

    def _boto(self):
        if self._client is None:
            try:
                import boto3
                from botocore.config import Config
            except ImportError:
                raise ExtractorUnavailable("boto3 belum terpasang. Jalankan: python -m pip install -r requirements.txt") from None
            # None = the old v1 setting (botocore reads max_attempts=1 as ONE RETRY, i.e. up to 2 physical requests per call).
            # A number = exactly that many physical requests per call; the application does its own bounded retries.
            retries = ({"max_attempts": 1} if self.total_attempts is None
                       else {"total_max_attempts": self.total_attempts, "mode": "standard"})
            self._client = boto3.client("bedrock-runtime", region_name=self.region, config=Config(
                connect_timeout=10, read_timeout=self.read_timeout, retries=retries))
        return self._client

    def converse(self, model_id, system, messages, schema_text, schema_name, description, max_tokens=None):
        from botocore.exceptions import BotoCoreError, ClientError

        inference = {"maxTokens": max_tokens or self.max_tokens or DEFAULT_MAX_TOKENS}
        if self.temperature is not None:
            inference["temperature"] = self.temperature
        try:
            response = self._boto().converse(
                modelId=model_id,
                system=[{"text": system}],
                messages=[{"role": item["role"], "content": [{"text": item["text"]}]} for item in messages],
                inferenceConfig=inference,
                outputConfig={"textFormat": {"type": "json_schema", "structure": {"jsonSchema": {
                    "schema": schema_text, "name": schema_name, "description": description}}}},
            )
        except ClientError as error:
            code = error.response.get("Error", {}).get("Code", "?")
            message = (error.response.get("Error", {}).get("Message", "") or "")[:300]
            kind = "transient" if code in TRANSIENT else "auth" if code in AUTH else "model"
            raise BedrockCallError(kind, code, message) from None
        except BotoCoreError as error:
            raise BedrockCallError("transient", type(error).__name__, "Koneksi ke Bedrock gagal atau habis waktu") from None
        content = response.get("output", {}).get("message", {}).get("content", [])
        usage = response.get("usage", {})
        return {"text": "".join(part.get("text", "") for part in content),
                "input_tokens": usage.get("inputTokens"), "output_tokens": usage.get("outputTokens"),
                "stop_reason": response.get("stopReason")}


def _env_number(name, cast):
    raw = (os.getenv(name) or "").strip()
    if not raw:
        return None
    try:
        return cast(raw)
    except ValueError:
        raise ExtractorUnavailable(f"{name} harus berupa angka") from None


DEFAULT_V2_TOTAL_ATTEMPTS = 1


def make_client(config, v2=False):
    """v2=True: one call = one physical request unless BEDROCK_BOTO_TOTAL_ATTEMPTS says otherwise. v1 is unchanged."""
    attempts = _env_number("BEDROCK_BOTO_TOTAL_ATTEMPTS", int)
    if attempts is None and v2:
        attempts = DEFAULT_V2_TOTAL_ATTEMPTS
    read_timeout = _env_number("BEDROCK_READ_TIMEOUT_SECONDS", int)
    if read_timeout is not None and not 30 <= read_timeout <= 1800:
        raise ExtractorUnavailable("BEDROCK_READ_TIMEOUT_SECONDS harus berada pada rentang 30-1800")
    return BedrockRuntimeClient(config.region, _env_number("BEDROCK_MAX_TOKENS", int),
                                _env_number("BEDROCK_TEMPERATURE", float),
                                read_timeout=read_timeout or DEFAULT_READ_TIMEOUT, total_attempts=attempts)


# ---------------------------------------------------------------- merging batches

def merge_batches(outputs):
    """Combine per-batch outputs into one CompileOutput. Cross-batch references the model could not see are repaired
    conservatively: unknown depends_on entries are dropped (and noted in ambiguities), unknown duplicate_of becomes OTHER."""
    sections, unresolved, seen_keys = [], [], set()
    for output in outputs:
        data = output.model_dump(mode="json")
        for section in data["sections"]:
            for rule in section["rules"]:
                original = rule["local_key"]
                key, number = original, 2
                while key in seen_keys:
                    key = f"{original[:56]}_{number}"
                    number += 1
                seen_keys.add(key)
                if key != original:
                    for other in section["rules"]:
                        other["depends_on"] = [key if item == original else item for item in other["depends_on"]]
                    for item in section["not_requirements"]:
                        if item["duplicate_of"] == original:
                            item["duplicate_of"] = key
                    rule["local_key"] = key
            sections.append(section)
        unresolved.extend(data["unresolved"])
    keys = {rule["local_key"] for section in sections for rule in section["rules"]}
    section_ids = {section["section_id"] for section in sections}
    for section in sections:
        for rule in section["rules"]:
            dropped = [item for item in rule["depends_on"] if item not in keys or item == rule["local_key"]]
            if dropped:
                rule["depends_on"] = [item for item in rule["depends_on"] if item not in dropped]
                rule["ambiguities"].append("Ketergantungan ke rule yang tidak dikenal dibuang: " + ", ".join(dropped))
            rule["additional_sources"] = [s for s in rule["additional_sources"] if s["section_id"] in section_ids]
        for item in section["not_requirements"]:
            if item["reason"] == "DUPLICATE" and item["duplicate_of"] not in keys:
                item["reason"], item["duplicate_of"] = "OTHER", None
    by_key = {rule["local_key"]: rule for section in sections for rule in section["rules"]}
    for section in sections:
        for item in section["not_requirements"]:
            target = by_key.get(item["duplicate_of"]) if item["reason"] == "DUPLICATE" else None
            if target is None or target["source"]["section_id"] == section["section_id"]:
                continue
            known = {(s["section_id"], " ".join(s["quote"].split())) for s in target["additional_sources"]}
            if (section["section_id"], " ".join(item["quote"].split())) not in known and len(target["additional_sources"]) < 20:
                target["additional_sources"].append({"section_id": section["section_id"], "quote": item["quote"]})
    unresolved = [item for item in unresolved if item["section_id"] is None or item["section_id"] in section_ids]
    return CompileOutput.model_validate({"schema_version": "1.0", "sections": sections, "unresolved": unresolved})


def make_batches(src, max_chars=BATCH_CHARS, max_sections=BATCH_SECTIONS):
    batches, current, size = [], [], 0
    for section in src.sections:
        if not build_units(src, section):
            continue
        if current and (size + len(section.text) > max_chars or len(current) >= max_sections):
            batches.append(current)
            current, size = [], 0
        current.append(section.section_id)
        size += len(section.text)
    if current:
        batches.append(current)
    return batches


# -------------------------------------------------------------------- extractor

class BedrockExtractor:
    name = "bedrock"
    prompt_version = PROMPT_VERSION

    def __init__(self, config, client, sleep=time.sleep, markdown=None):
        self.config, self.client, self._sleep = config, client, sleep
        self.markdown = markdown
        self.batch_chars, self.batch_sections = BATCH_CHARS, BATCH_SECTIONS
        self.usage = []
        self.notes = []
        self.repair_totals = {}
        self._schemas = {}
        self.progress = None          # callable(dict); the service uses it for heartbeat, progress and cancellation
        self.batch = None
        self.last_problems = []
        self.pipeline = "v1"          # "v2" = unit based compiler (app/policy/v2/runner.py); set by build_bedrock_extractor
        self.v2_settings = None

    @property
    def model_id(self):
        return ",".join(sorted({item["model"] for item in self.usage if item.get("ok")})) or None

    def usage_summary(self):
        totals = {"calls": len(self.usage), "input_tokens": 0, "output_tokens": 0}
        for item in self.usage:
            totals["input_tokens"] += item.get("input_tokens") or 0
            totals["output_tokens"] += item.get("output_tokens") or 0
        return {"totals": totals, "calls": self.usage, "notes": self.notes, "repairs": self.repair_totals,
                "config": self.config.describe()}

    def _schema(self, model_cls):
        if model_cls not in self._schemas:
            self._schemas[model_cls] = json.dumps(to_wire_schema(model_cls), separators=(",", ":"))
        return self._schemas[model_cls]

    def _tick(self, role, model_id, attempt):
        if self.progress:
            totals = self.usage_summary()["totals"]
            self.progress({"role": role, "model": model_id, "attempt": attempt, "batch": self.batch,
                           "calls": totals["calls"], "input_tokens": totals["input_tokens"],
                           "output_tokens": totals["output_tokens"], "last_problems": self.last_problems[:5]})

    def _record(self, role, model_id, started, reply=None, error=None, ok=False, attempt=1, note=None, problems=None):
        entry = {"role": role, "model": model_id, "seconds": round(time.time() - started, 1), "attempt": attempt, "ok": ok}
        if reply:
            entry.update(input_tokens=reply.get("input_tokens"), output_tokens=reply.get("output_tokens"),
                         stop_reason=reply.get("stop_reason"))
        if error:
            entry["error"] = f"{error.code}: {error.message}"[:200]
        if note:
            entry["note"] = note
        if problems:
            entry["problems"] = [problem[:200] for problem in problems[:5]]
        self.usage.append(entry)

    def _parse(self, model_cls, text, context):
        """Parse and validate one model answer: returns (parsed, []) or (None, problems). Structural noise is repaired first."""
        body = (text or "").strip()
        if body.startswith("```"):
            body = body.strip("`")
            if body[:4].lower() == "json":
                body = body[4:]
        try:
            data = json.loads(body)
        except ValueError as error:
            return None, ["Jawaban bukan JSON yang valid: " + str(error)[:120]]
        if model_cls is CompileOutput:
            data, repairs = repair_compile_output(data)
            for code, number in repairs.items():
                self.repair_totals[code] = self.repair_totals.get(code, 0) + number
        try:
            return model_cls.model_validate(data, context=context), []
        except ValidationError as error:
            return None, [f"{'.'.join(str(p) for p in item['loc'])}: {item['msg']}" for item in error.errors()[:12]]

    def _structured(self, role, system, prompt, model_cls, check=None, context=None):
        """Return a validated model_cls instance. `check(parsed)` returns a list of problems (empty = fine)."""
        name = model_cls.__name__
        schema = self._schema(model_cls)
        failures = []
        self.last_problems = []
        for model_id in self.config.chain(role):
            messages = [{"role": "user", "text": prompt}]
            transient = 0
            attempt = 0
            while attempt <= MAX_FEEDBACK_RETRIES:
                attempt += 1
                self._tick(role, model_id, attempt)
                started = time.time()
                try:
                    reply = self.client.converse(model_id, system, messages, schema, name, f"{name} for the policy compiler")
                except BedrockCallError as error:
                    self._record(role, model_id, started, error=error, attempt=attempt)
                    if error.kind == "auth":
                        raise ExtractorError("Bedrock menolak kredensial atau key (" + error.code +
                                             "). Periksa AWS_BEARER_TOKEN_BEDROCK atau profil AWS, dan region-nya.") from None
                    if error.kind == "transient" and transient < MAX_TRANSIENT_ATTEMPTS - 1:
                        transient += 1
                        attempt -= 1
                        self._sleep(2 ** transient)
                        continue
                    failures.append(f"{model_id}: {error.code}")
                    break
                parsed, problems = self._parse(model_cls, reply["text"], context)
                if parsed is not None and check:
                    problems = check(parsed)
                if reply.get("stop_reason") == "max_tokens":
                    problems = ["Jawaban terpotong karena batas token. Kembalikan jawaban yang lebih ringkas."] + problems
                if not problems:
                    self._record(role, model_id, started, reply=reply, ok=True, attempt=attempt)
                    return parsed
                self.last_problems = [problem[:200] for problem in problems[:5]]
                self._record(role, model_id, started, reply=reply, attempt=attempt, note="ditolak validasi",
                             problems=problems)
                messages = messages + [{"role": "assistant", "text": reply["text"] or "{}"},
                                       {"role": "user", "text": feedback_prompt(problems)}]
            else:
                reason = self.last_problems[0][:120] if self.last_problems else "-"
                failures.append(f"{model_id}: jawaban tidak lolos validasi ({reason})")
        raise ExtractorError(f"Semua model untuk peran {role} gagal ({'; '.join(failures)})")

    # ---------------------------------------------------------------- stages
    def map(self, src):
        markdown = src.text

        def check(parsed):
            return [p.message or p.code for p in validate_document_map(markdown, parsed)
                    if p.code in KEYS_STRUCTURAL or p.code == "QUOTE_NOT_FOUND"]

        return self._structured("MAP", MAP_SYSTEM, map_prompt(src), DocumentMap, check)

    @staticmethod
    def batch_check(src, ids):
        """Validation of one EXTRACT batch answer against the source: returns a function parsed -> list of problems."""

        by_id = {section.section_id: section for section in src.sections}

        def label(section_id):
            section = by_id.get(section_id)
            first = section.text.lstrip().split("\n", 1)[0].strip()[:60] if section else ""
            return f"{section_id} ({first})"

        def check(parsed):
            returned = {section.section_id for section in parsed.sections}
            problems = []
            if returned - ids:
                problems.append("Section di luar batch: " + ", ".join(sorted(returned - ids)))
            result = validate_compile_output(src.text, parsed)
            for problem in result.problems:
                if problem.code == "MISSING_SECTION":
                    if problem.section_id in ids:
                        problems.append(f"Section {problem.section_id} tidak ada di hasil")
                elif problem.code == "UNKNOWN_SECTION":
                    continue
                elif problem.code == "QUOTE_WRONG_SECTION" and problem.found_in:
                    where = f" (rule {problem.owner})" if problem.owner else ""
                    outside = "" if problem.found_in in ids else " Section itu BUKAN bagian batch ini: jangan kutip teks itu."
                    problems.append(f"Kutipan{where} {problem.quote[:70]!r} kamu taruh di {problem.section_id}, padahal teks "
                                    f"itu ada di {label(problem.found_in)}.{outside} Id section bukan nomor heading.")
                elif problem.quote:
                    where = f" (rule {problem.owner})" if problem.owner else ""
                    extra = f" {problem.hint}" if problem.hint else ""
                    problems.append(f"{problem.code}{where} di {problem.section_id}: kutipan {problem.quote[:80]!r} "
                                    f"tidak ditemukan di section itu.{extra}")
                else:
                    problems.append(problem.message or problem.code)
            return problems

        return check

    def extract(self, src, document_map):
        batches = make_batches(src, self.batch_chars, self.batch_sections)
        if not batches:
            raise ExtractorError("Dokumen tidak memuat teks yang bisa diproses")
        system = extract_system()
        outputs, earlier = [], []
        for number, batch in enumerate(batches, 1):
            self.batch = [number, len(batches)]
            ids = set(batch)

            check = self.batch_check(src, ids)
            context = {"external_keys": {item[0] for item in earlier}}
            parsed = self._structured("EXTRACT", system, extract_prompt(src, batch, document_map, earlier),
                                      CompileOutput, check, context)
            outputs.append(parsed)
            earlier.extend((rule.local_key, section.section_id, rule.requirement, rule.source.quote)
                           for section in parsed.sections for rule in section.rules)
        return merge_batches(outputs)

    def check_omission(self, src, output):
        return self._structured("OMISSION", OMISSION_SYSTEM, omission_prompt(src, output), OmissionReport)

    def run_v2(self, src, progress=None):
        """Compiler V2 (unit ids instead of retyped quotes). Returns app.policy.v2.runner.V2Result; usage is added to self.usage."""
        from app.policy.v2.runner import V2Pipeline

        pipeline = V2Pipeline(self.config, self.client, self.v2_settings or load_v2_settings(), sleep=self._sleep,
                              progress=progress or self.progress, map_fn=self.map, usage=self.usage)
        return pipeline.run(src)


# --------------------------------------------------------------------- factory

def build_bedrock_extractor(client=None, sleep=time.sleep):
    try:
        config = load_config()
    except BedrockConfigError as error:
        raise ExtractorUnavailable(str(error)) from None
    try:
        name, settings = pipeline_name(), load_v2_settings()
    except BedrockConfigError as error:
        raise ExtractorUnavailable(str(error)) from None
    extractor = BedrockExtractor(config, client or make_client(config, v2=name == "v2"), sleep)
    extractor.pipeline, extractor.v2_settings = name, settings
    if name == "v2":
        extractor.prompt_version = PROMPT_VERSION_V2
    return extractor
