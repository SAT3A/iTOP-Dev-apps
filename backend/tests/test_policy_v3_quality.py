import unittest

from app.policy.v3.quality import (_title_without_source_modal, check_obligation_support, check_standalone,
                                 find_duplicates, quality_issues)


def grounded(key, quote, section="sec-0", heading="Aturan", context=""):
    refs = [{"role": "PRIMARY", "section_id": section, "exact_quote": quote, "quote_hash": "hash-" + key}]
    if context:
        refs.append({"role": "CONTEXT", "section_id": section, "exact_quote": context, "quote_hash": "ctx"})
    return {"candidate_key": key, "source_refs": refs, "primary": {"quote_hash": "hash-" + key},
            "section_headings": {section: heading}}


class RuleQualityTests(unittest.TestCase):
    def test_purpose_bullets_and_scope_catalog_do_not_support_must(self):
        purpose = {"candidate_key": "p", "requirement": "Engineer wajib menjaga layanan tetap baik.", "obligation": "MUST"}
        scope = {"candidate_key": "s", "requirement": "Engineer wajib menangani dua belas layanan.", "obligation": "MUST"}
        p_ground = grounded("p", "Tujuan kebijakan:\n- butir satu\n- butir dua\n- butir tiga\n- butir empat\n"
                            "- butir lima\n- butir enam\n- butir tujuh\n- butir delapan\n- butir sembilan\n- butir sepuluh",
                            heading="Tujuan")
        s_ground = grounded("s", "Cakupan layanan: satu, dua, tiga, empat, lima, enam, tujuh, delapan, sembilan, "
                            "sepuluh, sebelas, dua belas.", heading="Ruang lingkup")
        self.assertFalse(check_obligation_support(purpose, p_ground)[0])
        self.assertFalse(check_obligation_support(scope, s_ground)[0])

    def test_numbered_purpose_scope_titles_are_recognized(self):
        for heading in ("1. Tujuan", "2. Scope", "3. Tujuan dan Ruang Lingkup"):
            with self.subTest(heading=heading):
                item = grounded("numbered", "Tidak ada kata kewajiban.", heading=heading)
                self.assertTrue(_title_without_source_modal(item))
        unrelated = grounded("unrelated", "Tidak ada kata kewajiban.",
                             heading="3. Ticket sebagai Single Source of Truth")
        self.assertFalse(_title_without_source_modal(unrelated))

    def test_inherited_intro_supports_obligation(self):
        item = {"candidate_key": "nested", "requirement": "Engineer wajib mencatat status tiket.", "obligation": "MUST"}
        evidence = grounded("nested", "status tiket setelah perubahan", context="Engineer wajib mencatat:")
        self.assertTrue(check_obligation_support(item, evidence)[0])

    def test_truncated_requirement_is_not_standalone(self):
        self.assertFalse(check_standalone("Engineer wajib mencatat dengan:")[0])
        self.assertFalse(check_standalone("Engineer wajib mencatat")[0])
        self.assertTrue(check_standalone("Engineer wajib mencatat status tiket.")[0])

    def test_polarity_reversal_is_unsupported(self):
        item = {"candidate_key": "reverse", "requirement": "Engineer wajib menghapus catatan.", "obligation": "MUST"}
        evidence = grounded("reverse", "Engineer tidak boleh menghapus catatan.")
        ok, reason = check_obligation_support(item, evidence)
        self.assertFalse(ok)
        self.assertIn("dibalik", reason)

    def test_duplicates_are_reported_not_removed(self):
        candidates = [
            {"candidate_key": "a", "requirement": "Engineer wajib mencatat status.", "obligation": "MUST"},
            {"candidate_key": "b", "requirement": " engineer wajib mencatat status. ", "obligation": "MUST"},
        ]
        findings = find_duplicates(candidates, [grounded("a", "wajib mencatat status"), grounded("b", "wajib mencatat status")])
        self.assertEqual(findings[0].candidate_key, "b")
        self.assertEqual(findings[0].issue_code, "DUPLICATE_CANDIDATE")
        self.assertEqual(len(candidates), 2)

    def test_quality_issues_keep_candidates_and_have_required_codes(self):
        candidates = [{"candidate_key": "kept", "requirement": "Engineer wajib mencatat dengan:", "obligation": "MUST"}]
        findings = quality_issues(candidates, [grounded("kept", "Tidak ada kewajiban eksplisit.")])
        self.assertEqual({item.issue_code for item in findings}, {"NOT_STANDALONE", "OBLIGATION_UNSUPPORTED"})
        self.assertEqual(len(candidates), 1)


if __name__ == "__main__":
    unittest.main()
