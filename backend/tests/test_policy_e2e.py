"""End-to-end test of the compile service against a real PostgreSQL (migration 0005 applied).

It leaves its rows behind: versions that were ACTIVE cannot be deleted by design. Every row uses a policy whose slug
starts with 'e2e-test-' and whose title is 'E2E TEST', so it is easy to recognise. The test skips itself when the
database is unreachable or the migration is missing. It does not call recover_interrupted_runs(), because that
touches every open run in the database.
"""
import hashlib
import sys
import unittest
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

try:
    import psycopg
    from psycopg.types.json import Jsonb
except ImportError:  # pragma: no cover
    psycopg = None

FIXTURES = Path(__file__).resolve().parents[1] / "tests" / "fixtures"


def sample():
    with open(FIXTURES / "ticket_documentation_sample.md", encoding="utf-8") as handle:
        return handle.read().replace("\r\n", "\n")


class CompilerEndToEndTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if psycopg is None:
            raise unittest.SkipTest("psycopg is not installed")
        from app.db import connect

        cls.connect = staticmethod(connect)
        try:
            with connect() as db:
                db.execute("SELECT 1 FROM compile_runs LIMIT 1")
        except Exception as error:
            raise unittest.SkipTest(f"database or migration 0005 not available: {type(error).__name__}")
        from app.policy import service

        cls.service = service

    def make_version(self, markdown, number=1, policy_id=None):
        with self.connect() as db:
            if policy_id is None:
                policy_id = db.execute("INSERT INTO policies (slug, title) VALUES (%s, 'E2E TEST') RETURNING id",
                                       ("e2e-test-" + uuid.uuid4().hex[:10],)).fetchone()["id"]
            version = db.execute("""
                INSERT INTO policy_versions (policy_id, version_no, source_type, source_markdown, source_hash, source_meta)
                VALUES (%s, %s, 'OUTLINE', %s, %s, %s) RETURNING id
            """, (policy_id, number, markdown,
                  hashlib.sha256(markdown.encode("utf-8")).hexdigest(),
                  Jsonb({"document_id": "e2e"}))).fetchone()
        return policy_id, version["id"]

    def review(self, version_id):
        with self.connect() as db:
            return self.service.get_review(db, version_id)

    def compile(self, version_id):
        with self.connect() as db:
            run = self.service.start_compile(db, version_id, "tester", "heuristic-mock")
        self.service.run_compile(run["id"])
        return run["id"]

    def finish_review(self, version_id):
        data = self.review(version_id)
        with self.connect() as db:
            ids = [rule["id"] for rule in data["rules"]]
            self.service.bulk_review(db, version_id, ids, "APPROVED", "MEDIUM", True, None, "tester")
        for item in self.review(version_id)["unresolved"]:
            if not item["resolved_at"]:
                with self.connect() as db:
                    self.service.resolve_unresolved(db, item["id"], "diperiksa saat tes", "tester")
        for passage in self.review(version_id)["uncovered"]:
            with self.connect() as db:
                self.service.add_not_requirement(db, version_id, passage["section_id"], passage["text"], "OTHER", "tester")

    def test_compile_review_activate_and_supersede(self):
        policy_id, first = self.make_version(sample())
        run_id = self.compile(first)
        data = self.review(first)
        self.assertEqual(data["version"]["lifecycle_status"], "IN_REVIEW")
        self.assertEqual(data["run"]["status"], "SUCCEEDED")
        self.assertGreater(len(data["rules"]), 0)
        self.assertEqual(len({r["rule_id"] for r in data["rules"]}), len(data["rules"]))
        self.assertIn("RULES_PENDING_REVIEW", data["blocking"])
        self.assertIn("SEVERITY_MISSING", data["blocking"])

        with self.connect() as db:
            with self.assertRaises(self.service.ServiceError) as caught:
                self.service.activate(db, first, "tester")
        self.assertEqual(caught.exception.status, 409)

        self.finish_review(first)
        data = self.review(first)
        self.assertEqual(data["blocking"], [])
        with self.connect() as db:
            self.service.activate(db, first, "tester")
        self.assertEqual(self.review(first)["version"]["lifecycle_status"], "ACTIVE")

        _, second = self.make_version(sample() + "\nSetiap ticket wajib memiliki owner.\n", 2, policy_id)
        self.compile(second)
        second_rules = {r["rule_id"] for r in self.review(second)["rules"]}
        first_rules = {r["rule_id"] for r in data["rules"]}
        self.assertTrue(first_rules <= second_rules, "unchanged rules keep their ids in the next version")
        self.finish_review(second)
        with self.connect() as db:
            self.service.activate(db, second, "tester")
        self.assertEqual(self.review(first)["version"]["lifecycle_status"], "DEACTIVATED")
        self.assertEqual(self.review(second)["version"]["lifecycle_status"], "ACTIVE")

        with self.connect() as db:
            history = db.execute("SELECT to_status FROM policy_version_status_history WHERE policy_version_id = %s "
                                 "ORDER BY id", (first,)).fetchall()
        self.assertEqual([h["to_status"] for h in history],
                         ["DRAFT", "COMPILING", "IN_REVIEW", "ACTIVE", "DEACTIVATED"])
        with self.connect() as db:
            self.service.deactivate(db, second, "tester")
        self.assertIsNotNone(run_id)

    def test_unavailable_extractor_leaves_the_version_in_draft(self):
        from app.policy.bedrock.extractors import ExtractorUnavailable

        import os
        from unittest import mock

        # Hermetic: backend/.env is loaded into os.environ when app.db is imported, so a configured machine would not raise.
        # The loader only fills variables that are absent; empty strings count as set and are treated as unconfigured.
        unconfigured = {name: "" for name in (
            "BEDROCK_REGION", "BEDROCK_MODEL_IDS", "BEDROCK_MODEL_ID", "BEDROCK_MODEL_MAP", "BEDROCK_MODEL_EXTRACT",
            "BEDROCK_MODEL_OMISSION", "BEDROCK_MODEL_CLASSIFY", "BEDROCK_MODEL_ENRICH", "COMPILER_PIPELINE")}
        _, version_id = self.make_version(sample())
        with mock.patch.dict(os.environ, unconfigured):
            with self.assertRaises(ExtractorUnavailable):
                with self.connect() as db:
                    self.service.start_compile(db, version_id, "tester", "bedrock")
        self.assertEqual(self.review(version_id)["version"]["lifecycle_status"], "DRAFT")

    def test_cancelled_run_returns_the_version_to_draft_and_the_job_stops(self):
        _, version_id = self.make_version(sample())
        with self.connect() as db:
            run = self.service.start_compile(db, version_id, "tester", "heuristic-mock")
        with self.connect() as db:
            self.service.cancel_run(db, run["id"], "tester")
        self.service.run_compile(run["id"])
        data = self.review(version_id)
        self.assertEqual(data["version"]["lifecycle_status"], "DRAFT")
        self.assertEqual(data["run"]["status"], "CANCELLED")

    def test_recompile_replaces_the_review_and_keeps_rule_ids(self):
        _, version_id = self.make_version(sample())
        self.compile(version_id)
        before = {r["rule_id"] for r in self.review(version_id)["rules"]}
        with self.connect() as db:
            run = self.service.recompile(db, version_id, "tester", "heuristic-mock")
        self.service.run_compile(run["id"])
        data = self.review(version_id)
        self.assertEqual(data["version"]["lifecycle_status"], "IN_REVIEW")
        self.assertEqual({r["rule_id"] for r in data["rules"]}, before)

    def test_editing_a_rule_marks_it_edited_and_validates_the_validator(self):
        _, version_id = self.make_version(sample())
        self.compile(version_id)
        rule = self.review(version_id)["rules"][0]
        with self.connect() as db:
            self.service.edit_rule(db, rule["id"], {"requirement": "Diubah admin", "severity": "HIGH"}, None, "tester")
        changed = next(r for r in self.review(version_id)["rules"] if r["id"] == rule["id"])
        self.assertEqual((changed["review_status"], changed["severity"], changed["requirement"]),
                         ("EDITED", "HIGH", "Diubah admin"))
        with self.assertRaises(self.service.ServiceError):
            with self.connect() as db:
                self.service.edit_rule(db, rule["id"], {"evaluation_type": "DETERMINISTIC",
                                                        "validator_name": "magic"}, None, "tester")

    def test_manual_rule_needs_a_quote_that_exists_in_its_section(self):
        _, version_id = self.make_version(sample())
        self.compile(version_id)
        body = {"section_id": "sec-1", "quote": "kalimat yang tidak ada", "requirement": "Rule manual",
                "obligation": "MUST", "subject": "TICKET_STATE", "evaluation_type": "SEMANTIC",
                "evidence_sources": ["public_log"], "applicability": {},
                "criteria": {"pass_when": ["a"], "fail_when": ["b"], "unknown_when": []}}
        with self.assertRaises(self.service.ServiceError):
            with self.connect() as db:
                self.service.add_manual_rule(db, version_id, body, "tester")


if __name__ == "__main__":
    unittest.main()
