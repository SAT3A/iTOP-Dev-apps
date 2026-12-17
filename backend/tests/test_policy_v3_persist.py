import hashlib
import unittest

from psycopg.types.json import Jsonb

from policy.full_document_persist import (
    PersistError, assert_recompile_allowed, clone_draft_version, get_readiness, persist_plan,
)
from app.policy.shared.splitter import split_markdown
from tests.v3_db_support import connect, create_v3_fixture, persist_fixture, require_database_available


class PolicyV3PersistTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        require_database_available()

    def setUp(self):
        self.db = connect()
        self.fixture = create_v3_fixture(self.db)

    def tearDown(self):
        self.db.rollback()
        self.db.close()

    def test_persist_complete_plan_records_reviewable_rows(self):
        result = persist_fixture(self.db, self.fixture)
        self.assertEqual((result["status"], result["version_status"], result["sections"], result["rules"], result["issues"]),
                         ("SUCCEEDED", "IN_REVIEW", 3, 3, 2))
        stored_run = self.db.execute("SELECT status, compiler_strategy, prompt_version, schema_version, model_id "
                                     "FROM compile_runs WHERE id = %s", (self.fixture["run_id"],)).fetchone()
        self.assertEqual((stored_run["status"], stored_run["compiler_strategy"], stored_run["prompt_version"],
                          stored_run["schema_version"], stored_run["model_id"]),
                         ("SUCCEEDED", "FULL_DOCUMENT_V3", "full-document-v3", "3.0", "synthetic-model"))
        self.assertEqual(self.db.execute("SELECT count(*) AS n FROM policy_not_requirements WHERE policy_version_id = %s",
                                         (self.fixture["version_id"],)).fetchone()["n"], 0)
        self.assertEqual(self.db.execute("SELECT count(*) AS n FROM policy_version_flags WHERE policy_version_id = %s",
                                         (self.fixture["version_id"],)).fetchone()["n"], 0)

    def test_persist_is_atomic_when_second_rule_insert_fails(self):
        self.fixture["plan"]["rules"][1]["obligation"] = "NOT_A_REAL_OBLIGATION"
        with self.assertRaises(Exception):
            with self.db.transaction():
                persist_fixture(self.db, self.fixture)
        counts = self.db.execute("""
            SELECT (SELECT count(*) FROM policy_sections WHERE policy_version_id = %s) AS sections,
                   (SELECT count(*) FROM policy_rules WHERE policy_version_id = %s) AS rules,
                   (SELECT count(*) FROM policy_unresolved_items WHERE policy_version_id = %s) AS issues
        """, (self.fixture["version_id"],) * 3).fetchone()
        self.assertEqual((counts["sections"], counts["rules"], counts["issues"]), (0, 0, 0))
        self.assertEqual(self.db.execute("SELECT lifecycle_status FROM policy_versions WHERE id = %s",
                                         (self.fixture["version_id"],)).fetchone()["lifecycle_status"], "COMPILING")

    def test_incomplete_scan_is_failed_and_retains_diagnostics_only(self):
        self.fixture["plan"] = self.fixture["plan"] | {"validation_report": {
            **self.fixture["plan"]["validation_report"], "scan": {"complete": False, "truncated": False, "model": "synthetic-model"}}}
        result = persist_fixture(self.db, self.fixture)
        self.assertEqual(result["status"], "FAILED")
        self.assertEqual(result["version_status"], "DRAFT")
        row = self.db.execute("SELECT status, error_summary, extract_output, validation_report, document_map "
                              "FROM compile_runs WHERE id = %s", (self.fixture["run_id"],)).fetchone()
        self.assertEqual(row["status"], "FAILED")
        self.assertIn("hasil parsial tersimpan", row["error_summary"])
        self.assertTrue(row["extract_output"])
        self.assertFalse(row["validation_report"]["scan"]["complete"])
        self.assertTrue(row["document_map"])
        self.assertEqual(self.db.execute("SELECT count(*) AS n FROM policy_rules WHERE policy_version_id = %s",
                                         (self.fixture["version_id"],)).fetchone()["n"], 0)

    def test_source_hash_mismatch_is_rejected_before_writes(self):
        with self.assertRaises(PersistError) as caught:
            persist_plan(self.db, version_id=self.fixture["version_id"], run_id=self.fixture["run_id"],
                         plan=self.fixture["plan"], markdown=self.fixture["markdown"] + " ", actor="v3-test")
        self.assertEqual(caught.exception.code, "SOURCE_HASH_MISMATCH")
        self.assertEqual(self.db.execute("SELECT count(*) AS n FROM policy_sections WHERE policy_version_id = %s",
                                         (self.fixture["version_id"],)).fetchone()["n"], 0)

    def test_primary_reference_mismatch_is_rejected_by_python(self):
        rule = self.fixture["plan"]["rules"][0]
        rule["source_refs"][0]["line_start"] += 1
        with self.assertRaises(PersistError) as caught:
            persist_fixture(self.db, self.fixture)
        self.assertEqual(caught.exception.code, "PRIMARY_SOURCE_MISMATCH")
        self.assertEqual(self.db.execute("SELECT count(*) AS n FROM policy_sections WHERE policy_version_id = %s",
                                         (self.fixture["version_id"],)).fetchone()["n"], 0)

    def test_primary_reference_mismatch_is_also_rejected_by_database_check(self):
        src = split_markdown(self.fixture["markdown"])
        for section in src.sections:
            self.db.execute("""
                INSERT INTO policy_sections (policy_version_id, section_id, position, level, heading, anchor,
                    start_line, end_line, content_hash, text) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """, (self.fixture["version_id"], section.section_id, section.position, section.level, section.heading,
                  section.anchor, section.start_line, section.end_line, section.content_hash, section.text))
        rule = self.fixture["plan"]["rules"][0]
        refs = [dict(ref) for ref in rule["source_refs"]]
        refs[0]["exact_quote"] = "a synthetic mismatched quotation"
        with self.assertRaises(Exception):
            with self.db.transaction():
                self.db.execute("""
                    INSERT INTO policy_rules (policy_version_id, compile_run_id, rule_id, local_key, section_id,
                        line_start, line_end, source_quote, quote_hash, requirement, obligation, subject,
                        evaluation_type, evidence_sources, criteria, llm_proposal, source_refs)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """, (self.fixture["version_id"], self.fixture["run_id"], rule["rule_id"], rule["local_key"],
                      rule["section_id"], rule["line_start"], rule["line_end"], rule["source_quote"], rule["quote_hash"],
                      rule["requirement"], rule["obligation"], rule["subject"], rule["evaluation_type"],
                      Jsonb(rule["evidence_sources"]), Jsonb(rule["criteria"]), Jsonb(rule["llm_proposal"]), Jsonb(refs)))

    def test_readiness_clone_and_recompile_guard(self):
        persist_fixture(self.db, self.fixture)
        self.assertTrue(get_readiness(self.db, self.fixture["version_id"])["blockers"])
        assert_recompile_allowed(self.db, self.fixture["version_id"])
        rule = self.fixture["plan"]["rules"][0]
        self.db.execute("UPDATE policy_rules SET severity = 'LOW', mandatory = true, review_status = 'APPROVED', "
                        "reviewed_by = 'admin', reviewed_at = now() WHERE policy_version_id = %s AND rule_id = %s",
                        (self.fixture["version_id"], rule["rule_id"]))
        self.db.execute("""
            INSERT INTO policy_review_events (policy_version_id, compile_run_id, policy_rule_id, event_type, actor,
                                              before_state, after_state)
            SELECT %s, %s, id, 'RULE_APPROVED', 'admin', '{"review_status":"PROPOSED"}', '{"review_status":"APPROVED"}'
              FROM policy_rules WHERE policy_version_id = %s AND rule_id = %s
        """, (self.fixture["version_id"], self.fixture["run_id"], self.fixture["version_id"], rule["rule_id"]))
        with self.assertRaises(PersistError) as caught:
            assert_recompile_allowed(self.db, self.fixture["version_id"])
        self.assertEqual(caught.exception.code, "NEW_VERSION_REQUIRED")
        clone = clone_draft_version(self.db, self.fixture["version_id"], "admin")
        self.assertEqual(clone["lifecycle_status"], "DRAFT")
        self.assertEqual(clone["source_markdown"], self.fixture["markdown"])
        self.assertEqual(clone["source_hash"], self.fixture["source_hash"])
        self.assertEqual(clone["source_meta"]["cloned_from"], self.fixture["version_id"])
        self.assertEqual(self.db.execute("SELECT count(*) AS n FROM policy_rules WHERE policy_version_id = %s",
                                         (clone["id"],)).fetchone()["n"], 0)

    def test_one_open_run_per_version_and_default_strategy_is_legacy(self):
        with self.assertRaises(Exception):
            with self.db.transaction():
                self.db.execute("""
                    INSERT INTO compile_runs (policy_version_id, status, extractor, schema_version, input_hash,
                        compiler_strategy) VALUES (%s, 'RUNNING', 'bedrock', '3.0', %s, 'FULL_DOCUMENT_V3')
                """, (self.fixture["version_id"], self.fixture["source_hash"]))
        other = self.db.execute("""
            INSERT INTO policy_versions (policy_id, version_no, source_type, source_markdown, source_hash)
            SELECT policy_id, 2, source_type, source_markdown, source_hash FROM policy_versions WHERE id = %s RETURNING id
        """, (self.fixture["version_id"],)).fetchone()["id"]
        legacy = self.db.execute("""
            INSERT INTO compile_runs (policy_version_id, status, extractor, schema_version, input_hash)
            VALUES (%s, 'QUEUED', 'mock', '1.0', %s) RETURNING compiler_strategy
        """, (other, self.fixture["source_hash"])).fetchone()
        self.assertEqual(legacy["compiler_strategy"], "LEGACY")


if __name__ == "__main__":
    unittest.main()
