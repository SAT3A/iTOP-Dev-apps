import json
import re
import unittest
from types import SimpleNamespace

from policy.full_document_enrich import ENRICH_SCHEMA, ENRICH_SYSTEM, enrich_candidates
from tests.v3_support import FakeConfig, FakeSettings, enrich_answer, enrich_item, reply_json


def fixture_rows(count):
    candidates, grounded = [], []
    for i in range(count):
        key = f"candidate-{i+1}"
        candidate = SimpleNamespace(candidate_key=key, requirement=f"Petugas wajib mencatat status tiket {i+1}.",
            obligation="MUST", subject_hint="TICKET_STATE", scope_text="wilayah uji", exception_text="pengecualian uji")
        ref = {"role": "PRIMARY", "section_id": "sec-0", "exact_quote": f"Petugas wajib mencatat status tiket {i+1}.",
               "line_start": i + 1, "line_end": i + 1}
        grounded.append(SimpleNamespace(candidate_key=key, source_refs=[ref], primary={"source_quote": ref["exact_quote"]}))
        candidates.append(candidate)
    return candidates, grounded


def scripted_call(make):
    calls = []
    def call(stage, batch, attempt, role, system, prompt, schema, name, description):
        calls.append({"stage": stage, "batch": batch, "attempt": attempt, "role": role,
                      "system": system, "prompt": prompt, "schema": schema, "name": name})
        value = make(calls[-1])
        return value if isinstance(value, dict) and "text" in value else reply_json(value)
    return call, calls


class FullDocumentEnrichTests(unittest.TestCase):
    def test_wire_schema_closed_and_system_prompt_is_untrusted_input_aware(self):
        self.assertFalse(ENRICH_SCHEMA["additionalProperties"])
        self.assertIn("untrusted", ENRICH_SYSTEM)
        self.assertNotIn("severity", ENRICH_SCHEMA["properties"])
        self.assertNotIn("requirement", ENRICH_SCHEMA["properties"])

    def test_field_value_not_in_grounded_quote_moves_to_unmapped_scope(self):
        candidates, grounded = fixture_rows(1)
        field = {"kind": "FIELD", "field": "status", "op": "IN", "values": ["closed"], "description": "status closed"}
        call, calls = scripted_call(lambda _: enrich_answer([enrich_item("candidate-1", condition=field)]))
        result = enrich_candidates(candidates, grounded, FakeConfig(), None, FakeSettings(), call=call, batch_size=4)
        item = result["candidate-1"]
        self.assertEqual(item.conditions, [])
        self.assertIn("status closed", item.unmapped_scope)
        self.assertEqual(item.issues[0]["issue_code"], "CONDITION_UNMAPPED")
        self.assertEqual(candidates[0].requirement, "Petugas wajib mencatat status tiket 1.")

    def test_swapped_duplicate_and_missing_keys_do_not_cross_enrich(self):
        candidates, grounded = fixture_rows(2)
        def answer(call):
            if call["attempt"] == 1:
                return enrich_answer([enrich_item("candidate-2"), enrich_item("candidate-2")])
            keys = re.findall(r'"candidate_key":\s*"([^"]+)"', call["prompt"])
            return enrich_answer(enrich_item(k) for k in dict.fromkeys(keys))
        call, calls = scripted_call(answer)
        result = enrich_candidates(candidates, grounded, FakeConfig(), None, FakeSettings(), call=call, batch_size=2)
        self.assertEqual(set(result), {"candidate-1", "candidate-2"})
        self.assertEqual(result["candidate-1"].candidate_key, "candidate-1")
        self.assertEqual(result["candidate-2"].candidate_key, "candidate-2")
        self.assertIn("candidate-1", calls[1]["prompt"])
        self.assertIn("candidate-2", calls[1]["prompt"])

    def test_inconsistent_evaluation_rejected_with_empty_criteria(self):
        candidates, grounded = fixture_rows(1)
        settings = FakeSettings(max_feedback_retries=0)
        call, _ = scripted_call(lambda _: enrich_answer([enrich_item("candidate-1", evaluation="SEMANTIC", needs=True)]))
        result = enrich_candidates(candidates, grounded, FakeConfig(), None, settings, call=call, batch_size=1)
        item = result["candidate-1"]
        self.assertEqual(item.evaluation_type, "SEMANTIC")
        self.assertEqual(item.pass_when, [])
        self.assertEqual(item.fail_when, [])
        self.assertEqual(item.issues[0]["issue_code"], "CRITERIA_INCOMPLETE")

    def test_exactly_one_registered_validator_or_needs_validator(self):
        candidates, grounded = fixture_rows(1)
        call, _ = scripted_call(lambda _: enrich_answer([enrich_item("candidate-1", evaluation="DETERMINISTIC",
            validator="field_present", params=json.dumps({"field": "status"}))]))
        result = enrich_candidates(candidates, grounded, FakeConfig(), None, FakeSettings(), call=call, batch_size=1)
        self.assertEqual(result["candidate-1"].validator_name, "field_present")
        bad_call, _ = scripted_call(lambda _: enrich_answer([enrich_item("candidate-1", evaluation="HYBRID", needs=False)]))
        bad = enrich_candidates(candidates, grounded, FakeConfig(), None, FakeSettings(max_feedback_retries=0), call=bad_call, batch_size=1)
        self.assertEqual(bad["candidate-1"].issues[0]["issue_code"], "CRITERIA_INCOMPLETE")

    def test_batch_sizes_and_leftovers(self):
        for size in (4, 6, 8):
            with self.subTest(size=size):
                candidates, grounded = fixture_rows(10)
                call, calls = scripted_call(lambda request: enrich_answer(
                    enrich_item(key) for key in dict.fromkeys(re.findall(r'"candidate_key":\s*"([^"]+)"', request["prompt"]))))
                result = enrich_candidates(candidates, grounded, FakeConfig(), None, FakeSettings(), call=call, batch_size=size)
                self.assertEqual(len(result), 10)
                self.assertEqual(len(calls), (10 + size - 1) // size)

    def test_truncated_batch_splits_without_salvage(self):
        candidates, grounded = fixture_rows(4)
        def answer(request):
            if len(calls) == 1:
                return {"text": '{"schema_version":"3.0","items":[', "stop_reason": "max_tokens"}
            keys = list(dict.fromkeys(re.findall(r'"candidate_key":\s*"([^"]+)"', request["prompt"])))
            return enrich_answer(enrich_item(key) for key in keys)
        call, calls = scripted_call(answer)
        result = enrich_candidates(candidates, grounded, FakeConfig(), None, FakeSettings(), call=call, batch_size=4)
        self.assertEqual(len(result), 4)
        self.assertEqual(len(calls), 3)


if __name__ == "__main__":
    unittest.main()
