"""Pure tests of the compile pipeline: registry, heuristic extractor, normalization, rule ids and plan building.
No database and no network. A run on the real SOP happens only if the file exists at the repo root (git-ignored)."""
import json
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.policy.shared.assemble import (  # noqa: E402
    assign_rule_ids, build_plan, norm_text, normalize_output, quote_hash, rule_only_ranges, rule_prefix,
)
from app.policy.shared.contract import CompileOutput, FlagType, compute_flags_from_facts  # noqa: E402
from app.policy.bedrock.extractors import (  # noqa: E402
    ExtractorError, ExtractorUnavailable, HeuristicExtractor, classify_obligation, get_extractor,
)
from app.policy.shared.registry import VALIDATORS, catalog, validate_validator  # noqa: E402
from app.policy.legacy.source_check import check_omission, validate_compile_output, validate_document_map  # noqa: E402
from app.policy.shared.splitter import split_markdown  # noqa: E402

BACKEND = Path(__file__).resolve().parents[1]
FIXTURES = BACKEND / "policy" / "fixtures"
SOP = BACKEND.parent / "it-operations-ticket-documentation-handover-policy.md"


def read(path):
    with open(path, encoding="utf-8-sig") as handle:
        return handle.read().replace("\r\n", "\n")


def run_pipeline(markdown, slug="it-ops-ticket-doc", existing=()):
    extractor = HeuristicExtractor()
    src = split_markdown(markdown)
    document_map = extractor.map(src)
    output, notes = normalize_output(extractor.extract(src, document_map))
    check = validate_compile_output(markdown, output)
    report = extractor.check_omission(src, output)
    ranges = rule_only_ranges(src, output, check.invalid_rule_keys)
    accepted, rejected = check_omission(markdown, report, SimpleNamespace(ranges=ranges))
    open_findings = [item for item in accepted if not item["already_covered"]]
    plan = build_plan(markdown, output, check, rule_prefix(slug), list(existing), document_map, open_findings)
    return SimpleNamespace(src=src, map=document_map, output=output, notes=notes, check=check, plan=plan,
                           rejected=rejected, findings=open_findings)


class RegistryTest(unittest.TestCase):
    def test_validator_parameters_are_checked(self):
        self.assertEqual(validate_validator("field_present", {"field": "owner"}), [])
        self.assertEqual(validate_validator("pattern_absent", {"pattern_set": "credential"}), [])
        self.assertTrue(validate_validator("field_present", {}))
        self.assertTrue(validate_validator("field_present", {"field": "x", "extra": 1}))
        self.assertTrue(validate_validator("pattern_absent", {"pattern_set": "anything"}))
        self.assertTrue(validate_validator("run_shell", {"cmd": "rm -rf /"}))

    def test_catalog_lists_every_validator(self):
        data = catalog()
        self.assertEqual({item["name"] for item in data["validators"]}, set(VALIDATORS))
        self.assertTrue(data["provisional"])


class NormalizeTest(unittest.TestCase):
    def test_unknown_validator_and_field_are_neutralised(self):
        sample = read(FIXTURES / "firewall_acl_compile_output.json")
        data = json.loads(sample)
        out = CompileOutput.model_validate(data)
        normalized, notes = normalize_output(out)
        codes = {note["code"] for note in notes}
        self.assertIn("UNKNOWN_CONDITION_FIELD", codes)  # 'category' is not a catalogued field
        for section in normalized.sections:
            for rule in section.rules:
                self.assertEqual([c for c in rule.applicability.conditions if c.field == "category"], [])
                if rule.evaluation.validator is None and rule.evaluation.type.value != "SEMANTIC":
                    self.assertTrue(rule.evaluation.needs_validator)

    def test_invented_validator_becomes_needs_validator(self):
        data = json.loads(read(FIXTURES / "ticket_documentation_compile_output.json"))
        data["sections"][2]["rules"][0]["evaluation"] = {"type": "HYBRID", "validator": {"name": "magic_check", "params": {}}}
        normalized, notes = normalize_output(CompileOutput.model_validate(data))
        rule = normalized.sections[2].rules[0]
        self.assertTrue(rule.evaluation.needs_validator)
        self.assertIsNone(rule.evaluation.validator)
        self.assertEqual(notes[0]["code"], "VALIDATOR_REJECTED")


class RuleIdTest(unittest.TestCase):
    def test_prefix(self):
        self.assertEqual(rule_prefix("it-operations-ticket-documentation-handover"), "IOTD")
        self.assertEqual(rule_prefix("firewall"), "FIR")
        self.assertEqual(rule_prefix("123"), "POL")
        self.assertRegex(rule_prefix("a-b"), r"^[A-Z][A-Z0-9]*$")

    def test_new_rules_get_sequential_ids(self):
        ids = assign_rule_ids("POL", [("a", "q1", "r1"), ("b", "q2", "r2")], [])
        self.assertEqual(ids, {"a": "POL-001", "b": "POL-002"})

    def test_known_rules_keep_their_id_and_new_ones_continue(self):
        existing = [("POL-001", quote_hash("q1"), norm_text("r1")), ("POL-007", quote_hash("q2"), norm_text("r2"))]
        ids = assign_rule_ids("POL", [("x", "q2", "r2"), ("y", "q1", "r1"), ("z", "q3", "r3")], existing)
        self.assertEqual(ids, {"x": "POL-007", "y": "POL-001", "z": "POL-008"})

    def test_reworded_requirement_keeps_id_only_when_the_quote_is_unambiguous(self):
        existing = [("POL-001", quote_hash("q1"), norm_text("lama"))]
        self.assertEqual(assign_rule_ids("POL", [("a", "q1", "baru")], existing), {"a": "POL-001"})
        two_new = assign_rule_ids("POL", [("a", "q1", "baru1"), ("b", "q1", "baru2")], existing)
        self.assertEqual(len(set(two_new.values())), 2)
        self.assertNotEqual(two_new["a"], two_new["b"])

    def test_an_old_id_is_never_given_twice(self):
        existing = [("POL-001", quote_hash("q"), norm_text("r"))]
        ids = assign_rule_ids("POL", [("a", "q", "r"), ("b", "q", "r")], existing)
        self.assertEqual(len(set(ids.values())), 2)


class HeuristicTest(unittest.TestCase):
    def test_obligation_words(self):
        self.assertEqual(classify_obligation("Setiap perubahan wajib disetujui."), "MUST")
        self.assertEqual(classify_obligation("Dilarang menyimpan password."), "MUST_NOT")
        self.assertEqual(classify_obligation("Tidak boleh dibagikan."), "MUST_NOT")
        self.assertEqual(classify_obligation("Pending hanya boleh dipakai jika menunggu."), "MUST")
        self.assertEqual(classify_obligation("Sebaiknya dicatat."), "SHOULD")
        self.assertEqual(classify_obligation("Boleh dilewati."), "MAY")
        self.assertIsNone(classify_obligation("Contoh tidak diperbolehkan:"))
        self.assertIsNone(classify_obligation("Ini hanya uraian."))

    def test_factory(self):
        """The default is Bedrock now, so only named lookups are tested here (no network, no configuration needed)."""
        self.assertIsInstance(get_extractor("heuristic-mock"), HeuristicExtractor)
        with self.assertRaises(ExtractorUnavailable):
            get_extractor("tidak-ada")

    def test_fixtures_run_end_to_end_without_problems(self):
        for name in ("firewall_acl_policy.md", "ticket_documentation_sample.md"):
            with self.subTest(name=name):
                markdown = read(FIXTURES / name)
                result = run_pipeline(markdown)
                self.assertTrue(result.check.ok, [p.to_dict() for p in result.check.problems])
                self.assertEqual(result.check.coverage.uncovered_total, 0)
                self.assertEqual(result.plan.dropped, [])
                self.assertEqual(validate_document_map(markdown, result.map), [])
                ids = [rule["rule_id"] for rule in result.plan.rules]
                self.assertEqual(len(ids), len(set(ids)))
                self.assertTrue(ids)

    def test_deterministic_mapping_of_known_patterns(self):
        result = run_pipeline(read(FIXTURES / "ticket_documentation_sample.md"))
        by_text = {rule["requirement"]: rule for rule in result.plan.rules}
        credential = next(rule for text, rule in by_text.items() if "password" in text.lower())
        self.assertEqual((credential["obligation"], credential["validator_name"], credential["subject"]),
                         ("MUST_NOT", "pattern_absent", "JOURNAL_ENTRY"))
        pending = next(rule for text, rule in by_text.items() if text.startswith("Status Pending"))
        self.assertEqual(pending["applicability"]["conditions"][0]["values"], ["pending"])

    def test_identical_sentence_in_two_sections_becomes_one_rule_with_two_sources(self):
        markdown = ("## 1. Satu\n\nSetiap ticket wajib memiliki owner.\n\n## 2. Dua\n\nSetiap ticket wajib memiliki owner.\n")
        result = run_pipeline(markdown)
        self.assertEqual(len(result.plan.rules), 1)
        self.assertEqual(len(result.plan.rules[0]["additional_sources"]), 1)
        self.assertEqual(result.check.coverage.uncovered_total, 0)

    def test_omission_finding_is_raised_for_text_no_rule_covers(self):
        result = run_pipeline("## 1. Satu\n\nSemua engineer bertanggung jawab atas kualitas.\n")
        self.assertEqual(len(result.findings), 1)
        self.assertEqual(result.plan.unresolved[0]["origin"], "OMISSION_CHECK")
        self.assertEqual(result.plan.unresolved[0]["quote"], "Semua engineer bertanggung jawab atas kualitas.")

    def test_empty_document_is_rejected_cleanly(self):
        extractor = HeuristicExtractor()
        src = split_markdown("## 1. Kosong\n")
        with self.assertRaises(ExtractorError):
            extractor.extract(src, extractor.map(src))


class PlanTest(unittest.TestCase):
    def test_a_rule_with_a_made_up_quote_is_dropped_and_its_text_reported_uncovered(self):
        markdown = read(FIXTURES / "ticket_documentation_sample.md")
        extractor = HeuristicExtractor()
        src = split_markdown(markdown)
        document_map = extractor.map(src)
        data = extractor.extract(src, document_map).model_dump(mode="json")
        victim = next(rule for s in data["sections"] for rule in s["rules"])
        victim["source"]["quote"] = "kalimat yang tidak pernah ada di sumber"
        output = CompileOutput.model_validate(data)
        check = validate_compile_output(markdown, output)
        plan = build_plan(markdown, output, check, "TST", [], document_map, [])
        self.assertFalse(check.ok)
        self.assertEqual([item["key"] for item in plan.dropped], [victim["local_key"]])
        self.assertNotIn(victim["local_key"], {rule["local_key"] for rule in plan.rules})
        self.assertTrue(check.coverage_incomplete)

    def test_plan_rows_match_the_database_contract(self):
        result = run_pipeline(read(FIXTURES / "ticket_documentation_sample.md"))
        for rule in result.plan.rules:
            self.assertRegex(rule["rule_id"], r"^[A-Z][A-Z0-9]*-[0-9]{3,}$")
            self.assertLessEqual(rule["line_start"], rule["line_end"])
            self.assertIn(rule["source_quote"], read(FIXTURES / "ticket_documentation_sample.md"))
            semantic = rule["evaluation_type"] == "SEMANTIC"
            self.assertEqual(semantic, rule["validator_name"] is None and not rule["needs_validator"])
            self.assertTrue(rule["llm_proposal"])
        section_ids = {s["section_id"] for s in result.plan.sections}
        for item in result.plan.not_requirements:
            self.assertIn(item["section_id"], section_ids)
            self.assertEqual(item["reason"] == "DUPLICATE", item["duplicate_of_key"] is not None)

    def test_recompiling_the_same_document_keeps_every_rule_id(self):
        markdown = read(FIXTURES / "ticket_documentation_sample.md")
        first = run_pipeline(markdown)
        existing = [(r["rule_id"], r["quote_hash"], norm_text(r["requirement"])) for r in first.plan.rules]
        second = run_pipeline(markdown, existing=existing)
        self.assertEqual({r["local_key"]: r["rule_id"] for r in first.plan.rules},
                         {r["local_key"]: r["rule_id"] for r in second.plan.rules})

    def test_editing_one_sentence_changes_only_that_rule(self):
        markdown = read(FIXTURES / "ticket_documentation_sample.md")
        first = run_pipeline(markdown)
        existing = [(r["rule_id"], r["quote_hash"], norm_text(r["requirement"])) for r in first.plan.rules]
        edited = markdown.replace("Dilarang menyimpan password atau token di ticket.",
                                  "Dilarang menyimpan secret atau kunci di ticket.")
        second = run_pipeline(edited, existing=existing)
        old = {r["rule_id"] for r in first.plan.rules}
        new = {r["rule_id"] for r in second.plan.rules}
        self.assertEqual(len(old & new), len(old) - 1)
        self.assertEqual(len(new - old), 1)


class FlagFactsTest(unittest.TestCase):
    def test_flags_from_facts(self):
        none = compute_flags_from_facts(open_unresolved=0, coverage_incomplete=False, needs_validator=False,
                                        pending_review=False, severity_missing=False)
        self.assertEqual(none, set())
        everything = compute_flags_from_facts(open_unresolved=3, coverage_incomplete=True, needs_validator=True,
                                              pending_review=True, severity_missing=True, source_changed=True)
        self.assertEqual(everything, set(FlagType))


class RealSopSmokeTest(unittest.TestCase):
    def test_real_sop_compiles_without_structural_problems(self):
        if not SOP.exists():
            self.skipTest("SOP file not present at repo root")
        result = run_pipeline(read(SOP), "it-operations-ticket-documentation-handover")
        self.assertTrue(result.check.ok, [p.to_dict() for p in result.check.problems][:3])
        self.assertGreaterEqual(len(result.plan.sections), 40)
        self.assertEqual(result.check.coverage.uncovered_total, 0)
        self.assertGreater(len(result.plan.rules), 5)


if __name__ == "__main__":
    unittest.main()
