"""HTTP API of the policy compiler: compile, review and lifecycle.

Admin identity is a placeholder until auth exists: the X-Actor header (set by a reverse proxy) or AUDIT_DEV_ACTOR.
"""
import hashlib
import os
import re
from typing import Literal

import psycopg
from fastapi import APIRouter, BackgroundTasks, Depends, Header, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.db import connect
from app.integrations.outline import OutlineClient, OutlineError
from policy import service
from app.policy.bedrock.extractors import ExtractorError
from app.policy.shared.contract import (
    Applicability, Criteria, EvaluationType, Obligation, RuleSubject, Severity,
)
from app.policy.shared.registry import catalog
from policy.full_document_persist import PersistError, get_readiness
from policy.full_document_review import (
    ReviewError, activate_version, add_manual_rule as add_v3_manual_rule, approve_rule,
    attest_document_review, bulk_approve as bulk_approve_v3, edit_rule as edit_v3_rule,
    reject_rule, resolve_issue, revoke_attestation,
)

router = APIRouter()


class _ApiError(Exception):
    def __init__(self, status, code, message, detail=None):
        self.status, self.code, self.message, self.detail = status, code, message, detail or {}


def actor(x_actor: str | None = Header(default=None)):
    value = (x_actor or os.getenv("AUDIT_DEV_ACTOR") or "local-dev").strip()
    if not re.fullmatch(r"[\w.@ -]{1,100}", value):
        raise HTTPException(400, "Header X-Actor tidak valid")
    return value


def call(action, who=None, reason=None):
    try:
        with connect() as db:
            if who:
                service.set_actor(db, who, reason)
            return action(db)
    except service.ServiceError as error:
        raise HTTPException(error.status, detail={"error": error.message, **error.detail}) from None
    except psycopg.errors.RaiseException as error:
        raise HTTPException(409, detail={"error": error.diag.message_primary or "Ditolak oleh database"}) from None
    except psycopg.errors.IntegrityError:
        raise HTTPException(409, detail={"error": "Perubahan melanggar aturan data"}) from None
    except ExtractorError as error:
        raise HTTPException(409, detail={"error": str(error)}) from None
    except PersistError as error:
        status = 404 if error.code == "VERSION_NOT_FOUND" else 409
        return JSONResponse(status_code=status, content={"code": error.code, "message": error.message,
                                                         "detail": error.detail})
    except ReviewError as error:
        status = 404 if error.code in _V3_NOT_FOUND else 422 if error.code in _V3_INVALID else 409
        return JSONResponse(status_code=status, content={"code": error.code, "message": error.message,
                                                         "detail": error.detail})
    except _ApiError as error:
        return JSONResponse(status_code=error.status,
                            content={"code": error.code, "message": error.message, "detail": error.detail})


def _strategy_for_version(db, version_id):
    if not db.execute("SELECT id FROM policy_versions WHERE id = %s", (version_id,)).fetchone():
        raise service.ServiceError(404, "Versi policy tidak ditemukan")
    row = db.execute("SELECT compiler_strategy FROM compile_runs WHERE policy_version_id = %s "
                     "ORDER BY id DESC LIMIT 1", (version_id,)).fetchone()
    return row["compiler_strategy"] if row else "LEGACY"


def _require_v3(db, version_id):
    if _strategy_for_version(db, version_id) != "FULL_DOCUMENT_V3":
        raise ReviewError("NOT_V3_VERSION", "Versi ini bukan hasil FULL_DOCUMENT_V3")


def _require_legacy_version(db, version_id):
    if _strategy_for_version(db, version_id) == "FULL_DOCUMENT_V3":
        raise _ApiError(409, "USE_V3_ENDPOINTS", "Gunakan endpoint V3 untuk versi ini")


def _legacy_target_version(db, table, item_id):
    if table not in {"policy_rules", "policy_not_requirements", "policy_unresolved_items"}:
        raise ValueError("unsupported target table")
    row = db.execute(f"SELECT policy_version_id FROM {table} WHERE id = %s", (item_id,)).fetchone()
    if row:
        _require_legacy_version(db, row["policy_version_id"])


_V3_NOT_FOUND = {"VERSION_NOT_FOUND", "RULE_NOT_FOUND", "ISSUE_NOT_FOUND", "RUN_NOT_FOUND"}
_V3_INVALID = {
    "INVALID_SOURCE_REFS", "SOURCE_REFS_REQUIRED", "PRIMARY_SOURCE_REQUIRED", "PASS_CRITERIA_REQUIRED",
    "FAIL_CRITERIA_REQUIRED", "EVIDENCE_REQUIRED", "SEVERITY_REQUIRED", "MANDATORY_REQUIRED",
    "INVALID_SEVERITY", "INVALID_WEIGHT", "INVALID_OBLIGATION", "INVALID_SUBJECT", "INVALID_EVALUATION",
    "INVALID_MANDATORY", "INVALID_RULE", "IMMUTABLE_FIELDS", "NO_CHANGES",
    "REQUIREMENT_REQUIRED", "CRITERIA_REQUIRED", "INVALID_RESOLUTION_KIND", "REJECTION_NOTE_REQUIRED",
    "RESOLUTION_NOTE_REQUIRED", "REVOCATION_NOTE_REQUIRED", "SOURCE_AMBIGUOUS",
    "SOURCE_UNVERIFIED", "SECTION_NOT_FOUND",
}


def v3_call(action, who=None, reason=None):
    try:
        with connect() as db:
            if who:
                service.set_actor(db, who, reason)
            return action(db)
    except ReviewError as error:
        status = 404 if error.code in _V3_NOT_FOUND else 422 if error.code in _V3_INVALID else 409
        return JSONResponse(status_code=status, content={"code": error.code, "message": error.message,
                                                         "detail": error.detail})
    except PersistError as error:
        status = 404 if error.code in _V3_NOT_FOUND else 422 if error.code in _V3_INVALID else 409
        return JSONResponse(status_code=status, content={"code": error.code, "message": error.message,
                                                         "detail": error.detail})
    except service.ServiceError as error:
        code = "VERSION_NOT_FOUND" if error.status == 404 else "NOT_V3_VERSION" if "V3" in error.message else "SERVICE_ERROR"
        return JSONResponse(status_code=error.status, content={"code": code, "message": error.message,
                                                              "detail": error.detail})
    except psycopg.errors.RaiseException as error:
        return JSONResponse(status_code=409, content={"code": "DATABASE_GUARD",
                                                       "message": "Ditolak oleh guard database", "detail": {}})
    except psycopg.errors.IntegrityError:
        return JSONResponse(status_code=409, content={"code": "DATABASE_CONSTRAINT",
                                                       "message": "Perubahan melanggar aturan data", "detail": {}})
    except psycopg.Error:
        return JSONResponse(status_code=409, content={"code": "DATABASE_ERROR",
                                                       "message": "Operasi database ditolak", "detail": {}})


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class RuleEdit(_Body):
    requirement: str | None = Field(default=None, min_length=3, max_length=500)
    obligation: Obligation | None = None
    subject: RuleSubject | None = None
    evaluation_type: EvaluationType | None = None
    validator_name: str | None = Field(default=None, max_length=60)
    validator_params: dict | None = None
    severity: Severity | None = None
    mandatory: bool | None = None
    weight: int | None = Field(default=None, ge=1, le=1000)
    criteria: Criteria | None = None
    applicability: Applicability | None = None
    evidence_sources: list[str] | None = Field(default=None, min_length=1, max_length=30)
    decision: Literal["APPROVED", "REJECTED"] | None = None


class DecisionBody(_Body):
    decision: Literal["APPROVED", "REJECTED", "PROPOSED"]


class BulkReview(_Body):
    rule_ids: list[int] = Field(min_length=1, max_length=2000)
    decision: Literal["APPROVED", "REJECTED"] | None = None
    severity: Severity | None = None
    mandatory: bool | None = None
    weight: int | None = Field(default=None, ge=1, le=1000)


class ManualRule(_Body):
    section_id: str = Field(pattern=r"^[a-z0-9][a-z0-9._-]{0,63}$")
    quote: str = Field(min_length=3, max_length=2000)
    requirement: str = Field(min_length=3, max_length=500)
    obligation: Obligation = Obligation.MUST
    subject: RuleSubject = RuleSubject.TICKET_STATE
    evaluation_type: EvaluationType = EvaluationType.SEMANTIC
    validator_name: str | None = Field(default=None, max_length=60)
    validator_params: dict | None = None
    evidence_sources: list[str] = Field(default_factory=lambda: ["public_log", "private_log"], min_length=1, max_length=30)
    criteria: Criteria
    applicability: Applicability = Field(default_factory=Applicability)
    severity: Severity | None = None
    mandatory: bool | None = None
    weight: int = Field(default=1, ge=1, le=1000)


class NotRequirementBody(_Body):
    section_id: str = Field(pattern=r"^[a-z0-9][a-z0-9._-]{0,63}$")
    quote: str = Field(min_length=3, max_length=2000)
    reason: Literal["INTRODUCTION", "EXAMPLE", "DEFINITION", "NOT_AUDITABLE", "OTHER"]


class ResolveBody(_Body):
    note: str = Field(min_length=3, max_length=1000)


class CompileBody(_Body):
    strategy: Literal["LEGACY", "FULL_DOCUMENT_V3"] | None = None


class V3ApproveBody(_Body):
    severity: Severity | None = None
    mandatory: bool | None = None
    weight: int | None = Field(default=None, ge=1, le=1000)
    note: str | None = Field(default=None, max_length=1000)


class V3RejectBody(_Body):
    note: str = Field(min_length=5, max_length=1000)


class V3EditBody(_Body):
    changes: dict

    @model_validator(mode="after")
    def changes_are_review_fields(self):
        allowed = {"requirement", "obligation", "subject", "evaluation_type", "validator_name",
                   "validator_params", "needs_validator", "applicability", "evidence_sources", "criteria",
                   "severity", "mandatory", "weight", "ambiguities", "depends_on"}
        if not isinstance(self.changes, dict) or not self.changes or set(self.changes) - allowed:
            raise ValueError("changes hanya boleh memuat field review yang dapat diedit")
        return self


class V3BulkApproveItem(_Body):
    rule_id: str = Field(min_length=1, max_length=100)
    severity: Severity | None = None
    mandatory: bool | None = None
    weight: int | None = Field(default=None, ge=1, le=1000)


class V3BulkApproveBody(_Body):
    items: list[V3BulkApproveItem] = Field(min_length=1, max_length=2000)
    note: str | None = Field(default=None, max_length=1000)


class V3ManualRule(_Body):
    section_id: str = Field(pattern=r"^[a-z0-9][a-z0-9._-]{0,63}$")
    anchor_hint: str = Field(min_length=3, max_length=2000)
    requirement: str = Field(min_length=3, max_length=500)
    obligation: Obligation = Obligation.MUST
    subject: RuleSubject = RuleSubject.TICKET_STATE
    evaluation_type: EvaluationType = EvaluationType.SEMANTIC
    evidence_sources: list[str] = Field(min_length=1, max_length=30)
    criteria: dict
    severity: Severity
    mandatory: bool
    weight: int = Field(default=1, ge=1, le=1000)
    validator_name: str | None = Field(default=None, max_length=60)
    validator_params: dict | None = None
    applicability: dict | None = None
    ambiguities: list[str] | None = None
    depends_on: list[str] | None = None


class V3IssueResolveBody(_Body):
    resolution_kind: Literal["RULE_EDITED", "RULE_REJECTED", "SOURCE_CORRECTED", "RULE_ADDED", "ACCEPTED_AS_IS_WITH_REASON"]
    note: str = Field(min_length=10, max_length=1000)


class V3RevokeBody(_Body):
    note: str = Field(min_length=5, max_length=1000)


class ActivateBody(_Body):
    effective_from: str | None = None


class ReasonBody(_Body):
    reason: str | None = Field(default=None, max_length=500)


@router.get("/policy-catalog")
def get_catalog():
    return catalog()


@router.post("/policy-versions/{version_id}/compile", status_code=202)
def compile_version(version_id: int, background: BackgroundTasks, body: CompileBody | None = None,
                    who: str = Depends(actor)):
    run = call(lambda db: service.start_compile(db, version_id, who,
                                                strategy=body.strategy if body else None), who)
    background.add_task(service.run_compile, run["id"])
    return run


@router.post("/policy-versions/{version_id}/recompile", status_code=202)
def recompile_version(version_id: int, background: BackgroundTasks, who: str = Depends(actor)):
    run = call(lambda db: service.recompile(db, version_id, who), who)
    background.add_task(service.run_compile, run["id"])
    return run


@router.get("/policy-versions/{version_id}/v3/review")
def v3_review(version_id: int, who: str = Depends(actor)):
    def action(db):
        _require_v3(db, version_id)
        version = db.execute("SELECT * FROM policy_versions WHERE id = %s", (version_id,)).fetchone()
        version.pop("source_markdown", None)
        run = db.execute("SELECT id, status, stage, model_id, error_summary, validation_report, "
                         "extract_output, omission_report FROM compile_runs WHERE policy_version_id = %s "
                         "ORDER BY id DESC LIMIT 1", (version_id,)).fetchone()
        if run:
            report = run.pop("validation_report") or {}
            run.pop("extract_output", None)
            run.pop("omission_report", None)
            run["progress"] = report.get("progress")
            run["usage"] = report.get("metrics") or {}
            run["scan"] = report.get("scan") or {}
        rules = db.execute("SELECT * FROM policy_rules WHERE policy_version_id = %s ORDER BY rule_id",
                           (version_id,)).fetchall()
        issues = db.execute("SELECT id, issue_code, candidate_key, kind, origin, description, section_id, quote, resolved_at, "
                            "resolved_by, resolution_note FROM policy_unresolved_items "
                            "WHERE policy_version_id = %s ORDER BY id", (version_id,)).fetchall()
        sections = db.execute("SELECT id, section_id, heading, start_line, end_line, text FROM policy_sections "
                              "WHERE policy_version_id = %s ORDER BY position", (version_id,)).fetchall()
        events = db.execute("SELECT * FROM policy_review_events WHERE policy_version_id = %s "
                            "ORDER BY created_at, id", (version_id,)).fetchall()
        readiness = get_readiness(db, version_id)
        last_attestation = db.execute("SELECT event_type, actor, created_at FROM policy_review_events "
                                      "WHERE policy_version_id = %s AND event_type IN "
                                      "('DOCUMENT_REVIEW_ATTESTED', 'ATTESTATION_REVOKED') ORDER BY id DESC LIMIT 1",
                                      (version_id,)).fetchone()
        blocker_codes = {item.get("code") for item in (readiness.get("blockers") or [])}
        active = bool(last_attestation and last_attestation["event_type"] == "DOCUMENT_REVIEW_ATTESTED")
        stale = active and bool({"ATTESTATION_STALE_RUN", "ATTESTATION_STALE_STATE"} & blocker_codes)
        return {"version": version, "strategy": "FULL_DOCUMENT_V3", "run": run, "rules": rules,
                "issues": issues, "sections": sections, "readiness": readiness,
                "attestation": {"exists": active, "stale": stale,
                                "actor": last_attestation["actor"] if active else None,
                                "created_at": last_attestation["created_at"] if active else None},
                "events": events}
    return v3_call(action)


@router.post("/policy-versions/{version_id}/v3/rules/{rule_id}/approve")
def v3_approve(version_id: int, rule_id: str, body: V3ApproveBody, who: str = Depends(actor)):
    def action(db):
        _require_v3(db, version_id)
        return approve_rule(db, version_id, rule_id, who,
                            body.severity.value if body.severity else None, body.mandatory, body.weight, body.note or "")
    return v3_call(action, who, "FULL_DOCUMENT_V3 rule disetujui")


@router.post("/policy-versions/{version_id}/v3/rules/{rule_id}/reject")
def v3_reject(version_id: int, rule_id: str, body: V3RejectBody, who: str = Depends(actor)):
    def action(db):
        _require_v3(db, version_id)
        return reject_rule(db, version_id, rule_id, who, body.note)
    return v3_call(action, who, "FULL_DOCUMENT_V3 rule ditolak")


@router.patch("/policy-versions/{version_id}/v3/rules/{rule_id}")
def v3_edit(version_id: int, rule_id: str, body: V3EditBody, who: str = Depends(actor)):
    def action(db):
        _require_v3(db, version_id)
        return edit_v3_rule(db, version_id, rule_id, who, body.changes)
    return v3_call(action, who, "FULL_DOCUMENT_V3 rule diedit")


@router.post("/policy-versions/{version_id}/v3/rules/bulk-approve")
def v3_bulk_approve(version_id: int, body: V3BulkApproveBody, who: str = Depends(actor)):
    def action(db):
        _require_v3(db, version_id)
        return bulk_approve_v3(db, version_id, [item.model_dump(mode="json") for item in body.items], who,
                               note=body.note or "")
    return v3_call(action, who, "FULL_DOCUMENT_V3 persetujuan rule massal")


@router.post("/policy-versions/{version_id}/v3/rules", status_code=201)
def v3_add_rule(version_id: int, body: V3ManualRule, who: str = Depends(actor)):
    def action(db):
        _require_v3(db, version_id)
        data = body.model_dump(mode="json")
        return add_v3_manual_rule(db, version_id, who, data.pop("section_id"), data.pop("anchor_hint"),
                                  data.pop("requirement"), data.pop("obligation"), data.pop("subject"),
                                  data.pop("evaluation_type"), data.pop("evidence_sources"), data.pop("criteria"),
                                  data.pop("severity"), data.pop("mandatory"), **data)
    return v3_call(action, who, "FULL_DOCUMENT_V3 rule manual ditambahkan")


@router.post("/policy-versions/{version_id}/v3/issues/{issue_id}/resolve")
def v3_resolve_issue(version_id: int, issue_id: int, body: V3IssueResolveBody, who: str = Depends(actor)):
    def action(db):
        _require_v3(db, version_id)
        return resolve_issue(db, version_id, issue_id, who, body.resolution_kind, body.note)
    return v3_call(action, who, "FULL_DOCUMENT_V3 issue diselesaikan")


@router.post("/policy-versions/{version_id}/v3/attest")
def v3_attest(version_id: int, who: str = Depends(actor)):
    def action(db):
        _require_v3(db, version_id)
        return attest_document_review(db, version_id, who)
    return v3_call(action, who, "FULL_DOCUMENT_V3 dokumen diattest")


@router.post("/policy-versions/{version_id}/v3/attest/revoke")
def v3_revoke_attestation(version_id: int, body: V3RevokeBody, who: str = Depends(actor)):
    def action(db):
        _require_v3(db, version_id)
        return revoke_attestation(db, version_id, who, body.note)
    return v3_call(action, who, "FULL_DOCUMENT_V3 attestation dicabut")


@router.get("/policy-versions/{version_id}/v3/readiness")
def v3_readiness(version_id: int, who: str = Depends(actor)):
    def action(db):
        _require_v3(db, version_id)
        return get_readiness(db, version_id)
    return v3_call(action)


@router.get("/policy-versions/{version_id}/v3/events")
def v3_events(version_id: int, who: str = Depends(actor)):
    def action(db):
        _require_v3(db, version_id)
        return db.execute("SELECT * FROM policy_review_events WHERE policy_version_id = %s "
                          "ORDER BY created_at, id", (version_id,)).fetchall()
    return v3_call(action)


@router.get("/policy-versions/{version_id}/compile-runs")
def list_runs(version_id: int):
    def action(db):
        return db.execute("SELECT id, status, stage, extractor, model_id, prompt_version, requested_by, error_summary, "
                          "compiler_strategy, "
                          "created_at, started_at, finished_at FROM compile_runs WHERE policy_version_id = %s "
                          "ORDER BY id DESC", (version_id,)).fetchall()
    return call(action)


@router.post("/compile-runs/{run_id}/cancel")
def cancel_run(run_id: int, who: str = Depends(actor)):
    return call(lambda db: service.cancel_run(db, run_id, who), who)


@router.get("/policy-versions/{version_id}/review")
def review(version_id: int):
    def action(db):
        _require_legacy_version(db, version_id)
        return service.get_review(db, version_id)
    return call(action)


@router.patch("/policy-rules/{rule_id}")
def patch_rule(rule_id: int, body: RuleEdit, who: str = Depends(actor)):
    data = body.model_dump(exclude_unset=True)
    decision = data.pop("decision", None)
    for key in ("criteria", "applicability"):
        if key in data and data[key] is not None:
            data[key] = getattr(body, key).model_dump(mode="json")
    for key in ("obligation", "subject", "evaluation_type", "severity"):
        if data.get(key) is not None:
            data[key] = data[key].value if hasattr(data[key], "value") else data[key]
    def action(db):
        _legacy_target_version(db, "policy_rules", rule_id)
        return {"flags": service.edit_rule(db, rule_id, data, decision, who)}
    return call(action, who)


@router.post("/policy-rules/{rule_id}/review")
def review_rule(rule_id: int, body: DecisionBody, who: str = Depends(actor)):
    def action(db):
        _legacy_target_version(db, "policy_rules", rule_id)
        if body.decision == "PROPOSED":
            return {"flags": service.reopen_rule(db, rule_id)}
        return {"flags": service.edit_rule(db, rule_id, {}, body.decision, who)}
    return call(action, who)


@router.post("/policy-versions/{version_id}/rules/bulk-review")
def bulk_review(version_id: int, body: BulkReview, who: str = Depends(actor)):
    def action(db):
        _require_legacy_version(db, version_id)
        return service.bulk_review(db, version_id, body.rule_ids, body.decision,
                                   body.severity.value if body.severity else None,
                                   body.mandatory, body.weight, who)
    return call(action, who)


@router.post("/policy-versions/{version_id}/rules", status_code=201)
def add_rule(version_id: int, body: ManualRule, who: str = Depends(actor)):
    data = body.model_dump(mode="json")
    def action(db):
        _require_legacy_version(db, version_id)
        return service.add_manual_rule(db, version_id, data, who)
    return call(action, who)


@router.post("/policy-versions/{version_id}/not-requirements", status_code=201)
def add_not_requirement(version_id: int, body: NotRequirementBody, who: str = Depends(actor)):
    def action(db):
        _require_legacy_version(db, version_id)
        return service.add_not_requirement(db, version_id, body.section_id, body.quote, body.reason, who)
    return call(action, who)


@router.post("/policy-not-requirements/{item_id}/review")
def review_not_requirement(item_id: int, body: DecisionBody, who: str = Depends(actor)):
    def action(db):
        _legacy_target_version(db, "policy_not_requirements", item_id)
        return service.review_not_requirement(db, item_id, body.decision, who)
    return call(action, who)


@router.post("/policy-unresolved/{item_id}/resolve")
def resolve_item(item_id: int, body: ResolveBody, who: str = Depends(actor)):
    def action(db):
        _legacy_target_version(db, "policy_unresolved_items", item_id)
        return service.resolve_unresolved(db, item_id, body.note, who)
    return call(action, who)


@router.post("/policy-versions/{version_id}/activate")
def activate(version_id: int, body: ActivateBody | None = None, who: str = Depends(actor)):
    effective = body.effective_from if body else None
    return call(lambda db: service.activate(db, version_id, who, effective), who)


@router.post("/policy-versions/{version_id}/discard")
def discard(version_id: int, body: ReasonBody | None = None, who: str = Depends(actor)):
    return call(lambda db: service.discard(db, version_id, who, body.reason if body else None), who)


@router.post("/policy-versions/{version_id}/deactivate")
def deactivate(version_id: int, body: ReasonBody | None = None, who: str = Depends(actor)):
    return call(lambda db: service.deactivate(db, version_id, who, body.reason if body else None), who)


@router.post("/policy-versions/{version_id}/check-source")
def check_source(version_id: int, who: str = Depends(actor)):
    """Re-export the document from Outline and compare its hash with the stored source."""
    def load(db):
        version = service.get_version(db, version_id)
        meta = version["source_meta"] or {}
        if version["source_type"] != "OUTLINE" or not meta.get("document_id"):
            raise service.ServiceError(409, "Versi ini tidak berasal dari Outline")
        return meta["document_id"]

    document_id = call(load)
    try:
        current = OutlineClient().export_markdown(document_id)
    except OutlineError as error:
        raise HTTPException(error.status, detail={"error": str(error)}) from None
    digest = hashlib.sha256(current.encode("utf-8")).hexdigest()
    return call(lambda db: service.record_source_check(db, version_id, digest), who)
