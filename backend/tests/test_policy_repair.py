"""Repair of structural noise and grounding of condition values. Pure Python, no database, no network."""
import copy
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.policy.shared.assemble import normalize_output, squash  # noqa: E402
from app.policy.shared.contract import CompileOutput  # noqa: E402
from app.policy.legacy.repair import repair_compile_output  # noqa: E402

FIXTURES = Path(__file__).resolve().parents[1] / "policy" / "fixtures"


def load(name):
    return open(str(FIXTURES / name), encoding="utf-8").read().replace("\r\n", "\n")


SAMPLE_MD = load("ticket_documentation_sample.md")
SAMPLE = json.loads(load("ticket_documentation_compile_output.json"))


def fresh():
    return copy.deepcopy(SAMPLE)


def section(data, section_id):
    return next(item for item in data["sections"] if item["section_id"] == section_id)


def rule(data, key):
    return next(r for s in data["sections"] for r in s["rules"] if r["local_key"] == key)


class RepairTest(unittest.TestCase):
    def test_a_clean_answer_is_untouched(self):
        data = fresh()
        before = json.dumps(data, sort_keys=True)
        repaired, repairs = repair_compile_output(data)
        self.assertEqual(repairs, {})
        self.assertEqual(json.dumps(repaired, sort_keys=True), before)

    def test_reported_failure_has_rules_without_rules(self):
        data = fresh()
        section(data, "sec-1")["disposition"] = "HAS_RULES"        # the model said HAS_RULES but gave only passages
        with self.assertRaises(Exception):
            CompileOutput.model_validate(copy.deepcopy(data))
        repaired, repairs = repair_compile_output(data)
        self.assertEqual(repairs, {"DISPOSITION_DERIVED": 1})
        self.assertEqual(section(repaired, "sec-1")["disposition"], "NOT_REQUIREMENT")
        CompileOutput.model_validate(repaired)

    def test_reported_failure_field_condition_with_description_and_quote(self):
        data = fresh()
        condition = rule(data, "pending_valid_use")["applicability"]["conditions"][0]
        condition["description"] = "Semua jenis ticket"
        condition["quote"] = "Policy berlaku untuk seluruh engineer"
        with self.assertRaises(Exception):
            CompileOutput.model_validate(copy.deepcopy(data))
        repaired, repairs = repair_compile_output(data)
        self.assertEqual(repairs, {"FIELD_CONDITION_TEXT_DROPPED": 1})
        output = CompileOutput.model_validate(repaired)
        kept = next(r for s in output.sections for r in s.rules if r.local_key == "pending_valid_use")
        self.assertEqual(kept.applicability.conditions[0].values, ["pending"])     # real content untouched

    def test_semantic_condition_with_field_values_is_cleaned(self):
        data = fresh()
        condition = rule(data, "handover_required")["applicability"]["conditions"][0]
        condition.update(field="status", op="IN", values=["x"])
        repaired, repairs = repair_compile_output(data)
        self.assertEqual(repairs, {"SEMANTIC_CONDITION_FIELD_DROPPED": 1})
        CompileOutput.model_validate(repaired)

    def test_evaluation_flags_are_made_consistent(self):
        data = fresh()
        rule(data, "pending_valid_use")["evaluation"] = {"type": "SEMANTIC", "validator": None, "needs_validator": True}
        rule(data, "pending_followup")["evaluation"]["needs_validator"] = True
        rule(data, "handover_fields")["evaluation"] = {"type": "HYBRID", "validator": None, "needs_validator": False}
        repaired, repairs = repair_compile_output(data)
        self.assertEqual(repairs, {"SEMANTIC_VALIDATOR_DROPPED": 1, "VALIDATOR_FLAG_CLEARED": 1, "NEEDS_VALIDATOR_SET": 1})
        output = CompileOutput.model_validate(repaired)
        by_key = {r.local_key: r for s in output.sections for r in s.rules}
        self.assertTrue(by_key["handover_fields"].evaluation.needs_validator)       # conservative: flags NEEDS_VALIDATOR

    def test_proposal_without_basis_is_dropped_but_with_basis_is_kept(self):
        data = fresh()
        rule(data, "pending_valid_use")["proposal"] = {"severity": "HIGH", "mandatory": True, "weight": 3, "basis_quote": None}
        rule(data, "pending_followup")["proposal"] = {"severity": "LOW", "mandatory": None, "weight": None,
                                                      "basis_quote": "kapan follow-up dilakukan"}
        repaired, repairs = repair_compile_output(data)
        self.assertEqual(repairs, {"PROPOSAL_WITHOUT_BASIS_DROPPED": 1})
        output = CompileOutput.model_validate(repaired)
        by_key = {r.local_key: r for s in output.sections for r in s.rules}
        self.assertIsNone(by_key["pending_valid_use"].proposal.severity)
        self.assertEqual(by_key["pending_followup"].proposal.severity.value, "LOW")

    def test_duplicate_markers_are_made_consistent(self):
        data = fresh()
        item = section(data, "sec-4")["not_requirements"][0]
        item["duplicate_of"] = None
        other = section(data, "sec-1")["not_requirements"][0]
        other["duplicate_of"] = "pending_valid_use"
        repaired, repairs = repair_compile_output(data)
        self.assertEqual(repairs, {"DUPLICATE_WITHOUT_TARGET": 1, "DUPLICATE_OF_IGNORED": 1})
        CompileOutput.model_validate(repaired)

    def test_content_problems_are_not_hidden(self):
        data = fresh()
        rule(data, "pending_valid_use")["criteria"]["pass_when"] = []
        rule(data, "pending_waiting_who")["source"]["section_id"] = "sec-4"
        repaired, _ = repair_compile_output(data)
        with self.assertRaises(Exception):
            CompileOutput.model_validate(repaired)

    def test_garbage_input_does_not_crash(self):
        for value in (None, [], "text", {"sections": "x"}, {"sections": [None, 1, {"rules": "x"}]}):
            self.assertEqual(repair_compile_output(value)[1], {})


def grounding_notes(notes):
    """Only the notes about condition values (the fixture also carries an unrelated evidence-source note)."""
    return [note for note in notes if note["code"] == "UNGROUNDED_CONDITION_VALUE"]


def with_condition(values, field="finalclass"):
    data = fresh()
    target = rule(data, "pending_valid_use")
    target["applicability"]["conditions"] = [{"kind": "FIELD", "field": field, "op": "IN", "values": values}]
    return CompileOutput.model_validate(data)


class GroundingTest(unittest.TestCase):
    def test_squash(self):
        self.assertEqual(squash("Service Request"), "servicerequest")
        self.assertEqual(squash("  Pending!"), "pending")

    def test_values_named_in_the_document_are_kept(self):
        output, notes = normalize_output(with_condition(["pending"], "status"), SAMPLE_MD)
        kept = next(r for s in output.sections for r in s.rules if r.local_key == "pending_valid_use")
        self.assertEqual(kept.applicability.conditions[0].values, ["pending"])
        self.assertEqual(grounding_notes(notes), [])

    def test_invented_class_values_move_to_unmapped_scope(self):
        """Reported case: the model listed ticket classes the policy never mentions."""
        output, notes = normalize_output(with_condition(["UserRequest", "Incident", "Change"]), SAMPLE_MD)
        moved = next(r for s in output.sections for r in s.rules if r.local_key == "pending_valid_use")
        self.assertEqual(moved.applicability.conditions, [])
        self.assertIn("finalclass IN UserRequest, Incident, Change", moved.applicability.unmapped_scope[0])
        self.assertEqual(len(grounding_notes(notes)), 1)
        self.assertIn("UserRequest", grounding_notes(notes)[0]["message"])

    def test_one_ungrounded_value_moves_the_whole_condition(self):
        output, notes = normalize_output(with_condition(["pending", "unknownstatus"], "status"), SAMPLE_MD)
        moved = next(r for s in output.sections for r in s.rules if r.local_key == "pending_valid_use")
        self.assertEqual(moved.applicability.conditions, [])
        self.assertEqual(len(moved.applicability.unmapped_scope), 1)

    def test_without_source_text_grounding_is_skipped(self):
        output, notes = normalize_output(with_condition(["UserRequest"]))
        kept = next(r for s in output.sections for r in s.rules if r.local_key == "pending_valid_use")
        self.assertEqual(len(kept.applicability.conditions), 1)
        self.assertEqual(grounding_notes(notes), [])


if __name__ == "__main__":
    unittest.main()
