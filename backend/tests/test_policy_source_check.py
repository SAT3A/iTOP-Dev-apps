import copy
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.policy.shared.contract import CompileOutput, DocumentMap, OmissionReport  # noqa: E402
from app.policy.legacy.source_check import (  # noqa: E402
    build_units, check_omission, validate_compile_output, validate_document_map,
)
from app.policy.shared.splitter import split_markdown  # noqa: E402

FIXTURES = Path(__file__).resolve().parents[1] / "policy" / "fixtures"


def read(name):
    with open(FIXTURES / name, encoding="utf-8") as handle:
        return handle.read().replace("\r\n", "\n")


FIREWALL_MD = read("firewall_acl_policy.md")
FIREWALL = json.loads(read("firewall_acl_compile_output.json"))
SAMPLE_MD = read("ticket_documentation_sample.md")
SAMPLE = json.loads(read("ticket_documentation_compile_output.json"))
SAMPLE_MAP = json.loads(read("ticket_documentation_document_map.json"))
TEMPLATE = "[HANDOVER]\nIssue:\nNext Action:\nOwner:"


def check(markdown, data, mutate=None):
    data = copy.deepcopy(data)
    if mutate:
        mutate(data)
    return validate_compile_output(markdown, CompileOutput.model_validate(data))


def rule(data, key):
    return next(r for s in data["sections"] for r in s["rules"] if r["local_key"] == key)


def section(data, section_id):
    return next(s for s in data["sections"] if s["section_id"] == section_id)


class UnitTest(unittest.TestCase):
    def units(self, markdown):
        src = split_markdown(markdown)
        return [(u.kind, u.text) for s in src.sections for u in build_units(src, s)]

    def test_sentences_lists_and_skipped_lines(self):
        md = ("## A\n\nSatu kalimat. Dua kalimat? Tiga!\n\n- butir satu\n1. butir dua\n- [ ] tugas\n> kutipan teks\n\n"
              "---\n:::warning\nIsi callout.\n:::\n\n### Sub\n\n❌ ✅\n-\n")
        texts = [t for _, t in self.units(md)]
        self.assertEqual(texts, ["Satu kalimat.", "Dua kalimat?", "Tiga!", "butir satu", "butir dua", "tugas",
                                 "kutipan teks", "Isi callout."])

    def test_code_block_is_one_unit_and_unclosed_fence_runs_to_section_end(self):
        units = self.units("## A\n```\n[HANDOVER]\nIssue:\n-\n```\nteks\n## B\n```\nx1 y2\n")
        self.assertEqual([k for k, _ in units], ["code", "text", "code"])
        self.assertEqual(units[0][1], "[HANDOVER]\nIssue:\n-")

    def test_tables(self):
        md = "## A\n\n| Status | Definisi |\n|---|---|\n| New | Ticket baru |\n| Closed | Selesai |\n"
        self.assertEqual(self.units(md), [("table_row", "| New | Ticket baru |"), ("table_row", "| Closed | Selesai |")])


class ValidateTest(unittest.TestCase):
    def test_fixtures_are_clean(self):
        for markdown, data in ((FIREWALL_MD, FIREWALL), (SAMPLE_MD, SAMPLE)):
            result = check(markdown, data)
            self.assertTrue(result.ok, [p.to_dict() for p in result.problems])
            self.assertFalse(result.coverage_incomplete, result.coverage.to_dict())
            self.assertEqual(result.warnings, [])

    def test_rule_lines_come_from_the_source(self):
        result = check(SAMPLE_MD, SAMPLE)
        self.assertEqual(result.rule_lines["pending_valid_use"], (9, 9))
        self.assertEqual(result.rule_lines["handover_fields"], (38, 41))
        lines = SAMPLE_MD.split("\n")
        self.assertIn("Status Pending", lines[8])

    def test_made_up_quote_invalidates_only_its_rule(self):
        def mutate(data):
            rule(data, "pending_waiting_who")["source"]["quote"] = "tidak pernah ditulis di policy"

        result = check(SAMPLE_MD, SAMPLE, mutate)
        self.assertFalse(result.ok)
        self.assertEqual(result.invalid_rule_keys, {"pending_waiting_who"})
        self.assertEqual([p.code for p in result.problems], ["QUOTE_NOT_FOUND"])
        self.assertNotIn("pending_waiting_who", result.rule_lines)
        self.assertIn("pending_followup", result.rule_lines)

    def test_quote_from_another_section_is_rejected(self):
        def mutate(data):
            rule(data, "no_credentials")["source"]["quote"] = "Dilarang menyimpan password atau token"
            rule(data, "no_credentials")["source"]["section_id"] = "sec-6"
            section(data, "sec-6")["rules"] = [rule(data, "no_credentials")]
            section(data, "sec-6")["disposition"] = "HAS_RULES"
            section(data, "sec-5")["rules"] = []
            section(data, "sec-5")["disposition"] = "NOT_REQUIREMENT"
            section(data, "sec-5")["not_requirements"] = [{"reason": "OTHER", "quote": "## 5. Keamanan"}]

        result = check(SAMPLE_MD, SAMPLE, mutate)
        self.assertIn("QUOTE_WRONG_SECTION", [p.code for p in result.problems])
        self.assertIn("no_credentials", result.invalid_rule_keys)

    def test_invalid_rule_does_not_cover_text(self):
        def mutate(data):
            rule(data, "no_credentials")["examples"] = [
                {"label": "BAD", "text": "contoh palsu", "quote": "teks yang tidak ada"}]

        result = check(SAMPLE_MD, SAMPLE, mutate)
        self.assertIn("no_credentials", result.invalid_rule_keys)
        self.assertTrue(result.coverage_incomplete)
        self.assertEqual(result.coverage.sections["sec-5"].uncovered[0]["text"],
                         "Dilarang menyimpan password atau token di ticket.")

    def test_whitespace_difference_is_accepted_with_a_warning(self):
        def mutate(data):
            rule(data, "handover_fields")["source"]["quote"] = TEMPLATE.replace("\n", " ")

        result = check(SAMPLE_MD, SAMPLE, mutate)
        self.assertTrue(result.ok)
        self.assertEqual([w.code for w in result.warnings], ["QUOTE_WHITESPACE"])

    def test_missing_and_unknown_sections(self):
        def drop_section(data):
            data["sections"] = [s for s in data["sections"] if s["section_id"] != "sec-6"]

        def add_unknown(data):
            data["sections"].append({"section_id": "sec-99", "disposition": "NOT_REQUIREMENT", "rules": [],
                                     "not_requirements": [{"reason": "OTHER", "quote": "apa saja"}]})

        self.assertIn("MISSING_SECTION", [p.code for p in check(SAMPLE_MD, SAMPLE, drop_section).problems])
        self.assertIn("UNKNOWN_SECTION", [p.code for p in check(SAMPLE_MD, SAMPLE, add_unknown).problems])

    def test_changed_source_is_noticed(self):
        result = check(SAMPLE_MD + "\n## 7. Baru\n\nDokumen berubah dan ada section baru.\n", SAMPLE)
        self.assertIn("MISSING_SECTION", [p.code for p in result.problems])

    def test_uncovered_text_is_reported_with_its_line(self):
        def mutate(data):
            section(data, "sec-6")["not_requirements"] = [{"reason": "OTHER", "quote": "## 6. Tanggung Jawab Team Lead"}]

        result = check(SAMPLE_MD, SAMPLE, mutate)
        self.assertTrue(result.ok)
        self.assertTrue(result.coverage_incomplete)
        item = result.coverage.sections["sec-6"].uncovered[0]
        self.assertEqual(item["text"], "Team Lead melakukan review kualitas ticket setiap minggu.")
        self.assertEqual(SAMPLE_MD.split("\n")[item["line"] - 1], item["text"])

    def test_unresolved_quote_never_covers(self):
        def mutate(data):
            section(data, "sec-6")["not_requirements"] = [{"reason": "OTHER", "quote": "## 6. Tanggung Jawab Team Lead"}]
            data["unresolved"].append({"kind": "AMBIGUITY", "description": "mungkin requirement", "section_id": "sec-6",
                                       "quote": "Team Lead melakukan review kualitas ticket setiap minggu."})

        self.assertTrue(check(SAMPLE_MD, SAMPLE, mutate).coverage_incomplete)

    def test_same_template_in_two_sections_is_found_in_each(self):
        result = check(SAMPLE_MD, SAMPLE)
        self.assertEqual(result.coverage.sections["sec-4"].uncovered, [])
        self.assertEqual(result.coverage.sections["sec-3"].uncovered, [])

    def test_report_is_json_serialisable(self):
        report = check(SAMPLE_MD, SAMPLE).to_dict()
        self.assertEqual(json.loads(json.dumps(report))["ok"], True)


class MapAndOmissionTest(unittest.TestCase):
    def test_document_map_fixture_matches_source(self):
        self.assertEqual(validate_document_map(SAMPLE_MD, DocumentMap.model_validate(SAMPLE_MAP)), [])

    def test_document_map_problems(self):
        data = copy.deepcopy(SAMPLE_MAP)
        data["sections"] = [s for s in data["sections"] if s["section_id"] != "sec-5"]
        data["duplicates"] = []
        data["references"][0]["quote"] = "kutipan yang dikarang"
        problems = validate_document_map(SAMPLE_MD, DocumentMap.model_validate(data))
        self.assertEqual(sorted(p.code for p in problems), ["MISSING_SECTION", "QUOTE_NOT_FOUND"])

    def test_omission_findings_are_verified_against_the_source(self):
        report = OmissionReport.model_validate({"schema_version": "1.0", "findings": [
            {"section_id": "sec-6", "quote": "review kualitas ticket setiap minggu", "description": "mungkin requirement"},
            {"section_id": "sec-6", "quote": "kalimat karangan", "description": "tidak ada di sumber"},
            {"section_id": "sec-2", "quote": "review kualitas ticket", "description": "salah section"},
            {"section_id": "sec-5", "quote": "Dilarang menyimpan password", "description": "sudah ada rule"},
        ]})
        accepted, rejected = check_omission(SAMPLE_MD, report, check(SAMPLE_MD, SAMPLE))
        self.assertEqual([item["section_id"] for item in accepted], ["sec-6", "sec-5"])
        self.assertEqual(len(rejected), 2)
        self.assertEqual([item["already_covered"] for item in accepted], [True, True])
        self.assertIn("review kualitas ticket", SAMPLE_MD.split("\n")[accepted[0]["line"] - 1])


class SplicedQuoteTest(unittest.TestCase):
    """Real failure: a model joined '### Prinsip ... Closed = ...' with a sentence from the end of the document."""

    DOC = ("## 1. Status Closed\n\n### Prinsip\n\n:::tip\n**Resolved** = Technical work completed\n\n"
           "**Closed** = Ticket lifecycle completed\n\n:::\n\n## 2. Penutup\n\n"
           "> The next engineer should be able to continue the work.\n")
    SPLICE = ("### Prinsip\n\n:::tip\n**Resolved** = Technical work completed\n\n**Closed** = Ticket lifecycle completed\n\n"
              ":::\n\n> The next engineer should be able to continue the work.")

    def output(self, quote):
        return CompileOutput.model_validate({"schema_version": "1.0", "unresolved": [], "sections": [
            {"section_id": "sec-0", "disposition": "NOT_REQUIREMENT", "rules": [], "not_requirements": [
                {"reason": "DEFINITION", "quote": quote, "duplicate_of": None}]},
            {"section_id": "sec-1", "disposition": "NOT_REQUIREMENT", "rules": [], "not_requirements": [
                {"reason": "OTHER", "quote": "> The next engineer should be able to continue the work.", "duplicate_of": None}]}]})

    def test_a_spliced_quote_is_rejected_and_explained(self):
        result = validate_compile_output(self.DOC, self.output(self.SPLICE))
        problem = next(p for p in result.problems if p.code == "QUOTE_NOT_FOUND")
        self.assertIsNotNone(problem.hint)
        self.assertIn("memang ada di section itu", problem.hint)
        self.assertIn("The next engineer", problem.hint)
        self.assertIn("ada di sec-1", problem.hint)
        self.assertIn("Jangan menyambung dua tempat", problem.hint)
        self.assertEqual(problem.to_dict()["hint"], problem.hint)

    def test_a_changed_word_is_explained_by_where_it_stops_matching(self):
        quote = "**Closed** = Ticket lifecycle finished early"
        result = validate_compile_output(self.DOC, self.output(quote))
        problem = next(p for p in result.problems if p.code == "QUOTE_NOT_FOUND")
        self.assertIn("cocok sampai kata", problem.hint)
        self.assertIn("Salin persis", problem.hint)

    def test_a_quote_with_nothing_in_common_gets_no_hint(self):
        result = validate_compile_output(self.DOC, self.output("kalimat yang sama sekali tidak ada di dokumen ini"))
        problem = next(p for p in result.problems if p.code == "QUOTE_NOT_FOUND")
        self.assertIsNone(problem.hint)

    def test_valid_quotes_produce_no_problems(self):
        result = validate_compile_output(self.DOC, self.output("### Prinsip\n\n:::tip\n**Resolved** = Technical work completed"))
        self.assertEqual([p for p in result.problems if p.code == "QUOTE_NOT_FOUND"], [])


if __name__ == "__main__":
    unittest.main()
