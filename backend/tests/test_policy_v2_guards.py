"""Compiler V2 guards: repeated error signature, circuit breaker, budget/deadline as FAILED with a kept report, quotes from the
source only, and one call = one physical request. Offline; nothing calls AWS."""
import json
import os
import sys
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from v2_support import (  # noqa: E402
    INV, MD, OfflineV2Client, default_classify, default_extract, key_of, payload_targets, run, settings,
)

from app.policy.bedrock.config import BedrockConfig  # noqa: E402
from app.policy.bedrock.extractor import BedrockCallError, BedrockExtractor, BedrockRuntimeClient, make_client  # noqa: E402

A = key_of("Setiap aktivitas")
B = key_of("Jangan menulis password")
BAD_ANCHOR = "kalimat yang sama sekali tidak ada"


def break_unit(unit, only_first=False):
    state = {"n": 0}

    def maker(payload):
        state["n"] += 1
        answer = default_extract(payload)
        for rule in answer["rules"]:
            if rule["primary"][0]["unit_id"] == unit and not (only_first and state["n"] > 1):
                rule["primary"][0]["anchor"] = BAD_ANCHOR
        return answer
    return maker


class RepeatedSignatureTest(unittest.TestCase):
    def test_the_same_error_for_the_same_item_stops_after_two_attempts_and_only_that_item(self):
        client = OfflineV2Client({"ExtractOutput": break_unit(B)})
        pipe, client, result = run(client, pool=("m1",), circuit_breaker=True)
        calls = [c for c in client.calls if c["schema_name"] == "ExtractOutput"]
        self.assertEqual(len(calls), 2)                                   # full batch once, then only B once; not a third time
        self.assertEqual(payload_targets(calls[1]["prompt"]), [B])
        self.assertEqual(result.report["metrics"]["rules_accepted"], 7)   # the valid rules stayed stored
        self.assertEqual(pipe.ledger.entries[B].state, "UNRESOLVED")
        self.assertEqual(result.report["anchor_rejections"], {"ANCHOR_NOT_FOUND": 2})
        self.assertEqual(pipe.stopped_signatures[0]["code"], "ANCHOR_NOT_FOUND")
        self.assertEqual(pipe.stopped_signatures[0]["ref"], B)
        self.assertEqual(result.report["metrics"]["enrich_calls"], 2)
        self.assertTrue(any(u.quote and "password" in u.quote for u in result.output.unresolved))

    def test_a_different_item_failing_does_not_stop_a_healthy_one(self):
        def two_bad(payload):
            answer = default_extract(payload)
            for rule in answer["rules"]:
                if rule["primary"][0]["unit_id"] in (A, B):
                    rule["primary"][0]["anchor"] = BAD_ANCHOR
            return answer
        pipe, client, result = run(OfflineV2Client({"ExtractOutput": two_bad}), pool=("m1",))
        self.assertEqual(result.report["metrics"]["rules_accepted"], 6)
        second = [c for c in client.calls if c["schema_name"] == "ExtractOutput"][1]
        self.assertEqual(sorted(payload_targets(second["prompt"])), sorted([A, B]))

    def test_ambiguous_and_unknown_unit_signatures_stop_the_same_way(self):
        def unknown(payload):
            answer = default_extract(payload)
            answer["rules"][0]["primary"][0]["unit_id"] = "U900000"
            return answer
        pipe, client, result = run(OfflineV2Client({"ExtractOutput": unknown}), pool=("m1",))
        self.assertEqual(len([c for c in client.calls if c["schema_name"] == "ExtractOutput"]), 2)
        self.assertEqual(result.report["rejections"]["by_code"]["UNKNOWN_UNIT"], 2)

    def test_two_models_with_an_identical_signature_stop_the_fallback_for_that_batch(self):
        client = OfflineV2Client({"ExtractOutput": break_unit(B)})
        pipe, client, result = run(client, pool=("m1", "m2", "m3"))
        extract_models = [c["model"] for c in client.calls if c["schema_name"] == "ExtractOutput"]
        self.assertEqual(extract_models.count("m3"), 0)
        self.assertEqual(extract_models.count("m1"), 2)
        self.assertEqual(extract_models.count("m2"), 2)       # m2 was asked about B only, twice; then the breaker tripped
        self.assertEqual(result.report["metrics"]["circuit_breaker_trips"], 1)
        self.assertTrue(any(n["code"] == "CIRCUIT_BREAKER" for n in pipe.notes))

    def test_without_the_breaker_the_third_model_is_still_asked(self):
        client = OfflineV2Client({"ExtractOutput": break_unit(B)})
        pipe, client, result = run(client, pool=("m1", "m2", "m3"), circuit_breaker=False)
        self.assertGreater([c["model"] for c in client.calls if c["schema_name"] == "ExtractOutput"].count("m3"), 0)

    def test_a_recovering_item_is_not_cut_short(self):
        client = OfflineV2Client({"ExtractOutput": break_unit(B, only_first=True)})
        pipe, client, result = run(client, pool=("m1",))
        self.assertEqual(result.report["metrics"]["rules_accepted"], 8)
        self.assertEqual(pipe.stopped_signatures, [])


class SourceIsTheOnlyTruthTest(unittest.TestCase):
    def test_fake_quote_fields_from_the_model_are_rejected_and_never_stored(self):
        def with_quote(payload):
            answer = default_extract(payload)
            answer["rules"][0]["quote"] = "TEKS PALSU DARI MODEL"
            return answer
        pipe, client, result = run(OfflineV2Client({"ExtractOutput": with_quote}), pool=("m1",))
        dumped = json.dumps(result.output.model_dump(mode="json")) + json.dumps(result.report)
        self.assertNotIn("TEKS PALSU", dumped)
        self.assertEqual(result.report["rejections"]["by_code"]["INVALID_ITEM"], 2)

    def test_stored_quotes_offsets_and_text_come_from_the_source_not_from_model_words(self):
        def wordy(payload):
            answer = default_extract(payload)
            for rule in answer["rules"]:
                rule["requirement"] = "KUTIPAN PALSU: " + rule["requirement"][:40]
            return answer
        pipe, client, result = run(OfflineV2Client({"ExtractOutput": wordy}))
        texts = {u.text for u in INV.units}
        for section in result.output.sections:
            for rule in section.rules:
                self.assertIn(rule.source.quote, texts)
                self.assertNotIn("PALSU", rule.source.quote)
        for link in [l for item in result.report["links"] for l in item["primary"]]:
            start, end = link["abs"]
            self.assertEqual(INV.src.text[start:end], link["matched"])
            unit = INV.get(link["unit"])
            self.assertEqual(unit.text[link["rel"][0]:link["rel"][1]], link["matched"])
            self.assertIn(link["mode"], ("exact", "whitespace", "markdown"))


# ----------------------------------------------------------------- service

class FakeResult:
    def __init__(self, rows):
        self.rows = rows

    def fetchone(self):
        return self.rows[0] if self.rows else None

    def fetchall(self):
        return list(self.rows)


class FakeDB:
    def __init__(self):
        self.log, self.counter = [], 100

    def execute(self, sql, params=None):
        text = " ".join(sql.split())
        self.log.append((text, params))
        if text.startswith("UPDATE compile_runs SET status = 'RUNNING'"):
            return FakeResult([{"id": 7, "policy_version_id": 3, "extractor": "bedrock"}])
        if "FROM policy_versions v JOIN policies p" in text:
            return FakeResult([{"id": 3, "policy_id": 1, "slug": "syn-policy", "source_markdown": MD, "lifecycle_status": "COMPILING"}])
        if text.startswith("UPDATE compile_runs SET status = 'FAILED'"):
            return FakeResult([{"policy_version_id": 3}])
        if text.startswith("SELECT status FROM compile_runs"):
            return FakeResult([{"status": "RUNNING"}])
        if "AS unresolved" in text and "AS needs_validator" in text:
            return FakeResult([{"unresolved": 0, "needs_validator": False, "pending": True, "severity_missing": True,
                                "source_changed": False}])
        if "SELECT source_markdown FROM policy_versions" in text:
            return FakeResult([{"source_markdown": MD}])
        if "RETURNING id" in text:
            self.counter += 1
            return FakeResult([{"id": self.counter}])
        return FakeResult([])


class ServiceBudgetTest(unittest.TestCase):
    def run_service(self, **changes):
        from app.policy import service

        extractor = BedrockExtractor(BedrockConfig("r", ("m1",)), OfflineV2Client(), sleep=lambda s: None)
        extractor.pipeline, extractor.v2_settings = "v2", settings(**changes)
        db = FakeDB()

        @contextmanager
        def fake_connect():
            yield db

        with mock.patch.object(service, "connect", fake_connect), mock.patch.object(service, "get_extractor", lambda name=None: extractor):
            service.run_compile(7)
        return db

    def statements(self, db, prefix):
        return [(t, p) for t, p in db.log if t.startswith(prefix)]

    def test_budget_reached_is_failed_with_the_partial_report_and_nothing_inserted(self):
        db = self.run_service(max_calls=5)
        self.assertEqual(self.statements(db, "UPDATE compile_runs SET status = 'SUCCEEDED'"), [])
        self.assertEqual(self.statements(db, "INSERT INTO policy_rules"), [])
        self.assertEqual(self.statements(db, "INSERT INTO policy_not_requirements"), [])
        self.assertEqual(self.statements(db, "DELETE FROM policy_rules"), [])             # the review package is untouched
        failed = self.statements(db, "UPDATE compile_runs SET status = 'FAILED'")
        self.assertEqual(len(failed), 1)
        message, report, run_id = failed[0][1]
        self.assertIn("bukan hasil lengkap", message)
        self.assertIn("validation_report", message)
        data = report.obj
        self.assertTrue(data["incomplete"])
        self.assertIn("V2_MAX_CALLS", data["v2"]["budget_hit"])
        self.assertFalse(data["v2"]["complete"])
        self.assertIn("batches", data["v2"])
        self.assertIn("units", data["v2"])
        self.assertIn("rejections", data["v2"])
        self.assertEqual(data["v2"]["metrics"]["physical_requests"], 5)
        self.assertEqual(data["llm"]["totals"]["calls"], 5)
        self.assertTrue(any(t.startswith("UPDATE policy_versions SET lifecycle_status = 'DRAFT'") for t, _ in db.log))

    def test_a_complete_run_is_still_succeeded(self):
        db = self.run_service()
        self.assertEqual(len(self.statements(db, "UPDATE compile_runs SET status = 'SUCCEEDED'")), 1)
        self.assertEqual(self.statements(db, "UPDATE compile_runs SET status = 'FAILED'"), [])


# -------------------------------------------------------------------- boto

class PhysicalRequestTest(unittest.TestCase):
    """botocore sends are counted through a before-send hook that answers 429 itself: no network is used."""

    def sends_for(self, attempts):
        import botocore.awsrequest as awsrequest

        class Raw:
            def __init__(self, body):
                self.body = body

            def stream(self):
                yield self.body

        sends = []

        def hook(request, **kwargs):
            sends.append(request.url)
            body = json.dumps({"message": "slow down"}).encode()
            return awsrequest.AWSResponse(request.url, 429, {"x-amzn-errortype": "ThrottlingException",
                                                              "content-type": "application/json"}, Raw(body))

        creds = {"AWS_ACCESS_KEY_ID": "AKIAEXAMPLE", "AWS_SECRET_ACCESS_KEY": "example", "AWS_DEFAULT_REGION": "us-east-1"}
        with mock.patch.dict(os.environ, creds), mock.patch("time.sleep"):
            os.environ.pop("AWS_BEARER_TOKEN_BEDROCK", None)
            client = BedrockRuntimeClient("us-east-1", total_attempts=attempts)
            client._boto().meta.events.register("before-send.bedrock-runtime.Converse", hook)
            with self.assertRaises(BedrockCallError) as caught:
                client.converse("model-x", "system", [{"role": "user", "text": "halo"}], "{}", "Name", "desc")
        return len(sends), caught.exception

    def test_one_call_is_one_physical_request_for_v2(self):
        count, error = self.sends_for(1)
        self.assertEqual(count, 1)
        self.assertEqual((error.kind, error.code), ("transient", "ThrottlingException"))

    def test_the_old_v1_setting_can_send_two_requests_for_one_call(self):
        count, _ = self.sends_for(None)
        self.assertEqual(count, 2)                                   # documents why v2 must not use it

    def test_v2_clients_default_to_one_attempt_and_v1_clients_are_unchanged(self):
        config = BedrockConfig("us-east-1", ("m",))
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertEqual(make_client(config, v2=True).total_attempts, 1)
            self.assertIsNone(make_client(config).total_attempts)
        with mock.patch.dict(os.environ, {"BEDROCK_BOTO_TOTAL_ATTEMPTS": "2"}, clear=True):
            self.assertEqual(make_client(config, v2=True).total_attempts, 2)
        retries = BedrockRuntimeClient("us-east-1", total_attempts=1)._boto().meta.config.retries
        self.assertEqual((retries.get("total_max_attempts"), retries.get("mode")), (1, "standard"))

    def test_deliberate_transient_retries_still_count_against_the_budget(self):
        throttle = BedrockCallError("transient", "ThrottlingException", "slow")
        client = OfflineV2Client(script=[throttle, throttle, throttle])
        from v2_support import pipeline
        pipe, client = pipeline(client, max_calls=2)
        result = pipe.run(__import__("v2_support").SRC)
        self.assertIn("V2_MAX_CALLS", result.report["budget_hit"])
        self.assertEqual(pipe.requests, 2)
        self.assertIsNone(result.output)


if __name__ == "__main__":
    unittest.main()
