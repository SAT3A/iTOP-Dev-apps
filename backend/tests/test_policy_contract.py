import copy
import json
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path

from pydantic import ValidationError

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.policy.shared.contract import (  # noqa: E402
    FLAG_BLOCKS_ACTIVATION, REFERENCE_TABLES, VERSION_TRANSITIONS, CompiledRule, CompileOutput,
    DeactivationReason, DocumentMap, EvaluationType, FlagType, NotRequirementReason, Obligation,
    OmissionReport, PolicyVersionStatus, RuleReview, RuleReviewStatus, RuleSubject, Severity,
    blocking_flags, can_transition, collect_quotes, compute_flags, map_quotes,
)

BACKEND = Path(__file__).resolve().parents[1]
FIXTURES = BACKEND / "policy" / "fixtures"
DOCS = BACKEND.parent / "docs"


def read(path):
    with open(path, encoding="utf-8") as handle:
        return handle.read().replace("\r\n", "\n")


FIREWALL_MD = read(FIXTURES / "firewall_acl_policy.md")
FIREWALL = json.loads(read(FIXTURES / "firewall_acl_compile_output.json"))
SAMPLE_MD = read(FIXTURES / "ticket_documentation_sample.md")
SAMPLE = json.loads(read(FIXTURES / "ticket_documentation_compile_output.json"))
SAMPLE_MAP = json.loads(read(FIXTURES / "ticket_documentation_document_map.json"))


def rules_of(data):
    return [rule for section in data["sections"] for rule in section["rules"]]


def first_rule(data):
    return rules_of(data)[0]


def section(data, section_id):
    return next(item for item in data["sections"] if item["section_id"] == section_id)


def rule_by_key(data, key):
    return next(rule for rule in rules_of(data) if rule["local_key"] == key)


def mutated(base, case):
    data = copy.deepcopy(base)
    case(data)
    return data


class FixtureTest(unittest.TestCase):
    def test_fixtures_are_valid_and_every_quote_is_in_its_source(self):
        for data, markdown in ((FIREWALL, FIREWALL_MD), (SAMPLE, SAMPLE_MD)):
            output = CompileOutput.model_validate(data)
            quotes = collect_quotes(output)
            self.assertTrue(quotes)
            for _, quote in quotes:
                self.assertIn(quote, markdown)
        self.assertEqual(len(rules_of(FIREWALL)), 9)
        self.assertEqual(len(rules_of(SAMPLE)), 8)

    def test_document_map_and_omission_report_fixtures(self):
        document_map = DocumentMap.model_validate(SAMPLE_MAP)
        for _, quote in map_quotes(document_map):
            self.assertIn(quote, SAMPLE_MD)
        ids = {item["section_id"] for item in SAMPLE["sections"]}
        self.assertEqual({item.section_id for item in document_map.sections}, ids)
        OmissionReport.model_validate({"schema_version": "1.0", "findings": []})

    def test_sample_exercises_the_sop_driven_constructs(self):
        output = CompileOutput.model_validate(SAMPLE)
        rules = [rule for item in output.sections for rule in item.rules]
        self.assertIn(Obligation.MUST_NOT, {rule.obligation for rule in rules})
        self.assertEqual({rule.subject for rule in rules} & {RuleSubject.JOURNAL_ENTRY, RuleSubject.TICKET_STATE},
                         {RuleSubject.JOURNAL_ENTRY, RuleSubject.TICKET_STATE})
        self.assertTrue(any(c.kind == "SEMANTIC" for rule in rules for c in rule.applicability.conditions))
        self.assertTrue(any(rule.additional_sources for rule in rules))
        self.assertTrue(any(rule.examples for rule in rules))
        reasons = {item.reason for sec in output.sections for item in sec.not_requirements}
        self.assertTrue({NotRequirementReason.NOT_AUDITABLE, NotRequirementReason.DUPLICATE} <= reasons)
        mixed = [sec for sec in output.sections if sec.rules and sec.not_requirements]
        self.assertTrue(mixed, "a section may hold rules and non-requirement passages together")


class InvalidOutputTest(unittest.TestCase):
    def assertRejected(self, base, case):
        with self.subTest(case=case.__name__), self.assertRaises(ValidationError):
            CompileOutput.model_validate(mutated(base, case))

    def test_firewall_cases(self):
        def duplicate_key(data):
            data["sections"][2]["rules"][1]["local_key"] = data["sections"][2]["rules"][0]["local_key"]

        def unknown_dependency(data):
            first_rule(data)["depends_on"] = ["does_not_exist"]

        def self_dependency(data):
            rule = first_rule(data)
            rule["depends_on"] = [rule["local_key"]]

        def cycle(data):
            rules = data["sections"][2]["rules"]
            rules[0]["depends_on"] = [rules[1]["local_key"]]
            rules[1]["depends_on"] = [rules[0]["local_key"]]

        def deterministic_without_validator(data):
            first_rule(data)["evaluation"] = {"type": "DETERMINISTIC"}

        def validator_and_needs_validator(data):
            first_rule(data)["evaluation"]["needs_validator"] = True

        def semantic_with_validator(data):
            first_rule(data)["evaluation"] = {"type": "SEMANTIC", "validator": {"name": "field_present"}}

        def has_rules_without_rules(data):
            data["sections"][1]["rules"] = []

        def not_requirement_with_rules(data):
            data["sections"][0]["rules"] = copy.deepcopy(data["sections"][1]["rules"])

        def not_requirement_without_items(data):
            data["sections"][0]["not_requirements"] = []

        def rule_cites_other_section(data):
            first_rule(data)["source"]["section_id"] = "sec-4"

        def severity_without_basis(data):
            first_rule(data)["proposal"] = {"severity": "HIGH"}

        def empty_pass_criteria(data):
            first_rule(data)["criteria"]["pass_when"] = []

        def no_evidence_sources(data):
            first_rule(data)["evidence_sources"] = []

        def llm_sets_rule_id(data):
            first_rule(data)["rule_id"] = "FW-001"

        def duplicate_section(data):
            data["sections"][1]["section_id"] = data["sections"][2]["section_id"]

        def wrong_version(data):
            data["schema_version"] = "2.0"

        def unresolved_unknown_section(data):
            data["unresolved"][0]["section_id"] = "nope"

        def missing_subject(data):
            del first_rule(data)["subject"]

        def unknown_subject(data):
            first_rule(data)["subject"] = "WHOLE_COMPANY"

        def unknown_obligation(data):
            first_rule(data)["obligation"] = "FORBIDDEN"

        for case in (duplicate_key, unknown_dependency, self_dependency, cycle, deterministic_without_validator,
                     validator_and_needs_validator, semantic_with_validator, has_rules_without_rules,
                     not_requirement_with_rules, not_requirement_without_items, rule_cites_other_section,
                     severity_without_basis, empty_pass_criteria, no_evidence_sources, llm_sets_rule_id,
                     duplicate_section, wrong_version, unresolved_unknown_section, missing_subject,
                     unknown_subject, unknown_obligation):
            self.assertRejected(FIREWALL, case)

    def test_sample_cases(self):
        def duplicate_without_target(data):
            section(data, "sec-4")["not_requirements"][0]["duplicate_of"] = None

        def duplicate_of_unknown_rule(data):
            section(data, "sec-4")["not_requirements"][0]["duplicate_of"] = "no_such_rule"

        def duplicate_of_on_other_reason(data):
            section(data, "sec-3")["not_requirements"][0]["duplicate_of"] = "handover_fields"

        def semantic_condition_without_quote(data):
            del rule_by_key(data, "handover_required")["applicability"]["conditions"][0]["quote"]

        def semantic_condition_with_field(data):
            rule_by_key(data, "handover_required")["applicability"]["conditions"][0]["field"] = "status"

        def field_condition_without_values(data):
            rule_by_key(data, "pending_valid_use")["applicability"]["conditions"][0]["values"] = []

        def field_condition_with_description(data):
            rule_by_key(data, "pending_valid_use")["applicability"]["conditions"][0]["description"] = "bukan field"

        def example_without_quote(data):
            del rule_by_key(data, "pending_valid_use")["examples"][0]["quote"]

        def example_with_unknown_label(data):
            rule_by_key(data, "pending_valid_use")["examples"][0]["label"] = "OKAY"

        def additional_source_unknown_section(data):
            rule_by_key(data, "handover_fields")["additional_sources"][0]["section_id"] = "sec-99"

        def additional_source_bad_section_id(data):
            rule_by_key(data, "handover_fields")["additional_sources"][0]["section_id"] = "Sec 4!"

        def not_auditable_section_with_rules(data):
            section(data, "sec-6")["rules"] = copy.deepcopy(section(data, "sec-5")["rules"])
            section(data, "sec-6")["rules"][0]["source"]["section_id"] = "sec-6"
            section(data, "sec-6")["rules"][0]["local_key"] = "other_key"

        for case in (duplicate_without_target, duplicate_of_unknown_rule, duplicate_of_on_other_reason,
                     semantic_condition_without_quote, semantic_condition_with_field,
                     field_condition_without_values, field_condition_with_description, example_without_quote,
                     example_with_unknown_label, additional_source_unknown_section,
                     additional_source_bad_section_id, not_auditable_section_with_rules):
            self.assertRejected(SAMPLE, case)

    def test_proposal_with_basis_quote_is_accepted(self):
        def with_basis(data):
            first_rule(data)["proposal"] = {"severity": "HIGH", "mandatory": True,
                                            "basis_quote": "wajib mendapatkan persetujuan"}

        output = CompileOutput.model_validate(mutated(FIREWALL, with_basis))
        self.assertEqual(output.sections[1].rules[0].proposal.severity, Severity.HIGH)

    def test_must_not_and_every_subject_are_accepted(self):
        def widen(data):
            rules = rules_of(data)
            for rule, subject in zip(rules, RuleSubject):
                rule["subject"] = subject.value
            rule_by_key(data, "no_credentials")["obligation"] = "MUST_NOT"

        CompileOutput.model_validate(mutated(SAMPLE, widen))


class DocumentMapTest(unittest.TestCase):
    def assertRejected(self, case):
        with self.subTest(case=case.__name__), self.assertRaises(ValidationError):
            DocumentMap.model_validate(mutated(SAMPLE_MAP, case))

    def test_invalid_maps(self):
        def duplicate_section(data):
            data["sections"][1]["section_id"] = data["sections"][0]["section_id"]

        def duplicates_unknown_section(data):
            data["duplicates"][0]["section_ids"] = ["sec-3", "sec-77"]

        def duplicates_single_section(data):
            data["duplicates"][0]["section_ids"] = ["sec-3"]

        def conflict_single_source(data):
            data["conflicts"][0]["sources"] = data["conflicts"][0]["sources"][:1]

        def reference_unknown_section(data):
            data["references"][0]["to_section_id"] = "sec-77"

        def unknown_classification(data):
            data["sections"][0]["classification"] = "MAGIC"

        for case in (duplicate_section, duplicates_unknown_section, duplicates_single_section,
                     conflict_single_source, reference_unknown_section, unknown_classification):
            self.assertRejected(case)

    def test_omission_report(self):
        report = OmissionReport.model_validate({"schema_version": "1.0", "findings": [
            {"section_id": "sec-6", "quote": "review kualitas ticket", "description": "Tampak seperti requirement"}]})
        self.assertEqual(len(report.findings), 1)
        with self.assertRaises(ValidationError):
            OmissionReport.model_validate({"schema_version": "1.0", "findings": [{"section_id": "sec-6"}]})


class LifecycleTest(unittest.TestCase):
    def test_allowed_transitions(self):
        allowed = [
            ("DRAFT", "COMPILING"), ("DRAFT", "DISCARDED"), ("COMPILING", "IN_REVIEW"), ("COMPILING", "DRAFT"),
            ("IN_REVIEW", "DRAFT"), ("IN_REVIEW", "ACTIVE"), ("IN_REVIEW", "DISCARDED"), ("ACTIVE", "DEACTIVATED"),
        ]
        for source, target in allowed:
            self.assertTrue(can_transition(source, target), (source, target))

    def test_forbidden_transitions(self):
        forbidden = [
            ("DRAFT", "ACTIVE"), ("COMPILING", "ACTIVE"), ("COMPILING", "DISCARDED"), ("ACTIVE", "DRAFT"),
            ("ACTIVE", "IN_REVIEW"), ("DEACTIVATED", "ACTIVE"), ("DEACTIVATED", "DRAFT"),
            ("DISCARDED", "DRAFT"), ("DISCARDED", "ACTIVE"), ("DRAFT", "DRAFT"),
        ]
        for source, target in forbidden:
            self.assertFalse(can_transition(source, target), (source, target))

    def test_terminal_states_and_coverage(self):
        self.assertEqual(set(VERSION_TRANSITIONS), set(PolicyVersionStatus))
        self.assertEqual(VERSION_TRANSITIONS[PolicyVersionStatus.DEACTIVATED], frozenset())
        self.assertEqual(VERSION_TRANSITIONS[PolicyVersionStatus.DISCARDED], frozenset())

    def test_blocking_flags(self):
        self.assertEqual(blocking_flags({FlagType.SOURCE_CHANGED}), [])
        self.assertEqual(
            blocking_flags({FlagType.SEVERITY_MISSING, FlagType.SOURCE_CHANGED, FlagType.UNRESOLVED_ITEMS}),
            [FlagType.UNRESOLVED_ITEMS, FlagType.SEVERITY_MISSING],
        )
        self.assertEqual(set(FLAG_BLOCKS_ACTIVATION), set(FlagType))


def compiled(local_key, *, status="PROPOSED", severity=None, mandatory=None, needs_validator=False):
    rule = first_rule(FIREWALL)
    evaluation = {"type": "HYBRID", "needs_validator": True} if needs_validator else rule["evaluation"]
    review = {"status": status, "severity": severity, "mandatory": mandatory}
    if status != "PROPOSED":
        review.update(reviewed_by="admin.test", reviewed_at=datetime(2026, 12, 16, tzinfo=timezone.utc))
    body = {key: value for key, value in rule.items() if key not in ("local_key", "proposal", "evaluation")}
    return CompiledRule(**body, evaluation=evaluation, rule_id="FW-001", local_key=local_key,
                        line_start=3, line_end=3, review=review, llm_proposal=rule)


class FlagTest(unittest.TestCase):
    def flags(self, rules, **kwargs):
        options = {"open_unresolved": 0, "coverage_incomplete": False}
        options.update(kwargs)
        return compute_flags(rules, **options)

    def test_clean_version_has_no_flags(self):
        rules = [compiled("a", status="APPROVED", severity="HIGH", mandatory=True),
                 compiled("b", status="EDITED", severity="LOW", mandatory=False)]
        self.assertEqual(self.flags(rules), set())

    def test_each_flag(self):
        proposed = [compiled("a")]
        self.assertIn(FlagType.RULES_PENDING_REVIEW, self.flags(proposed))
        self.assertIn(FlagType.SEVERITY_MISSING, self.flags(proposed))
        self.assertIn(FlagType.UNRESOLVED_ITEMS, self.flags([], open_unresolved=2))
        self.assertIn(FlagType.COVERAGE_INCOMPLETE, self.flags([], coverage_incomplete=True))
        self.assertIn(FlagType.SOURCE_CHANGED, self.flags([], source_changed=True))
        needs = [compiled("a", status="APPROVED", severity="HIGH", mandatory=True, needs_validator=True)]
        self.assertEqual(self.flags(needs), {FlagType.NEEDS_VALIDATOR})

    def test_rejected_rules_do_not_block(self):
        rejected = [compiled("a", status="REJECTED", needs_validator=True)]
        self.assertEqual(self.flags(rejected), set())

    def test_source_changed_alone_does_not_block_activation(self):
        self.assertEqual(blocking_flags(self.flags([], source_changed=True)), [])


class ReviewTest(unittest.TestCase):
    def test_reviewer_required_once_decided(self):
        with self.assertRaises(ValidationError):
            RuleReview(status=RuleReviewStatus.APPROVED)
        with self.assertRaises(ValidationError):
            RuleReview(status=RuleReviewStatus.PROPOSED, reviewed_by="admin.test")

    def test_line_range_and_rule_id_format(self):
        rule = first_rule(FIREWALL)
        body = {key: value for key, value in rule.items() if key not in ("local_key", "proposal")}
        with self.assertRaises(ValidationError):
            CompiledRule(**body, rule_id="FW-001", local_key="a", line_start=5, line_end=4, llm_proposal=rule)
        for bad in ("fw-001", "FW1", "FW-1"):
            with self.subTest(bad=bad), self.assertRaises(ValidationError):
                CompiledRule(**body, rule_id=bad, local_key="a", line_start=1, line_end=1, llm_proposal=rule)


class ReferenceTest(unittest.TestCase):
    def test_reference_groups(self):
        self.assertEqual(len(REFERENCE_TABLES), 17)
        self.assertTrue(all(name.startswith("ref_") for name in REFERENCE_TABLES))
        self.assertEqual({e.value for e in EvaluationType}, {"DETERMINISTIC", "SEMANTIC", "HYBRID"})
        self.assertEqual({e.value for e in DeactivationReason}, {"SUPERSEDED", "MANUAL"})
        self.assertEqual({e.value for e in Obligation}, {"MUST", "MUST_NOT", "SHOULD", "MAY"})

    def test_checked_in_schemas_match_models(self):
        files = {
            "policy-compile-output.schema.json": CompileOutput,
            "policy-document-map.schema.json": DocumentMap,
            "policy-omission-report.schema.json": OmissionReport,
        }
        for name, model in files.items():
            with self.subTest(schema=name):
                checked_in = json.loads(read(DOCS / name))
                current = model.model_json_schema()
                self.assertEqual(checked_in, current, "Schema file is stale: run python policy/export_schema.py")


if __name__ == "__main__":
    unittest.main()
