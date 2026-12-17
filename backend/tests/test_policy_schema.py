"""Integration tests for migration 0005. They need PostgreSQL with `alembic upgrade head` applied and skip
themselves otherwise. Every test runs inside a transaction that is rolled back, so nothing is left behind."""
import hashlib
import sys
import unittest
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.policy.shared.contract import REFERENCE_TABLES, VERSION_TRANSITIONS  # noqa: E402

try:
    import psycopg
    from psycopg.rows import dict_row
    from psycopg.types.json import Jsonb
except ImportError:  # pragma: no cover
    psycopg = None


def connect():
    from app.db import database_url

    return psycopg.connect(database_url(), row_factory=dict_row, connect_timeout=3)


class PolicySchemaTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if psycopg is None:
            raise unittest.SkipTest("psycopg is not installed")
        try:
            probe = connect()
        except Exception as error:
            raise unittest.SkipTest(f"database not reachable: {error}")
        try:
            probe.execute("SELECT 1 FROM ref_flag_type LIMIT 1")
        except psycopg.Error:
            raise unittest.SkipTest("migration 0005 is not applied") from None
        finally:
            probe.rollback()
            probe.close()

    def setUp(self):
        self.db = connect()
        slug = "schema-test-" + uuid.uuid4().hex[:12]
        self.policy_id = self.db.execute(
            "INSERT INTO policies (slug, title) VALUES (%s, 'Schema test') RETURNING id", (slug,)).fetchone()["id"]
        self.version_id = self.new_version(1)

    def tearDown(self):
        self.db.rollback()
        self.db.close()

    # ---- helpers
    def new_version(self, number, source_type="OUTLINE"):
        markdown = "# T\n" if source_type else None
        digest = (
            hashlib.sha256(markdown.encode("utf-8")).hexdigest()
            if source_type else None
        )
        return self.db.execute("""
            INSERT INTO policy_versions (policy_id, version_no, source_type, source_markdown, source_hash)
            VALUES (%s, %s, %s, %s, %s) RETURNING id
        """, (self.policy_id, number, source_type, markdown, digest)).fetchone()["id"]

    def status(self, version_id=None):
        return self.db.execute("SELECT lifecycle_status FROM policy_versions WHERE id = %s",
                               (version_id or self.version_id,)).fetchone()["lifecycle_status"]

    def move(self, status, version_id=None, extra=""):
        self.db.execute(f"UPDATE policy_versions SET lifecycle_status = %s{extra} WHERE id = %s",
                        (status, version_id or self.version_id))

    def expect_error(self, sql, params=()):
        with self.assertRaises(psycopg.Error):
            with self.db.transaction():
                self.db.execute(sql, params)

    def add_run(self, status="RUNNING", version_id=None):
        finished = ", now()" if status in ("SUCCEEDED", "CANCELLED") else ", NULL"
        return self.db.execute(f"""
            INSERT INTO compile_runs (policy_version_id, status, extractor, schema_version, input_hash, finished_at)
            VALUES (%s, %s, 'mock', '1.0', 'hash'{finished}) RETURNING id
        """, (version_id or self.version_id, status)).fetchone()["id"]

    def add_section(self, section_id="sec-1"):
        self.db.execute("""
            INSERT INTO policy_sections (policy_version_id, section_id, position, level, heading, start_line, end_line,
                                         content_hash, text)
            VALUES (%s, %s, 1, 2, 'Satu', 1, 2, 'h', '## Satu')
        """, (self.version_id, section_id))

    def add_rule(self, run_id, rule_id="TST-001", **overrides):
        values = {
            "policy_version_id": self.version_id, "compile_run_id": run_id, "rule_id": rule_id, "local_key": "k1",
            "section_id": "sec-1", "line_start": 1, "line_end": 1, "source_quote": "teks", "quote_hash": "qh",
            "requirement": "Contoh", "obligation": "MUST", "subject": "TICKET_STATE", "evaluation_type": "SEMANTIC",
            "evidence_sources": Jsonb(["journal"]), "criteria": Jsonb({"pass_when": ["a"], "fail_when": ["b"]}),
            "llm_proposal": Jsonb({"x": 1}),
        }
        values.update(overrides)
        columns = ", ".join(values)
        marks = ", ".join(["%s"] * len(values))
        return self.db.execute(f"INSERT INTO policy_rules ({columns}) VALUES ({marks}) RETURNING id",
                               tuple(values.values())).fetchone()["id"]

    def add_accepted_rule(self, run_id, rule_id="TST-001", version_id=None):
        version_id = version_id or self.version_id
        section_exists = self.db.execute("SELECT 1 FROM policy_sections WHERE policy_version_id = %s LIMIT 1",
                                          (version_id,)).fetchone()
        if not section_exists:
            self.db.execute("""
                INSERT INTO policy_sections (policy_version_id, section_id, position, level, heading, start_line,
                                             end_line, content_hash, text)
                VALUES (%s, 'sec-1', 1, 1, 'Synthetic', 1, 1, 'synthetic-hash', 'Synthetic section')
            """, (version_id,))
        rule_id_pk = self.add_rule(run_id, rule_id, policy_version_id=version_id, section_id="sec-1")
        self.db.execute("""
            UPDATE policy_rules SET review_status = 'APPROVED', severity = 'LOW', mandatory = true,
                reviewed_by = 'schema-tester', reviewed_at = now()
            WHERE id = %s
        """, (rule_id_pk,))
        return rule_id_pk

    def to_review(self):
        self.move("COMPILING")
        run = self.add_run()
        self.db.execute("UPDATE compile_runs SET status = 'SUCCEEDED', finished_at = now() WHERE id = %s", (run,))
        self.move("IN_REVIEW", extra=", current_compile_run_id = %s".replace("%s", str(run)))
        return run

    # ---- tests
    def test_reference_tables_equal_the_contract(self):
        for table, enum in REFERENCE_TABLES.items():
            with self.subTest(table=table):
                rows = self.db.execute(f"SELECT code FROM {table} ORDER BY sort_order").fetchall()
                self.assertEqual([row["code"] for row in rows], [member.value for member in enum])

    def test_transition_table_equals_the_contract(self):
        rows = self.db.execute("SELECT from_status, to_status FROM policy_version_status_transitions").fetchall()
        expected = {(s.value, t.value) for s, targets in VERSION_TRANSITIONS.items() for t in targets}
        self.assertEqual({(r["from_status"], r["to_status"]) for r in rows}, expected)

    def test_reference_rows_cannot_be_deleted(self):
        self.expect_error("DELETE FROM ref_severity WHERE code = 'LOW'")

    def test_allowed_path_is_recorded_in_history(self):
        self.db.execute("SELECT set_config('audit.actor', 'tester', true)")
        self.move("COMPILING")
        rows = self.db.execute("""
            SELECT from_status, to_status, changed_by FROM policy_version_status_history
            WHERE policy_version_id = %s ORDER BY id
        """, (self.version_id,)).fetchall()
        self.assertEqual([(r["from_status"], r["to_status"]) for r in rows], [(None, "DRAFT"), ("DRAFT", "COMPILING")])
        self.assertEqual(rows[1]["changed_by"], "tester")

    def test_forbidden_transitions_are_rejected(self):
        self.expect_error("UPDATE policy_versions SET lifecycle_status = 'ACTIVE' WHERE id = %s", (self.version_id,))
        self.expect_error("UPDATE policy_versions SET lifecycle_status = 'IN_REVIEW' WHERE id = %s", (self.version_id,))
        self.assertEqual(self.status(), "DRAFT")

    def test_unknown_status_is_rejected_by_the_reference_table(self):
        self.expect_error("UPDATE policy_versions SET lifecycle_status = 'PUBLISHED' WHERE id = %s", (self.version_id,))

    def test_legacy_file_import_can_still_publish_directly(self):
        legacy = self.new_version(2, source_type=None)
        self.move("ACTIVE", legacy)
        self.assertEqual(self.status(legacy), "ACTIVE")
        effective = self.db.execute("SELECT effective_from FROM policy_versions WHERE id = %s", (legacy,)).fetchone()
        self.assertIsNotNone(effective["effective_from"])

    def test_activation_needs_a_compile_run_and_no_blocking_flag(self):
        self.move("COMPILING")
        self.move("IN_REVIEW")
        self.expect_error("UPDATE policy_versions SET lifecycle_status = 'ACTIVE' WHERE id = %s", (self.version_id,))
        run = self.add_run("SUCCEEDED")
        self.db.execute("UPDATE policy_versions SET current_compile_run_id = %s WHERE id = %s", (run, self.version_id))
        self.db.execute("INSERT INTO policy_version_flags (policy_version_id, flag_type) VALUES (%s, 'SEVERITY_MISSING')",
                        (self.version_id,))
        self.expect_error("UPDATE policy_versions SET lifecycle_status = 'ACTIVE' WHERE id = %s", (self.version_id,))
        self.db.execute("UPDATE policy_version_flags SET cleared_at = now() WHERE policy_version_id = %s", (self.version_id,))
        self.db.execute("INSERT INTO policy_version_flags (policy_version_id, flag_type) VALUES (%s, 'SOURCE_CHANGED')",
                        (self.version_id,))
        self.add_accepted_rule(run)
        self.move("ACTIVE")
        self.assertEqual(self.status(), "ACTIVE")

    def test_activation_without_an_accepted_rule_is_rejected(self):
        run = self.to_review()
        self.add_section()
        self.db.execute("UPDATE policy_versions SET current_compile_run_id = %s WHERE id = %s",
                        (run, self.version_id))
        with self.assertRaises(psycopg.Error) as caught:
            self.move("ACTIVE")
        self.assertIn("NO_ACCEPTED_RULE", caught.exception.diag.message_primary)

    def test_open_flag_is_unique_per_version_and_type(self):
        sql = "INSERT INTO policy_version_flags (policy_version_id, flag_type) VALUES (%s, 'NEEDS_VALIDATOR')"
        self.db.execute(sql, (self.version_id,))
        self.expect_error(sql, (self.version_id,))

    def test_active_source_is_immutable_and_deactivation_needs_a_reason(self):
        run = self.to_review()
        self.add_accepted_rule(run)
        self.move("ACTIVE")
        self.expect_error("UPDATE policy_versions SET source_markdown = 'diubah' WHERE id = %s", (self.version_id,))
        self.expect_error("UPDATE policy_versions SET lifecycle_status = 'DEACTIVATED' WHERE id = %s", (self.version_id,))
        self.move("DEACTIVATED", extra=", deactivation_reason = 'MANUAL'")
        self.expect_error("UPDATE policy_versions SET lifecycle_status = 'ACTIVE' WHERE id = %s", (self.version_id,))

    def test_only_one_active_version_per_policy(self):
        run = self.to_review()
        self.add_accepted_rule(run)
        self.move("ACTIVE")
        second = self.new_version(2, source_type=None)
        self.expect_error("UPDATE policy_versions SET lifecycle_status = 'ACTIVE' WHERE id = %s", (second,))

    def test_sections_and_rules_only_while_compiling_or_in_review(self):
        self.expect_error("""
            INSERT INTO policy_sections (policy_version_id, section_id, position, start_line, end_line, content_hash, text)
            VALUES (%s, 'sec-1', 1, 1, 1, 'h', 't')
        """, (self.version_id,))
        self.move("COMPILING")
        run = self.add_run()
        self.add_section()
        rule = self.add_rule(run)
        self.db.execute("INSERT INTO policy_rule_examples (policy_rule_id, label, text, quote) VALUES (%s, 'BAD', 'x', 'y')", (rule,))
        self.db.execute("UPDATE compile_runs SET status = 'SUCCEEDED', finished_at = now() WHERE id = %s", (run,))
        self.move("IN_REVIEW")
        self.move("DISCARDED")
        self.expect_error("UPDATE policy_rules SET severity = 'HIGH' WHERE id = %s", (rule,))
        self.expect_error("INSERT INTO policy_rule_examples (policy_rule_id, label, text, quote) VALUES (%s, 'GOOD', 'x', 'y')", (rule,))

    def test_rule_identity_and_llm_proposal_are_protected(self):
        self.move("COMPILING")
        run = self.add_run()
        self.add_section()
        rule = self.add_rule(run)
        self.expect_error("UPDATE policy_rules SET rule_id = 'TST-999' WHERE id = %s", (rule,))
        self.expect_error("UPDATE policy_rules SET llm_proposal = '{}' WHERE id = %s", (rule,))
        self.db.execute("UPDATE policy_rules SET requirement = 'Diubah admin' WHERE id = %s", (rule,))

    def test_rule_constraints(self):
        self.move("COMPILING")
        run = self.add_run()
        self.add_section()
        for bad in (
            {"rule_id": "tst-001"},
            {"evaluation_type": "SEMANTIC", "validator_name": "field_present"},
            {"evaluation_type": "DETERMINISTIC"},
            {"evaluation_type": "DETERMINISTIC", "validator_name": "x", "needs_validator": True},
            {"line_start": 5, "line_end": 4},
            {"obligation": "FORBIDDEN"},
            {"section_id": "sec-404"},
            {"review_status": "APPROVED"},
        ):
            with self.subTest(bad=bad), self.assertRaises(psycopg.Error):
                with self.db.transaction():
                    self.add_rule(run, **bad)
        self.add_rule(run, "TST-002", evaluation_type="DETERMINISTIC", validator_name="field_present", local_key="k2")

    def test_only_one_open_compile_run_per_version(self):
        self.move("COMPILING")
        self.add_run("QUEUED")
        self.expect_error("""
            INSERT INTO compile_runs (policy_version_id, status, extractor, schema_version, input_hash)
            VALUES (%s, 'RUNNING', 'mock', '1.0', 'h')
        """, (self.version_id,))

    def test_failed_run_needs_an_error_summary(self):
        self.expect_error("""
            INSERT INTO compile_runs (policy_version_id, status, extractor, schema_version, input_hash, finished_at)
            VALUES (%s, 'FAILED', 'mock', '1.0', 'h', now())
        """, (self.version_id,))


if __name__ == "__main__":
    unittest.main()
