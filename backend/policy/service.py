"""Database operations of the policy compiler: compile runs, flags, review, activation.

Every public function takes an open connection (db) unless noted and raises ServiceError for expected problems.
The database enforces the lifecycle (migration 0005 triggers); this layer produces readable errors first.
"""
import hashlib
import logging
import os
from types import SimpleNamespace

from psycopg.types.json import Jsonb
from app.db import connect
from app.policy.shared.assemble import (
    build_plan, next_rule_number, norm_text, normalize_output, quote_hash, rule_only_ranges, rule_prefix,
)
from app.policy.shared.contract import (
    SCHEMA_VERSION, EvaluationType, FlagType, Obligation, RuleSubject, Severity, compute_flags_from_facts,
)
from app.policy.bedrock.extractors import ExtractorError, get_extractor
from app.policy.v2.provenance import build_basis
from app.policy.shared.registry import validate_validator
from app.policy.legacy.source_check import check_omission, compute_coverage, validate_compile_output, validate_document_map
from app.policy.shared.splitter import locate, split_markdown

logger = logging.getLogger(__name__)

STRUCTURAL = {"MISSING_SECTION", "UNKNOWN_SECTION"}
JSON_RULE_COLUMNS = {"validator_params", "applicability", "evidence_sources", "criteria"}


class ServiceError(Exception):
    def __init__(self, status, message, detail=None):
        super().__init__(message)
        self.status, self.message, self.detail = status, message, detail or {}


def set_actor(db, actor, reason=None):
    db.execute("SELECT set_config('audit.actor', %s, true), set_config('audit.reason', %s, true)",
               (actor or "", reason or ""))


def sha(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def get_version(db, version_id, lock=False):
    row = db.execute(
        "SELECT v.*, p.slug, p.title AS policy_title FROM policy_versions v JOIN policies p ON p.id = v.policy_id "
        f"WHERE v.id = %s{' FOR UPDATE OF v' if lock else ''}", (version_id,)).fetchone()
    if not row:
        raise ServiceError(404, "Versi policy tidak ditemukan")
    return row


def require_status(version, *allowed):
    if version["lifecycle_status"] not in allowed:
        raise ServiceError(409, f"Aksi ini hanya untuk versi berstatus {' atau '.join(allowed)} "
                                f"(sekarang {version['lifecycle_status']})")


# ============================================================ compile runs

def start_compile(db, version_id, actor, extractor_name=None, strategy=None):
    return _start_compile(db, version_id, actor, extractor_name, strategy)


def _start_compile(db, version_id, actor, extractor_name=None, strategy=None):
    version = get_version(db, version_id, lock=True)
    require_status(version, "DRAFT")
    if not version["source_markdown"]:
        raise ServiceError(409, "Versi ini tidak memiliki Markdown sumber")
    strategy = strategy if strategy is not None else (os.getenv("COMPILER_STRATEGY") or "LEGACY")
    strategy = str(strategy).strip().upper()
    if strategy not in {"LEGACY", "FULL_DOCUMENT_V3"}:
        raise ServiceError(422, "COMPILER_STRATEGY harus LEGACY atau FULL_DOCUMENT_V3",
                           {"strategy": strategy})
    extractor = get_extractor(extractor_name) if strategy == "LEGACY" else None
    src = split_markdown(version["source_markdown"])
    if not src.sections:
        raise ServiceError(422, "Dokumen tidak memuat teks yang bisa diproses")
    if strategy == "FULL_DOCUMENT_V3":
        input_hash = sha(version["source_markdown"])
        if input_hash != version["source_hash"]:
            raise ServiceError(409, "Snapshot sumber tidak cocok dengan source_hash")
        set_actor(db, actor, "compile FULL_DOCUMENT_V3 dimulai")
        run = db.execute("""
            INSERT INTO compile_runs (policy_version_id, status, requested_by, extractor, model_id, prompt_version,
                                      schema_version, input_hash, compiler_strategy)
            VALUES (%s, 'QUEUED', %s, 'bedrock', NULL, 'full-document-v3', '3.0', %s, 'FULL_DOCUMENT_V3')
            RETURNING *
        """, (version_id, actor, input_hash)).fetchone()
        db.execute("UPDATE policy_versions SET lifecycle_status = 'COMPILING' WHERE id = %s", (version_id,))
        return run
    set_actor(db, actor, "compile dimulai")
    run = db.execute("""
        INSERT INTO compile_runs (policy_version_id, status, requested_by, extractor, model_id, prompt_version,
                                  schema_version, input_hash)
        VALUES (%s, 'QUEUED', %s, %s, %s, %s, %s, %s) RETURNING *
    """, (version_id, actor, extractor.name, extractor.model_id, extractor.prompt_version, SCHEMA_VERSION,
          src.normalized_hash)).fetchone()
    db.execute("UPDATE policy_versions SET lifecycle_status = 'COMPILING' WHERE id = %s", (version_id,))
    return run


def recompile(db, version_id, actor, extractor_name=None):
    version = get_version(db, version_id, lock=True)
    require_status(version, "IN_REVIEW")
    last = db.execute("SELECT compiler_strategy FROM compile_runs WHERE policy_version_id = %s "
                      "ORDER BY id DESC LIMIT 1", (version_id,)).fetchone()
    if last and last["compiler_strategy"] == "FULL_DOCUMENT_V3":
        from policy.full_document_persist import assert_recompile_allowed, clone_draft_version

        assert_recompile_allowed(db, version_id)
        cloned = clone_draft_version(db, version_id, actor)
        run = _start_compile(db, cloned["id"], actor, extractor_name, "FULL_DOCUMENT_V3")
        return {**run, "new_version_id": cloned["id"]}
    set_actor(db, actor, "kompilasi ulang; hasil review sebelumnya diganti")
    db.execute("UPDATE policy_versions SET lifecycle_status = 'DRAFT' WHERE id = %s", (version_id,))
    return start_compile(db, version_id, actor, extractor_name)


def cancel_run(db, run_id, actor):
    run = db.execute("SELECT * FROM compile_runs WHERE id = %s FOR UPDATE", (run_id,)).fetchone()
    if not run:
        raise ServiceError(404, "Compile run tidak ditemukan")
    if run["status"] not in ("QUEUED", "RUNNING"):
        raise ServiceError(409, f"Run sudah {run['status']}")
    set_actor(db, actor, "compile dibatalkan")
    db.execute("UPDATE compile_runs SET status = 'CANCELLED', finished_at = now() WHERE id = %s", (run_id,))
    db.execute("UPDATE policy_versions SET lifecycle_status = 'DRAFT' "
               "WHERE id = %s AND lifecycle_status = 'COMPILING'", (run["policy_version_id"],))
    return {"id": run_id, "status": "CANCELLED"}


def fail_run(run_id, message, usage=None, report=None):
    """report: a diagnostic validation_report to keep (V2 budget/deadline); it replaces the progress record."""
    stored = report if report is not None else ({"llm": usage} if usage else None)
    with connect() as db:
        set_actor(db, "compiler", "compile gagal")
        run = db.execute("UPDATE compile_runs SET status = 'FAILED', stage = NULL, finished_at = now(), "
                         "error_summary = %s, validation_report = COALESCE(%s, validation_report) "
                         "WHERE id = %s AND status IN ('QUEUED', 'RUNNING') RETURNING policy_version_id",
                         (message[:500], Jsonb(stored) if stored else None, run_id)).fetchone()
        if run:
            db.execute("UPDATE policy_versions SET lifecycle_status = 'DRAFT' "
                       "WHERE id = %s AND lifecycle_status = 'COMPILING'", (run["policy_version_id"],))


def recover_interrupted_runs():
    """Run once at startup. The app runs as a single process, so a QUEUED or RUNNING run is an orphan."""
    with connect() as db:
        set_actor(db, "compiler", "proses dihentikan sebelum selesai")
        rows = db.execute("UPDATE compile_runs SET status = 'FAILED', stage = NULL, finished_at = now(), "
                          "error_summary = 'Proses dihentikan sebelum selesai' "
                          "WHERE status IN ('QUEUED', 'RUNNING') RETURNING policy_version_id").fetchall()
        for row in rows:
            db.execute("UPDATE policy_versions SET lifecycle_status = 'DRAFT' "
                       "WHERE id = %s AND lifecycle_status = 'COMPILING'", (row["policy_version_id"],))
    return len(rows)


def _step(run_id, stage, **columns):
    sets, params = ["stage = %s", "heartbeat_at = now()"], [stage]
    for column, value in columns.items():
        sets.append(f"{column} = %s")
        params.append(Jsonb(value) if isinstance(value, (dict, list)) else value)
    with connect() as db:
        row = db.execute(f"UPDATE compile_runs SET {', '.join(sets)} WHERE id = %s AND status = 'RUNNING' RETURNING id",
                         (*params, run_id)).fetchone()
    if not row:
        raise ServiceError(409, "Kompilasi dibatalkan atau dihentikan")


def run_compile(run_id):
    """Background job. Never raises: every failure ends in fail_run()."""
    with connect() as db:
        row = db.execute("SELECT compiler_strategy FROM compile_runs WHERE id = %s", (run_id,)).fetchone()
    if row and row["compiler_strategy"] == "FULL_DOCUMENT_V3":
        from policy.full_document_runner import run_compile_v3
        run_compile_v3(run_id)
        return
    holder = {}
    try:
        _run_compile(run_id, holder)
    except Exception as error:
        known = isinstance(error, (ExtractorError, ServiceError))
        if not known:
            logger.exception("Compile run %s failed", run_id)
        extractor = holder.get("extractor")
        usage = extractor.usage_summary() if hasattr(extractor, "usage_summary") else None
        fail_run(run_id, str(error) if known else "Kompilasi gagal diproses", usage, holder.get("report"))


def _tick(run_id, info):
    """Called by the extractor before every model call: heartbeat, progress for the UI and the cancellation check."""
    with connect() as db:
        row = db.execute("UPDATE compile_runs SET heartbeat_at = now(), validation_report = %s "
                         "WHERE id = %s AND status = 'RUNNING' RETURNING id",
                         (Jsonb({"progress": info}), run_id)).fetchone()
    if not row:
        raise ServiceError(409, "Kompilasi dibatalkan atau dihentikan")


def _run_compile(run_id, holder):
    with connect() as db:
        set_actor(db, "compiler", "compile berjalan")
        run = db.execute("UPDATE compile_runs SET status = 'RUNNING', stage = 'SPLIT', started_at = now(), "
                         "heartbeat_at = now() WHERE id = %s AND status = 'QUEUED' RETURNING *", (run_id,)).fetchone()
        if not run:
            return
        version = get_version(db, run["policy_version_id"])
    markdown = version["source_markdown"]
    extractor = holder["extractor"] = get_extractor(run["extractor"])
    if hasattr(extractor, "progress"):
        extractor.progress = lambda info: _tick(run_id, info)
    src = split_markdown(markdown)
    if not src.sections:
        raise ExtractorError("Dokumen tidak memuat teks yang bisa diproses")

    v2 = getattr(extractor, "pipeline", "v1") == "v2" and hasattr(extractor, "run_v2")
    v2_result = None
    if v2:
        # Compiler V2 (COMPILER_PIPELINE=v2): units + unit ids. The sub-stages CLASSIFY/EXTRACT/ENRICH/OMISSION are reported in
        # progress.v2_stage; compile_runs.stage keeps the five values of ref_compile_stage (no migration in stage 1).
        _step(run_id, "EXTRACT")
        v2_result = extractor.run_v2(src)
        if v2_result.report.get("budget_hit"):
            # Not a result: keep the diagnostics, insert nothing, back to DRAFT through the existing FAILED path (no PARTIAL yet).
            holder["report"] = {"v2": v2_result.report, "llm": extractor.usage_summary(), "incomplete": True}
            raise ExtractorError("Anggaran/deadline kompilasi tercapai (" + str(v2_result.report["budget_hit"])[:120] + "); hasil parsial "
                                 "tersimpan di validation_report; bukan hasil lengkap")
        document_map, output = v2_result.document_map, v2_result.output
        if document_map is not None:
            problems = [p for p in validate_document_map(markdown, document_map) if p.code in STRUCTURAL]
            if problems:
                document_map = None
        _step(run_id, "VALIDATE", extract_output=output.model_dump(mode="json"))
        output, notes = normalize_output(output, markdown)
        notes = list(v2_result.notes) + notes
        check = validate_compile_output(markdown, output)
        skipped = set(v2_result.sections_without_output)
        check.problems = [p for p in check.problems if not (p.code == "MISSING_SECTION" and p.section_id in skipped)]
        structural = [p for p in check.problems if p.code in STRUCTURAL]
        if structural:
            raise ExtractorError("Output extractor tidak cocok dengan sumber: " + structural[0].message)
        report = None
        accepted, rejected = [], []
        open_findings = list(v2_result.omission_findings)
    else:
        _step(run_id, "MAP")
        document_map = extractor.map(src)
        problems = [p for p in validate_document_map(markdown, document_map) if p.code in STRUCTURAL]
        if problems:
            raise ExtractorError("Peta dokumen tidak cocok dengan sumber: " + problems[0].message)
        _step(run_id, "EXTRACT", document_map=document_map.model_dump(mode="json"))
        output = extractor.extract(src, document_map)

        _step(run_id, "VALIDATE", extract_output=output.model_dump(mode="json"))
        output, notes = normalize_output(output, markdown)
        check = validate_compile_output(markdown, output)
        structural = [p for p in check.problems if p.code in STRUCTURAL]
        if structural:
            raise ExtractorError("Output extractor tidak cocok dengan sumber: " + structural[0].message)

        _step(run_id, "OMISSION_CHECK")
        report = extractor.check_omission(src, output)
        ranges = rule_only_ranges(src, output, check.invalid_rule_keys)
        accepted, rejected = check_omission(markdown, report, SimpleNamespace(ranges=ranges))
        open_findings = [item for item in accepted if not item["already_covered"]]

    with connect() as db:
        set_actor(db, "compiler", f"compile run {run_id} selesai")
        status = db.execute("SELECT status FROM compile_runs WHERE id = %s FOR UPDATE", (run_id,)).fetchone()
        if not status or status["status"] != "RUNNING":
            raise ServiceError(409, "Kompilasi dibatalkan atau dihentikan")
        policy_id = version["policy_id"]
        existing = [(r["rule_id"], r["quote_hash"], norm_text(r["requirement"])) for r in db.execute(
            "SELECT r.rule_id, r.quote_hash, r.requirement FROM policy_rules r "
            "JOIN policy_versions v ON v.id = r.policy_version_id WHERE v.policy_id = %s", (policy_id,)).fetchall()]
        plan = build_plan(markdown, output, check, rule_prefix(version["slug"]), existing, document_map, open_findings)
        delete_children(db, version["id"])
        insert_plan(db, version["id"], run_id, plan)
        report_json = {
            "problems": [p.to_dict() for p in check.problems], "warnings": [w.to_dict() for w in check.warnings],
            "normalization": notes, "dropped": plan.dropped, "coverage": check.coverage.to_dict(),
            "omission_rejected": rejected,
            "llm": extractor.usage_summary() if hasattr(extractor, "usage_summary") else None, "counts": {
                "sections": len(plan.sections), "rules": len(plan.rules),
                "not_requirements": len(plan.not_requirements), "unresolved": len(plan.unresolved)},
        }
        omission_json = report.model_dump(mode="json") if report is not None else {
            "schema_version": "2.0", "findings": [{k: v for k, v in item.items() if k != "line"} for item in v2_result.omission_findings]}
        if v2_result is not None:
            report_json["v2"] = v2_result.report
        db.execute("UPDATE compile_runs SET status = 'SUCCEEDED', stage = NULL, finished_at = now(), "
                   "heartbeat_at = now(), omission_report = %s, validation_report = %s, "
                   "model_id = COALESCE(%s, model_id) WHERE id = %s",
                   (Jsonb(omission_json), Jsonb(report_json), getattr(extractor, "model_id", None), run_id))
        db.execute("UPDATE policy_versions SET lifecycle_status = 'IN_REVIEW', current_compile_run_id = %s "
                   "WHERE id = %s", (run_id, version["id"]))
        sync_flags(db, version["id"])


def delete_children(db, version_id):
    for sql in (
        "DELETE FROM policy_rule_examples WHERE policy_rule_id IN (SELECT id FROM policy_rules WHERE policy_version_id = %s)",
        "DELETE FROM policy_rule_additional_sources WHERE policy_rule_id IN "
        "(SELECT id FROM policy_rules WHERE policy_version_id = %s)",
        "DELETE FROM policy_not_requirements WHERE policy_version_id = %s",
        "DELETE FROM policy_unresolved_items WHERE policy_version_id = %s",
        "DELETE FROM policy_rules WHERE policy_version_id = %s",
        "DELETE FROM policy_sections WHERE policy_version_id = %s",
    ):
        db.execute(sql, (version_id,))


def insert_plan(db, version_id, run_id, plan):
    for s in plan.sections:
        db.execute("""
            INSERT INTO policy_sections (policy_version_id, section_id, position, level, heading, anchor, start_line,
                                         end_line, content_hash, text)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """, (version_id, s["section_id"], s["position"], s["level"], s["heading"], s["anchor"], s["start_line"],
              s["end_line"], s["content_hash"], s["text"]))
    keys = {}
    for r in plan.rules:
        row = db.execute("""
            INSERT INTO policy_rules (policy_version_id, compile_run_id, rule_id, local_key, section_id, line_start,
                line_end, source_quote, quote_hash, requirement, obligation, subject, evaluation_type, validator_name,
                validator_params, needs_validator, applicability, evidence_sources, criteria, depends_on, ambiguities,
                llm_proposal, severity, mandatory, weight)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            RETURNING id
        """, (version_id, run_id, r["rule_id"], r["local_key"], r["section_id"], r["line_start"], r["line_end"],
              r["source_quote"], r["quote_hash"], r["requirement"], r["obligation"], r["subject"], r["evaluation_type"],
              r["validator_name"], Jsonb(r["validator_params"]), r["needs_validator"], Jsonb(r["applicability"]),
              Jsonb(r["evidence_sources"]), Jsonb(r["criteria"]), Jsonb(r["depends_on"]), Jsonb(r["ambiguities"]),
              Jsonb(r["llm_proposal"]), r["severity"], r["mandatory"], r["weight"])).fetchone()
        keys[r["local_key"]] = row["id"]
        for a in r["additional_sources"]:
            db.execute("INSERT INTO policy_rule_additional_sources (policy_rule_id, section_id, quote, line_start, line_end) "
                       "VALUES (%s, %s, %s, %s, %s)", (row["id"], a["section_id"], a["quote"], a["line_start"], a["line_end"]))
        for e in r["examples"]:
            db.execute("INSERT INTO policy_rule_examples (policy_rule_id, label, text, quote) VALUES (%s, %s, %s, %s)",
                       (row["id"], e["label"], e["text"], e["quote"]))
    for n in plan.not_requirements:
        db.execute("""
            INSERT INTO policy_not_requirements (policy_version_id, compile_run_id, section_id, reason, quote,
                                                 line_start, line_end, duplicate_of_rule_id)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
        """, (version_id, run_id, n["section_id"], n["reason"], n["quote"], n["line_start"], n["line_end"],
              keys.get(n["duplicate_of_key"])))
    for u in plan.unresolved:
        db.execute("INSERT INTO policy_unresolved_items (policy_version_id, compile_run_id, origin, kind, description, "
                   "section_id, quote) VALUES (%s, %s, %s, %s, %s, %s, %s)",
                   (version_id, run_id, u["origin"], u["kind"], u["description"], u["section_id"], u["quote"]))


# ===================================================================== flags

def uncovered_passages(db, version_id):
    """Coverage recomputed from what is stored now (rules not rejected, additional sources, examples, accepted
    non-requirement passages). This reflects the admin's edits, not only the original compile output."""
    version = db.execute("SELECT source_markdown FROM policy_versions WHERE id = %s", (version_id,)).fetchone()
    if not version or not version["source_markdown"]:
        return []
    src = split_markdown(version["source_markdown"])
    by_id = {s.section_id: s for s in src.sections}
    ranges = []

    def add(section_id, quote):
        section = by_id.get(section_id) if section_id else None
        match = locate(src.text, quote, section.start_offset, section.end_offset) if section else (
            locate(src.text, quote) if section_id is None else None)
        if match:
            ranges.append((match.start, match.end))

    rules = db.execute("SELECT id, section_id, source_quote, applicability FROM policy_rules "
                       "WHERE policy_version_id = %s AND review_status <> 'REJECTED'", (version_id,)).fetchall()
    for r in rules:
        add(r["section_id"], r["source_quote"])
        applicability = r["applicability"] or {}
        for item in applicability.get("exceptions", []) + applicability.get("conditions", []):
            if item.get("quote"):
                add(None, item["quote"])
    ids = [r["id"] for r in rules]
    if ids:
        for a in db.execute("SELECT section_id, quote FROM policy_rule_additional_sources WHERE policy_rule_id = ANY(%s)", (ids,)).fetchall():
            add(a["section_id"], a["quote"])
        for e in db.execute("SELECT quote FROM policy_rule_examples WHERE policy_rule_id = ANY(%s)", (ids,)).fetchall():
            add(None, e["quote"])
    for n in db.execute("SELECT section_id, quote FROM policy_not_requirements WHERE policy_version_id = %s "
                        "AND review_status <> 'REJECTED'", (version_id,)).fetchall():
        add(n["section_id"], n["quote"])
    report = compute_coverage(src, ranges)
    return [{"section_id": sid, **item} for sid, cov in report.sections.items() for item in cov.uncovered]


def sync_flags(db, version_id):
    facts = db.execute("""
        SELECT
          (SELECT count(*) FROM policy_unresolved_items WHERE policy_version_id = %(v)s AND resolved_at IS NULL) AS unresolved,
          EXISTS (SELECT 1 FROM policy_rules WHERE policy_version_id = %(v)s AND review_status <> 'REJECTED'
                  AND needs_validator) AS needs_validator,
          EXISTS (SELECT 1 FROM policy_rules WHERE policy_version_id = %(v)s AND review_status = 'PROPOSED') AS pending,
          EXISTS (SELECT 1 FROM policy_rules WHERE policy_version_id = %(v)s AND review_status <> 'REJECTED'
                  AND (severity IS NULL OR mandatory IS NULL)) AS severity_missing,
          EXISTS (SELECT 1 FROM policy_version_flags WHERE policy_version_id = %(v)s AND flag_type = 'SOURCE_CHANGED'
                  AND cleared_at IS NULL) AS source_changed
    """, {"v": version_id}).fetchone()
    uncovered = uncovered_passages(db, version_id)
    wanted = compute_flags_from_facts(
        open_unresolved=facts["unresolved"], coverage_incomplete=bool(uncovered),
        needs_validator=facts["needs_validator"], pending_review=facts["pending"],
        severity_missing=facts["severity_missing"], source_changed=facts["source_changed"])
    open_flags = {r["flag_type"]: r["id"] for r in db.execute(
        "SELECT id, flag_type FROM policy_version_flags WHERE policy_version_id = %s AND cleared_at IS NULL",
        (version_id,)).fetchall()}
    for flag in wanted:
        if flag.value not in open_flags:
            detail = {"uncovered": len(uncovered)} if flag == FlagType.COVERAGE_INCOMPLETE else {}
            db.execute("INSERT INTO policy_version_flags (policy_version_id, flag_type, detail) VALUES (%s, %s, %s)",
                       (version_id, flag.value, Jsonb(detail)))
    for flag_type, flag_id in open_flags.items():
        if flag_type not in {flag.value for flag in wanted}:
            db.execute("UPDATE policy_version_flags SET cleared_at = now() WHERE id = %s", (flag_id,))
    return open_flags_with_blocking(db, version_id)


def open_flags_with_blocking(db, version_id):
    return db.execute("""
        SELECT f.flag_type, f.raised_at, f.detail, t.blocks_activation, t.label
        FROM policy_version_flags f JOIN ref_flag_type t ON t.code = f.flag_type
        WHERE f.policy_version_id = %s AND f.cleared_at IS NULL ORDER BY t.sort_order
    """, (version_id,)).fetchall()


def set_flag(db, version_id, flag, on, detail=None):
    open_row = db.execute("SELECT id FROM policy_version_flags WHERE policy_version_id = %s AND flag_type = %s "
                          "AND cleared_at IS NULL", (version_id, flag.value)).fetchone()
    if on and not open_row:
        db.execute("INSERT INTO policy_version_flags (policy_version_id, flag_type, detail) VALUES (%s, %s, %s)",
                   (version_id, flag.value, Jsonb(detail or {})))
    if not on and open_row:
        db.execute("UPDATE policy_version_flags SET cleared_at = now() WHERE id = %s", (open_row["id"],))


# ==================================================================== review

RULE_LIST_COLUMNS = """
    r.id, r.rule_id, r.local_key, r.section_id, r.line_start, r.line_end, r.source_quote, r.requirement, r.obligation,
    r.subject, r.evaluation_type, r.validator_name, r.validator_params, r.needs_validator, r.applicability,
    r.evidence_sources, r.criteria, r.depends_on, r.ambiguities, r.created_by_admin, r.review_status, r.severity,
    r.mandatory, r.weight, r.reviewed_by, r.reviewed_at,
    (SELECT count(*) FROM policy_rule_additional_sources a WHERE a.policy_rule_id = r.id) AS additional_source_count,
    (SELECT count(*) FROM policy_rule_examples e WHERE e.policy_rule_id = r.id) AS example_count
"""


def attach_basis(db, version_id, markdown, rules):
    """Add `basis` (inherited-obligation provenance, V2 runs only) and `basis_status` to each rule row, in place.

    A rule is matched to the run that made it (policy_rules.compile_run_id) and to the candidate key of that run
    (policy_rules.local_key, unique per version and run). Text is never matched. Rules of v1 runs, manual rules and rules whose key is
    not in the report get an empty `basis` and status "none". Nothing here can fail a review request.
    """
    for rule in rules:
        rule["basis"], rule["basis_status"] = [], "none"
    try:
        keys = {r["id"]: r for r in db.execute("SELECT id, compile_run_id, local_key FROM policy_rules WHERE policy_version_id = %s",
                                               (version_id,)).fetchall() if r["compile_run_id"] is not None}
        run_ids = sorted({r["compile_run_id"] for r in keys.values()})
        if not run_ids or not markdown:
            return
        reports = {r["id"]: r["v2"] for r in db.execute(
            "SELECT id, validation_report -> 'v2' AS v2 FROM compile_runs WHERE id = ANY(%s)", (run_ids,)).fetchall()}
        built = {}
        for run_id, v2 in reports.items():
            if isinstance(v2, dict) and v2.get("links"):
                built[run_id] = build_basis(markdown, v2)
        for rule in rules:
            ident = keys.get(rule["id"])
            if ident is None or ident["compile_run_id"] not in built:
                continue
            by_key, status = built[ident["compile_run_id"]]
            if ident["local_key"] in by_key:
                rule["basis"], rule["basis_status"] = by_key[ident["local_key"]], status
    except Exception:                                   # provenance is an aid: never break the review itself
        logger.exception("basis provenance failed for version %s", version_id)
        for rule in rules:
            rule["basis"], rule["basis_status"] = [], "none"


def get_review(db, version_id):
    version = get_version(db, version_id)
    markdown = version.pop("source_markdown", None)
    run = None
    row = db.execute("SELECT id, status, stage, extractor, model_id, prompt_version, error_summary, created_at, "
                     "started_at, finished_at, validation_report FROM compile_runs WHERE policy_version_id = %s "
                     "ORDER BY id DESC LIMIT 1", (version_id,)).fetchone()
    if row:
        report = row.pop("validation_report") or {}
        row["counts"] = report.get("counts")
        row["llm_totals"] = (report.get("llm") or {}).get("totals")
        row["progress"] = report.get("progress")
        row["problems"] = len(report.get("problems", []))
        row["normalization"] = report.get("normalization", [])
        run = row
    flags = open_flags_with_blocking(db, version_id)
    rules = db.execute(f"SELECT {RULE_LIST_COLUMNS} FROM policy_rules r WHERE r.policy_version_id = %s "
                       "ORDER BY r.rule_id", (version_id,)).fetchall()
    attach_basis(db, version_id, markdown, rules)
    return {
        "version": version, "run": run, "flags": flags,
        "blocking": [f["flag_type"] for f in flags if f["blocks_activation"]],
        "rules": rules,
        "not_requirements": db.execute("SELECT id, section_id, reason, quote, line_start, line_end, review_status, "
                                       "duplicate_of_rule_id FROM policy_not_requirements WHERE policy_version_id = %s "
                                       "ORDER BY line_start", (version_id,)).fetchall(),
        "unresolved": db.execute("SELECT id, origin, kind, description, section_id, quote, resolved_at, resolved_by, "
                                 "resolution_note FROM policy_unresolved_items WHERE policy_version_id = %s "
                                 "ORDER BY id", (version_id,)).fetchall(),
        "sections": db.execute("SELECT section_id, position, heading, start_line, end_line FROM policy_sections "
                               "WHERE policy_version_id = %s ORDER BY position", (version_id,)).fetchall(),
        "uncovered": uncovered_passages(db, version_id) if version["lifecycle_status"] in ("IN_REVIEW", "ACTIVE") else [],
    }


def _rule_for_edit(db, rule_pk):
    rule = db.execute("SELECT r.*, v.lifecycle_status FROM policy_rules r JOIN policy_versions v ON v.id = r.policy_version_id "
                      "WHERE r.id = %s FOR UPDATE OF r", (rule_pk,)).fetchone()
    if not rule:
        raise ServiceError(404, "Rule tidak ditemukan")
    if rule["lifecycle_status"] != "IN_REVIEW":
        raise ServiceError(409, "Rule hanya bisa diubah saat versi IN_REVIEW")
    return rule


def _resolve_evaluation(evaluation_type, validator_name, validator_params):
    etype = EvaluationType(evaluation_type)
    if etype == EvaluationType.SEMANTIC:
        return etype.value, None, {}, False
    if validator_name:
        errors = validate_validator(validator_name, validator_params)
        if errors:
            raise ServiceError(422, "Validator tidak valid: " + "; ".join(errors))
        return etype.value, validator_name, validator_params or {}, False
    return etype.value, None, {}, True


def edit_rule(db, rule_pk, changes, decision, actor):
    """changes: dict of editable fields (already validated by the API model). decision: APPROVED/REJECTED/None."""
    rule = _rule_for_edit(db, rule_pk)
    values = {}
    for key in ("requirement", "obligation", "subject", "severity", "mandatory", "weight"):
        if key in changes:
            values[key] = changes[key]
    for key in ("criteria", "applicability", "evidence_sources"):
        if key in changes:
            values[key] = changes[key]
    if {"evaluation_type", "validator_name", "validator_params"} & set(changes):
        etype, name, params, needs = _resolve_evaluation(
            changes.get("evaluation_type", rule["evaluation_type"]),
            changes["validator_name"] if "validator_name" in changes else rule["validator_name"],
            changes["validator_params"] if "validator_params" in changes else rule["validator_params"])
        values.update(evaluation_type=etype, validator_name=name, validator_params=params, needs_validator=needs)
    if "obligation" in values:
        Obligation(values["obligation"])
    if "subject" in values:
        RuleSubject(values["subject"])
    if values.get("severity"):
        Severity(values["severity"])
    status = decision or ("EDITED" if values else None)
    if status is None:
        raise ServiceError(422, "Tidak ada perubahan atau keputusan")
    if status == "APPROVED" and rule["review_status"] == "EDITED":
        status = "EDITED"
    sets, params = [], []
    for key, value in values.items():
        sets.append(f"{key} = %s")
        params.append(Jsonb(value) if key in JSON_RULE_COLUMNS else value)
    sets += ["review_status = %s", "reviewed_by = %s", "reviewed_at = now()"]
    params += [status, actor]
    db.execute(f"UPDATE policy_rules SET {', '.join(sets)} WHERE id = %s", (*params, rule_pk))
    return sync_flags(db, rule["policy_version_id"])


def reopen_rule(db, rule_pk):
    rule = _rule_for_edit(db, rule_pk)
    db.execute("UPDATE policy_rules SET review_status = 'PROPOSED', reviewed_by = NULL, reviewed_at = NULL WHERE id = %s",
               (rule_pk,))
    return sync_flags(db, rule["policy_version_id"])


def bulk_review(db, version_id, rule_ids, decision, severity, mandatory, weight, actor):
    version = get_version(db, version_id, lock=True)
    require_status(version, "IN_REVIEW")
    if not rule_ids:
        raise ServiceError(422, "Pilih minimal satu rule")
    if decision is None and severity is None and mandatory is None and weight is None:
        raise ServiceError(422, "Tidak ada perubahan atau keputusan")
    sets, params = [], []
    for column, value in (("severity", severity), ("mandatory", mandatory), ("weight", weight)):
        if value is not None:
            sets.append(f"{column} = %s")
            params.append(value)
    if decision:
        sets += ["review_status = CASE WHEN %s::text = 'APPROVED' AND review_status = 'EDITED' THEN 'EDITED' ELSE %s::text END",
                 "reviewed_by = %s", "reviewed_at = now()"]
        params += [decision, decision, actor]
    updated = db.execute(f"UPDATE policy_rules SET {', '.join(sets)} WHERE policy_version_id = %s AND id = ANY(%s) "
                         "RETURNING id", (*params, version_id, rule_ids)).fetchall()
    return {"updated": len(updated), "flags": sync_flags(db, version_id)}


def add_manual_rule(db, version_id, body, actor):
    version = get_version(db, version_id, lock=True)
    require_status(version, "IN_REVIEW")
    section = db.execute("SELECT * FROM policy_sections WHERE policy_version_id = %s AND section_id = %s",
                         (version_id, body["section_id"])).fetchone()
    if not section:
        raise ServiceError(422, "Section tidak ada di versi ini")
    src = split_markdown(version["source_markdown"])
    sec = next(s for s in src.sections if s.section_id == body["section_id"])
    match = locate(src.text, body["quote"], sec.start_offset, sec.end_offset)
    if not match:
        raise ServiceError(422, "Kutipan tidak ditemukan di section itu")
    etype, name, params, needs = _resolve_evaluation(body["evaluation_type"], body.get("validator_name"),
                                                     body.get("validator_params"))
    ids = [r["rule_id"] for r in db.execute(
        "SELECT r.rule_id FROM policy_rules r JOIN policy_versions v ON v.id = r.policy_version_id "
        "WHERE v.policy_id = %s", (version["policy_id"],)).fetchall()]
    rule_id = f"{rule_prefix(version['slug'])}-{next_rule_number(ids):03d}"
    quote = src.text[match.start:match.end]
    db.execute("""
        INSERT INTO policy_rules (policy_version_id, compile_run_id, rule_id, local_key, section_id, line_start, line_end,
            source_quote, quote_hash, requirement, obligation, subject, evaluation_type, validator_name, validator_params,
            needs_validator, applicability, evidence_sources, criteria, depends_on, ambiguities, llm_proposal,
            created_by_admin, review_status, severity, mandatory, weight, reviewed_by, reviewed_at)
        VALUES (%s, NULL, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, '[]', '[]', NULL,
                true, 'APPROVED', %s, %s, %s, %s, now())
    """, (version_id, rule_id, "manual_" + rule_id.lower().replace("-", "_"), body["section_id"],
          src.line_of(match.start), src.line_of(match.end - 1), quote, quote_hash(quote), body["requirement"],
          body["obligation"], body["subject"], etype, name, Jsonb(params), needs, Jsonb(body["applicability"]),
          Jsonb(body["evidence_sources"]), Jsonb(body["criteria"]), body.get("severity"), body.get("mandatory"),
          body.get("weight", 1), actor))
    return {"rule_id": rule_id, "flags": sync_flags(db, version_id)}


def add_not_requirement(db, version_id, section_id, quote, reason, actor):
    version = get_version(db, version_id, lock=True)
    require_status(version, "IN_REVIEW")
    if reason == "DUPLICATE":
        raise ServiceError(422, "Alasan DUPLICATE hanya dari hasil kompilasi")
    src = split_markdown(version["source_markdown"])
    sec = next((s for s in src.sections if s.section_id == section_id), None)
    match = locate(src.text, quote, sec.start_offset, sec.end_offset) if sec else None
    if not match:
        raise ServiceError(422, "Kutipan tidak ditemukan di section itu")
    db.execute("""
        INSERT INTO policy_not_requirements (policy_version_id, compile_run_id, section_id, reason, quote, line_start,
                                             line_end, review_status, reviewed_by, reviewed_at)
        VALUES (%s, %s, %s, %s, %s, %s, %s, 'APPROVED', %s, now())
    """, (version_id, version["current_compile_run_id"], section_id, reason, src.text[match.start:match.end],
          src.line_of(match.start), src.line_of(match.end - 1), actor))
    return {"flags": sync_flags(db, version_id)}


def review_not_requirement(db, item_id, decision, actor):
    row = db.execute("SELECT n.policy_version_id, v.lifecycle_status FROM policy_not_requirements n "
                     "JOIN policy_versions v ON v.id = n.policy_version_id WHERE n.id = %s FOR UPDATE OF n", (item_id,)).fetchone()
    if not row:
        raise ServiceError(404, "Item tidak ditemukan")
    if row["lifecycle_status"] != "IN_REVIEW":
        raise ServiceError(409, "Hanya bisa diubah saat versi IN_REVIEW")
    if decision == "PROPOSED":
        db.execute("UPDATE policy_not_requirements SET review_status = 'PROPOSED', reviewed_by = NULL, reviewed_at = NULL "
                   "WHERE id = %s", (item_id,))
    else:
        db.execute("UPDATE policy_not_requirements SET review_status = %s, reviewed_by = %s, reviewed_at = now() "
                   "WHERE id = %s", (decision, actor, item_id))
    return {"flags": sync_flags(db, row["policy_version_id"])}


def resolve_unresolved(db, item_id, note, actor):
    row = db.execute("SELECT u.policy_version_id, u.resolved_at, v.lifecycle_status FROM policy_unresolved_items u "
                     "JOIN policy_versions v ON v.id = u.policy_version_id WHERE u.id = %s FOR UPDATE OF u", (item_id,)).fetchone()
    if not row:
        raise ServiceError(404, "Item tidak ditemukan")
    if row["lifecycle_status"] != "IN_REVIEW":
        raise ServiceError(409, "Hanya bisa diubah saat versi IN_REVIEW")
    db.execute("UPDATE policy_unresolved_items SET resolved_at = now(), resolved_by = %s, resolution_note = %s WHERE id = %s",
               (actor, note, item_id))
    return {"flags": sync_flags(db, row["policy_version_id"])}


# ============================================================== lifecycle

def activate(db, version_id, actor, effective_from=None):
    version = get_version(db, version_id, lock=True)
    current = db.execute("SELECT compiler_strategy FROM compile_runs WHERE id = %s AND policy_version_id = %s",
                         (version.get("current_compile_run_id"), version_id)).fetchone()
    if current and current["compiler_strategy"] == "FULL_DOCUMENT_V3":
        from policy.full_document_review import activate_version
        return activate_version(db, version_id, actor, effective_from)
    db.execute("SELECT id FROM policies WHERE id = %s FOR UPDATE", (version["policy_id"],))
    require_status(version, "IN_REVIEW")
    set_actor(db, actor, "versi diaktifkan")
    flags = sync_flags(db, version_id)
    blocking = [f["flag_type"] for f in flags if f["blocks_activation"]]
    live = db.execute("SELECT count(*) AS n FROM policy_rules WHERE policy_version_id = %s AND review_status <> 'REJECTED'",
                      (version_id,)).fetchone()["n"]
    if live == 0:
        raise ServiceError(409, "Versi tidak punya rule yang aktif", {"blocking": blocking})
    if blocking:
        raise ServiceError(409, "Masih ada flag yang menghalangi aktivasi", {"blocking": blocking})
    db.execute("UPDATE policy_versions SET lifecycle_status = 'DEACTIVATED', deactivation_reason = 'SUPERSEDED', "
               "retired_at = now() WHERE policy_id = %s AND lifecycle_status = 'ACTIVE'", (version["policy_id"],))
    db.execute("UPDATE policy_versions SET lifecycle_status = 'ACTIVE', published_at = now(), "
               "effective_from = COALESCE(%s, now()) WHERE id = %s", (effective_from, version_id))
    return {"id": version_id, "status": "ACTIVE", "rules": live}


def discard(db, version_id, actor, reason=None):
    version = get_version(db, version_id, lock=True)
    require_status(version, "DRAFT", "IN_REVIEW")
    set_actor(db, actor, reason or "versi dibuang")
    db.execute("UPDATE policy_versions SET lifecycle_status = 'DISCARDED' WHERE id = %s", (version_id,))
    return {"id": version_id, "status": "DISCARDED"}


def deactivate(db, version_id, actor, reason=None):
    version = get_version(db, version_id, lock=True)
    require_status(version, "ACTIVE")
    set_actor(db, actor, reason or "dinonaktifkan admin")
    db.execute("UPDATE policy_versions SET lifecycle_status = 'DEACTIVATED', deactivation_reason = 'MANUAL', "
               "retired_at = now() WHERE id = %s", (version_id,))
    return {"id": version_id, "status": "DEACTIVATED"}


def record_source_check(db, version_id, current_hash):
    version = get_version(db, version_id)
    changed = current_hash != version["source_hash"]
    set_flag(db, version_id, FlagType.SOURCE_CHANGED, changed, {"checked_hash": current_hash[:16]})
    return {"changed": changed}
