"""Grouped ENRICH wire and validation regression tests (synthetic/offline only)."""
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from v2_support import INV, SRC, OfflineV2Client, default_enrich, pipeline  # noqa: E402

from app.policy.bedrock.schema import MAX_OPTIONAL, MAX_UNIONS, check_wire_schema, schema_stats  # noqa: E402
from app.policy.v2.offline import sections_of  # noqa: E402
from app.policy.v2.wire import ENRICH_SCHEMA, schema_text  # noqa: E402


def enrich_calls(client):
    return [call for call in client.calls if call["schema_name"] == "EnrichOutput"]


def enrich_payload(call):
    return sections_of(call["prompt"])


class GroupedEnrichTest(unittest.TestCase):
    def execute(self, client=None, **settings):
        settings.setdefault("max_feedback_retries", 0)
        pipe, client = pipeline(client, pool=("m1",), classify_units=100, extract_units=100, **settings)
        stages = pipe.execute(SRC, upto="enrich")
        return pipe, client, stages

    def test_wire_schema_has_no_optional_or_union_properties(self):
        schema = json.loads(schema_text("ENRICH"))
        stats = schema_stats(schema)
        self.assertEqual(check_wire_schema(schema), [])
        self.assertEqual(stats["optional"], 0)
        self.assertEqual(stats["unions"], 0)
        self.assertEqual((MAX_OPTIONAL, MAX_UNIONS), (12, 16))
        self.assertEqual(schema["additionalProperties"], False)
        self.assertEqual(set(schema["properties"]), {"schema_version", "items"})
        self.assertEqual(set(schema["properties"]["items"]["items"]["properties"]), {
            "rule_ref", "primary_unit_id", "local_key", "evaluation_type", "validator_name", "params_json",
            "needs_validator", "conditions", "evidence_keys", "pass_when", "fail_when", "unknown_when",
            "severity", "mandatory", "weight", "proposal_basis_unit_id"})

    def test_batches_of_four_six_eight_and_last_partial_batch(self):
        expected = {4: [4, 4], 6: [6, 2], 8: [8]}
        for size, grouping in expected.items():
            with self.subTest(size=size):
                pipe, client, stages = self.execute(enrich_batch_size=size)
                calls = enrich_calls(client)
                groups = [len(enrich_payload(call)["rules"]) for call in calls]
                self.assertEqual(groups, grouping)
                self.assertEqual(len(stages["enrich"].accepted), 8)
                self.assertEqual(stages["enrich_failed"], set())
                self.assertEqual(stages["enrich"].batch_sizes, {n: groups.count(n) for n in set(groups)})
                for call in calls:
                    payload = enrich_payload(call)
                    refs = [row["rule_ref"] for row in payload["rules"]]
                    self.assertEqual(refs, [f"E{i}" for i in range(1, len(refs) + 1)])
                    unit_ids = [unit["unit_id"] for unit in (payload["units"]["targets"] + payload["units"]["context"])]
                    self.assertEqual(len(unit_ids), len(set(unit_ids)))
                    for rule in payload["rules"]:
                        self.assertIn(rule["primary_unit_id"], unit_ids)
                        self.assertTrue(set(rule["basis_unit_ids"]) <= set(unit_ids))
                self.assertEqual(stages["extract"].rules, pipe.extract.rules)

    def test_size_one_preserves_enrichment_results_and_extract_rules(self):
        one, one_client, one_stages = self.execute(enrich_batch_size=1)
        four, four_client, four_stages = self.execute(enrich_batch_size=4)
        signature = lambda stages: {key: (value.evaluation_type, value.conditions, value.evidence_keys,
                                           value.pass_when, value.fail_when, value.unknown_when)
                                    for key, value in stages["enrich"].accepted.items()}
        extract_signature = lambda stages: [(r.key, r.requirement, r.obligation, r.primary_keys, r.support)
                                            for r in stages["extract"].rules]
        self.assertEqual(signature(one_stages), signature(four_stages))
        self.assertEqual(extract_signature(one_stages), extract_signature(four_stages))
        self.assertEqual(len(enrich_calls(one_client)), 8)
        self.assertEqual(len(enrich_calls(four_client)), 2)
        self.assertEqual(len(one.extract.rules), len(four.extract.rules))

    def test_one_invalid_item_does_not_discard_valid_items_and_retries_only_that_item(self):
        state = {"calls": 0}

        def one_bad(payload):
            answer = default_enrich(payload)
            state["calls"] += 1
            if state["calls"] == 1:
                answer["items"][2]["local_key"] = "not-this-rule"
            return answer

        pipe, client, stages = self.execute(OfflineV2Client({"EnrichOutput": one_bad}),
                                            enrich_batch_size=4, max_feedback_retries=1)
        calls = enrich_calls(client)
        self.assertEqual(len(calls), 3)
        self.assertEqual([row["rule_ref"] for row in enrich_payload(calls[1])["rules"]], ["E3"])
        self.assertEqual(len(stages["enrich"].accepted), 8)
        self.assertFalse(stages["enrich_failed"])
        self.assertGreaterEqual(stages["enrich"].retry_items, 1)
        self.assertIn("WRONG_KEY", stages["enrich"].invalid_by_code)

    def test_swapped_duplicate_missing_and_unknown_refs_are_isolated(self):
        state = {"calls": 0}

        def swapped(payload):
            answer = default_enrich(payload)
            state["calls"] += 1
            if state["calls"] == 1:
                answer["items"][0]["rule_ref"], answer["items"][1]["rule_ref"] = (
                    answer["items"][1]["rule_ref"], answer["items"][0]["rule_ref"])
            return answer

        _, _, stages = self.execute(OfflineV2Client({"EnrichOutput": swapped}), enrich_batch_size=4)
        self.assertEqual(len(stages["enrich"].accepted), 6)
        self.assertEqual(len(stages["enrich_failed"]), 2)
        self.assertGreaterEqual(stages["enrich"].invalid_by_code["WRONG_PRIMARY"], 2)

        def duplicate_and_missing(payload):
            answer = default_enrich(payload)
            answer["items"] = [answer["items"][0], answer["items"][0], *answer["items"][2:]]
            return answer

        _, _, duplicate_stages = self.execute(OfflineV2Client({"EnrichOutput": duplicate_and_missing}), enrich_batch_size=4)
        self.assertIn("DUPLICATE_REF", duplicate_stages["enrich"].invalid_by_code)
        self.assertEqual(len(duplicate_stages["enrich"].missing_rules), 2)
        self.assertEqual(len(duplicate_stages["enrich"].accepted), 4)

        def unknown(payload):
            answer = default_enrich(payload)
            answer["items"].append({**answer["items"][0], "rule_ref": "E99"})
            return answer

        _, _, unknown_stages = self.execute(OfflineV2Client({"EnrichOutput": unknown}), enrich_batch_size=4)
        self.assertEqual(len(unknown_stages["enrich"].accepted), 8)
        self.assertEqual(unknown_stages["enrich"].invalid_by_code["UNKNOWN_REF"], 2)

    def test_wrong_primary_and_basis_unit_from_another_rule_are_rejected(self):
        state = {"calls": 0}

        def wrong_primary(payload):
            answer = default_enrich(payload)
            state["calls"] += 1
            if state["calls"] == 1:
                answer["items"][0]["primary_unit_id"] = "U999999"
            return answer

        _, _, primary_stages = self.execute(OfflineV2Client({"EnrichOutput": wrong_primary}), enrich_batch_size=4)
        self.assertIn("WRONG_PRIMARY", primary_stages["enrich"].invalid_by_code)
        self.assertEqual(len(primary_stages["enrich"].accepted), 7)

        basis_calls = {"count": 0}

        def cross_rule_basis(payload):
            answer = default_enrich(payload)
            basis_calls["count"] += 1
            if basis_calls["count"] > 1:
                return answer
            rules = payload["rules"]
            pair = next(((left, right) for left in rules for right in rules if left is not right
                         and right["primary_unit_ids"][0] not in left["basis_unit_ids"]), None)
            self.assertIsNotNone(pair, "fixture must contain a primary unit not allowed for another rule")
            left, right = pair
            item = answer["items"][rules.index(left)]
            item["conditions"] = [{"kind": "FIELD", "field": "status", "op": "IN", "values": ["pending"],
                                   "description": "", "basis_unit_id": right["primary_unit_ids"][0]}]
            return answer

        _, _, basis_stages = self.execute(OfflineV2Client({"EnrichOutput": cross_rule_basis}), enrich_batch_size=4)
        self.assertIn("CONDITION_BASIS", basis_stages["enrich"].invalid_by_code)
        self.assertEqual(len(basis_stages["enrich"].accepted), 7)

    def test_truncated_group_splits_and_respects_physical_call_budget(self):
        state = {"calls": 0}

        def truncate_once(payload):
            state["calls"] += 1
            if state["calls"] == 1:
                return '{"schema_version":"2.0","items":[{"rule_ref":"E1"'
            return default_enrich(payload)

        pipe, client, stages = self.execute(OfflineV2Client({"EnrichOutput": truncate_once}),
                                            enrich_batch_size=8, max_calls=5)
        calls = enrich_calls(client)
        self.assertEqual([len(enrich_payload(call)["rules"]) for call in calls], [8, 4, 4])
        self.assertEqual(pipe.requests, 5)  # one CLASSIFY + one EXTRACT + three ENRICH physical requests
        self.assertEqual(stages["enrich"].splits, 1)
        self.assertEqual(len(stages["enrich"].accepted), 8)
        self.assertFalse(stages["enrich_failed"])


if __name__ == "__main__":
    unittest.main()
