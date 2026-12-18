import hashlib
import os
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest.mock import patch

from fastapi.testclient import TestClient
from psycopg.types.json import Jsonb

from app.policy.service import set_actor
from tests.v3_db_support import connect, create_v3_fixture, persist_fixture


class PolicyV3ApiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from tests.v3_db_support import require_database_available
        require_database_available()
        from app.main import app
        cls.client = TestClient(app)

    def setUp(self):
        self.db = connect()

    def tearDown(self):
        self.db.rollback()
        self.db.close()

    def make_draft(self, source="Synthetic legacy draft source."):
        slug = "v3-api-" + uuid.uuid4().hex[:12]
        policy_id = self.db.execute("INSERT INTO policies (slug, title) VALUES (%s, %s) RETURNING id",
                                    (slug, "Synthetic API test")).fetchone()["id"]
        digest = hashlib.sha256(source.encode("utf-8")).hexdigest()
        set_actor(self.db, "api-test", "synthetic API fixture")
        version_id = self.db.execute("""
            INSERT INTO policy_versions (policy_id, version_no, source_type, source_markdown, source_hash, source_meta)
            VALUES (%s, 1, 'OUTLINE', %s, %s, %s) RETURNING id
        """, (policy_id, source, digest, Jsonb({"synthetic": True}))).fetchone()["id"]
        self.db.commit()
        return version_id

    def persisted_v3(self, *, rules=1, issues=0):
        fixture = create_v3_fixture(self.db, rules_count=rules, issue_count=issues)
        persist_fixture(self.db, fixture)
        self.db.commit()
        return fixture

    def request(self, method, path, **kwargs):
        kwargs.setdefault("headers", {"X-Actor": "api-reviewer"})
        return getattr(self.client, method)(path, **kwargs)

    def test_strategy_defaults_to_legacy_supports_override_and_rejects_unknown(self):
        from app.main import app
        first = self.make_draft()
        second = self.make_draft()
        third = self.make_draft()
        extractor = SimpleNamespace(name="synthetic", model_id="synthetic", prompt_version="legacy", progress=None)
        with patch.dict(os.environ, {"COMPILER_STRATEGY": "LEGACY"}), \
             patch("app.policy.service.get_extractor", return_value=extractor), \
             patch("app.policy.service.run_compile", return_value=None):
            default = self.request("post", f"/policy-versions/{first}/compile")
            override = self.request("post", f"/policy-versions/{second}/compile",
                                    json={"strategy": "FULL_DOCUMENT_V3"})
            invalid = self.request("post", f"/policy-versions/{third}/compile",
                                   json={"strategy": "OTHER"})
            bad_source = self.request("post", f"/policy-versions/{third}/compile",
                                      json={"strategy": "LEGACY", "source_markdown": "forbidden"})
        self.assertEqual(default.status_code, 202)
        self.assertEqual(default.json()["compiler_strategy"], "LEGACY")
        self.assertEqual(override.status_code, 202)
        self.assertEqual(override.json()["compiler_strategy"], "FULL_DOCUMENT_V3")
        self.assertEqual(invalid.status_code, 422)
        self.assertEqual(bad_source.status_code, 422)

    def test_api_approve_resolve_attest_activate_and_legacy_route_guard(self):
        fixture = self.persisted_v3(rules=1, issues=0)
        rule = self.db.execute("SELECT rule_id, local_key FROM policy_rules WHERE policy_version_id = %s",
                               (fixture["version_id"],)).fetchone()
        self.db.execute("""
            INSERT INTO policy_unresolved_items (policy_version_id, compile_run_id, origin, kind, description,
                issue_code, candidate_key) VALUES (%s, %s, 'VALIDATE', 'AMBIGUITY', 'Synthetic blocker', 'MANUAL', %s)
        """, (fixture["version_id"], fixture["run_id"], rule["local_key"]))
        self.db.commit()

        missing = self.request("post", f"/policy-versions/{fixture['version_id']}/v3/rules/{rule['rule_id']}/approve",
                               json={"mandatory": True})
        blocked = self.request("post", f"/policy-versions/{fixture['version_id']}/v3/rules/{rule['rule_id']}/approve",
                               json={"severity": "MEDIUM", "mandatory": True})
        resolved = self.request("post", f"/policy-versions/{fixture['version_id']}/v3/issues/"
                                f"{self._issue_id(fixture['version_id'])}/resolve",
                                json={"resolution_kind": "RULE_EDITED", "note": "Synthetic issue resolution"})
        approved = self.request("post", f"/policy-versions/{fixture['version_id']}/v3/rules/{rule['rule_id']}/approve",
                                json={"severity": "MEDIUM", "mandatory": True, "note": "reviewed"})
        attested = self.request("post", f"/policy-versions/{fixture['version_id']}/v3/attest")
        legacy_rejected = self.request("get", f"/policy-versions/{fixture['version_id']}/review")
        readiness = self.request("get", f"/policy-versions/{fixture['version_id']}/v3/readiness")
        events = self.request("get", f"/policy-versions/{fixture['version_id']}/v3/events")
        review = self.request("get", f"/policy-versions/{fixture['version_id']}/v3/review")
        activated = self.request("post", f"/policy-versions/{fixture['version_id']}/activate")

        self.assertEqual((missing.status_code, missing.json()["code"]), (422, "SEVERITY_REQUIRED"))
        self.assertEqual((blocked.status_code, blocked.json()["code"]), (409, "OPEN_CANDIDATE_ISSUE"))
        self.assertEqual(resolved.status_code, 200)
        self.assertEqual(approved.status_code, 200)
        self.assertEqual(attested.status_code, 200)
        self.assertEqual((legacy_rejected.status_code, legacy_rejected.json()["code"]),
                         (409, "USE_V3_ENDPOINTS"))
        self.assertTrue(readiness.json()["can_activate"])
        self.assertGreaterEqual(len(events.json()), 3)
        approved_event = next(item for item in events.json() if item["event_type"] == "RULE_APPROVED")
        self.assertEqual(approved_event["after_state"]["note"], "reviewed")
        self.assertEqual(review.status_code, 200)
        self.assertEqual(review.json()["strategy"], "FULL_DOCUMENT_V3")
        review_event = next(item for item in review.json()["events"] if item["event_type"] == "RULE_APPROVED")
        self.assertEqual(review_event["after_state"]["note"], "reviewed")
        self.assertNotIn("source_markdown", review.json()["version"])
        self.assertTrue(review.json()["sections"][0]["text"])
        self.assertEqual(activated.status_code, 200)
        self.assertEqual(activated.json()["lifecycle_status"], "ACTIVE")

    def test_compile_runs_return_strategy_for_legacy_and_full_document_v3(self):
        legacy_version = self.make_draft()
        legacy_source_hash = self.db.execute("SELECT source_hash FROM policy_versions WHERE id = %s",
                                             (legacy_version,)).fetchone()["source_hash"]
        self.db.execute("""
            INSERT INTO compile_runs (policy_version_id, status, requested_by, extractor, model_id,
                prompt_version, schema_version, input_hash, compiler_strategy)
            VALUES (%s, 'QUEUED', 'api-test', 'synthetic-legacy', 'synthetic-model', 'legacy-test',
                '1.0', %s, 'LEGACY')
        """, (legacy_version, legacy_source_hash))
        self.db.commit()
        v3_fixture = self.persisted_v3(rules=1, issues=0)

        legacy_runs = self.request("get", f"/policy-versions/{legacy_version}/compile-runs")
        v3_runs = self.request("get", f"/policy-versions/{v3_fixture['version_id']}/compile-runs")

        self.assertEqual(legacy_runs.status_code, 200)
        self.assertEqual(legacy_runs.json()[0]["compiler_strategy"], "LEGACY")
        self.assertEqual(v3_runs.status_code, 200)
        self.assertEqual(v3_runs.json()[0]["compiler_strategy"], "FULL_DOCUMENT_V3")

    def test_v3_review_returns_issue_section_and_quote_when_present_and_null_when_absent(self):
        fixture = self.persisted_v3(rules=1, issues=1)
        self.db.execute("""
            INSERT INTO policy_unresolved_items (policy_version_id, compile_run_id, origin, kind, description,
                section_id, quote, issue_code, candidate_key)
            VALUES (%s, %s, 'MANUAL', 'AMBIGUITY', 'Synthetic issue without source',
                NULL, NULL, 'MANUAL', NULL)
        """, (fixture["version_id"], fixture["run_id"]))
        self.db.commit()

        response = self.request("get", f"/policy-versions/{fixture['version_id']}/v3/review")

        self.assertEqual(response.status_code, 200)
        issues = response.json()["issues"]
        sourced = next(item for item in issues if item["description"] == "Synthetic issue 1")
        unsourced = next(item for item in issues if item["description"] == "Synthetic issue without source")
        self.assertEqual(sourced["section_id"], "sec-0")
        self.assertEqual(sourced["quote"], "The synthetic record stores a unique alpha marker for review.")
        self.assertIsNone(unsourced["section_id"])
        self.assertIsNone(unsourced["quote"])

    def test_state_change_after_attestation_is_stale_and_blocks_activation(self):
        fixture = self.persisted_v3(rules=1, issues=0)
        rule = self.db.execute("SELECT rule_id FROM policy_rules WHERE policy_version_id = %s",
                               (fixture["version_id"],)).fetchone()["rule_id"]
        self.db.commit()
        approved = self.request("post", f"/policy-versions/{fixture['version_id']}/v3/rules/{rule}/approve",
                                json={"severity": "LOW", "mandatory": False})
        attested = self.request("post", f"/policy-versions/{fixture['version_id']}/v3/attest")
        edited = self.request("patch", f"/policy-versions/{fixture['version_id']}/v3/rules/{rule}",
                              json={"changes": {"requirement": "Synthetic edited requirement"}})
        readiness = self.request("get", f"/policy-versions/{fixture['version_id']}/v3/readiness")
        activate = self.request("post", f"/policy-versions/{fixture['version_id']}/activate")
        self.assertEqual(approved.status_code, 200)
        self.assertEqual(attested.status_code, 200)
        self.assertEqual(edited.status_code, 200)
        self.assertIn("ATTESTATION_STALE_STATE", {item["code"] for item in readiness.json()["blockers"]})
        self.assertEqual((activate.status_code, activate.json()["code"]), (409, "ACTIVATION_BLOCKED"))

    def test_v3_routes_reject_legacy_version_and_legacy_activate_is_preserved(self):
        version_id = self.make_draft()
        rejected = self.request("get", f"/policy-versions/{version_id}/v3/review")
        legacy_review = self.request("get", f"/policy-versions/{version_id}/review")
        self.assertEqual((rejected.status_code, rejected.json()["code"]), (409, "NOT_V3_VERSION"))
        self.assertEqual(legacy_review.status_code, 200)

        from app.policy import service
        with patch.object(service, "activate", return_value={"id": version_id, "status": "LEGACY_PATH"}) as old_activate:
            response = self.request("post", f"/policy-versions/{version_id}/activate")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], "LEGACY_PATH")
        old_activate.assert_called_once()

    def test_concurrent_approve_requests_create_one_review_event(self):
        fixture = self.persisted_v3(rules=1, issues=0)
        rule = self.db.execute("SELECT rule_id FROM policy_rules WHERE policy_version_id = %s",
                               (fixture["version_id"],)).fetchone()["rule_id"]
        self.db.commit()
        url = f"/policy-versions/{fixture['version_id']}/v3/rules/{rule}/approve"
        def send():
            return self.request("post", url, json={"severity": "MEDIUM", "mandatory": True})
        with ThreadPoolExecutor(max_workers=2) as pool:
            responses = list(pool.map(lambda _: send(), range(2)))
        self.assertEqual(sorted(response.status_code for response in responses), [200, 409])
        count = self.db.execute("SELECT count(*) AS n FROM policy_review_events WHERE policy_version_id = %s "
                                "AND event_type = 'RULE_APPROVED'", (fixture["version_id"],)).fetchone()["n"]
        self.assertEqual(count, 1)
        event = self.db.execute("SELECT after_state FROM policy_review_events WHERE policy_version_id = %s "
                                "AND event_type = 'RULE_APPROVED'", (fixture["version_id"],)).fetchone()
        self.assertNotIn("note", event["after_state"])

    def test_bulk_approve_note_is_returned_in_events(self):
        fixture = self.persisted_v3(rules=1, issues=0)
        rule = self.db.execute("SELECT rule_id FROM policy_rules WHERE policy_version_id = %s",
                               (fixture["version_id"],)).fetchone()["rule_id"]
        self.db.commit()
        response = self.request("post", f"/policy-versions/{fixture['version_id']}/v3/rules/bulk-approve",
                                json={"items": [{"rule_id": rule, "severity": "MEDIUM", "mandatory": True}],
                                      "note": "bulk approval note"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.json()["approved"]), 1)
        events = self.request("get", f"/policy-versions/{fixture['version_id']}/v3/events")
        approval = next(item for item in events.json() if item["event_type"] == "RULE_APPROVED")
        self.assertEqual(approval["after_state"]["note"], "bulk approval note")

    def _issue_id(self, version_id):
        with connect() as db:
            return db.execute("SELECT id FROM policy_unresolved_items WHERE policy_version_id = %s "
                              "ORDER BY id DESC LIMIT 1", (version_id,)).fetchone()["id"]


if __name__ == "__main__":
    unittest.main()
