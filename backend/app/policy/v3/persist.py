"""Persistence boundary for FULL_DOCUMENT_V3 compiler plans.

All functions use the caller's transaction. In particular, persist_plan never commits.
"""
import hashlib
import json

from psycopg.types.json import Jsonb

from app.policy.service import set_actor
from app.policy.shared.splitter import split_markdown


class PersistError(Exception):
    def __init__(self, code, message, detail=None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.detail = detail or {}


def _plain(value):
    if isinstance(value, str):
        try:
            return json.loads(value)
        except (TypeError, ValueError):
            return value
    return value


def _is_incomplete(plan):
    report = plan.get("validation_report") or {}
    scan = report.get("scan") or {}
    issues = plan.get("issues") or []
    if scan.get("complete") is not True or scan.get("truncated") is True:
        return True
    if any(issue.get("issue_code") == "DOCUMENT_TOO_LARGE" for issue in issues):
        return True
    # Budget/deadline/cancellation indicators may be surfaced in nested diagnostics.
    def flagged(value):
        if isinstance(value, dict):
            for key, item in value.items():
                normalized = str(key).lower()
                if normalized in {"budget_hit", "deadline_hit", "cancelled", "canceled", "cancel_requested"} and item:
                    return True
                if flagged(item):
                    return True
        elif isinstance(value, list):
            return any(flagged(item) for item in value)
        return False
    return flagged(report) or flagged(plan.get("extract_output") or {})


def _section_rows(markdown):
    src = split_markdown(markdown)
    return src, [{
        "section_id": section.section_id,
        "position": section.position,
        "level": section.level,
        "heading": section.heading,
        "anchor": section.anchor,
        "start_line": section.start_line,
        "end_line": section.end_line,
        "content_hash": section.content_hash,
        "text": section.text,
    } for section in src.sections]


def _validate_rule_source(rule, markdown, sections):
    refs = rule.get("source_refs") or []
    if not isinstance(refs, list):
        raise PersistError("INVALID_SOURCE_REFS", "source_refs harus berupa array", {"local_key": rule.get("local_key")})
    if not refs:
        raise PersistError("SOURCE_REFS_REQUIRED", "Rule FULL_DOCUMENT_V3 wajib memiliki sumber terverifikasi",
                           {"local_key": rule.get("local_key")})
    primaries = [ref for ref in refs if ref.get("role") == "PRIMARY"]
    if refs and len(primaries) != 1:
        raise PersistError("PRIMARY_SOURCE_INVALID", "source_refs harus memiliki tepat satu PRIMARY",
                           {"local_key": rule.get("local_key"), "primary_count": len(primaries)})
    if refs:
        primary = primaries[0]
        columns = (rule.get("section_id"), rule.get("line_start"), rule.get("line_end"), rule.get("source_quote"))
        referenced = (primary.get("section_id"), primary.get("line_start"), primary.get("line_end"), primary.get("exact_quote"))
        if referenced != columns:
            raise PersistError("PRIMARY_SOURCE_MISMATCH", "PRIMARY source_refs tidak sama dengan kolom primary",
                               {"local_key": rule.get("local_key")})
    for ref in refs:
        section_id = ref.get("section_id")
        quote = ref.get("exact_quote")
        section = sections.get(section_id)
        line_start, line_end = ref.get("line_start"), ref.get("line_end")
        if (section is None or not isinstance(quote, str) or not quote or quote not in section["text"] or
                not isinstance(line_start, int) or not isinstance(line_end, int) or
                line_start < section["start_line"] or line_end > section["end_line"] or line_end < line_start):
            raise PersistError("SOURCE_NOT_GROUNDED", "Kutipan source_refs tidak terverifikasi pada snapshot",
                               {"local_key": rule.get("local_key"), "section_id": section_id})


def _insert_rule(db, version_id, run_id, rule):
    return db.execute("""
        INSERT INTO policy_rules (
            policy_version_id, compile_run_id, rule_id, local_key, section_id, line_start, line_end,
            source_quote, quote_hash, requirement, obligation, subject, evaluation_type, validator_name,
            validator_params, needs_validator, applicability, evidence_sources, criteria, depends_on,
            ambiguities, llm_proposal, severity, mandatory, weight, source_refs
        ) VALUES (
            %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s
        ) RETURNING id
    """, (
        version_id, run_id, rule["rule_id"], rule["local_key"], rule["section_id"], rule["line_start"],
        rule["line_end"], rule["source_quote"], rule["quote_hash"], rule["requirement"], rule["obligation"],
        rule["subject"], rule["evaluation_type"], rule.get("validator_name"), Jsonb(rule.get("validator_params") or {}),
        bool(rule.get("needs_validator", False)), Jsonb(rule.get("applicability") or {}),
        Jsonb(rule.get("evidence_sources") or []), Jsonb(rule.get("criteria") or {}),
        Jsonb(rule.get("depends_on") or []), Jsonb(rule.get("ambiguities") or []),
        Jsonb(rule.get("llm_proposal") or {}), rule.get("severity"), rule.get("mandatory"),
        rule.get("weight", 1), Jsonb(rule.get("source_refs") or []),
    )).fetchone()


def _insert_issue(db, version_id, run_id, issue, sections):
    section_id = issue.get("section_id")
    quote = issue.get("quote")
    if section_id not in sections:
        section_id, quote = None, None
    kind = issue.get("kind") or "AMBIGUITY"
    if kind not in {"AMBIGUITY", "CONFLICT", "UNREADABLE_ASSET", "UNRESOLVED_REFERENCE"}:
        kind = "AMBIGUITY"
    origin = issue.get("origin") or "VALIDATE"
    if origin not in {"EXTRACT", "VALIDATE", "OMISSION_CHECK", "MANUAL"}:
        origin = "VALIDATE"
    return db.execute("""
        INSERT INTO policy_unresolved_items
            (policy_version_id, compile_run_id, origin, kind, description, section_id, quote, issue_code, candidate_key)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id
    """, (version_id, run_id, origin, kind, str(issue.get("description") or "V3 issue"), section_id,
          quote if section_id else None, issue.get("issue_code"), issue.get("candidate_key") or None)).fetchone()


def persist_plan(db, *, version_id, run_id, plan, markdown, actor):
    """Persist a complete V3 plan atomically inside the caller's transaction."""
    version = db.execute("SELECT * FROM policy_versions WHERE id = %s FOR UPDATE", (version_id,)).fetchone()
    if not version:
        raise PersistError("VERSION_NOT_FOUND", "Versi policy tidak ditemukan")
    if version["lifecycle_status"] != "COMPILING":
        raise PersistError("VERSION_NOT_COMPILING", "Versi harus berstatus COMPILING")
    run = db.execute("SELECT * FROM compile_runs WHERE id = %s AND policy_version_id = %s FOR UPDATE",
                     (run_id, version_id)).fetchone()
    if not run:
        raise PersistError("RUN_NOT_OF_VERSION", "Compile run tidak ditemukan pada versi tersebut")
    if run["status"] != "RUNNING" or run["compiler_strategy"] != "FULL_DOCUMENT_V3":
        raise PersistError("RUN_NOT_V3_RUNNING", "Compile run harus RUNNING dengan strategi FULL_DOCUMENT_V3")
    digest = hashlib.sha256(markdown.encode("utf-8")).hexdigest()
    if digest != version["source_hash"] or digest != run["input_hash"]:
        raise PersistError("SOURCE_HASH_MISMATCH", "SHA-256 markdown harus sama dengan source_hash dan input_hash")

    if _is_incomplete(plan):
        message = "Scan FULL_DOCUMENT_V3 tidak lengkap; hasil parsial tersimpan di extract_output/validation_report; bukan hasil lengkap"
        fail_run_v3(db, run_id, message, plan=plan, actor=actor)
        return {"status": "FAILED", "version_status": "DRAFT", "rules": 0,
                "issues": 0, "incomplete": True}

    sections = plan.get("rules")
    issues = plan.get("issues")
    if not isinstance(sections, list) or not isinstance(issues, list):
        raise PersistError("INVALID_PLAN", "Plan harus memuat arrays rules dan issues")
    src, section_rows = _section_rows(markdown)
    section_ids = {row["section_id"]: row for row in section_rows}
    for rule in sections:
        _validate_rule_source(rule, markdown, section_ids)

    set_actor(db, actor, "hasil FULL_DOCUMENT_V3 disimpan")
    for section in section_rows:
        db.execute("""
            INSERT INTO policy_sections
                (policy_version_id, section_id, position, level, heading, anchor, start_line, end_line, content_hash, text)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """, (version_id, section["section_id"], section["position"], section["level"], section["heading"],
              section["anchor"], section["start_line"], section["end_line"], section["content_hash"], section["text"]))
    for rule in sections:
        _insert_rule(db, version_id, run_id, rule)
    for issue in issues:
        _insert_issue(db, version_id, run_id, issue, set(section_ids))

    report = plan.get("validation_report") or {}
    scan = report.get("scan") or {}
    db.execute("""
        UPDATE compile_runs SET status = 'SUCCEEDED', stage = NULL, finished_at = now(), heartbeat_at = now(),
            document_map = %s, extract_output = %s, omission_report = %s, validation_report = %s,
            model_id = %s, prompt_version = 'full-document-v3', schema_version = '3.0'
        WHERE id = %s
    """, (Jsonb(plan.get("document_map") or {}), Jsonb(plan.get("extract_output") or {}),
          Jsonb(plan.get("omission_report") or {}), Jsonb(report), scan.get("model") or None, run_id))
    db.execute("UPDATE policy_versions SET current_compile_run_id = %s, lifecycle_status = 'IN_REVIEW' WHERE id = %s",
               (run_id, version_id))
    return {"status": "SUCCEEDED", "version_status": "IN_REVIEW", "sections": len(section_rows),
            "rules": len(sections), "issues": len(issues), "incomplete": False}


def fail_run_v3(db, run_id, message, plan=None, actor="compiler"):
    """Mark a V3 run failed in the caller's transaction (normally after a prior rollback)."""
    run = db.execute("SELECT policy_version_id, status FROM compile_runs WHERE id = %s FOR UPDATE", (run_id,)).fetchone()
    if not run:
        raise PersistError("RUN_NOT_FOUND", "Compile run tidak ditemukan")
    if run["status"] not in ("QUEUED", "RUNNING"):
        raise PersistError("RUN_NOT_OPEN", "Compile run bukan QUEUED atau RUNNING")
    set_actor(db, actor, "compile FULL_DOCUMENT_V3 gagal")
    if plan is None:
        db.execute("UPDATE compile_runs SET status = 'FAILED', stage = NULL, finished_at = now(), error_summary = %s "
                   "WHERE id = %s", (str(message)[:500], run_id))
    else:
        db.execute("""
            UPDATE compile_runs SET status = 'FAILED', stage = NULL, finished_at = now(), error_summary = %s,
                document_map = %s, extract_output = %s, omission_report = %s, validation_report = %s,
                model_id = %s, prompt_version = 'full-document-v3', schema_version = '3.0'
            WHERE id = %s
        """, (str(message)[:500], Jsonb(plan.get("document_map") or {}),
              Jsonb(plan.get("extract_output") or {}), Jsonb(plan.get("omission_report") or {}),
              Jsonb(plan.get("validation_report") or {}),
              ((plan.get("validation_report") or {}).get("scan") or {}).get("model") or None, run_id))
    db.execute("UPDATE policy_versions SET lifecycle_status = 'DRAFT' WHERE id = %s AND lifecycle_status = 'COMPILING'",
               (run["policy_version_id"],))
    return {"id": run_id, "status": "FAILED", "version_status": "DRAFT"}


def get_readiness(db, version_id):
    row = db.execute("SELECT policy_activation_readiness(%s) AS readiness", (version_id,)).fetchone()
    if not row:
        return {}
    return _plain(row["readiness"])


def assert_recompile_allowed(db, version_id):
    version = db.execute("SELECT id FROM policy_versions WHERE id = %s", (version_id,)).fetchone()
    if not version:
        raise PersistError("VERSION_NOT_FOUND", "Versi policy tidak ditemukan")
    has_event = db.execute("SELECT 1 FROM policy_review_events WHERE policy_version_id = %s LIMIT 1",
                           (version_id,)).fetchone()
    has_decision = db.execute("SELECT 1 FROM policy_rules WHERE policy_version_id = %s "
                              "AND review_status <> 'PROPOSED' LIMIT 1", (version_id,)).fetchone()
    if has_event or has_decision:
        raise PersistError("NEW_VERSION_REQUIRED", "Versi yang telah ditinjau tidak dapat dikompilasi ulang; buat versi DRAFT baru")
    return True


def clone_draft_version(db, version_id, actor):
    source = db.execute("SELECT * FROM policy_versions WHERE id = %s FOR UPDATE", (version_id,)).fetchone()
    if not source:
        raise PersistError("VERSION_NOT_FOUND", "Versi policy tidak ditemukan")
    if source["lifecycle_status"] not in ("DRAFT", "IN_REVIEW", "COMPILING"):
        raise PersistError("VERSION_NOT_CLONEABLE", "Hanya versi yang belum dipublikasikan yang dapat disalin")
    version_no = db.execute("SELECT COALESCE(MAX(version_no), 0) + 1 AS next_no FROM policy_versions WHERE policy_id = %s",
                            (source["policy_id"],)).fetchone()["next_no"]
    meta = _plain(source["source_meta"]) or {}
    meta = {**meta, "cloned_from": version_id}
    set_actor(db, actor, "membuat salinan DRAFT untuk kompilasi baru")
    row = db.execute("""
        INSERT INTO policy_versions (policy_id, version_no, source_type, source_markdown, source_hash, source_meta)
        VALUES (%s, %s, %s, %s, %s, %s) RETURNING *
    """, (source["policy_id"], version_no, source["source_type"], source["source_markdown"], source["source_hash"],
          Jsonb(meta))).fetchone()
    return row
