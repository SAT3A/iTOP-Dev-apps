import logging
import re
from contextlib import asynccontextmanager
from datetime import date
from typing import Literal

from fastapi import BackgroundTasks, FastAPI, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field
from psycopg.types.json import Jsonb

from app.db import connect, lock_audit_state
from app.demo_reset import router as demo_reset_router
from app.integrations.itop import ItopMcp, SourceError
from app.tickets.api import router as ticket_router
from app.policy import service as policy_service
from app.policy.api import router as policy_api_router
from app.policy.source_import import router as policy_source_router


logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app):
    try:
        recovered = policy_service.recover_interrupted_runs()
        if recovered:
            logger.warning("%s compile run yang terhenti ditandai FAILED", recovered)
    except Exception as error:
        logger.error("Pemulihan compile run dilewati: %s", type(error).__name__)
    yield


app = FastAPI(title="iTop DEV Ticket Audit", lifespan=lifespan)
app.include_router(demo_reset_router)
app.include_router(policy_source_router)
app.include_router(policy_api_router)
app.include_router(ticket_router)


class Rule(BaseModel):
    rule_code: str = Field(pattern=r"^[A-Z0-9-]+$", max_length=60)
    section_ref: str = Field(min_length=1)
    severity: Literal["low", "medium", "high", "critical"] = "medium"


TicketStatus = Literal["new", "assigned", "pending", "resolved", "closed"]


class StatusSection(BaseModel):
    ticket_status: TicketStatus
    section_ref: str = Field(min_length=1)
    title: str = Field(min_length=1)
    guidance: str = Field(min_length=1)


class Draft(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sections: list[StatusSection] = Field(min_length=1, max_length=5)
    rules: list[Rule] = Field(default_factory=list)


class Policy(Draft):
    slug: str = Field(pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$", max_length=100)
    title: str = Field(min_length=1, max_length=250)


class AuditScope(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ticket_ref: str | None = Field(default=None, pattern=r"^[A-Z]{1,12}-\d{1,20}$")
    statuses: set[TicketStatus] | None = Field(default=None, min_length=1, max_length=5)


def save_draft_contents(db, version_id, draft):
    rules = draft.rules
    if len({rule.rule_code for rule in rules}) != len(rules):
        raise HTTPException(422, "Duplicate rule codes")
    sections = {section.ticket_status: section for section in draft.sections}
    if len(sections) != len(draft.sections):
        raise HTTPException(422, "Each ticket status can appear once per version")
    pending = sections.get("pending")
    if rules and (not pending or any(rule.section_ref != pending.section_ref for rule in rules)):
        raise HTTPException(422, "Pilot rules must reference the Pending section")
    db.execute("DELETE FROM audit_rules WHERE policy_version_id = %s", (version_id,))
    db.execute("DELETE FROM policy_status_sections WHERE policy_version_id = %s", (version_id,))
    for section in draft.sections:
        db.execute("""
            INSERT INTO policy_status_sections
                (policy_version_id, ticket_status, section_ref, title, guidance)
            VALUES (%s, %s, %s, %s, %s)
        """, (version_id, section.ticket_status, section.section_ref, section.title, section.guidance))
    for rule in rules:
        db.execute("""
            INSERT INTO audit_rules (policy_version_id, rule_code, section_ref,
                ticket_class, ticket_status, evaluator, severity, pass_criteria, evidence_sources)
            VALUES (%s, %s, %s, 'UserRequest', 'pending', 'pending_followup', %s,
                'An explicit follow-up date or time is documented.', %s)
        """, (version_id, rule.rule_code, rule.section_ref, rule.severity,
              Jsonb(["pending_reason", "public_log", "private_log"])))


def insert_draft(db, policy_id, draft):
    version = db.execute("""
        INSERT INTO policy_versions (policy_id, version_no)
        SELECT %s, COALESCE(MAX(version_no), 0) + 1
        FROM policy_versions WHERE policy_id = %s
        RETURNING *
    """, (policy_id, policy_id)).fetchone()
    save_draft_contents(db, version["id"], draft)
    return version


def lock_policy(db, policy_id=None, version_id=None):
    if version_id is not None:
        policy = db.execute("""
            SELECT p.* FROM policies p JOIN policy_versions v ON v.policy_id = p.id
            WHERE v.id = %s FOR UPDATE OF p
        """, (version_id,)).fetchone()
    else:
        policy = db.execute("SELECT * FROM policies WHERE id = %s FOR UPDATE", (policy_id,)).fetchone()
    if not policy:
        raise HTTPException(404, "Policy or version not found")
    if policy["archived_at"]:
        raise HTTPException(409, "Policy is archived")
    return policy


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/tickets/with-attachments")
def list_tickets_with_attachments():
    """List tickets with at least one visible attachment across all statuses."""
    try:
        with ItopMcp().session() as source:
            return list(source.tickets_with_attachments())
    except SourceError as error:
        raise HTTPException(502, str(error)) from error


@app.get("/policies")
def list_policies():
    with connect() as db:
        return db.execute("""
            SELECT p.*, v.id AS active_version_id,
                   l.id AS latest_version_id, l.version_no AS latest_version_no,
                   l.lifecycle_status AS latest_lifecycle_status
            FROM policies p
            LEFT JOIN policy_versions v
              ON v.policy_id = p.id AND v.published_at IS NOT NULL AND v.retired_at IS NULL
            LEFT JOIN LATERAL (
                SELECT id, version_no, lifecycle_status FROM policy_versions
                WHERE policy_id = p.id ORDER BY version_no DESC LIMIT 1
            ) l ON true
            ORDER BY p.id
        """).fetchall()


@app.post("/policies", status_code=201)
def create_policy(payload: Policy):
    with connect() as db:
        policy = db.execute("""
            INSERT INTO policies (slug, title) VALUES (%s, %s)
            ON CONFLICT (slug) DO NOTHING RETURNING *
        """, (payload.slug, payload.title)).fetchone()
        if not policy:
            raise HTTPException(409, "Policy slug already exists")
        return {"policy": policy, "draft": insert_draft(db, policy["id"], payload)}


@app.post("/policies/{policy_id}/versions", status_code=201)
def create_version(policy_id: int, payload: Draft):
    with connect() as db:
        lock_policy(db, policy_id=policy_id)
        return insert_draft(db, policy_id, payload)


@app.get("/policy-versions/{version_id}")
def get_version(version_id: int, status: TicketStatus | None = None):
    with connect() as db:
        version = db.execute("SELECT * FROM policy_versions WHERE id = %s", (version_id,)).fetchone()
        if not version:
            raise HTTPException(404, "Version not found")
        sections = db.execute("""
            SELECT * FROM policy_status_sections
            WHERE policy_version_id = %s AND (%s::text IS NULL OR ticket_status = %s)
            ORDER BY array_position(ARRAY['new', 'assigned', 'pending', 'resolved', 'closed'], ticket_status)
        """, (version_id, status, status)).fetchall()
        rules = db.execute("""
            SELECT * FROM audit_rules
            WHERE policy_version_id = %s AND (%s::text IS NULL OR ticket_status = %s)
            ORDER BY id
        """, (version_id, status, status)).fetchall()
        return {"version": version, "sections": sections, "rules": rules}


@app.put("/policy-versions/{version_id}")
def edit_draft(version_id: int, payload: Draft):
    with connect() as db:
        lock_policy(db, version_id=version_id)
        version = db.execute("SELECT * FROM policy_versions WHERE id = %s", (version_id,)).fetchone()
        if version["published_at"]:
            raise HTTPException(409, "Published versions cannot be edited")
        save_draft_contents(db, version_id, payload)
        return version


@app.post("/policy-versions/{version_id}/publish")
def publish_version(version_id: int):
    with connect() as db:
        policy = lock_policy(db, version_id=version_id)
        version = db.execute("SELECT * FROM policy_versions WHERE id = %s", (version_id,)).fetchone()
        if version["published_at"]:
            raise HTTPException(409, "Version already published")
        if version["source_type"] == "OUTLINE" and version["lifecycle_status"] != "IN_REVIEW":
            raise HTTPException(409, "Versi dari Outline harus dikompilasi dan di-review sebelum diterbitkan")
        db.execute("""
            UPDATE policy_versions SET retired_at = now(), lifecycle_status = 'DEACTIVATED',
                deactivation_reason = 'SUPERSEDED'
            WHERE policy_id = %s AND published_at IS NOT NULL AND retired_at IS NULL
        """, (policy["id"],))
        return db.execute("""
            UPDATE policy_versions SET published_at = now(), lifecycle_status = 'ACTIVE'
            WHERE id = %s RETURNING *
        """, (version_id,)).fetchone()


@app.post("/policies/{policy_id}/archive")
def archive_policy(policy_id: int):
    with connect() as db:
        lock_policy(db, policy_id=policy_id)
        return db.execute(
            "UPDATE policies SET archived_at = now() WHERE id = %s RETURNING *", (policy_id,),
        ).fetchone()


MONTHS = {
    name: number
    for number, names in enumerate((
        ("januari", "january", "jan"), ("februari", "february", "feb"),
        ("maret", "march", "mar"), ("april", "apr"), ("mei", "may"),
        ("juni", "june", "jun"), ("juli", "july", "jul"),
        ("agustus", "august", "agu", "aug"), ("september", "sep"),
        ("oktober", "october", "okt", "oct"), ("november", "nov"),
        ("desember", "december", "des", "dec"),
    ), start=1)
    for name in names
}
FOLLOWUP_DATE = re.compile(
    r"\b(?:follow[- ]?up|tindak lanjut)\s*(?::\s*|(?:pada|tanggal|on)\s+)"
    r"((?P<iso>\d{4}-\d{2}-\d{2})"
    r"|(?P<day>\d{1,2})[/.-](?P<month>\d{1,2})[/.-](?P<year>\d{4}|\d{2})"
    rf"|(?P<named_day>\d{{1,2}})\s+(?P<named_month>{'|'.join(MONTHS)})"
    r"(?:\s+(?P<named_year>\d{4}))?)\b",
    re.IGNORECASE,
)
FOLLOWUP_TIME = re.compile(
    r"\b(?:follow[- ]?up|tindak lanjut)\s*(?::\s*|(?:pada|at)\s+)"
    r"(?:(?:pukul|jam)\s+)?((?:[01]?\d|2[0-3])[:.][0-5]\d(?:\s+(?:WIB|WITA|WIT|UTC))?)"
    r"(?![\w:./-])", re.IGNORECASE,
)


def evaluate_followup(pending_reason):
    for match in FOLLOWUP_DATE.finditer(pending_reason):
        try:
            if match["iso"]:
                date.fromisoformat(match["iso"])
            elif match["day"]:
                year = int(match["year"]) + (2000 if len(match["year"]) == 2 else 0)
                date(year, int(match["month"]), int(match["day"]))
            else:
                date(int(match["named_year"] or 2000), MONTHS[match["named_month"].lower()],
                     int(match["named_day"]))
        except ValueError:
            continue
        return ("pass", "Alasan tiket mencantumkan tanggal follow-up.",
                {"source": "pending_reason", "followup_date_as_written": match[1]})
    if match := FOLLOWUP_TIME.search(pending_reason):
        return ("pass", "Alasan tiket mencantumkan jam follow-up.",
                {"source": "pending_reason", "followup_time_as_written": match[1]})
    return ("finding", "Alasan tiket yang dibaca dari iTop tidak mencantumkan waktu follow-up yang jelas.",
            {"source": "pending_reason", "journal_available": False})


@app.post("/audit-runs", status_code=202)
def run_audit(scope: AuditScope, background_tasks: BackgroundTasks):
    with connect() as db:
        lock_audit_state(db)
        if db.execute("SELECT 1 FROM audit_runs WHERE status = 'running' LIMIT 1").fetchone():
            raise HTTPException(409, "Audit sedang berjalan")
        rules = db.execute("""
            SELECT r.* FROM audit_rules r JOIN policy_versions v ON v.id = r.policy_version_id
            JOIN policies p ON p.id = v.policy_id
            WHERE p.archived_at IS NULL AND v.published_at IS NOT NULL AND v.retired_at IS NULL
              AND r.ticket_class = 'UserRequest' AND r.ticket_status = 'pending'
              AND r.evaluator = 'pending_followup'
            ORDER BY r.id
        """).fetchall()
        if not rules:
            raise HTTPException(409, "Publish an applicable rule before running an audit")
        run = db.execute("""
            INSERT INTO audit_runs (trigger_type, environment, scope, status)
            VALUES ('manual', 'DEV', %s, 'running') RETURNING *
        """, (Jsonb({
            "ticket_class": "Ticket", **scope.model_dump(mode="json"),
        }),)).fetchone()
        for version_id in {rule["policy_version_id"] for rule in rules}:
            db.execute("INSERT INTO audit_run_policy_versions VALUES (%s, %s)", (run["id"], version_id))
    background_tasks.add_task(execute_audit, run["id"], scope, rules)
    return run


def execute_audit(run_id, scope, rules):
    try:
        with ItopMcp().session() as source:
            scanned = set()
            for page in source.scan_ticket_ids(scope.ticket_ref, scope.statuses):
                if scanned.intersection(page):
                    raise SourceError("Inventaris MCP mengembalikan ID tiket ganda")
                scanned.update(page)
                with connect() as db:
                    db.execute("UPDATE audit_runs SET tickets_scanned = %s WHERE id = %s",
                               (len(scanned), run_id))
            if not scanned and scope.ticket_ref:
                raise SourceError("Nomor tiket tidak ditemukan dengan filter yang dipilih")
            applies = scope.statuses is None or "pending" in scope.statuses
            tickets = list(source.tickets(scope.ticket_ref)) if scanned and applies else []
            if any(ticket["id"] not in scanned for ticket, _ in tickets):
                raise SourceError("Daftar tiket berubah saat audit. Coba jalankan ulang.")
        with connect() as db:
            for ticket, reason in tickets:
                outcome, summary, evidence = evaluate_followup(reason)
                for rule in rules:
                    db.execute("""
                        INSERT INTO audit_results (audit_run_id, audit_rule_id, ticket_id,
                            ticket_class, ticket_ref, ticket_title, outcome, reason, evidence)
                        VALUES (%s, %s, %s, 'UserRequest', %s, %s, %s, %s, %s)
                    """, (run_id, rule["id"], ticket["id"], ticket["friendlyname"], ticket["title"],
                          outcome, summary, Jsonb(evidence)))
            db.execute("""
                UPDATE audit_runs SET status = 'completed', finished_at = now(), tickets_checked = %s
                WHERE id = %s
            """, (len(tickets), run_id))
    except Exception as error:
        if isinstance(error, SourceError):
            summary = str(error)
        else:
            logger.error("Audit run %s failed with %s", run_id, type(error).__name__)
            summary = "Audit gagal diproses"
        with connect() as db:
            db.execute("""
                UPDATE audit_runs SET status = 'failed', finished_at = now(), error_summary = %s
                WHERE id = %s
            """, (summary, run_id))


@app.get("/audit-runs")
def list_runs(limit: int = Query(20, ge=1, le=100), offset: int = Query(0, ge=0),
              include_history: bool = False):
    with connect() as db:
        if include_history:
            return db.execute("""
                SELECT * FROM audit_runs ORDER BY started_at DESC, id DESC LIMIT %s OFFSET %s
            """, (limit, offset)).fetchall()
        return db.execute("""
            SELECT * FROM audit_runs WHERE status = 'completed' AND results_reset_at IS NULL
            ORDER BY finished_at DESC, id DESC LIMIT %s OFFSET %s
        """, (limit, offset)).fetchall()


@app.get("/audit-runs/{run_id}")
def get_run(run_id: int):
    with connect() as db:
        run = db.execute("SELECT * FROM audit_runs WHERE id = %s", (run_id,)).fetchone()
        if not run:
            raise HTTPException(404, "Audit run not found")
        return run


@app.get("/audit-results")
def list_results(
    run_id: int,
    outcome: Literal["pass", "finding"] | None = None,
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
):
    with connect() as db:
        return db.execute("""
            SELECT a.*, r.rule_code, r.section_ref, r.severity, r.policy_version_id, r.ticket_status,
                   r.pass_criteria, p.title AS policy_title, s.title AS policy_section_title
            FROM audit_results a JOIN audit_rules r ON r.id = a.audit_rule_id
            JOIN policy_versions v ON v.id = r.policy_version_id
            JOIN policies p ON p.id = v.policy_id
            JOIN policy_status_sections s ON s.policy_version_id = v.id AND s.ticket_status = r.ticket_status
            WHERE a.audit_run_id = %s AND (%s::text IS NULL OR a.outcome = %s)
              AND a.outcome IN ('pass', 'finding')
            ORDER BY a.id LIMIT %s OFFSET %s
        """, (run_id, outcome, outcome, limit, offset)).fetchall()
