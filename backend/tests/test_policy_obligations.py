"""Modal classes (app/policy/shared/obligations.py) and their use in UNSUPPORTED_OBLIGATION. Synthetic text only."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import v2_support  # noqa: E402,F401

from app.policy.shared.obligations import CLASS_WORDS, added_obligation, modal_classes  # noqa: E402
from app.policy.shared.units import build_inventory, has_obligation_cue  # noqa: E402
from app.policy.v2.units_check import check_extract  # noqa: E402
from app.policy.shared.batching import build_batch  # noqa: E402


def verdict(requirement, *sources):
    problem = added_obligation(requirement, list(sources))
    return problem[0] if problem else None


class ClassesTest(unittest.TestCase):
    def test_every_word_of_the_brief_is_in_its_class(self):
        expected = {
            "REQUIRE": ["harus", "wajib", "perlu", "mesti", "diharuskan", "diwajibkan", "must", "shall", "required", "is required to"],
            "PROHIBIT": ["dilarang", "tidak boleh", "jangan", "tidak diperkenankan", "must not", "shall not", "prohibited"],
            "ADVISE": ["sebaiknya", "disarankan", "should"], "OPTIONAL": ["boleh", "dapat", "may"]}
        for name, words in expected.items():
            for word in words:
                self.assertIn(name, modal_classes(f"Engineer {word} mencatat"), word)
                self.assertIn(word, CLASS_WORDS[name])

    def test_whole_words_only_and_case_is_ignored_for_matching_only(self):
        for text in ("harusnya begitu", "perlunya waktu", "mayor", "shallow", "mustard", "bolehkah", "kedapatan", "jangankan"):
            self.assertEqual(modal_classes(text), set(), text)
        self.assertEqual(modal_classes("Engineer WAJIB mencatat"), {"REQUIRE"})
        self.assertEqual(modal_classes("Data Must Not dibagikan"), {"PROHIBIT"})
        self.assertEqual(modal_classes("diharuskan"), {"REQUIRE"})               # its own entry, not a match of "harus"
        self.assertEqual(modal_classes("tidak\nboleh"), {"PROHIBIT"})             # whitespace inside a phrase may be a line break

    def test_longest_phrase_wins(self):
        self.assertEqual(modal_classes("tidak boleh dibagikan"), {"PROHIBIT"})     # not also "boleh"
        self.assertEqual(modal_classes("tidak wajib diisi"), {"OPTIONAL"})          # a negated duty is not a duty
        self.assertEqual(modal_classes("hanya boleh oleh admin"), {"RESTRICT"})
        self.assertEqual(modal_classes("is required to log"), {"REQUIRE"})

    def test_the_text_is_not_normalised_or_altered(self):
        text = "Wajib \u00e9"
        modal_classes(text)
        self.assertEqual(text, "Wajib \u00e9")


class AcceptedTest(unittest.TestCase):
    def test_a_synonym_of_the_same_class_is_accepted(self):
        pairs = [("wajib", "harus"), ("harus", "wajib"), ("perlu", "harus"), ("mesti", "wajib"), ("diharuskan", "harus"),
                 ("diwajibkan", "wajib"), ("must", "harus"), ("shall", "must"), ("is required to", "wajib"), ("wajib", "must"),
                 ("dilarang", "tidak boleh"), ("jangan", "dilarang"), ("must not", "dilarang"), ("shall not", "tidak diperkenankan"),
                 ("tidak boleh", "must not"), ("prohibited", "jangan")]
        for source, wanted in pairs:
            self.assertIsNone(verdict(f"Engineer {wanted} mencatat hasil kerja", f"Setiap engineer {source} mencatat hasil kerja"),
                              (source, wanted))

    def test_the_same_or_a_weaker_class_than_the_source_is_accepted(self):
        for source, wanted in (("wajib", "sebaiknya"), ("wajib", "disarankan"), ("sebaiknya", "should"), ("dilarang", "tidak boleh"),
                               ("wajib", "dapat")):
            self.assertIsNone(verdict(f"Engineer {wanted} mencatat", f"Engineer {source} mencatat"), (source, wanted))

    def test_restrict_satisfies_both_polarities_and_prohibit_satisfies_restrict(self):
        self.assertIsNone(verdict("Status ini harus dipakai hati-hati", "Status ini hanya boleh dipakai jika menunggu"))
        self.assertIsNone(verdict("Status ini tidak boleh dipakai sembarangan", "Status ini hanya boleh dipakai jika menunggu"))
        self.assertIsNone(verdict("Status ini hanya boleh dipakai jika menunggu", "Status ini dilarang dipakai sembarangan"))

    def test_requirements_without_a_policed_word_are_never_refused_here(self):
        self.assertIsNone(verdict("Ticket memiliki informasi yang jelas", "Ticket memiliki informasi yang jelas"))     # no modal anywhere
        self.assertIsNone(verdict("Ticket memiliki informasi yang jelas", "Ticket harus jelas"))
        self.assertIsNone(verdict("Ticket dapat dilanjutkan engineer lain", "Ticket memiliki informasi"))               # OPTIONAL is not policed
        self.assertIsNone(verdict("Ticket tidak wajib memiliki lampiran", "Ticket memiliki informasi"))                 # a negated duty adds none
        self.assertIsNone(verdict("Ticket harus dapat dipahami", "Ticket wajib dapat dipahami engineer lain"))

    def test_the_source_chain_texts_are_all_considered(self):
        self.assertIsNone(verdict("Engineer harus mencatat investigasi awal", "Investigasi awal", "Engineer wajib mencatat hal berikut:"))


class RefusedTest(unittest.TestCase):
    def test_a_class_stronger_than_the_source_is_refused(self):
        for source, wanted in (("sebaiknya", "harus"), ("should", "must"), ("disarankan", "wajib"), ("boleh", "harus"), ("dapat", "wajib"),
                               ("tidak wajib", "wajib"), ("sebaiknya", "dilarang")):
            reason = verdict(f"Engineer {wanted} mencatat", f"Engineer {source} mencatat")
            self.assertIn(reason, ("STRONGER", "POLARITY"), (source, wanted))
        self.assertEqual(verdict("Engineer harus mencatat", "Engineer sebaiknya mencatat"), "STRONGER")
        self.assertEqual(verdict("Engineer wajib mencatat", "Engineer boleh mencatat"), "STRONGER")

    def test_negation_and_prohibition_must_agree_with_the_source(self):
        self.assertEqual(verdict("Engineer harus berbagi password", "Engineer dilarang berbagi password"), "POLARITY")
        self.assertEqual(verdict("Engineer dilarang menutup ticket", "Engineer wajib menutup ticket"), "POLARITY")
        self.assertEqual(verdict("Engineer tidak boleh menutup ticket", "Engineer harus menutup ticket"), "POLARITY")
        self.assertEqual(verdict("Engineer wajib berbagi password", "Engineer must not berbagi password"), "POLARITY")
        self.assertEqual(verdict("Engineer sebaiknya menutup ticket", "Engineer jangan menutup ticket"), "POLARITY")

    def test_no_obligation_word_in_the_sources_at_all_refuses_an_added_duty(self):
        self.assertEqual(verdict("Ticket harus memiliki informasi yang jelas", "Ticket memiliki informasi yang jelas"), "NO_SOURCE_MODAL")
        self.assertEqual(verdict("Ticket sebaiknya jelas", "Ticket jelas", "Ketentuan umum"), "NO_SOURCE_MODAL")

    def test_restrict_in_the_requirement_needs_a_restricting_source(self):
        self.assertEqual(verdict("Status hanya boleh dipakai jika menunggu", "Status wajib dipakai jika menunggu"), "STRONGER")


def md(*lines):
    return "## Bagian\n\n" + "\n\n".join(lines) + "\n"


def extraction(markdown, unit_fragment, requirement, support_fragment=None):
    inventory = build_inventory(markdown)
    unit = next(u for u in inventory.units if unit_fragment in u.text)
    support = [next(u for u in inventory.units if support_fragment in u.text).unit_key] if support_fragment else []
    raw = {"local_key": "r1", "primary": [{"unit_id": unit.unit_key, "anchor": " ".join(unit.text.split()[:4])}],
           "support_unit_ids": support, "requirement": requirement, "obligation": "MUST", "subject": "TICKET_STATE",
           "scope_text": "", "exception_text": ""}
    return check_extract([raw], [], build_batch(inventory, "EXTRACT", 1, [unit]), inventory, set())


class InheritedChainTest(unittest.TestCase):
    ITEMS = "- Investigasi awal pekerjaan\n- Hasil akhir pekerjaan"

    def test_a_duty_inherited_from_the_introduction_is_accepted_in_an_equivalent_word(self):
        text = md("Engineer wajib mencatat hal berikut:\n\n" + self.ITEMS)
        result = extraction(text, "Investigasi awal", "Engineer harus mencatat investigasi awal pekerjaan", "wajib mencatat")
        self.assertEqual(result.errors, [])
        self.assertEqual(len(result.rules), 1)

    def test_the_same_inherited_duty_is_refused_when_the_model_makes_it_stronger(self):
        text = md("Engineer sebaiknya mencatat hal berikut:\n\n" + self.ITEMS)
        result = extraction(text, "Investigasi awal", "Engineer harus mencatat investigasi awal pekerjaan", "sebaiknya mencatat")
        self.assertEqual(result.rules, [])
        self.assertEqual(result.errors[0].code, "UNSUPPORTED_OBLIGATION")
        self.assertIn("lebih kuat", result.errors[0].message)

    def test_a_prohibiting_unit_does_not_become_a_positive_duty(self):
        result = extraction(md("Password dilarang ditulis di journal maupun komentar tiket."), "Password", "Password wajib ditulis di journal")
        self.assertEqual(result.rules, [])
        self.assertIn("dibalik", result.errors[0].message)

    def test_a_heading_that_carries_the_duty_counts(self):
        text = "## Engineer wajib mencatat\n\nInvestigasi awal pekerjaan harian dan hasilnya.\n"
        result = extraction(text, "Investigasi awal", "Engineer harus mencatat investigasi awal pekerjaan harian")
        self.assertEqual(result.errors, [])

    def test_a_requirement_without_any_modal_passes_even_with_no_modal_in_the_chain(self):
        result = extraction(md("Ticket memiliki informasi yang jelas dan konsisten."), "Ticket memiliki",
                            "Ticket memiliki informasi yang jelas dan konsisten")
        self.assertEqual(result.errors, [])


class SafeguardIsUntouchedTest(unittest.TestCase):
    def test_the_cue_heuristic_of_the_pipeline_did_not_gain_words(self):
        self.assertFalse(has_obligation_cue("Engineer perlu mencatat"))
        self.assertFalse(has_obligation_cue("Engineer mesti mencatat"))
        self.assertFalse(has_obligation_cue("Ticket dapat dilanjutkan"))
        self.assertFalse(has_obligation_cue("Engineer may log"))
        self.assertTrue(has_obligation_cue("Engineer wajib mencatat"))


if __name__ == "__main__":
    unittest.main()
