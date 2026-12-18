"""app.cli.diagnose_compile helpers: the report ledger is final and limited to the replay scope. Offline; no pipeline behaviour changes."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from v2_support import INV, OfflineV2Client, SRC, default_classify, key_of, pipeline  # noqa: E402

import app.cli.diagnose_compile as diag  # noqa: E402

B = key_of("Jangan menulis password")                                      # a cue unit in sec-3
SCOPE = {u.unit_key for u in INV.units if u.section_id in ("sec-3",)}


def lenient(payload):
    answer = default_classify(payload)
    for item in answer["items"]:
        if item["unit_id"] == B:
            item.update(label="NON_REQUIREMENT", reason_code="OTHER")
    return answer


class FinalViewTest(unittest.TestCase):
    def setUp(self):
        self.pipe, self.client = pipeline(OfflineV2Client({"ClassifyOutput": lenient}))
        self.stages = self.pipe.execute(SRC, "all", SCOPE)

    def test_the_view_applies_omission_and_finalisation_to_a_copy_only(self):
        ledger, finalized = diag.final_view(self.pipe, self.stages, SCOPE)
        self.assertTrue(finalized)
        self.assertEqual(ledger.entries[B].state, "UNRESOLVED")                    # the omission finding disagreed with the label
        self.assertEqual(self.pipe.ledger.entries[B].state, "NON_REQUIREMENT_PROPOSED")   # the pipeline's own ledger is untouched

    def test_counts_cover_the_scope_only(self):
        ledger, _ = diag.final_view(self.pipe, self.stages, SCOPE)
        counts, entries = diag.scoped_counts(ledger, SCOPE)
        self.assertEqual(set(entries), SCOPE)
        self.assertEqual(counts["inventory"], len(SCOPE))
        self.assertEqual(sum(counts["by_state"].values()), len(SCOPE))
        self.assertLess(counts["inventory"], len(INV.units))
        full, _ = diag.scoped_counts(ledger, None)
        self.assertEqual(full["inventory"], len(INV.units))
        self.assertEqual(full["by_state"]["UNCLASSIFIED"], sum(1 for u in INV.targets() if u.unit_key not in SCOPE))

    def test_a_partial_run_is_marked_not_final(self):
        pipe, _ = pipeline()
        stages = pipe.execute(SRC, "classify", SCOPE)
        ledger, finalized = diag.final_view(pipe, stages, SCOPE)
        self.assertFalse(finalized)
        self.assertEqual(ledger.entries[B].state, pipe.ledger.entries[B].state)

    def test_the_replay_scope_helpers(self):
        self.assertEqual(diag.parse_units_spec(INV, "sec-3"), SCOPE)
        self.assertIn(INV.units[0].unit_key, diag.parse_units_spec(INV, "U000001..U000003"))


if __name__ == "__main__":
    unittest.main()
