"""app.cli.compare_sme with a synthetic CSV and a synthetic context: no real labels, no SOP text."""
import csv
import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app.cli.compare_sme as compare_sme  # noqa: E402

UNITS = {
    "U000001": {"group": "A", "model_label": "CONTEXT", "model_reason": "SCOPE", "has_rule": False, "has_finding": True},
    "U000002": {"group": "A", "model_label": "CONTEXT", "model_reason": "DEFINITION", "has_rule": False, "has_finding": True},
    "U000003": {"group": "D", "model_label": "CONTEXT", "model_reason": "OTHER", "has_rule": False, "has_finding": False},
    "U000004": {"group": "D", "model_label": "NON_REQUIREMENT", "model_reason": "OTHER", "has_rule": False, "has_finding": False},
    "U000005": {"group": "C", "model_label": "REQUIREMENT", "model_reason": "OBLIGATION", "has_rule": True, "has_finding": False},
    "U000006": {"group": "C", "model_label": "REQUIREMENT", "model_reason": "OBLIGATION", "has_rule": True, "has_finding": False},
    "U000007": {"group": "B", "model_label": "REQUIREMENT", "model_reason": "OBLIGATION", "has_rule": True, "has_finding": False},
}
CONTEXT = {"units": UNITS, "omission_unsupported_findings_new_rules": {"count": 5, "by_code": {"INVALID_ITEM": 5}}}


def write_csv(path, labels):
    with open(path, "w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=compare_sme.COLUMNS)
        writer.writeheader()
        for key in UNITS:
            writer.writerow({**{c: "" for c in compare_sme.COLUMNS}, "unit_key": key, "kelompok": UNITS[key]["group"], **labels.get(key, {})})


class CompareTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.csv = Path(self.dir.name) / "labels.csv"
        self.context = Path(self.dir.name) / "context.json"
        self.context.write_text(json.dumps(CONTEXT), encoding="utf-8")

    def run_main(self, *extra):
        buffer = io.StringIO()
        with redirect_stdout(buffer):
            code = compare_sme.main(["--csv", str(self.csv), "--context", str(self.context), *extra])
        return code, buffer.getvalue()

    def test_an_unfilled_template_makes_no_claim_and_prints_no_number(self):
        write_csv(self.csv, {})
        code, output = self.run_main()
        self.assertEqual(code, 0)
        self.assertIn("BELUM ADA LABEL SME: tidak ada klaim", output)
        self.assertNotRegex(output, r"\d")

    def test_metrics_on_a_synthetic_labelling(self):
        labels = {
            "U000001": {"label_sme": "OBLIGATION", "omission_benar": "YA"},        # a finding that was right
            "U000002": {"label_sme": "CONTEXT", "omission_benar": "TIDAK"},        # a finding that was wrong
            "U000003": {"label_sme": "OBLIGATION", "kewajiban_terlewat": "YA"},    # missed: no rule, no finding
            "U000004": {"label_sme": "SCOPE"},
            "U000005": {"label_sme": "OBLIGATION", "rule_benar": "YA", "atomic_ok": "YA", "requirement_mandiri": "YA"},
            "U000006": {"label_sme": "PURPOSE", "rule_benar": "TIDAK", "atomic_ok": "NA", "requirement_mandiri": "TIDAK"},
            "U000007": {"label_sme": "OBLIGATION", "rule_benar": "YA", "atomic_ok": "TIDAK", "requirement_mandiri": "YA"},
        }
        write_csv(self.csv, labels)
        rows = compare_sme.read_rows(self.csv)
        result = compare_sme.compute(rows, UNITS)
        self.assertEqual(result["unit_berlabel"], 7)
        self.assertEqual(result["omission_precision"], {"ya": 1, "dari": 2, "nilai": 0.5})
        self.assertEqual(result["omission_recall_sampel"], {"ya": 1, "dari": 2, "nilai": 0.5})        # U1 caught, U3 missed
        self.assertEqual(result["kewajiban_nyata_terlewat"]["unit"], ["U000003"])
        self.assertEqual(result["rule_precision"], {"ya": 2, "dari": 3, "nilai": 0.667})
        self.assertEqual(result["atomicity"], {"ya": 1, "dari": 2, "nilai": 0.5})                       # NA is not counted
        self.assertEqual(result["requirement_mandiri"], {"ya": 2, "dari": 3, "nilai": 0.667})
        fp, fn = result["klasifikasi"]["false_positive"], result["klasifikasi"]["false_negative"]
        self.assertEqual((fp["jumlah"], fp["per_label_sme"]), (1, {"PURPOSE": 1}))
        self.assertEqual(fn["jumlah"], 2)                                                              # U1 and U3 are obligations the model did not label so
        self.assertEqual(fn["unit"], ["U000001", "U000003"])
        self.assertEqual(result["ditandai_sme_terlewat"], 1)
        code, output = self.run_main()
        self.assertEqual(code, 0)
        self.assertIn("omission_precision: 1/2 = 0.5", output)
        self.assertIn("kewajiban nyata terlewat", output)
        self.assertIn("'count': 5", output)
        self.assertIn("bukan akurasi compiler", output)

    def test_partial_labelling_only_counts_what_is_answered(self):
        write_csv(self.csv, {"U000005": {"label_sme": "OBLIGATION", "rule_benar": "YA"}})
        result = compare_sme.compute(compare_sme.read_rows(self.csv), UNITS)
        self.assertEqual(result["unit_berlabel"], 1)
        self.assertEqual(result["rule_precision"], {"ya": 1, "dari": 1, "nilai": 1.0})
        self.assertEqual(result["atomicity"]["nilai"], None)                                           # no denominator, no number
        self.assertIsNone(result["omission_recall_sampel"]["nilai"])

    def test_bad_values_unknown_and_duplicate_units_are_reported_not_computed(self):
        write_csv(self.csv, {"U000001": {"label_sme": "MUNGKIN"}, "U000002": {"label_sme": "OBLIGATION", "rule_benar": "MAYBE"}})
        with open(self.csv, "a", encoding="utf-8", newline="") as handle:
            csv.writer(handle).writerow(["U999999", "X", "OBLIGATION", "", "", "", "", "", ""])
            csv.writer(handle).writerow(["U000001", "A", "OBLIGATION", "", "", "", "", "", ""])
        code, output = self.run_main()
        self.assertEqual(code, 2)
        for phrase in ("MUNGKIN", "MAYBE", "U999999", "dobel"):
            self.assertIn(phrase, output)

    def test_report_file_supplies_the_unsupported_finding_count(self):
        write_csv(self.csv, {"U000005": {"label_sme": "OBLIGATION"}})
        report = Path(self.dir.name) / "report.json"
        report.write_text(json.dumps({"v2": {"metrics": {"omission_unsupported_findings": {"count": 2, "by_code": {"ANCHOR_AMBIGUOUS": 2}}}}}),
                          encoding="utf-8")
        code, output = self.run_main("--report", str(report))
        self.assertEqual(code, 0)
        self.assertIn("'count': 2", output)
        self.assertIn("report.json", output)

    def test_the_script_never_writes(self):
        write_csv(self.csv, {})
        before = {p.name: p.read_bytes() for p in Path(self.dir.name).iterdir()}
        self.run_main()
        self.assertEqual(before, {p.name: p.read_bytes() for p in Path(self.dir.name).iterdir()})


if __name__ == "__main__":
    unittest.main()
