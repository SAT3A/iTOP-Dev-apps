"""Admin review operations for FULL_DOCUMENT_V3 plans.

Every mutation serializes on the version row and records its own append-only event.
The caller owns the transaction and commit/rollback policy.
"""
import re
from datetime import date, datetime

import psycopg
from psycopg.types.json import Jsonb

from app.policy.shared.assemble import assign_rule_ids, quote_hash, rule_prefix
from app.policy.shared.contract import Obligation, RuleSubject, Severity
from policy.full_document_persist import get_readiness
from policy.rule_grounding import ground_candidates
from policy.service import ServiceError, _resolve_evaluation, set_actor
from app.policy.shared.splitter import split_markdown


class ReviewError(Exception):
    def __init__(self, code, message, detail=None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.detail = detail or {}


EDITABLE_FIELDS = {
    "requirement", "obligation", "subject", "evaluation_type", "validator_name", "validator_params",
    "needs_validator", "applicability", "evidence_sources", "criteria", "severity", "mandatory", "weight",
    "ambiguities", "depends_on",
}
JSON_FIELDS = {"validator_params", "applicability", "evidence_sources", "criteria", "ambiguities", "depends_on"}
ISSUE_RESOLUTIONS = {
    "RULE_EDITED", "RULE_REJECTED", "SOURCE_CORRECTED", "RULE_ADDED", "ACCEPTED_AS_IS_WITH_REASON",
}


def _json_safe(value):
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, dict):
        return {key: _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    return value


def _review_context(db, version_id):
    version = db.execute("SELECT * FROM policy_versions WHERE id = %s FOR UPDATE", (version_id,)).fetchone()
    if not version:
        raise ReviewError("VERSION_NOT_FOUND", "Versi policy tidak ditemukan")
    if version["lifecycle_status"] != "IN_REVIEW":
        raise ReviewError("VERSION_NOT_IN_REVIEW", "Versi harus berstatus IN_REVIEW")
    run = db.execute("SELECT * FROM compile_runs WHERE id = %s AND policy_version_id = %s",
                     (version["current_compile_run_id"], version_id)).fetchone()
    if not run or run["compiler_strategy"] != "FULL_DOCUMENT_V3":
        raise ReviewError("RUN_NOT_V3", "Run saat ini bukan FULL_DOCUMENT_V3")
    return version, run


def _rule(db, version_id, rule_id):
    row = db.execute("SELECT * FROM policy_rules WHERE policy_version_id = %s AND rule_id = %s FOR UPDATE",
                     (version_id, rule_id)).fetchone()
    if not row:
        raise ReviewError("RULE_NOT_FOUND", "Rule tidak ditemukan pada versi ini", {"rule_id": rule_id})
    return row


def _check_reviewable(rule):
    refs = rule["source_refs"] or []
    if not refs:
        raise ReviewError("SOURCE_REFS_REQUIRED", "Rule wajib memiliki sumber terverifikasi")
    if sum(ref.get("role") == "PRIMARY" for ref in refs) != 1:
        raise ReviewError("PRIMARY_SOURCE_REQUIRED", "Rule harus memiliki tepat satu sumber PRIMARY")
    criteria = rule["criteria"] or {}
    if not isinstance(criteria.get("pass_when"), list) or not criteria["pass_when"]:
        raise ReviewError("PASS_CRITERIA_REQUIRED", "criteria.pass_when wajib diisi")
    if not isinstance(criteria.get("fail_when"), list) or not criteria["fail_when"]:
        raise ReviewError("FAIL_CRITERIA_REQUIRED", "criteria.fail_when wajib diisi")
    if not rule["evidence_sources"]:
        raise ReviewError("EVIDENCE_REQUIRED", "evidence_sources wajib diisi")


def _validate_severity_mandatory(severity, mandatory):
    if severity is None:
        raise ReviewError("SEVERITY_REQUIRED", "severity harus dipilih admin")
    if mandatory is None or not isinstance(mandatory, bool):
        raise ReviewError("MANDATORY_REQUIRED", "mandatory harus dipilih admin")
    try:
        Severity(severity)
    except ValueError:
        raise ReviewError("INVALID_SEVERITY", "severity tidak dikenal") from None


def _event(db, version_id, actor, event_type, *, run_id=None, rule_pk=None, issue_pk=None,
           before=None, after=None, fingerprint=None):
    row = db.execute("""
        INSERT INTO policy_review_events
            (policy_version_id, compile_run_id, policy_rule_id, unresolved_item_id, event_type, actor,
             before_state, after_state, state_fingerprint)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING *
    """, (version_id, run_id, rule_pk, issue_pk, event_type, actor or "", Jsonb(_json_safe(before or {})),
          Jsonb(_json_safe(after or {})),
          fingerprint)).fetchone()
    return row


def _event_rule_state(rule):
    fields = ("review_status", "reviewed_by", "severity", "mandatory", "weight", "requirement", "obligation",
              "subject", "evaluation_type", "validator_name", "validator_params", "needs_validator",
              "applicability", "evidence_sources", "criteria", "ambiguities", "depends_on")
    return {key: rule[key] for key in fields}


def approve_rule(db, version_id, rule_id, actor, severity, mandatory, weight=None, note=""):
    version, run = _review_context(db, version_id)
    rule = _rule(db, version_id, rule_id)
    if rule["review_status"] != "PROPOSED":
        raise ReviewError("RULE_NOT_PROPOSED", "Hanya rule PROPOSED yang dapat disetujui")
    _check_reviewable(rule)
    _validate_severity_mandatory(severity, mandatory)
    issue = db.execute("""
        SELECT id FROM policy_unresolved_items
         WHERE policy_version_id = %s AND candidate_key = %s AND resolved_at IS NULL
         ORDER BY id LIMIT 1
    """, (version_id, rule["local_key"])).fetchone()
    if issue:
        raise ReviewError("OPEN_CANDIDATE_ISSUE", "Kandidat memiliki issue terbuka", {"issue_id": issue["id"]})
    chosen_weight = rule["weight"] if weight is None else weight
    if not isinstance(chosen_weight, int) or chosen_weight < 1:
        raise ReviewError("INVALID_WEIGHT", "weight harus bilangan bulat minimal 1")
    before = {key: rule[key] for key in ("review_status", "reviewed_by", "reviewed_at", "severity", "mandatory", "weight")}
    updated = db.execute("""
        UPDATE policy_rules SET review_status = 'APPROVED', reviewed_by = %s, reviewed_at = now(),
            severity = %s, mandatory = %s, weight = %s
        WHERE id = %s RETURNING *
    """, (actor, severity, mandatory, chosen_weight, rule["id"])).fetchone()
    after = {"review_status": "APPROVED", "reviewed_by": actor, "reviewed_at": updated["reviewed_at"],
             "severity": severity, "mandatory": mandatory, "weight": chosen_weight}
    note = note.strip()[:1000] if isinstance(note, str) else ""
    if note:
        after["note"] = note
    set_actor(db, actor, "rule disetujui")
    event = _event(db, version_id, actor, "RULE_APPROVED", run_id=run["id"], rule_pk=rule["id"],
                   before=before, after=after)
    return {"rule": updated, "event": event}


def bulk_approve(db, version_id, items, actor, note=""):
    accepted, rejected = [], []
    for index, item in enumerate(items or []):
        try:
            with db.transaction():
                accepted.append(approve_rule(
                    db, version_id, item.get("rule_id"), actor, item.get("severity"), item.get("mandatory"),
                    item.get("weight"), item.get("note") or note))
        except ReviewError as error:
            rejected.append({"rule_id": item.get("rule_id"), "index": index,
                             "code": error.code, "message": error.message, "detail": error.detail})
        except psycopg.Error as error:
            rejected.append({"rule_id": item.get("rule_id"), "index": index,
                             "code": "DATABASE_CONSTRAINT", "message": error.diag.message_primary or "constraint error"})
    return {"approved": accepted, "rejected": rejected}


def edit_rule(db, version_id, rule_id, actor, changes):
    version, run = _review_context(db, version_id)
    changes = dict(changes or {})
    forbidden = sorted(set(changes) - EDITABLE_FIELDS)
    if forbidden:
        raise ReviewError("IMMUTABLE_FIELDS", "Perubahan memuat field sumber/identitas yang tidak boleh diubah",
                          {"fields": forbidden})
    rule = _rule(db, version_id, rule_id)
    if rule["review_status"] not in ("PROPOSED", "APPROVED", "EDITED"):
        raise ReviewError("RULE_NOT_EDITABLE", "Status rule tidak dapat diedit")
    _check_reviewable(rule)
    issue = db.execute("SELECT id FROM policy_unresolved_items WHERE policy_version_id = %s AND candidate_key = %s "
                       "AND resolved_at IS NULL ORDER BY id LIMIT 1", (version_id, rule["local_key"])).fetchone()
    if issue:
        raise ReviewError("OPEN_CANDIDATE_ISSUE", "Kandidat memiliki issue terbuka", {"issue_id": issue["id"]})
    values = dict(changes)
    if {"evaluation_type", "validator_name", "validator_params", "needs_validator"} & set(changes):
        try:
            etype, name, params, needs = _resolve_evaluation(
                changes.get("evaluation_type", rule["evaluation_type"]),
                changes.get("validator_name", rule["validator_name"]),
                changes.get("validator_params", rule["validator_params"]))
        except (ServiceError, ValueError, TypeError) as error:
            raise ReviewError("INVALID_EVALUATION", "Kombinasi evaluation/validator tidak valid",
                              {"reason": getattr(error, "message", str(error))}) from None
        values.update(evaluation_type=etype, validator_name=name, validator_params=params, needs_validator=needs)
    for key, enum in (("obligation", Obligation), ("subject", RuleSubject), ("severity", Severity)):
        if key in values and values[key] is not None:
            try:
                values[key] = enum(values[key]).value
            except ValueError:
                raise ReviewError("INVALID_" + key.upper(), f"Nilai {key} tidak dikenal") from None
    if "mandatory" in values and values["mandatory"] is not None and not isinstance(values["mandatory"], bool):
        raise ReviewError("INVALID_MANDATORY", "mandatory harus boolean")
    if "weight" in values and (not isinstance(values["weight"], int) or values["weight"] < 1):
        raise ReviewError("INVALID_WEIGHT", "weight harus bilangan bulat minimal 1")
    _validate_severity_mandatory(values.get("severity", rule["severity"]),
                                 values.get("mandatory", rule["mandatory"]))
    if not values:
        raise ReviewError("NO_CHANGES", "Tidak ada perubahan")
    before_all = _event_rule_state(rule)
    sets, params = [], []
    for key, value in values.items():
        sets.append(f"{key} = %s")
        params.append(Jsonb(value) if key in JSON_FIELDS else value)
    sets.extend(("review_status = 'EDITED'", "reviewed_by = %s", "reviewed_at = now()"))
    params.extend((actor, rule["id"]))
    updated = db.execute(f"UPDATE policy_rules SET {', '.join(sets)} WHERE id = %s RETURNING *", params).fetchone()
    after_all = _event_rule_state(updated)
    before = {key: before_all.get(key) for key in values if before_all.get(key) != after_all.get(key)}
    after = {key: after_all.get(key) for key in values if before_all.get(key) != after_all.get(key)}
    before["review_status"] = before_all["review_status"]
    after.update(review_status="EDITED", reviewed_by=actor, reviewed_at=updated["reviewed_at"])
    set_actor(db, actor, "rule diedit")
    event = _event(db, version_id, actor, "RULE_EDITED", run_id=run["id"], rule_pk=rule["id"],
                   before=before, after=after)
    return {"rule": updated, "event": event}


def reject_rule(db, version_id, rule_id, actor, note):
    version, run = _review_context(db, version_id)
    rule = _rule(db, version_id, rule_id)
    if not isinstance(note, str) or len(note.strip()) < 5:
        raise ReviewError("REJECTION_NOTE_REQUIRED", "Catatan penolakan minimal 5 karakter")
    if rule["review_status"] == "REJECTED":
        raise ReviewError("RULE_ALREADY_REJECTED", "Rule sudah ditolak")
    before = {"review_status": rule["review_status"], "reviewed_by": rule["reviewed_by"]}
    updated = db.execute("UPDATE policy_rules SET review_status = 'REJECTED', reviewed_by = %s, reviewed_at = now() "
                         "WHERE id = %s RETURNING *", (actor, rule["id"])).fetchone()
    set_actor(db, actor, "rule ditolak")
    event = _event(db, version_id, actor, "RULE_REJECTED", run_id=run["id"], rule_pk=rule["id"],
                   before=before, after={"review_status": "REJECTED", "reviewed_by": actor,
                                         "reviewed_at": updated["reviewed_at"], "note": note.strip()})
    return {"rule": updated, "event": event}


def add_manual_rule(db, version_id, actor, section_id, anchor_hint, requirement, obligation, subject,
                    evaluation_type, evidence_sources, criteria, severity, mandatory, *, validator_name=None,
                    validator_params=None, applicability=None, weight=1, ambiguities=None, depends_on=None):
    version, run = _review_context(db, version_id)
    _validate_severity_mandatory(severity, mandatory)
    if not isinstance(requirement, str) or not requirement.strip():
        raise ReviewError("REQUIREMENT_REQUIRED", "requirement wajib diisi")
    if not isinstance(criteria, dict) or not criteria.get("pass_when") or not criteria.get("fail_when"):
        raise ReviewError("CRITERIA_REQUIRED", "criteria.pass_when dan criteria.fail_when wajib diisi")
    if not isinstance(evidence_sources, list) or not evidence_sources:
        raise ReviewError("EVIDENCE_REQUIRED", "evidence_sources wajib diisi")
    if not isinstance(weight, int) or weight < 1:
        raise ReviewError("INVALID_WEIGHT", "weight harus bilangan bulat minimal 1")
    try:
        Obligation(obligation)
        RuleSubject(subject)
        etype, validator_name, validator_params, needs_validator = _resolve_evaluation(
            evaluation_type, validator_name, validator_params or {})
    except (ValueError, TypeError, ServiceError) as error:
        raise ReviewError("INVALID_RULE", "Field rule manual tidak valid",
                          {"reason": getattr(error, "message", str(error))}) from None

    section = db.execute("SELECT section_id FROM policy_sections WHERE policy_version_id = %s AND section_id = %s",
                         (version_id, section_id)).fetchone()
    if not section:
        raise ReviewError("SECTION_NOT_FOUND", "Section tidak ditemukan pada versi ini", {"section_id": section_id})
    candidate_key = "manual-grounding"
    grounded = ground_candidates([{"candidate_key": candidate_key, "source_refs": [
        {"section_id": section_id, "anchor_hint": anchor_hint}]}], version["source_markdown"], version["source_hash"])
    if len(grounded.grounded) != 1:
        issues = [{"issue_code": item.issue_code, "section_id": item.section_id} for item in grounded.issues]
        code = "SOURCE_AMBIGUOUS" if any(item["issue_code"] == "SOURCE_AMBIGUOUS" for item in issues) else "SOURCE_UNVERIFIED"
        raise ReviewError(code, "Sumber rule manual tidak terverifikasi secara unik", {"issues": issues})
    found = grounded.grounded[0]
    primary = found.primary
    refs = found.source_refs
    src = split_markdown(version["source_markdown"])
    sec = next(item for item in src.sections if item.section_id == primary["section_id"])
    quote_offset = src.text.find(primary["source_quote"], sec.start_offset, sec.end_offset)
    if quote_offset < 0:
        raise ReviewError("SOURCE_UNVERIFIED", "Kutipan sumber tidak ditemukan pada snapshot")

    local_rows = db.execute("SELECT local_key FROM policy_rules WHERE policy_version_id = %s AND local_key LIKE 'manual-%%'",
                            (version_id,)).fetchall()
    nums = [int(match.group(1)) for row in local_rows
            if (match := re.fullmatch(r"manual-(\d+)", row["local_key"]))]
    local_key = f"manual-{max(nums, default=0) + 1}"
    existing_rows = db.execute("SELECT r.policy_version_id, r.rule_id, r.quote_hash, r.requirement "
                                "FROM policy_rules r JOIN policy_versions v ON v.id = r.policy_version_id "
                                "WHERE v.policy_id = %s", (version["policy_id"],)).fetchall()
    occupied_ids = {row["rule_id"] for row in existing_rows if row["policy_version_id"] == version_id}
    existing = [(row["rule_id"], ("occupied:" + row["quote_hash"] if row["rule_id"] in occupied_ids else row["quote_hash"]),
                 " ".join(row["requirement"].split()).lower()) for row in existing_rows]
    slug = db.execute("SELECT slug FROM policies WHERE id = %s", (version["policy_id"],)).fetchone()["slug"]
    rule_id = assign_rule_ids(rule_prefix(slug), [(local_key, primary["source_quote"], requirement)], existing)[local_key]
    _check_reviewable({"source_refs": refs, "criteria": criteria, "evidence_sources": evidence_sources})
    updated = db.execute("""
        INSERT INTO policy_rules (
            policy_version_id, compile_run_id, rule_id, local_key, section_id, line_start, line_end,
            source_quote, quote_hash, requirement, obligation, subject, evaluation_type, validator_name,
            validator_params, needs_validator, applicability, evidence_sources, criteria, depends_on,
            ambiguities, llm_proposal, created_by_admin, review_status, severity, mandatory, weight,
            reviewed_by, reviewed_at, source_refs
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                  NULL, true, 'APPROVED', %s, %s, %s, %s, now(), %s) RETURNING *
    """, (version_id, run["id"], rule_id, local_key, primary["section_id"], primary["line_start"], primary["line_end"],
          primary["source_quote"], primary["quote_hash"], requirement, Obligation(obligation).value, RuleSubject(subject).value,
          etype, validator_name, Jsonb(validator_params), needs_validator, Jsonb(applicability or {}),
          Jsonb(evidence_sources), Jsonb(criteria), Jsonb(depends_on or []), Jsonb(ambiguities or []),
          severity, mandatory, weight, actor, Jsonb(refs))).fetchone()
    set_actor(db, actor, "rule manual ditambahkan")
    event = _event(db, version_id, actor, "RULE_ADDED", run_id=run["id"], rule_pk=updated["id"],
                   after={"review_status": "APPROVED", "created_by_admin": True, "rule_id": rule_id})
    return {"rule": updated, "event": event}


def resolve_issue(db, version_id, issue_id, actor, resolution_kind, note):
    _review_context(db, version_id)
    if resolution_kind not in ISSUE_RESOLUTIONS:
        raise ReviewError("INVALID_RESOLUTION_KIND", "Jenis resolusi tidak dikenal")
    minimum = 20 if resolution_kind == "ACCEPTED_AS_IS_WITH_REASON" else 10
    if not isinstance(note, str) or len(note.strip()) < minimum:
        raise ReviewError("RESOLUTION_NOTE_REQUIRED", f"Catatan resolusi minimal {minimum} karakter")
    issue = db.execute("SELECT * FROM policy_unresolved_items WHERE id = %s AND policy_version_id = %s FOR UPDATE",
                       (issue_id, version_id)).fetchone()
    if not issue:
        raise ReviewError("ISSUE_NOT_FOUND", "Issue tidak ditemukan pada versi ini", {"issue_id": issue_id})
    if issue["resolved_at"] is not None:
        raise ReviewError("ISSUE_ALREADY_RESOLVED", "Issue sudah diselesaikan")
    updated = db.execute("""
        UPDATE policy_unresolved_items SET resolved_at = now(), resolved_by = %s, resolution_note = %s
         WHERE id = %s RETURNING *
    """, (actor, note.strip(), issue_id)).fetchone()
    set_actor(db, actor, "issue diselesaikan")
    event = _event(db, version_id, actor, "ISSUE_RESOLVED", issue_pk=issue_id,
                   before={"resolved_at": None}, after={"resolution_kind": resolution_kind})
    return {"issue": updated, "event": event}


def attest_document_review(db, version_id, actor):
    version, run = _review_context(db, version_id)
    fingerprint = db.execute("SELECT policy_state_fingerprint(%s) AS fingerprint", (version_id,)).fetchone()["fingerprint"]
    set_actor(db, actor, "dokumen ditinjau penuh")
    try:
        with db.transaction():
            event = _event(db, version_id, actor, "DOCUMENT_REVIEW_ATTESTED", run_id=run["id"],
                           after={"event_type": "DOCUMENT_REVIEW_ATTESTED"}, fingerprint=fingerprint)
    except psycopg.Error as error:
        readiness = get_readiness(db, version_id)
        blockers = readiness.get("blockers", []) if isinstance(readiness, dict) else []
        raise ReviewError("ATTESTATION_BLOCKED", "Attestation ditolak oleh guard database",
                          {"blockers": blockers, "reason": error.diag.message_primary or "database guard"}) from None
    return event


def revoke_attestation(db, version_id, actor, note):
    version, run = _review_context(db, version_id)
    if not isinstance(note, str) or len(note.strip()) < 5:
        raise ReviewError("REVOCATION_NOTE_REQUIRED", "Catatan pencabutan minimal 5 karakter")
    last = db.execute("SELECT event_type FROM policy_review_events WHERE policy_version_id = %s "
                      "AND event_type IN ('DOCUMENT_REVIEW_ATTESTED', 'ATTESTATION_REVOKED') ORDER BY id DESC LIMIT 1",
                      (version_id,)).fetchone()
    if not last or last["event_type"] != "DOCUMENT_REVIEW_ATTESTED":
        raise ReviewError("ATTESTATION_NOT_ACTIVE", "Tidak ada attestation aktif untuk dicabut")
    set_actor(db, actor, "attestation dicabut")
    return _event(db, version_id, actor, "ATTESTATION_REVOKED", after={"note": note.strip()})


def activate_version(db, version_id, actor, effective_from=None):
    version, run = _review_context(db, version_id)
    db.execute("SELECT id FROM policies WHERE id = %s FOR UPDATE", (version["policy_id"],))
    set_actor(db, actor, "versi FULL_DOCUMENT_V3 diaktifkan")
    try:
        with db.transaction():
            db.execute("UPDATE policy_versions SET lifecycle_status = 'DEACTIVATED', "
                       "deactivation_reason = 'SUPERSEDED', retired_at = now() "
                       "WHERE policy_id = %s AND lifecycle_status = 'ACTIVE'", (version["policy_id"],))
            updated = db.execute("""
                UPDATE policy_versions SET lifecycle_status = 'ACTIVE', published_at = now(),
                    effective_from = COALESCE(%s, now()) WHERE id = %s RETURNING *
            """, (effective_from, version_id)).fetchone()
    except psycopg.Error as error:
        message = error.diag.message_primary or ""
        if "tidak bisa diaktifkan" not in message.lower():
            raise
        readiness = get_readiness(db, version_id)
        blockers = readiness.get("blockers", []) if isinstance(readiness, dict) else []
        raise ReviewError("ACTIVATION_BLOCKED", "Versi tidak bisa diaktifkan", {"blockers": blockers}) from None
    return updated
