import hashlib
import unittest
from types import SimpleNamespace

from app.policy.v3.grounding import _quote_for, ground_candidates
from app.policy.shared.splitter import split_markdown


def source_hash(markdown):
    return split_markdown(markdown).normalized_hash


def candidate(key, section, hint):
    return {"candidate_key": key, "source_refs": [{"section_id": section, "anchor_hint": hint}]}


class RuleGroundingTests(unittest.TestCase):
    def test_paragraph_table_code_html_wildcards_regex_and_unicode_offsets(self):
        markdown = ("# Kebijakan\nEngineer wajib mencatat tiket 🧪 secara lengkap.\n\n"
                    "| Pola | Keterangan |\n|---|---|\n| `*.log` | `^host\\d+$` wajib dipertahankan |\n\n"
                    "```conf\nservice.output=*.log\n```\n<div>Data wajib disimpan &amp; diverifikasi.</div>")
        cases = [candidate("p", "sec-0", "wajib mencatat tiket"),
                 candidate("t", "sec-0", "wajib dipertahankan"),
                 candidate("c", "sec-0", "service.output=*.log"),
                 candidate("h", "sec-0", "wajib disimpan")]
        result = ground_candidates(cases, markdown, source_hash(markdown))
        self.assertEqual(len(result.grounded), 4)
        for rule in result.grounded:
            ref = rule.source_refs[0]
            self.assertEqual(markdown[slice(*self._offsets(markdown, ref))], ref["exact_quote"])
            self.assertEqual(ref["source_hash"], source_hash(markdown))
            self.assertLessEqual(len(ref["exact_quote"]), 2000)
        self.assertIn("🧪", result.grounded[0].primary["source_quote"])
        self.assertIn("service.output=*.log", result.grounded[2].primary["source_quote"])
        self.assertIn("^host\\d+$", result.grounded[1].primary["source_quote"])

    @staticmethod
    def _offsets(markdown, ref):
        start = markdown.index(ref["exact_quote"])
        return start, start + len(ref["exact_quote"])

    def test_repeated_phrase_is_ambiguous_not_first_match(self):
        markdown = "# A\nEngineer wajib mencatat detail tiket.\nEngineer wajib mencatat detail tiket."
        result = ground_candidates([candidate("dup", "sec-0", "wajib mencatat detail tiket")], markdown, source_hash(markdown))
        self.assertEqual(result.grounded, [])
        self.assertEqual(result.issues[0].issue_code, "SOURCE_AMBIGUOUS")

    def test_wrong_section_corrected_when_unique(self):
        markdown = "# A\nTeks awal.\n# B\nEngineer wajib merekam aktivitas harian."
        result = ground_candidates([candidate("correct", "sec-0", "wajib merekam aktivitas harian")], markdown,
                                   source_hash(markdown))
        self.assertEqual(result.grounded[0].primary["section_id"], "sec-1")
        self.assertIn("SECTION_CORRECTED", result.grounded[0].warnings)
        self.assertEqual(result.grounded[0].source_refs[0]["grounding"], "SECTION_CORRECTED")

    def test_ellipsis_fragments_and_inherited_list_context(self):
        markdown = ("# Daftar\nEngineer wajib mencatat:\n- Metadata perubahan:\n"
                    "  - status tiket setelah perubahan\n- alasan perubahan dengan rinci.")
        result = ground_candidates([candidate("list", "sec-0", "status tiket ... setelah perubahan")], markdown,
                                   source_hash(markdown))
        self.assertEqual(len(result.grounded), 1)
        self.assertTrue(any(ref["role"] == "CONTEXT" and "wajib mencatat" in ref["exact_quote"]
                            for ref in result.grounded[0].source_refs))

    def test_missing_section_invalid_candidate_does_not_affect_valid_and_large_quote_capped(self):
        markdown = "# A\n" + ("Awalan sintetis dengan banyak keterangan.\n" * 140) + "Engineer wajib menyimpan catatan akhir."
        results = [candidate("bad", "sec-missing", "wajib menyimpan catatan akhir"),
                   candidate("long", "sec-0", "wajib menyimpan catatan akhir")]
        result = ground_candidates(results, markdown, source_hash(markdown))
        self.assertEqual([item.candidate_key for item in result.grounded], ["long"])
        self.assertLessEqual(len(result.grounded[0].primary["source_quote"]), 2000)
        self.assertEqual(result.issues[0].issue_code, "SOURCE_UNVERIFIED")

    def test_hint_with_ellipsis_finds_same_section_order_and_bad_ref_is_reported(self):
        markdown = "# A\nEngineer wajib mencatat semua status tiket dengan alasan jelas."
        hints = [candidate("ellipsis", "sec-0", "wajib mencatat ... dengan alasan jelas"),
                 candidate("short", "sec-0", "status")]
        result = ground_candidates(hints, markdown, source_hash(markdown))
        self.assertEqual([item.candidate_key for item in result.grounded], ["ellipsis"])
        self.assertEqual(result.issues[-1].issue_code, "SOURCE_UNVERIFIED")

    def test_failed_primary_and_support_are_reported_while_next_ref_becomes_primary(self):
        markdown = "# A\nEngineer wajib mencatat status tiket setelah perubahan."
        item = {"candidate_key": "fallback", "source_refs": [
            {"section_id": "sec-0", "anchor_hint": "frasa yang sama sekali tidak ada"},
            {"section_id": "sec-0", "anchor_hint": "wajib mencatat status tiket"},
            {"section_id": "sec-0", "anchor_hint": "petunjuk dukungan yang tidak ditemukan"},
        ]}
        result = ground_candidates([item], markdown, source_hash(markdown))
        self.assertEqual(len(result.grounded), 1)
        self.assertEqual(result.grounded[0].source_refs[0]["role"], "PRIMARY")
        self.assertEqual(result.grounded[0].primary["section_id"], "sec-0")
        self.assertEqual([issue.issue_code for issue in result.issues], ["SOURCE_UNVERIFIED", "SOURCE_UNVERIFIED"])

    def test_quote_window_is_line_bounded_under_2000_and_offset_is_verified(self):
        lines = [f"Baris sintetis {index:02d} " + ("x" * 150) for index in range(16)]
        lines[8] += " Engineer wajib mencatat hasil final."
        markdown = "\n".join(lines)
        unit = SimpleNamespace(text=markdown, start_offset=0, end_offset=len(markdown))
        anchor_offset = markdown.index("wajib mencatat hasil final")
        quote = _quote_for(unit, anchor_offset, markdown)
        self.assertIsNotNone(quote)
        self.assertLessEqual(len(quote["exact_quote"]), 2000)
        self.assertIn("wajib mencatat hasil final", quote["exact_quote"])
        self.assertEqual(markdown[quote["start_offset"]:quote["end_offset"]], quote["exact_quote"])

    def test_offset_mismatch_is_rejected(self):
        unit = SimpleNamespace(text="Engineer wajib mencatat hasil.", start_offset=2,
                               end_offset=2 + len("Engineer wajib mencatat hasil."))
        with self.assertRaisesRegex(ValueError, "offset unit"):
            _quote_for(unit, 5, "!Engineer wajib mencatat hasil.")


if __name__ == "__main__":
    unittest.main()
