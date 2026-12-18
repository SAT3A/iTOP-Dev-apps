"""Bedrock settings from the environment, and which models serve which compile role.

BEDROCK_MODEL_IDS       comma separated pool of models/inference profiles (tested by python -m app.cli.check_bedrock)
BEDROCK_MODEL_MAP       model for the MAP role           (empty = first model of the pool)
BEDROCK_MODEL_EXTRACT   model for the EXTRACT role       (empty = first model of the pool)
BEDROCK_MODEL_OMISSION  model for the OMISSION_CHECK role (empty = first model of the pool)

Every model of the pool that is not the chosen one is a fallback, in pool order. Nothing is guessed: with an empty
pool or an empty region there is no configuration and the compiler refuses to start a Bedrock compile.
"""
import os
from dataclasses import dataclass, field

ROLES = ("MAP", "EXTRACT", "OMISSION")
ROLE_VARIABLES = {"MAP": "BEDROCK_MODEL_MAP", "EXTRACT": "BEDROCK_MODEL_EXTRACT", "OMISSION": "BEDROCK_MODEL_OMISSION",
                  "CLASSIFY": "BEDROCK_MODEL_CLASSIFY", "ENRICH": "BEDROCK_MODEL_ENRICH"}
# Roles added by compiler V2. Unset CLASSIFY/ENRICH follow the EXTRACT choice.
ROLE_FALLBACK = {"CLASSIFY": "EXTRACT", "ENRICH": "EXTRACT"}


class BedrockConfigError(Exception):
    """Message is safe to show to the user."""


def split_models(raw):
    seen, models = set(), []
    for item in (raw or "").split(","):
        item = item.strip()
        if item and item not in seen:
            seen.add(item)
            models.append(item)
    return models


@dataclass(frozen=True)
class BedrockConfig:
    region: str
    pool: tuple
    roles: dict = field(default_factory=dict)

    def chain(self, role):
        """Models to try for a role: the chosen one first, then the rest of the pool in order."""
        chosen = self.roles.get(role) or self.roles.get(ROLE_FALLBACK.get(role)) or self.pool[0]
        return [chosen] + [model for model in self.pool if model != chosen]

    def describe(self):
        return {"region": self.region, "pool": list(self.pool),
                "roles": {role: self.chain(role)[0] for role in ROLES}}


def load_config(environ=None):
    env = os.environ if environ is None else environ
    region = (env.get("BEDROCK_REGION") or "").strip()
    pool = split_models(env.get("BEDROCK_MODEL_IDS") or env.get("BEDROCK_MODEL_ID"))
    if not region:
        raise BedrockConfigError("BEDROCK_REGION belum diisi di backend/.env")
    if not pool:
        raise BedrockConfigError("BEDROCK_MODEL_IDS belum diisi di backend/.env")
    roles = {}
    for role, variable in ROLE_VARIABLES.items():
        value = (env.get(variable) or "").strip()
        if value:
            if value not in pool:
                raise BedrockConfigError(f"{variable} berisi model yang tidak ada di BEDROCK_MODEL_IDS")
            roles[role] = value
    return BedrockConfig(region=region, pool=tuple(pool), roles=roles)


# ------------------------------------------------------------------ compiler V2

PIPELINES = ("v1", "v2")


@dataclass(frozen=True)
class V2Settings:
    """Tuning of the V2 pipeline. Every number is a starting point to benchmark, not an SLA.

    Guards ON by default for V2 (owner decision 2026-12-17): circuit breaker, call budget (150 physical requests) and
    wall-clock deadline (900 s). Reaching the budget or the deadline makes the run FAILED with its partial report kept (never
    SUCCEEDED). The older rules stay: at most 2 feedback retries per model, transient errors retried separately with a bounded
    backoff, authentication errors stop the run. An item whose error signature repeats `max_same_signature` times is not
    asked again by that model.
    """

    classify_units: int = 24            # V2_CLASSIFY_UNITS
    extract_units: int = 8              # V2_EXTRACT_UNITS
    omission_units: int = 16            # V2_OMISSION_UNITS
    enrich_batch_size: int = 4           # COMPILER_ENRICH_BATCH_SIZE: accepted rules per ENRICH call (1-8)
    input_budget_tokens: int = 6000     # V2_INPUT_BUDGET_TOKENS (estimate, per batch)
    max_output_tokens: int = 4000       # V2_MAX_OUTPUT_TOKENS (per call)
    enrich: bool = True                 # V2_ENRICH=0 skips ENRICH (rules then carry placeholders and an unresolved item)
    map_pass: bool = False              # V2_MAP=1 adds the advisory whole-document MAP call (a failure is only a warning)
    split_batches: bool = True          # V2_SPLIT=0: never split a batch after truncated/invalid JSON (diagnostics --no-retry)
    circuit_breaker: bool = True        # V2_CIRCUIT_BREAKER=0 turns it off: two models with an identical error signature stop the fallback
    max_calls: int = 150                # V2_MAX_CALLS: physical requests per run, 0 = no limit
    deadline_seconds: int = 900         # V2_DEADLINE_SECONDS: wall clock per run, 0 = no limit
    max_same_signature: int = 2         # V2_MAX_SAME_SIGNATURE: the same (stage, code, item) error this many times stops that item
    backoff_base: float = 2.0           # V2_BACKOFF_BASE seconds, doubled per transient retry, with jitter
    backoff_cap: float = 30.0           # V2_BACKOFF_CAP seconds
    max_transient_attempts: int = 3     # V2_MAX_TRANSIENT_ATTEMPTS per logical call (same as v1)
    max_feedback_retries: int = 2       # V2_MAX_FEEDBACK_RETRIES per model per batch (the confirmed decision: 2)

    def describe(self):
        return dict(self.__dict__)


def _number(env, name, default, cast=int, minimum=0):
    raw = (env.get(name) or "").strip()
    if not raw:
        return default
    try:
        value = cast(raw)
    except ValueError:
        raise BedrockConfigError(f"{name} harus berupa angka") from None
    if value < minimum:
        raise BedrockConfigError(f"{name} tidak boleh kurang dari {minimum}")
    return value


def _flag(env, name, default):
    raw = (env.get(name) or "").strip().lower()
    return default if not raw else raw in ("1", "true", "yes", "on")


def pipeline_name(environ=None):
    """COMPILER_PIPELINE: v1 (default, the existing path) or v2."""
    env = os.environ if environ is None else environ
    value = (env.get("COMPILER_PIPELINE") or "v1").strip().lower()
    if value not in PIPELINES:
        raise BedrockConfigError("COMPILER_PIPELINE harus v1 atau v2")
    return value


def load_v2_settings(environ=None):
    env = os.environ if environ is None else environ
    defaults = V2Settings()
    return V2Settings(
        classify_units=_number(env, "V2_CLASSIFY_UNITS", defaults.classify_units, minimum=1),
        extract_units=_number(env, "V2_EXTRACT_UNITS", defaults.extract_units, minimum=1),
        omission_units=_number(env, "V2_OMISSION_UNITS", defaults.omission_units, minimum=1),
        enrich_batch_size=_bounded_integer(env, "COMPILER_ENRICH_BATCH_SIZE", defaults.enrich_batch_size, 1, 8),
        input_budget_tokens=_number(env, "V2_INPUT_BUDGET_TOKENS", defaults.input_budget_tokens, minimum=500),
        max_output_tokens=_number(env, "V2_MAX_OUTPUT_TOKENS", defaults.max_output_tokens, minimum=256),
        enrich=_flag(env, "V2_ENRICH", defaults.enrich),
        map_pass=_flag(env, "V2_MAP", defaults.map_pass),
        split_batches=_flag(env, "V2_SPLIT", defaults.split_batches),
        circuit_breaker=_flag(env, "V2_CIRCUIT_BREAKER", defaults.circuit_breaker),
        max_same_signature=_number(env, "V2_MAX_SAME_SIGNATURE", defaults.max_same_signature, minimum=1),
        max_calls=_number(env, "V2_MAX_CALLS", defaults.max_calls),
        deadline_seconds=_number(env, "V2_DEADLINE_SECONDS", defaults.deadline_seconds),
        backoff_base=_number(env, "V2_BACKOFF_BASE", defaults.backoff_base, float),
        backoff_cap=_number(env, "V2_BACKOFF_CAP", defaults.backoff_cap, float),
        max_transient_attempts=_number(env, "V2_MAX_TRANSIENT_ATTEMPTS", defaults.max_transient_attempts, minimum=1),
        max_feedback_retries=_number(env, "V2_MAX_FEEDBACK_RETRIES", defaults.max_feedback_retries),
    )


def _bounded_integer(env, name, default, minimum, maximum):
    raw = (env.get(name) or "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        raise BedrockConfigError(f"{name} harus bilangan bulat {minimum}-{maximum}") from None
    if not minimum <= value <= maximum:
        raise BedrockConfigError(f"{name} harus antara {minimum} dan {maximum}")
    return value
