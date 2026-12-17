import hashlib
import os
import time
import uuid
import unittest
from unittest.mock import patch

from psycopg.types.json import Jsonb

from app.policy.bedrock.extractor import BedrockCallError, BedrockRuntimeClient, ExtractorUnavailable, make_client
from policy.full_document_compiler import load_v3_settings
from policy.full_document_persist import PersistError, persist_plan
from policy.full_document_runner import run_compile_v3
from policy.service import recover_interrupted_runs, set_actor, start_compile
from tests.v3_db_support import connect, create_v3_fixture
from tests.v3_support import (
    FakeBedrockClient, FakeConfig, FakeSettings, candidate, completeness_answer,
    enrich_answer, enrich_item, reply_json, scan_answer,
)


SOURCE = """# Alpha
The operator must record the approval outcome for each request.
"""
QUOTE = "The operator must record the approval outcome for each request."


class PolicyV3RunnerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from tests.v3_db_support import require_database_available
        require_database_available()

    def setUp(self):
        self.db = connect()

    def tearDown(self):
        self.db.rollback()
        self.db.close()

    def queued_version(self, markdown=SOURCE):
        policy_id = self.db.execute("INSERT INTO policies (slug, title) VALUES (%s, %s) RETURNING id",
                                    ("v3-runner-" + uuid.uuid4().hex[:12],
                                     "Synthetic V3 runner policy")).fetchone()["id"]
        digest = hashlib.sha256(markdown.encode("utf-8")).hexdigest()
        set_actor(self.db, "runner-test", "synthetic fixture")
        version = self.db.execute("""
            INSERT INTO policy_versions (policy_id, version_no, source_type, source_markdown, source_hash, source_meta)
            VALUES (%s, 1, 'OUTLINE', %s, %s, %s) RETURNING id
        """, (policy_id, markdown, digest, Jsonb({"synthetic": True}))).fetchone()["id"]
        run = start_compile(self.db, version, "runner-test", strategy="FULL_DOCUMENT_V3")
        self.db.commit()
        return version, run["id"], digest

    def fake_client(self, *, with_issue=True, scan_replies=None):
        candidate_row = candidate("candidate-alpha", "Synthetic approval requirement", QUOTE)
        scan = scan_answer([candidate_row])
        defaults = {
            "full_document_v3_scan": scan,
            "full_document_v3_enrich": enrich_answer([enrich_item("candidate-alpha")]),
            "full_document_v3_completeness": completeness_answer([
                {"kind": "MISSING_REQUIREMENT", "candidate_key": "candidate-alpha", "section_id": "sec-0",
                 "anchor_hint": QUOTE, "description": "Synthetic review issue"}
            ] if with_issue else []),
        }
        return FakeBedrockClient(scan_replies or [], defaults), FakeConfig()

    def run_fake(self, run_id, client, config, settings=None):
        with patch("policy.full_document_runner.load_config", return_value=config), \
             patch("policy.full_document_runner.make_client", return_value=client), \
             patch("policy.full_document_runner.load_v3_settings", return_value=settings or FakeSettings()):
            run_compile_v3(run_id)

    def row(self, sql, params):
        with connect() as db:
            return db.execute(sql, params).fetchone()

    def test_v3_compile_persists_proposed_rule_and_issue(self):
        version, run_id, digest = self.queued_version()
        client, config = self.fake_client(with_issue=True)
        self.run_fake(run_id, client, config)
        self.assertEqual(self.row("SELECT lifecycle_status FROM policy_versions WHERE id = %s", (version,))["lifecycle_status"],
                         "IN_REVIEW")
        rule = self.row("SELECT review_status, source_refs, requirement FROM policy_rules WHERE policy_version_id = %s",
                        (version,))
        self.assertEqual(rule["review_status"], "PROPOSED")
        self.assertEqual(rule["requirement"], "Synthetic approval requirement")
        self.assertTrue(rule["source_refs"])
        issue = self.row("SELECT issue_code FROM policy_unresolved_items WHERE policy_version_id = %s "
                         "AND issue_code = 'COMPLETENESS_FINDING'", (version,))
        self.assertEqual(issue["issue_code"], "COMPLETENESS_FINDING")
        run = self.row("SELECT status, compiler_strategy, input_hash, validation_report FROM compile_runs WHERE id = %s",
                       (run_id,))
        self.assertEqual((run["status"], run["compiler_strategy"], run["input_hash"]),
                         ("SUCCEEDED", "FULL_DOCUMENT_V3", digest))
        self.assertEqual(run["validation_report"]["scan"]["complete"], True)

    def test_truncated_scan_fails_and_inserts_no_rules(self):
        version, run_id, _ = self.queued_version()
        replies = [reply_json(scan_answer(), stop_reason="max_tokens") for _ in range(4)]
        client, config = self.fake_client(scan_replies=replies)
        self.run_fake(run_id, client, config)
        self.assertEqual(self.row("SELECT status FROM compile_runs WHERE id = %s", (run_id,))["status"], "FAILED")
        self.assertEqual(self.row("SELECT lifecycle_status FROM policy_versions WHERE id = %s", (version,))["lifecycle_status"],
                         "DRAFT")
        self.assertEqual(self.row("SELECT count(*) AS n FROM policy_rules WHERE policy_version_id = %s",
                                  (version,))["n"], 0)

    def test_budget_and_deadline_fail_without_partial_rule_inserts(self):
        for mode in ("budget", "deadline"):
            with self.subTest(mode=mode):
                version, run_id, _ = self.queued_version()
                client, config = self.fake_client(with_issue=False)
                settings = FakeSettings(max_calls=1, deadline_seconds=0)
                if mode == "deadline":
                    settings.max_calls = 100
                    settings.deadline_seconds = 1
                    original = client.converse

                    def delayed(*args, **kwargs):
                        reply = original(*args, **kwargs)
                        time.sleep(1.05)
                        return reply
                    client.converse = delayed
                self.run_fake(run_id, client, config, settings)
                self.assertEqual(self.row("SELECT status FROM compile_runs WHERE id = %s", (run_id,))["status"], "FAILED")
                self.assertEqual(self.row("SELECT lifecycle_status FROM policy_versions WHERE id = %s",
                                          (version,))["lifecycle_status"], "DRAFT")
                self.assertEqual(self.row("SELECT count(*) AS n FROM policy_rules WHERE policy_version_id = %s",
                                          (version,))["n"], 0)

    def test_cancel_during_model_call_stays_cancelled_and_inserts_nothing(self):
        version, run_id, _ = self.queued_version()
        client, config = self.fake_client(with_issue=False)
        original = client.converse
        cancelled = {"done": False}

        def cancel_then_reply(*args, **kwargs):
            if not cancelled["done"]:
                cancelled["done"] = True
                with connect() as db:
                    from policy.service import cancel_run
                    cancel_run(db, run_id, "cancel-test")
            return original(*args, **kwargs)
        client.converse = cancel_then_reply
        self.run_fake(run_id, client, config)
        self.assertEqual(self.row("SELECT status FROM compile_runs WHERE id = %s", (run_id,))["status"], "CANCELLED")
        self.assertEqual(self.row("SELECT lifecycle_status FROM policy_versions WHERE id = %s", (version,))["lifecycle_status"],
                         "DRAFT")
        self.assertEqual(self.row("SELECT count(*) AS n FROM policy_rules WHERE policy_version_id = %s", (version,))["n"], 0)

    def test_bedrock_error_summary_does_not_leak_source(self):
        version, run_id, _ = self.queued_version()
        client, config = self.fake_client(with_issue=False)
        client.script = [BedrockCallError("auth", "AccessDeniedException", QUOTE)]
        self.run_fake(run_id, client, config)
        row = self.row("SELECT status, error_summary, validation_report FROM compile_runs WHERE id = %s", (run_id,))
        self.assertEqual(row["status"], "FAILED")
        self.assertNotIn(QUOTE, row["error_summary"] or "")
        self.assertNotIn(QUOTE, str(row["validation_report"]))
        self.assertEqual(self.row("SELECT lifecycle_status FROM policy_versions WHERE id = %s", (version,))["lifecycle_status"],
                         "DRAFT")

    def test_recover_orphan_v3_run_to_failed_and_draft(self):
        version, run_id, _ = self.queued_version()
        recovered = recover_interrupted_runs()
        self.assertGreaterEqual(recovered, 1)
        self.assertEqual(self.row("SELECT status FROM compile_runs WHERE id = %s", (run_id,))["status"], "FAILED")
        self.assertEqual(self.row("SELECT lifecycle_status FROM policy_versions WHERE id = %s", (version,))["lifecycle_status"],
                         "DRAFT")

    def test_v3_recompile_clones_version_without_touching_old_children(self):
        old = create_v3_fixture(self.db)
        from policy.full_document_persist import persist_plan
        persist_plan(self.db, version_id=old["version_id"], run_id=old["run_id"], plan=old["plan"],
                     markdown=old["markdown"], actor="runner-test")
        old_count = self.db.execute("SELECT count(*) AS n FROM policy_rules WHERE policy_version_id = %s",
                                    (old["version_id"],)).fetchone()["n"]
        from policy.service import recompile
        run = recompile(self.db, old["version_id"], "runner-test")
        new_id = run["new_version_id"]
        self.assertNotEqual(new_id, old["version_id"])
        self.assertEqual(self.db.execute("SELECT lifecycle_status FROM policy_versions WHERE id = %s",
                                         (old["version_id"],)).fetchone()["lifecycle_status"], "IN_REVIEW")
        self.assertEqual(self.db.execute("SELECT count(*) AS n FROM policy_rules WHERE policy_version_id = %s",
                                         (old["version_id"],)).fetchone()["n"], old_count)
        self.assertEqual(self.db.execute("SELECT count(*) AS n FROM policy_sections WHERE policy_version_id = %s",
                                         (new_id,)).fetchone()["n"], 0)
        self.assertEqual(run["compiler_strategy"], "FULL_DOCUMENT_V3")

    def test_persist_rejects_empty_refs_and_cross_section_grounding(self):
        fixture = create_v3_fixture(self.db)
        fixture["plan"]["rules"][0]["source_refs"] = []
        with self.assertRaises(PersistError) as caught:
            persist_plan(self.db, version_id=fixture["version_id"], run_id=fixture["run_id"],
                         plan=fixture["plan"], markdown=fixture["markdown"], actor="runner-test")
        self.assertEqual(caught.exception.code, "SOURCE_REFS_REQUIRED")

        fixture = create_v3_fixture(self.db)
        rule = fixture["plan"]["rules"][0]
        other = fixture["plan"]["rules"][1]
        rule["source_quote"] = other["source_quote"]
        rule["source_refs"][0]["exact_quote"] = other["source_quote"]
        with self.assertRaises(PersistError) as caught:
            persist_plan(self.db, version_id=fixture["version_id"], run_id=fixture["run_id"],
                         plan=fixture["plan"], markdown=fixture["markdown"], actor="runner-test")
        self.assertEqual(caught.exception.code, "SOURCE_NOT_GROUNDED")

        fixture = create_v3_fixture(self.db)
        rule = fixture["plan"]["rules"][0]
        other = fixture["plan"]["rules"][1]
        rule["line_start"], rule["line_end"] = other["line_start"], other["line_end"]
        rule["source_refs"][0]["line_start"], rule["source_refs"][0]["line_end"] = other["line_start"], other["line_end"]
        with self.assertRaises(PersistError) as caught:
            persist_plan(self.db, version_id=fixture["version_id"], run_id=fixture["run_id"],
                         plan=fixture["plan"], markdown=fixture["markdown"], actor="runner-test")
        self.assertEqual(caught.exception.code, "SOURCE_NOT_GROUNDED")

    def test_bedrock_adapter_is_configured_for_one_physical_attempt(self):
        client = BedrockRuntimeClient("us-east-1", total_attempts=1)
        self.assertEqual(client.total_attempts, 1)

    def test_make_client_read_timeout_defaults_overrides_and_validates(self):
        config = FakeConfig()
        config.region = "us-east-1"
        with patch.dict(os.environ, {}, clear=True):
            legacy = make_client(config)
            v2 = make_client(config, v2=True)
        self.assertEqual((legacy.read_timeout, v2.read_timeout), (180, 180))
        self.assertIsNone(legacy.total_attempts)
        self.assertEqual(v2.total_attempts, 1)
        with patch.dict(os.environ, {"BEDROCK_READ_TIMEOUT_SECONDS": "420"}, clear=True):
            self.assertEqual(make_client(config).read_timeout, 420)
        for invalid in ("not-a-number", "29", "1801"):
            with self.subTest(invalid=invalid), patch.dict(
                    os.environ, {"BEDROCK_READ_TIMEOUT_SECONDS": invalid}, clear=True):
                with self.assertRaises(ExtractorUnavailable):
                    make_client(config)

    def test_v3_deadline_setting_overrides_legacy_deadline_and_keeps_call_budget(self):
        defaults = load_v3_settings(environ={})
        self.assertEqual((defaults.deadline_seconds, defaults.max_calls), (1500, 150))
        override = load_v3_settings(environ={"COMPILER_V3_DEADLINE_SECONDS": "0", "V2_DEADLINE_SECONDS": "20"})
        self.assertEqual((override.deadline_seconds, override.max_calls), (0, 150))
        with self.assertRaisesRegex(ValueError, "COMPILER_V3_DEADLINE_SECONDS"):
            load_v3_settings(environ={"COMPILER_V3_DEADLINE_SECONDS": "-1"})

    def test_runner_read_timeout_defaults_to_600_and_honors_bedrock_override(self):
        version, run_id, _ = self.queued_version()
        client, config = self.fake_client(with_issue=False)
        with patch.dict(os.environ, {"BEDROCK_READ_TIMEOUT_SECONDS": "",
                                     "COMPILER_V3_READ_TIMEOUT_SECONDS": ""}):
            self.run_fake(run_id, client, config)
        self.assertEqual(client.read_timeout, 600)
        stored = self.row("SELECT validation_report FROM compile_runs WHERE id = %s", (run_id,))
        self.assertEqual(stored["validation_report"]["scan"]["read_timeout_seconds"], 600)

        version, run_id, _ = self.queued_version()
        client, config = self.fake_client(with_issue=False)
        client.read_timeout = 420
        with patch.dict(os.environ, {"BEDROCK_READ_TIMEOUT_SECONDS": "420",
                                     "COMPILER_V3_READ_TIMEOUT_SECONDS": "700"}):
            self.run_fake(run_id, client, config)
        self.assertEqual(client.read_timeout, 420)
        stored = self.row("SELECT validation_report FROM compile_runs WHERE id = %s", (run_id,))
        self.assertEqual(stored["validation_report"]["scan"]["read_timeout_seconds"], 420)


if __name__ == "__main__":
    unittest.main()
