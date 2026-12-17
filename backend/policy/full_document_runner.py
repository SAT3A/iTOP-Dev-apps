"""Background execution boundary for FULL_DOCUMENT_V3."""
import os

from psycopg.types.json import Jsonb

from app.db import connect
from app.policy.bedrock.config import load_config
from app.policy.bedrock.extractor import make_client
from policy.full_document_compiler import BudgetExceeded, Cancelled, load_v3_settings, run_full_document
from policy.full_document_persist import fail_run_v3, persist_plan
from policy.service import set_actor


def _safe_failure(error):
    if isinstance(error, Cancelled):
        return "Kompilasi dibatalkan"
    if isinstance(error, BudgetExceeded):
        return "Anggaran atau deadline kompilasi tercapai"
    if error.__class__.__name__ == "PersistError":
        return "Hasil kompilasi tidak dapat disimpan (" + str(getattr(error, "code", "PERSIST_ERROR"))[:80] + ")"
    if error.__class__.__name__ == "BedrockCallError":
        return "Kompilasi gagal pada layanan model (Bedrock)"
    return "Kompilasi FULL_DOCUMENT_V3 gagal diproses"


def _sanitize_failed_plan(plan):
    if not plan:
        return
    report = plan.get("validation_report") or {}
    report["warnings"] = ["Tahap model gagal; detail internal disembunyikan."]
    metrics = report.get("metrics") or {}
    for model in metrics.get("models", []):
        if model.get("error"):
            model["error"] = "Panggilan model gagal"
    omission = plan.get("omission_report")
    if isinstance(omission, dict) and omission.get("note"):
        omission["note"] = "Pemeriksaan kelengkapan gagal; detail internal disembunyikan."


def _v3_read_timeout():
    raw = (os.getenv("COMPILER_V3_READ_TIMEOUT_SECONDS") or "").strip()
    if not raw:
        return 600
    try:
        value = int(raw)
    except ValueError:
        raise ValueError("COMPILER_V3_READ_TIMEOUT_SECONDS harus berupa bilangan bulat") from None
    if not 30 <= value <= 1800:
        raise ValueError("COMPILER_V3_READ_TIMEOUT_SECONDS harus berada pada rentang 30-1800")
    return value


def run_compile_v3(run_id):
    """Run V3 in transactions owned here. Never raises and never stores source/error secrets."""
    plan = None
    try:
        with connect() as db:
            set_actor(db, "compiler", "FULL_DOCUMENT_V3 dimulai")
            run = db.execute("""
                UPDATE compile_runs SET status = 'RUNNING', stage = 'EXTRACT', started_at = now(), heartbeat_at = now()
                 WHERE id = %s AND compiler_strategy = 'FULL_DOCUMENT_V3' AND status = 'QUEUED'
                 RETURNING *
            """, (run_id,)).fetchone()
            if not run:
                return
            version = db.execute("""
                SELECT v.*, p.slug, p.title AS policy_title FROM policy_versions v
                JOIN policies p ON p.id = v.policy_id WHERE v.id = %s
            """, (run["policy_version_id"],)).fetchone()
            if not version:
                raise RuntimeError("version missing")

        config = load_config()
        client = make_client(config, v2=True)
        # V3 owns retry/budget policy. Never let botocore issue a hidden physical retry.
        client.total_attempts = 1
        if not (os.getenv("BEDROCK_READ_TIMEOUT_SECONDS") or "").strip():
            client.read_timeout = _v3_read_timeout()
        settings = load_v3_settings()

        def progress(info):
            with connect() as db:
                row = db.execute("""
                    UPDATE compile_runs SET heartbeat_at = now(),
                        validation_report = %s
                     WHERE id = %s AND status = 'RUNNING' RETURNING id
                """, (Jsonb({"progress": {"v3_stage": info}}), run_id)).fetchone()
            return False if not row else True

        cloned_from = (version.get("source_meta") or {}).get("cloned_from")
        existing_rules = []
        if cloned_from:
            with connect() as db:
                existing_rules = db.execute("SELECT rule_id, quote_hash, requirement FROM policy_rules "
                                            "WHERE policy_version_id = %s ORDER BY rule_id", (cloned_from,)).fetchall()

        result = run_full_document(
            version["source_markdown"], version["source_hash"], version["policy_title"], version["slug"],
            config, client, settings=settings, progress=progress, existing_rules=existing_rules,
        )
        plan = result.plan
        report = plan.get("validation_report") or {}
        report.setdefault("scan", {})["read_timeout_seconds"] = client.read_timeout
        warnings = list(report.get("warnings") or [])
        if any(any(word in str(warning).lower() for word in ("budget", "deadline", "max_calls", "anggaran"))
               for warning in warnings):
            report["budget_hit"] = True
        if report.get("scan", {}).get("complete") is not True or report.get("budget_hit"):
            _sanitize_failed_plan(plan)
        with connect() as db:
            persist_plan(db, version_id=version["id"], run_id=run_id, plan=plan,
                         markdown=version["source_markdown"], actor="compiler")
    except Exception as error:
        _sanitize_failed_plan(plan)
        try:
            with connect() as db:
                fail_run_v3(db, run_id, _safe_failure(error), plan=plan, actor="compiler")
        except Exception:
            # A cancelled/finished run is intentionally not overwritten. The worker remains non-raising.
            return

