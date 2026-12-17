import unittest

import psycopg
from psycopg.types.json import Jsonb

from policy.full_document_persist import clone_draft_version, get_readiness, persist_plan
from policy.full_document_review import (
    ReviewError, activate_version, add_manual_rule, approve_rule, attest_document_review,
    bulk_approve, edit_rule, reject_rule, resolve_issue, revoke_attestation,
)
from policy.service import set_actor
from tests.v3_db_support import (
    connect, create_v3_fixture, make_activatable_version, persist_fixture,
    require_database_available,
)


class PolicyV3ReviewTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        require_database_available()

    def setUp(self):
        self.db = connect()
        self.fixture = create_v3_fixture(self.db)

    def tearDown(self):
        self.db.rollback()
        self.db.close()

    def _persist(self):
        persist_fixture(self.db, self.fixture)

    def _rules(self, version_id=None):
        return self.db.execute("SELECT * FROM policy_rules WHERE policy_version_id = %s ORDER BY rule_id",
                               (version_id or self.fixture["version_id"],)).fetchall()

    def test_full_review_attestation_activation_and_history(self):
        fixture = make_activatable_version(self.db)
        activated = activate_version(self.db, fixture["version_id"], "v3-publisher")
        self.assertEqual(activated["lifecycle_status"], "ACTIVE")
        history = self.db.execute("SELECT to_status FROM policy_version_status_history WHERE policy_version_id = %s "
                                  "ORDER BY id", (fixture["version_id"],)).fetchall()
        self.assertEqual([row["to_status"] for row in history], ["DRAFT", "COMPILING", "IN_REVIEW", "ACTIVE"])
        events = self.db.execute("SELECT event_type, count(*) AS n FROM policy_review_events "
                                 "WHERE policy_version_id = %s GROUP BY event_type",
                                 (fixture["version_id"],)).fetchall()
        counts = {row["event_type"]: row["n"] for row in events}
        self.assertEqual(counts["RULE_APPROVED"], 3)
        self.assertEqual(counts["ISSUE_RESOLVED"], 2)
        self.assertEqual(counts["DOCUMENT_REVIEW_ATTESTED"], 1)
        self.assertTrue(get_readiness(self.db, fixture["version_id"])["can_activate"] is False)

    def test_approve_rejects_missing_sources_criteria_admin_decisions_and_open_candidate_issue(self):
        self._persist()
        rule = self._rules()[0]
        self.db.execute("UPDATE policy_rules SET source_refs = '[]'::jsonb WHERE id = %s", (rule["id"],))
        with self.assertRaises(ReviewError) as caught:
            approve_rule(self.db, self.fixture["version_id"], rule["rule_id"], "admin", "LOW", True)
        self.assertEqual(caught.exception.code, "SOURCE_REFS_REQUIRED")

        self.db.execute("UPDATE policy_rules SET source_refs = %s, criteria = '{}'::jsonb WHERE id = %s",
                        (Jsonb(self.fixture["plan"]["rules"][0]["source_refs"]), rule["id"]))
        with self.assertRaises(ReviewError) as caught:
            approve_rule(self.db, self.fixture["version_id"], rule["rule_id"], "admin", "LOW", True)
        self.assertEqual(caught.exception.code, "PASS_CRITERIA_REQUIRED")

        self.db.execute("UPDATE policy_rules SET criteria = %s, evidence_sources = '[]'::jsonb WHERE id = %s",
                        (Jsonb(self.fixture["plan"]["rules"][0]["criteria"]), rule["id"]))
        with self.assertRaises(ReviewError) as caught:
            approve_rule(self.db, self.fixture["version_id"], rule["rule_id"], "admin", "LOW", True)
        self.assertEqual(caught.exception.code, "EVIDENCE_REQUIRED")
        self.db.execute("UPDATE policy_rules SET evidence_sources = %s WHERE id = %s",
                        (Jsonb(["public_log"]), rule["id"]))

        with self.assertRaises(ReviewError) as caught:
            approve_rule(self.db, self.fixture["version_id"], rule["rule_id"], "admin", None, True)
        self.assertEqual(caught.exception.code, "SEVERITY_REQUIRED")
        with self.assertRaises(ReviewError) as caught:
            approve_rule(self.db, self.fixture["version_id"], rule["rule_id"], "admin", "LOW", None)
        self.assertEqual(caught.exception.code, "MANDATORY_REQUIRED")

        self.db.execute("""
            INSERT INTO policy_unresolved_items (policy_version_id, compile_run_id, origin, kind, description,
                candidate_key, issue_code) VALUES (%s, %s, 'VALIDATE', 'AMBIGUITY', 'Synthetic open issue', %s, 'MANUAL')
        """, (self.fixture["version_id"], self.fixture["run_id"], rule["local_key"]))
        with self.assertRaises(ReviewError) as caught:
            approve_rule(self.db, self.fixture["version_id"], rule["rule_id"], "admin", "LOW", True)
        self.assertEqual(caught.exception.code, "OPEN_CANDIDATE_ISSUE")
        self.assertIn("issue_id", caught.exception.detail)

    def test_bulk_approve_reports_invalid_candidate_and_keeps_valid_approval(self):
        self._persist()
        rules = self._rules()
        self.db.execute("""
            INSERT INTO policy_unresolved_items (policy_version_id, compile_run_id, origin, kind, description,
                candidate_key, issue_code) VALUES (%s, %s, 'VALIDATE', 'AMBIGUITY', 'Synthetic open issue', %s, 'MANUAL')
        """, (self.fixture["version_id"], self.fixture["run_id"], rules[1]["local_key"]))
        result = bulk_approve(self.db, self.fixture["version_id"], [
            {"rule_id": rules[0]["rule_id"], "severity": "LOW", "mandatory": True},
            {"rule_id": rules[1]["rule_id"], "severity": "LOW", "mandatory": True},
            {"rule_id": rules[2]["rule_id"], "severity": "LOW"},
        ], "admin")
        self.assertEqual(len(result["approved"]), 1)
        self.assertEqual(len(result["rejected"]), 2)
        self.assertEqual({item["code"] for item in result["rejected"]}, {"OPEN_CANDIDATE_ISSUE", "MANDATORY_REQUIRED"})
        self.assertEqual(self.db.execute("SELECT review_status FROM policy_rules WHERE id = %s",
                                         (rules[0]["id"],)).fetchone()["review_status"], "APPROVED")

    def test_edit_cannot_change_source_identity_fields(self):
        self._persist()
        rule = self._rules()[0]
        with self.assertRaises(ReviewError) as caught:
            edit_rule(self.db, self.fixture["version_id"], rule["rule_id"], "admin", {"source_refs": []})
        self.assertEqual(caught.exception.code, "IMMUTABLE_FIELDS")

    def test_edit_after_attestation_makes_fingerprint_stale_and_blocks_activation(self):
        fixture = make_activatable_version(self.db)
        rule = self._rules(fixture["version_id"])[0]
        edit_rule(self.db, fixture["version_id"], rule["rule_id"], "admin", {"requirement": "Synthetic updated requirement"})
        readiness = get_readiness(self.db, fixture["version_id"])
        self.assertIn("ATTESTATION_STALE_STATE", {item["code"] for item in readiness["blockers"]})
        with self.assertRaises(ReviewError) as caught:
            activate_version(self.db, fixture["version_id"], "admin")
        self.assertEqual(caught.exception.code, "ACTIVATION_BLOCKED")
        self.assertIn("ATTESTATION_STALE_STATE", {item["code"] for item in caught.exception.detail["blockers"]})

    def test_attestation_trigger_rejects_bad_fingerprint_and_wrong_run(self):
        fixture = make_activatable_version(self.db)
        fingerprint = self.db.execute("SELECT policy_state_fingerprint(%s) AS fp", (fixture["version_id"],)).fetchone()["fp"]
        with self.assertRaises(psycopg.Error):
            with self.db.transaction():
                self.db.execute("""
                    INSERT INTO policy_review_events (policy_version_id, compile_run_id, event_type, actor, state_fingerprint)
                    VALUES (%s, %s, 'DOCUMENT_REVIEW_ATTESTED', 'admin', %s)
                """, (fixture["version_id"], fixture["run_id"], "0" * 64))
        wrong_run = self.db.execute("""
            INSERT INTO compile_runs (policy_version_id, status, extractor, schema_version, input_hash,
                compiler_strategy, started_at, finished_at) VALUES (%s, 'SUCCEEDED', 'bedrock', '3.0', %s,
                'FULL_DOCUMENT_V3', now(), now()) RETURNING id
        """, (fixture["version_id"], fixture["source_hash"])).fetchone()["id"]
        with self.assertRaises(psycopg.Error):
            with self.db.transaction():
                self.db.execute("""
                    INSERT INTO policy_review_events (policy_version_id, compile_run_id, event_type, actor, state_fingerprint)
                    VALUES (%s, %s, 'DOCUMENT_REVIEW_ATTESTED', 'admin', %s)
                """, (fixture["version_id"], wrong_run, fingerprint))

    def test_attestation_is_rejected_while_rule_or_issue_is_open(self):
        self._persist()
        with self.assertRaises(ReviewError) as caught:
            attest_document_review(self.db, self.fixture["version_id"], "admin")
        self.assertEqual(caught.exception.code, "ATTESTATION_BLOCKED")
        codes = {item["code"] for item in caught.exception.detail["blockers"]}
        self.assertTrue({"RULES_PENDING_REVIEW", "OPEN_ISSUES"}.issubset(codes))

    def test_direct_activation_without_attestation_is_rejected_by_guard(self):
        self._persist()
        with self.assertRaises(psycopg.Error):
            with self.db.transaction():
                self.db.execute("UPDATE policy_versions SET lifecycle_status = 'ACTIVE' WHERE id = %s",
                                (self.fixture["version_id"],))
        self.assertEqual(self.db.execute("SELECT lifecycle_status FROM policy_versions WHERE id = %s",
                                         (self.fixture["version_id"],)).fetchone()["lifecycle_status"], "IN_REVIEW")

    def test_review_events_and_status_history_are_append_only(self):
        fixture = make_activatable_version(self.db)
        statements = (
            ("UPDATE policy_review_events SET actor = 'changed' WHERE policy_version_id = %s", fixture["version_id"]),
            ("DELETE FROM policy_review_events WHERE policy_version_id = %s", fixture["version_id"]),
            ("UPDATE policy_version_status_history SET changed_by = 'changed' WHERE policy_version_id = %s", fixture["version_id"]),
            ("DELETE FROM policy_version_status_history WHERE policy_version_id = %s", fixture["version_id"]),
        )
        for statement, value in statements:
            with self.subTest(statement=statement), self.assertRaises(psycopg.Error):
                with self.db.transaction():
                    self.db.execute(statement, (value,))

    def test_event_foreign_keys_reject_rule_from_another_version(self):
        first = self.fixture
        self._persist()
        second = create_v3_fixture(self.db)
        persist_fixture(self.db, second)
        other_rule = self.db.execute("SELECT id FROM policy_rules WHERE policy_version_id = %s LIMIT 1",
                                     (second["version_id"],)).fetchone()["id"]
        with self.assertRaises(psycopg.Error):
            with self.db.transaction():
                self.db.execute("""
                    INSERT INTO policy_review_events (policy_version_id, compile_run_id, policy_rule_id,
                        event_type, actor) VALUES (%s, %s, %s, 'RULE_APPROVED', 'admin')
                """, (first["version_id"], first["run_id"], other_rule))

    def test_manual_rule_requires_unique_source_and_succeeds_with_grounded_source(self):
        markdown = """# Alpha
The synthetic record stores repeated grounding marker for synthetic review.
The synthetic record stores repeated grounding marker for synthetic review.
# Beta
The synthetic record stores unique manual grounding marker for synthetic review.
# Gamma
The synthetic record stores separate gamma marker for synthetic review.
"""
        self.fixture = create_v3_fixture(self.db, markdown=markdown)
        self._persist()
        with self.assertRaises(ReviewError) as caught:
            add_manual_rule(self.db, self.fixture["version_id"], "admin", "sec-0",
                            "The synthetic record stores repeated grounding marker for synthetic review.",
                            "Synthetic manual requirement", "MUST",
                            "TICKET_STATE", "SEMANTIC", ["public_log"],
                            {"pass_when": ["pass"], "fail_when": ["fail"]}, "MEDIUM", True)
        self.assertEqual(caught.exception.code, "SOURCE_AMBIGUOUS")
        result = add_manual_rule(self.db, self.fixture["version_id"], "admin", "sec-1",
                                 "The synthetic record stores unique manual grounding marker for synthetic review.",
                                 "Synthetic manual requirement", "MUST",
                                 "TICKET_STATE", "SEMANTIC", ["public_log"],
                                 {"pass_when": ["pass"], "fail_when": ["fail"]}, "MEDIUM", True)
        rule = result["rule"]
        self.assertTrue(rule["created_by_admin"])
        self.assertEqual(rule["review_status"], "APPROVED")
        self.assertEqual(rule["local_key"], "manual-1")
        self.assertEqual(rule["compile_run_id"], self.fixture["run_id"])
        self.assertEqual(sum(ref["role"] == "PRIMARY" for ref in rule["source_refs"]), 1)
        self.assertEqual(result["event"]["event_type"], "RULE_ADDED")

    def test_issue_resolution_kind_note_limits_and_wrong_version(self):
        self._persist()
        issue_id = self.db.execute("SELECT id FROM policy_unresolved_items WHERE policy_version_id = %s LIMIT 1",
                                   (self.fixture["version_id"],)).fetchone()["id"]
        with self.assertRaises(ReviewError):
            resolve_issue(self.db, self.fixture["version_id"], issue_id, "admin", "UNKNOWN", "Long enough note")
        with self.assertRaises(ReviewError):
            resolve_issue(self.db, self.fixture["version_id"], issue_id, "admin", "RULE_EDITED", "short")
        with self.assertRaises(ReviewError):
            resolve_issue(self.db, self.fixture["version_id"], issue_id, "admin", "ACCEPTED_AS_IS_WITH_REASON", "short reason")
        other = create_v3_fixture(self.db)
        persist_fixture(self.db, other)
        with self.assertRaises(ReviewError) as caught:
            resolve_issue(self.db, other["version_id"], issue_id, "admin", "RULE_EDITED", "Synthetic resolution note")
        self.assertEqual(caught.exception.code, "ISSUE_NOT_FOUND")

    def test_reject_requires_note_and_writes_event(self):
        self._persist()
        rule = self._rules()[0]
        with self.assertRaises(ReviewError):
            reject_rule(self.db, self.fixture["version_id"], rule["rule_id"], "admin", "no")
        result = reject_rule(self.db, self.fixture["version_id"], rule["rule_id"], "admin", "Synthetic rejection note")
        self.assertEqual(result["rule"]["review_status"], "REJECTED")
        self.assertEqual(result["event"]["event_type"], "RULE_REJECTED")

    def test_revoke_attestation_reblocks_activation(self):
        fixture = make_activatable_version(self.db)
        event = revoke_attestation(self.db, fixture["version_id"], "admin", "Synthetic revocation")
        self.assertEqual(event["event_type"], "ATTESTATION_REVOKED")
        blockers = {item["code"] for item in get_readiness(self.db, fixture["version_id"])["blockers"]}
        self.assertIn("ATTESTATION_MISSING", blockers)

    def test_second_activation_supersedes_first_and_blocker_rolls_back_old_version(self):
        first = make_activatable_version(self.db)
        clone = clone_draft_version(self.db, first["version_id"], "admin")
        run = self.db.execute("""
            INSERT INTO compile_runs (policy_version_id, status, stage, requested_by, extractor, model_id,
                prompt_version, schema_version, input_hash, started_at, heartbeat_at, compiler_strategy)
            VALUES (%s, 'RUNNING', 'SPLIT', 'admin', 'bedrock', 'synthetic-model', 'synthetic-prompt',
                    '3.0', %s, now(), now(), 'FULL_DOCUMENT_V3') RETURNING id
        """, (clone["id"], first["source_hash"])).fetchone()["id"]
        set_actor(self.db, "admin", "synthetic clone compile")
        self.db.execute("UPDATE policy_versions SET lifecycle_status = 'COMPILING' WHERE id = %s", (clone["id"],))
        second = {**first, "version_id": clone["id"], "run_id": run}
        persist_plan(self.db, version_id=second["version_id"], run_id=run, plan=first["plan"],
                     markdown=first["markdown"], actor="admin")
        for rule in self.db.execute("SELECT rule_id FROM policy_rules WHERE policy_version_id = %s", (clone["id"],)).fetchall():
            approve_rule(self.db, clone["id"], rule["rule_id"], "admin", "LOW", True)
        for issue in self.db.execute("SELECT id FROM policy_unresolved_items WHERE policy_version_id = %s", (clone["id"],)).fetchall():
            resolve_issue(self.db, clone["id"], issue["id"], "admin", "RULE_EDITED", "Synthetic clone resolution")
        attest_document_review(self.db, clone["id"], "admin")
        activate_version(self.db, first["version_id"], "admin")
        second_rule = self.db.execute("SELECT id FROM policy_rules WHERE policy_version_id = %s LIMIT 1",
                                      (clone["id"],)).fetchone()["id"]
        self.db.execute("UPDATE policy_rules SET review_status = 'PROPOSED', reviewed_by = NULL, reviewed_at = NULL "
                        "WHERE id = %s", (second_rule,))
        with self.assertRaises(ReviewError) as caught:
            activate_version(self.db, clone["id"], "admin")
        self.assertEqual(caught.exception.code, "ACTIVATION_BLOCKED")
        first_status = self.db.execute("SELECT lifecycle_status FROM policy_versions WHERE id = %s",
                                       (first["version_id"],)).fetchone()["lifecycle_status"]
        self.assertEqual(first_status, "ACTIVE")
        self.db.execute("UPDATE policy_rules SET review_status = 'APPROVED', reviewed_by = 'admin', reviewed_at = now() "
                        "WHERE id = %s", (second_rule,))
        attest_document_review(self.db, clone["id"], "admin")
        activate_version(self.db, clone["id"], "admin")
        old = self.db.execute("SELECT lifecycle_status, deactivation_reason FROM policy_versions WHERE id = %s",
                              (first["version_id"],)).fetchone()
        self.assertEqual((old["lifecycle_status"], old["deactivation_reason"]), ("DEACTIVATED", "SUPERSEDED"))
        self.assertEqual(self.db.execute("SELECT lifecycle_status FROM policy_versions WHERE id = %s",
                                         (clone["id"],)).fetchone()["lifecycle_status"], "ACTIVE")


if __name__ == "__main__":
    unittest.main()
