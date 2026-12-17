"""Synthetic PostgreSQL fixtures for FULL_DOCUMENT_V3 integration tests."""
import hashlib
import sys
import unittest
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from app.policy.shared.assemble import quote_hash
from policy.full_document_persist import persist_plan
from policy.full_document_review import approve_rule, attest_document_review, resolve_issue
from policy.service import set_actor
from app.policy.shared.splitter import split_markdown


SYNTHETIC_MARKDOWN = """# Alpha
The synthetic record stores a unique alpha marker for review.

# Beta
The synthetic record stores a unique beta marker for review.

# Gamma
The synthetic record stores a unique gamma marker for review.
"""


def connect():
    from app.db import database_url
    return psycopg.connect(database_url(), row_factory=dict_row, connect_timeout=3)


def require_database_available():
    try:
        db = connect()
        db.execute("SELECT 1 FROM ref_flag_type LIMIT 1")
        db.rollback()
        db.close()
    except Exception as error:
        raise unittest.SkipTest(f"database not reachable or migrations missing: {error}") from None


def create_v3_fixture(db, *, markdown=SYNTHETIC_MARKDOWN, rules_count=3, issue_count=2):
    policy_id = db.execute("INSERT INTO policies (slug, title) VALUES (%s, %s) RETURNING id",
                           ("v3-test-" + uuid.uuid4().hex[:12], "Synthetic policy fixture")).fetchone()["id"]
    digest = hashlib.sha256(markdown.encode("utf-8")).hexdigest()
    set_actor(db, "v3-test", "synthetic V3 fixture")
    version = db.execute("""
        INSERT INTO policy_versions (policy_id, version_no, source_type, source_markdown, source_hash, source_meta)
        VALUES (%s, 1, 'OUTLINE', %s, %s, %s) RETURNING id
    """, (policy_id, markdown, digest, Jsonb({"synthetic": True}))).fetchone()
    version_id = version["id"]
    run = db.execute("""
        INSERT INTO compile_runs (policy_version_id, status, stage, requested_by, extractor, model_id,
            prompt_version, schema_version, input_hash, started_at, heartbeat_at, compiler_strategy)
        VALUES (%s, 'RUNNING', 'SPLIT', 'v3-test', 'bedrock', 'synthetic-model', 'synthetic-prompt',
            '3.0', %s, now(), now(), 'FULL_DOCUMENT_V3') RETURNING id
    """, (version_id, digest)).fetchone()
    run_id = run["id"]
    db.execute("UPDATE policy_versions SET lifecycle_status = 'COMPILING' WHERE id = %s", (version_id,))
    plan = make_plan(markdown, digest, rules_count=rules_count, issue_count=issue_count)
    return {"policy_id": policy_id, "version_id": version_id, "run_id": run_id,
            "markdown": markdown, "source_hash": digest, "plan": plan}


def make_plan(markdown=SYNTHETIC_MARKDOWN, source_hash=None, *, rules_count=3, issue_count=2,
              complete=True, truncated=False):
    source_hash = source_hash or hashlib.sha256(markdown.encode("utf-8")).hexdigest()
    src = split_markdown(markdown)
    rules = []
    for index in range(min(rules_count, len(src.sections))):
        section = src.sections[index]
        excerpt = next(line.strip() for line in section.text.splitlines()
                       if "synthetic record stores" in line)
        start = markdown.index(excerpt)
        line_start = src.line_of(start)
        line_end = src.line_of(start + len(excerpt) - 1)
        local_key = f"candidate-{index + 1}"
        reference = {"role": "PRIMARY", "section_id": section.section_id,
                     "line_start": line_start, "line_end": line_end, "exact_quote": excerpt,
                     "quote_hash": quote_hash(excerpt), "source_hash": source_hash,
                     "anchor": excerpt, "grounding": "exact"}
        rules.append({
            "rule_id": f"V3T-{index + 1:03d}", "local_key": local_key,
            "section_id": section.section_id, "line_start": line_start, "line_end": line_end,
            "source_quote": excerpt, "quote_hash": quote_hash(excerpt),
            "requirement": f"Synthetic review candidate {index + 1}", "obligation": "MUST",
            "subject": "TICKET_STATE", "evaluation_type": "SEMANTIC", "validator_name": None,
            "validator_params": {}, "needs_validator": False, "applicability": {"conditions": [], "unmapped_scope": [], "exceptions": []},
            "evidence_sources": ["public_log"], "criteria": {"pass_when": ["synthetic pass"], "fail_when": ["synthetic fail"], "unknown_when": []},
            "depends_on": [], "ambiguities": [], "llm_proposal": {"synthetic": True},
            "review_status": "PROPOSED", "severity": None, "mandatory": None, "weight": 1,
            "source_refs": [reference],
        })
    issue_codes = ("MODEL_QUESTION", "COMPLETENESS_FINDING", "MANUAL")
    issues = []
    for index in range(issue_count):
        section = src.sections[index % len(src.sections)]
        line = next(line.strip() for line in section.text.splitlines() if "synthetic record stores" in line)
        issues.append({"origin": "VALIDATE", "kind": "AMBIGUITY", "issue_code": issue_codes[index % len(issue_codes)],
                       "candidate_key": f"issue-candidate-{index + 1}", "description": f"Synthetic issue {index + 1}",
                       "section_id": section.section_id, "quote": line})
    return {
        "rules": rules,
        "issues": issues,
        "extract_output": {"schema_version": "3.0", "candidates": [{"candidate_key": row["local_key"]} for row in rules]},
        "omission_report": {"findings": []},
        "document_map": {"schema_version": "3.0", "sections": [{"section_id": row.section_id} for row in src.sections]},
        "validation_report": {"pipeline": "full_document_v3",
                              "scan": {"complete": complete, "truncated": truncated, "model": "synthetic-model",
                                       "calls": 1, "input_tokens": 12, "output_tokens": 6, "passes": ["SCAN"]},
                              "assets": {"status": "NO_ASSETS", "references": 0, "pending": 0, "manifest": []},
                              "grounding": {"candidates": rules_count, "grounded": len(rules)},
                              "metrics": {"calls": 1, "input_tokens": 12, "output_tokens": 6, "seconds": 0.01}},
    }


def persist_fixture(db, fixture):
    return persist_plan(db, version_id=fixture["version_id"], run_id=fixture["run_id"],
                        plan=fixture["plan"], markdown=fixture["markdown"], actor="v3-test-admin")


def make_activatable_version(db):
    fixture = create_v3_fixture(db)
    persist_fixture(db, fixture)
    rules = db.execute("SELECT rule_id FROM policy_rules WHERE policy_version_id = %s ORDER BY rule_id",
                       (fixture["version_id"],)).fetchall()
    for rule in rules:
        approve_rule(db, fixture["version_id"], rule["rule_id"], "v3-reviewer", "MEDIUM", True)
    issues = db.execute("SELECT id FROM policy_unresolved_items WHERE policy_version_id = %s ORDER BY id",
                        (fixture["version_id"],)).fetchall()
    for item in issues:
        resolve_issue(db, fixture["version_id"], item["id"], "v3-reviewer", "RULE_EDITED", "Synthetic resolution noted")
    attest_document_review(db, fixture["version_id"], "v3-reviewer")
    return fixture
