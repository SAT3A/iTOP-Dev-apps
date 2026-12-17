"""Obligation guard: sentences with an obligation word that were declared 'not a requirement' go to a human."""
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.policy.shared.assemble import GUARD_LIMIT, OBLIGATION_WORDS, build_plan  # noqa: E402
from app.policy.shared.contract import CompileOutput  # noqa: E402
from app.policy.legacy.source_check import validate_compile_output  # noqa: E402

DOC = """## 1. Satu

Tujuan dokumen ini adalah mengatur ticket.

Namun, hasil komunikasi harus dicatat kembali di ticket.

Jangan hanya menyimpan approval di WhatsApp.

Setiap aktivitas harus mengikuti alur kerja.
"""


def output(reasons):
    quotes = ["Tujuan dokumen ini adalah mengatur ticket.", "Namun, hasil komunikasi harus dicatat kembali di ticket.",
              "Jangan hanya menyimpan approval di WhatsApp.", "Setiap aktivitas harus mengikuti alur kerja."]
    return CompileOutput.model_validate({"schema_version": "1.0", "unresolved": [], "sections": [{
        "section_id": "sec-0", "disposition": "NOT_REQUIREMENT", "rules": [],
        "not_requirements": [{"reason": reason, "quote": quote, "duplicate_of": None}
                             for reason, quote in zip(reasons, quotes)]}]})


def plan_for(reasons):
    result = output(reasons)
    check = validate_compile_output(DOC, result)
    return build_plan(DOC, result, check, "TST", [])


class GuardTest(unittest.TestCase):
    def test_words(self):
        for text in ("harus dicatat", "Jangan lakukan", "wajib ada", "tidak boleh", "Sebaiknya begitu"):
            self.assertTrue(OBLIGATION_WORDS.search(text), text)
        for text in ("Tujuan dokumen", "hasil akhir", "berharap saja"):
            self.assertFalse(OBLIGATION_WORDS.search(text), text)

    def test_obligation_sentences_declared_not_requirements_become_unresolved_items(self):
        plan = plan_for(["INTRODUCTION", "INTRODUCTION", "OTHER", "DEFINITION"])
        guard = [u for u in plan.unresolved if u["origin"] == "VALIDATE"]
        self.assertEqual(len(guard), 3)                       # the first sentence has no obligation word
        self.assertTrue(all(u["kind"] == "AMBIGUITY" and u["quote"] for u in guard))
        self.assertIn("INTRODUCTION", guard[0]["description"])
        self.assertEqual({u["section_id"] for u in guard}, {"sec-0"})

    def test_examples_and_deliberate_not_auditable_are_not_flagged(self):
        plan = plan_for(["INTRODUCTION", "NOT_AUDITABLE", "EXAMPLE", "NOT_AUDITABLE"])
        self.assertEqual([u for u in plan.unresolved if u["origin"] == "VALIDATE"], [])

    def test_the_guard_is_capped(self):
        lines = [f"Ketentuan nomor {i} harus dipenuhi." for i in range(GUARD_LIMIT + 7)]
        doc = "## 1. Satu\n\n" + "\n\n".join(lines) + "\n"
        data = {"schema_version": "1.0", "unresolved": [], "sections": [{
            "section_id": "sec-0", "disposition": "NOT_REQUIREMENT", "rules": [],
            "not_requirements": [{"reason": "OTHER", "quote": line, "duplicate_of": None} for line in lines]}]}
        result = CompileOutput.model_validate(data)
        plan = build_plan(doc, result, validate_compile_output(doc, result), "TST", [])
        guard = [u for u in plan.unresolved if u["origin"] == "VALIDATE"]
        self.assertEqual(len(guard), GUARD_LIMIT + 1)
        self.assertIn("7 kalimat", guard[-1]["description"])


if __name__ == "__main__":
    unittest.main()
