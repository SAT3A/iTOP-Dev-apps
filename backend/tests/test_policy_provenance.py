"""Inherited-obligation provenance in the review package (app/policy/v2/provenance.py, service.attach_basis / get_review).
Synthetic document and fake database rows only; the real database is not touched."""
import copy
import json
import sys
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_policy_v2_quality as q  # noqa: E402

from app.policy import service  # noqa: E402
from app.policy.v2.provenance import TEXT_LIMIT, build_basis  # noqa: E402
from app.policy.shared.units import build_inventory  # noqa: E402


def v2_report():
    specs = [q.rule(f"item{n}", k, f"Engineer harus mencatat {q.text_of(k).lower()}", support=[q.INTRO]) for n, k in enumerate(q.ITEMS, 1)]
    mapping = {k: ("REQUIREMENT", "OBLIGATION") for k in q.ITEMS}
    pipe, client, result = q.go({"ClassifyOutput": q.classify(mapping), "ExtractOutput": q.extract(specs)})
    return result.report, {r.primary_keys[0]: r.key for r in pipe.extract.rules}


REPORT, KEY_OF = v2_report()


class BuildBasisTest(unittest.TestCase):
    def test_entries_come_primary_first_then_inherited_nearest_first_with_text_from_the_source(self):
        basis, status = build_basis(q.MD2, REPORT)
        self.assertEqual(status, "ok")
        entries = basis[KEY_OF[q.ITEMS[0]]]
        self.assertEqual(entries[0]["role"], "PRIMARY")
        self.assertEqual(entries[0]["unit"], q.ITEMS[0])
        self.assertEqual(entries[0]["text"], q.text_of(q.ITEMS[0]))              # cut from the source, not from model output
        self.assertEqual(entries[0]["anchor"], q.text_of(q.ITEMS[0]).split("\n")[0][:len(entries[0]["anchor"])])
        inherited = [e for e in entries if e["role"] == "INHERITED"]
        self.assertEqual(inherited[0]["unit"], q.INTRO)
        self.assertEqual((inherited[0]["relation"], inherited[0]["distance"], inherited[0]["cited"]), ("parent_list_intro", 1, True))
        self.assertEqual(inherited[0]["text"], q.text_of(q.INTRO))
        self.assertEqual([e["distance"] for e in inherited], sorted(e["distance"] for e in inherited))
        self.assertIn(entries[0]["line_start"], range(1, 100))
        json.dumps(entries)                                                      # serialisable as is

    def test_text_is_cut_to_the_limit_and_marked(self):
        long_text = "Engineer wajib mencatat " + "pekerjaan harian " * 40
        markdown = f"## A\n\n{long_text}\n"
        inventory = build_inventory(markdown)
        unit = next(u for u in inventory.units if u.kind == "paragraph")
        report = {"manifest": {"manifest_hash": inventory.manifest_hash},
                  "links": [{"rule": "k1", "primary": [{"unit": unit.unit_key, "mode": "exact", "rel": [0, 6],
                                                         "abs": [unit.start_offset, unit.start_offset + 6], "matched": unit.text[:6]}], "support": []}]}
        basis, status = build_basis(markdown, report)
        entry = basis["k1"][0]
        self.assertLessEqual(len(entry["text"]), TEXT_LIMIT)
        self.assertTrue(entry["text_truncated"])
        self.assertTrue(unit.text.startswith(entry["text"]))
        self.assertEqual(entry["anchor"], unit.text[:6])

    def test_a_changed_source_lists_the_units_without_any_text(self):
        basis, status = build_basis(q.MD2.replace("Engineer harus mencatat", "Engineer harus menulis"), REPORT)
        self.assertEqual(status, "source_changed")
        for entries in basis.values():
            for entry in entries:
                self.assertIsNone(entry["text"])
                self.assertIsNone(entry["anchor"])
        self.assertEqual(basis[KEY_OF[q.ITEMS[0]]][0]["unit"], q.ITEMS[0])

    def test_no_v2_data_gives_nothing_and_never_raises(self):
        for report in (None, {}, {"links": []}, {"links": "bukan list"}, {"links": [None, 3, {"rule": 5}]}, [], "x"):
            basis, status = build_basis(q.MD2, report)
            self.assertEqual((basis, status), ({}, "none"), report)
        self.assertEqual(build_basis("", REPORT), ({}, "none"))
        self.assertEqual(build_basis(None, REPORT), ({}, "none"))

    def test_a_missing_manifest_is_treated_as_unverified(self):
        report = copy.deepcopy(REPORT)
        report.pop("manifest")
        basis, status = build_basis(q.MD2, report)
        self.assertEqual(status, "source_changed")
        self.assertIsNone(next(iter(basis.values()))[0]["text"])

    def test_unknown_unit_and_a_tampered_anchor_are_handled_safely(self):
        report = copy.deepcopy(REPORT)
        link = report["links"][0]
        link["primary"][0]["matched"] = "teks yang bukan dari sumber"
        link["support"].append({"unit": "U999999", "role": "INHERITED", "relation": "heading", "distance": 9, "cited": False})
        basis, status = build_basis(q.MD2, report)
        entries = basis[link["rule"]]
        self.assertIsNone(entries[0]["anchor"])                                  # the stored match no longer equals the source slice
        self.assertEqual(entries[0]["text"], q.text_of(link["primary"][0]["unit"]))
        ghost = next(e for e in entries if e["unit"] == "U999999")
        self.assertIsNone(ghost["text"])

    def test_source_text_is_returned_verbatim_never_rendered_or_altered(self):
        markdown = "## A\n\nEngineer wajib mencatat <b>tebal</b> & **miring** `kode` <script>x</script> di tiket.\n"
        inventory = build_inventory(markdown)
        unit = next(u for u in inventory.units if u.kind == "paragraph")
        report = {"manifest": {"manifest_hash": inventory.manifest_hash},
                  "links": [{"rule": "k1", "primary": [{"unit": unit.unit_key, "mode": "exact", "rel": [0, 5],
                                                         "abs": [unit.start_offset, unit.start_offset + 5], "matched": unit.text[:5]}], "support": []}]}
        entry = build_basis(markdown, report)[0]["k1"][0]
        self.assertEqual(entry["text"], unit.text)
        self.assertIn("<script>x</script>", entry["text"])


RUN_ID = 7


class FakeDB:
    """Answers only what attach_basis / get_review ask. `v2` is what compile_runs.validation_report -> 'v2' returns."""

    def __init__(self, rules, v2, markdown=q.MD2, fail=False):
        self.rules, self.v2, self.markdown, self.fail, self.log = rules, v2, markdown, fail, []

    def execute(self, sql, params=None):
        text = " ".join(sql.split())
        self.log.append(text)
        if self.fail and "validation_report -> 'v2'" in text:
            raise RuntimeError("boom")
        rows = []
        if text.startswith("SELECT id, compile_run_id, local_key FROM policy_rules"):
            rows = [{"id": r["id"], "compile_run_id": r["compile_run_id"], "local_key": r["local_key"]} for r in self.rules]
        elif "validation_report -> 'v2'" in text:
            rows = [{"id": RUN_ID, "v2": self.v2}]
        elif "FROM policy_versions v JOIN policies p" in text:
            rows = [{"id": 3, "policy_id": 1, "slug": "x", "policy_title": "T", "lifecycle_status": "IN_REVIEW", "source_markdown": self.markdown}]
        elif text.startswith("SELECT id, status, stage, extractor"):
            rows = [{"id": RUN_ID, "status": "SUCCEEDED", "stage": None, "extractor": "bedrock", "model_id": "m", "prompt_version": "p",
                     "error_summary": None, "created_at": None, "started_at": None, "finished_at": None, "validation_report": {"counts": {}}}]
        elif "FROM policy_rules r WHERE" in text:
            rows = [{"id": r["id"], "rule_id": f"QUA-00{r['id']}", "local_key": r["local_key"], "requirement": "x"} for r in self.rules]
        elif text.startswith("SELECT source_markdown FROM policy_versions"):
            rows = [{"source_markdown": self.markdown}]
        return mock.Mock(fetchone=lambda: rows[0] if rows else None, fetchall=lambda: list(rows))


def rule_rows(run_id=RUN_ID):
    keys = [KEY_OF[k] for k in q.ITEMS]
    rows = [{"id": n, "compile_run_id": run_id, "local_key": key} for n, key in enumerate(keys, 1)]
    rows.append({"id": 4, "compile_run_id": run_id, "local_key": "tidak_ada_di_laporan"})     # key not in the report
    rows.append({"id": 5, "compile_run_id": None, "local_key": "manual_rule"})                 # manual rule: no run
    return rows


class AttachBasisTest(unittest.TestCase):
    def attach(self, v2, **kwargs):
        rows = rule_rows(kwargs.pop("run_id", RUN_ID))
        rules = [{"id": r["id"]} for r in rows]
        service.attach_basis(FakeDB(rows, v2, **kwargs), 3, q.MD2, rules)
        return rules

    def test_rules_are_matched_by_run_and_candidate_key_only(self):
        rules = self.attach(REPORT)
        for rule in rules[:3]:
            self.assertEqual(rule["basis_status"], "ok")
            self.assertEqual(rule["basis"][0]["role"], "PRIMARY")
        self.assertEqual(rules[0]["basis"][0]["unit"], q.ITEMS[0])
        self.assertEqual(rules[1]["basis"][0]["unit"], q.ITEMS[1])
        for rule in rules[3:]:                                                 # unknown key, manual rule
            self.assertEqual((rule["basis"], rule["basis_status"]), ([], "none"))

    def test_a_v1_run_or_a_report_without_links_gives_empty_lists(self):
        for v2 in (None, {}, {"links": []}, {"manifest": {}}):
            for rule in self.attach(v2):
                self.assertEqual((rule["basis"], rule["basis_status"]), ([], "none"), v2)

    def test_a_database_problem_never_breaks_the_review(self):
        rows = rule_rows()
        rules = [{"id": r["id"]} for r in rows]
        with self.assertLogs("app.policy.service", level="ERROR"):                  # the failure is logged, not raised
            service.attach_basis(FakeDB(rows, REPORT, fail=True), 3, q.MD2, rules)
        self.assertTrue(all(r["basis"] == [] and r["basis_status"] == "none" for r in rules))

    def test_no_source_markdown_gives_empty_lists(self):
        rows = rule_rows()
        rules = [{"id": r["id"]} for r in rows]
        service.attach_basis(FakeDB(rows, REPORT), 3, None, rules)
        self.assertTrue(all(r["basis"] == [] for r in rules))

    def test_get_review_adds_basis_and_keeps_the_rest_of_the_shape(self):
        rows = rule_rows()
        db = FakeDB(rows, REPORT)
        with mock.patch.object(service, "open_flags_with_blocking", lambda *a: []):
            review = service.get_review(db, 3)
        self.assertEqual({"version", "run", "flags", "blocking", "rules", "not_requirements", "unresolved", "sections", "uncovered"}, set(review))
        self.assertNotIn("source_markdown", review["version"])                  # the whole source is still not returned
        first = review["rules"][0]
        self.assertEqual(first["basis_status"], "ok")
        self.assertEqual([e["role"] for e in first["basis"]][0], "PRIMARY")
        json.dumps(review["rules"], default=str)

    def test_get_review_for_a_v1_run_has_empty_basis_on_every_rule(self):
        db = FakeDB(rule_rows(), None)
        with mock.patch.object(service, "open_flags_with_blocking", lambda *a: []):
            review = service.get_review(db, 3)
        self.assertTrue(all(r["basis"] == [] and r["basis_status"] == "none" for r in review["rules"]))


if __name__ == "__main__":
    unittest.main()
