"""Per-item validation (app/policy/v2/units_check.py) and unit/token batching (app/policy/shared/batching.py). Offline."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from v2_support import INV, batch_for, key_of  # noqa: E402

from app.policy.v2.units_check import (  # noqa: E402
    ANCHOR_MAX_CHARS, KEY_LIMIT, AcceptedRule, AnchorLink, anchor_error, normalize_key, check_classify, check_enrich, check_extract, check_omission_items,
)
from app.policy.shared.batching import (  # noqa: E402
    build_batch, estimate_tokens, make_batches, restrict_batch, split_batch, unit_tokens,
)
from app.policy.v2.wire import EXAMPLES  # noqa: E402

A = key_of("Setiap aktivitas")                      # a target with a cue (section sec-3)
B = key_of("Jangan menulis password")               # a target in a callout (sec-3)
C = key_of("Wajib menyebut alasan")                 # a table row (sec-4)
HEADER = key_of("| Status | Aturan |")               # context only for the table rows
OUTSIDE = key_of("Penutup")                         # a heading far away


def rule(key="r1", primary=None, support=(), **extra):
    primary = primary if primary is not None else [{"unit_id": A, "anchor": "dicatat di tiket"}]
    return {"local_key": key, "primary": primary, "support_unit_ids": list(support), "requirement": "Aktivitas wajib dicatat",
            "obligation": "MUST", "subject": "JOURNAL_ENTRY", "scope_text": "", "exception_text": "", **extra}


def classify_item(unit, label="REQUIREMENT", reason="OBLIGATION"):
    return {"unit_id": unit, "label": label, "reason_code": reason}


class AnchorTest(unittest.TestCase):
    unit = INV.get(A)

    def test_markdown_markup_is_ignored_when_matching(self):
        # the unit is "Setiap aktivitas **wajib** dicatat ...": the rendered words match, and so does the raw text
        self.assertEqual(anchor_error("wajib dicatat di tiket", self.unit)[0], "markdown")
        self.assertEqual(anchor_error("**wajib** dicatat di tiket", self.unit)[0], "exact")

    def test_exact_whitespace_and_failures(self):
        self.assertEqual(anchor_error("**wajib** dicatat di tiket", self.unit), ("exact", None))
        self.assertEqual(anchor_error("dicatat   di\ntiket", self.unit)[0], "whitespace")
        self.assertIsNone(anchor_error("tidak ada di unit ini", self.unit)[0])
        self.assertIn("tidak ditemukan", anchor_error("tidak ada di unit ini", self.unit)[1])
        self.assertIn("pendek", anchor_error("  ", self.unit)[1])
        self.assertIn("pendek", anchor_error("wajib", self.unit)[1])
        self.assertIn("pendek", anchor_error("a", self.unit)[1])
        too_long = "Setiap " * (ANCHOR_MAX_CHARS // 6)
        self.assertIn("karakter", anchor_error(too_long, self.unit)[1])
        self.assertEqual(anchor_error(self.unit.text, self.unit)[1], None)          # the whole unit is always allowed, any word count

    def test_a_joined_anchor_from_two_units_is_not_accepted(self):
        joined = "dicatat di tiket pada hari yang sama Jangan menulis password"
        self.assertIsNone(anchor_error(joined, self.unit)[0])


class ClassifyCheckTest(unittest.TestCase):
    def test_valid_items_are_kept_and_bad_ones_rejected_individually(self):
        batch = batch_for([A, B, C], "CLASSIFY")
        raw = [classify_item(A), classify_item("U999999"), classify_item(OUTSIDE),
               {"unit_id": B, "label": "MAYBE", "reason_code": "OTHER"}, "not an object", classify_item(HEADER)]
        result = check_classify(raw, batch, INV)
        self.assertEqual(list(result.accepted), [A])
        self.assertEqual(sorted(e.code for e in result.errors),
                         ["INVALID_ITEM", "INVALID_ITEM", "NOT_A_TARGET", "OUT_OF_BATCH", "UNKNOWN_UNIT"])
        self.assertEqual(sorted(result.missing), sorted([B, C]))          # a target never disappears silently
        self.assertEqual(sorted(result.retry_keys), sorted([B, C]))

    def test_identical_duplicate_is_ignored_and_conflicting_duplicate_becomes_uncertain(self):
        batch = batch_for([A, B], "CLASSIFY")
        result = check_classify([classify_item(A), classify_item(A), classify_item(B),
                                 classify_item(B, "NON_REQUIREMENT", "OTHER")], batch, INV)
        self.assertEqual(result.accepted[A][0].value, "REQUIREMENT")
        self.assertEqual(result.accepted[B][0].value, "UNCERTAIN")
        self.assertEqual(result.conflicts, [B])
        self.assertEqual(result.missing, [])

    def test_unit_of_another_batch_is_rejected(self):
        batch = batch_for([A], "CLASSIFY")
        result = check_classify([classify_item(C)], batch, INV)
        self.assertEqual(result.errors[0].code, "OUT_OF_BATCH")
        self.assertEqual(result.missing, [A])


class ExtractCheckTest(unittest.TestCase):
    def check(self, rules, unresolved=(), keys=(A, B), taken=None):
        return check_extract(rules, list(unresolved), batch_for(list(keys)), INV, taken if taken is not None else set())

    def test_valid_rule_materializes_the_global_key_not_the_model_key(self):
        result = self.check([rule("r1"), rule("r1", [{"unit_id": B, "anchor": "menulis password"}])])
        self.assertEqual(len(result.rules), 1)                        # the second r1 is a duplicate key
        self.assertTrue(result.rules[0].key.startswith("sec3_r1"))
        self.assertEqual(result.errors[0].code, "DUPLICATE_KEY")

    def test_bad_anchor_rejects_only_that_rule(self):
        good, bad = rule("r1"), rule("r2", [{"unit_id": B, "anchor": "kata yang tidak ada"}])
        result = self.check([good, bad])
        self.assertEqual([r.model_key for r in result.rules], ["r1"])
        self.assertEqual(result.anchors_rejected, 1)
        self.assertEqual(result.rejected_rules, 1)
        self.assertEqual(result.errors[0].code, "ANCHOR_NOT_FOUND")
        self.assertEqual(result.retry_keys, [B])                      # only the failed unit is asked again

    def test_unknown_out_of_batch_and_context_only_primary_are_rejected(self):
        for unit, code in (("U999999", "UNKNOWN_UNIT"), (OUTSIDE, "OUT_OF_BATCH")):
            result = self.check([rule("r1", [{"unit_id": unit, "anchor": "judul"}])])
            self.assertEqual(result.rules, [], unit)
            self.assertEqual(result.errors[0].code, code, unit)
        batch = batch_for([C])
        self.assertIn(HEADER, batch.context_keys)
        context_only = check_extract([rule("r1", [{"unit_id": HEADER, "anchor": "Status"}])], [], batch, INV, set())
        self.assertEqual(context_only.errors[0].code, "NOT_A_TARGET")
        self.assertEqual(context_only.rules, [])

    def test_duplicate_primary_unit_in_one_rule_is_rejected(self):
        result = self.check([rule("r1", [{"unit_id": A, "anchor": "dicatat di tiket"}, {"unit_id": A, "anchor": "pada hari yang sama"}])])
        self.assertEqual(result.errors[0].code, "DUPLICATE_UNIT")
        self.assertEqual(result.rules, [])

    def test_support_may_be_context_but_must_be_known_and_in_batch(self):
        batch = batch_for([A])
        context_key = batch.context_keys[0]
        result = check_extract([rule("r1", support=[context_key])], [], batch, INV, set())
        self.assertEqual(result.rules[0].support, (context_key,))
        for bad in ("U999999", OUTSIDE):
            self.assertEqual(check_extract([rule("r1", support=[bad])], [], batch, INV, set()).rules, [])

    def test_one_unit_two_obligations_gives_two_rules(self):
        two = [rule("r1", [{"unit_id": A, "anchor": "dicatat di tiket"}]),
               rule("r2", [{"unit_id": A, "anchor": "pada hari yang sama"}], requirement="Pencatatan dilakukan pada hari yang sama")]
        result = self.check(two, keys=(A,))
        self.assertEqual(len(result.rules), 2)
        self.assertEqual(result.retry_keys, [])

    def test_non_contiguous_sources_keep_their_own_anchors(self):
        result = self.check([rule("r1", [{"unit_id": A, "anchor": "dicatat di tiket"}, {"unit_id": C, "anchor": "Wajib menyebut"}])], keys=(A, C))
        self.assertEqual(result.rules[0].primary_keys, (A, C))
        self.assertEqual([link.anchor for link in result.rules[0].primary], ["dicatat di tiket", "Wajib menyebut"])

    def test_every_target_must_be_referenced_or_it_is_retried(self):
        result = self.check([rule("r1")], keys=(A, B))
        self.assertEqual(result.unreferenced, [B])
        self.assertEqual(result.retry_keys, [B])
        unresolved = [{"unit_ids": [B], "kind": "AMBIGUITY", "description": "Tidak jelas"}]
        self.assertEqual(self.check([rule("r1")], unresolved, keys=(A, B)).retry_keys, [])

    def test_unresolved_item_with_unknown_unit_is_rejected_alone(self):
        unresolved = [{"unit_ids": ["U999999"], "kind": "AMBIGUITY", "description": "x y z"},
                      {"unit_ids": [B], "kind": "AMBIGUITY", "description": "Tidak jelas"}]
        result = self.check([rule("r1")], unresolved)
        self.assertEqual(len(result.unresolved), 1)
        self.assertEqual(result.errors[0].code, "UNKNOWN_UNIT")

    def test_invalid_item_shapes_do_not_crash(self):
        result = self.check([None, "x", {"local_key": "r1"}, rule("r2")])
        self.assertEqual([r.model_key for r in result.rules], ["r2"])
        self.assertEqual(sum(1 for e in result.errors if e.code == "INVALID_ITEM"), 3)

    def test_global_keys_do_not_collide_across_batches(self):
        taken = set()
        first = self.check([rule("r1")], taken=taken)
        second = self.check([rule("r1")], taken=taken)
        self.assertNotEqual(first.rules[0].key, second.rules[0].key)


def accepted_rule(key="sec3_r1"):
    return AcceptedRule(key, "r1", "EXTRACT#1", (AnchorLink(A, "dicatat di tiket", "exact", 0, 4, 0, 4, "x"),), (), "Aktivitas wajib dicatat", "MUST", "JOURNAL_ENTRY", "", "")


class EnrichCheckTest(unittest.TestCase):
    allowed = {A, key_of("2. Pencatatan Aktivitas")}

    def raw(self, **change):
        base = dict(EXAMPLES["ENRICH"]["items"][0])
        base.update(rule_ref="E1", primary_unit_id=A)
        base["conditions"] = []
        return {**base, **change}

    def test_valid_semantic_result(self):
        result, errors = check_enrich(self.raw(local_key="r1"), accepted_rule(), self.allowed, INV)
        self.assertEqual(errors, [])
        self.assertEqual(result.evaluation_type, "SEMANTIC")
        self.assertIsNone(result.severity)
        self.assertIsNone(result.mandatory)

    def test_envelope_version_field_is_ignored(self):
        result, errors = check_enrich({"schema_version": "2.0", **self.raw()}, accepted_rule(), self.allowed, INV)
        self.assertEqual(errors, [])

    def test_inconsistent_evaluation_is_rejected_not_downgraded(self):
        for change in ({"evaluation_type": "SEMANTIC", "needs_validator": True},
                       {"evaluation_type": "DETERMINISTIC", "needs_validator": False, "validator_name": ""},
                       {"evaluation_type": "DETERMINISTIC", "needs_validator": True, "validator_name": "field_present"},
                       {"local_key": "other"}, {"pass_when": []}, {"evidence_keys": []}):
            result, errors = check_enrich(self.raw(**change), accepted_rule(), self.allowed, INV)
            self.assertIsNone(result, change)
            self.assertTrue(errors, change)

    def test_params_must_be_a_json_object_string(self):
        change = {"evaluation_type": "DETERMINISTIC", "validator_name": "field_present", "params_json": "[1]"}
        self.assertEqual(check_enrich(self.raw(**change), accepted_rule(), self.allowed, INV)[1][0].code, "PARAMS")
        ok = check_enrich(self.raw(**{**change, "params_json": '{"field": "owner"}'}), accepted_rule(), self.allowed, INV)[0]
        self.assertEqual(ok.validator_params, {"field": "owner"})

    def test_condition_basis_must_be_a_unit_of_this_rule(self):
        condition = {"kind": "FIELD", "field": "status", "op": "IN", "values": ["pending"], "description": "",
                     "basis_unit_id": OUTSIDE}
        self.assertEqual(check_enrich(self.raw(conditions=[condition]), accepted_rule(), self.allowed, INV)[1][0].code,
                         "CONDITION_BASIS")
        ok = check_enrich(self.raw(conditions=[{**condition, "basis_unit_id": A}]), accepted_rule(), self.allowed, INV)[0]
        self.assertEqual(ok.conditions[0].values, ("pending",))

    def test_proposal_without_a_basis_unit_is_dropped_to_null(self):
        result, _ = check_enrich(self.raw(severity="HIGH", mandatory="TRUE", weight=5, proposal_basis_unit_id=""),
                                 accepted_rule(), self.allowed, INV)
        self.assertEqual((result.severity, result.mandatory, result.weight), (None, None, None))
        self.assertEqual(result.notes[0]["code"], "PROPOSAL_WITHOUT_BASIS")
        kept, _ = check_enrich(self.raw(severity="HIGH", mandatory="TRUE", weight=5, proposal_basis_unit_id=A),
                               accepted_rule(), self.allowed, INV)
        self.assertEqual((kept.severity, kept.mandatory, kept.weight, kept.basis_unit), ("HIGH", True, 5, A))


class KeyNormalisationTest(unittest.TestCase):
    def test_normalize_key_is_safe_short_and_unique(self):
        self.assertEqual(normalize_key("Kunci-Dengan Spasi!"), "kunci_dengan_spasi")
        self.assertEqual(normalize_key("123abc"), "r123abc")
        self.assertEqual(normalize_key("!!!"), "r")
        self.assertEqual(normalize_key(""), "r")
        long = "sec12_" + "panjang_sekali_" * 8
        self.assertLessEqual(len(normalize_key(long)), KEY_LIMIT)
        first = normalize_key(long)
        second = normalize_key(long, {first})
        self.assertNotEqual(first, second)
        self.assertLessEqual(len(second), KEY_LIMIT)
        self.assertEqual(normalize_key(first), first)                           # idempotent: the ENRICH echo matches

    def test_a_long_key_never_rejects_the_rule_and_two_long_keys_stay_distinct(self):
        base = "sec2_" + "x" * 80
        rules = [rule(base + "_satu"), rule(base + "_dua", [{"unit_id": B, "anchor": "menulis password"}], requirement="Password tidak ditulis")]
        result = check_extract(rules, [], batch_for([A, B]), INV, set())
        self.assertEqual(result.errors, [])
        keys = [r.model_key for r in result.rules]
        self.assertEqual(len(set(keys)), 2)
        self.assertTrue(all(len(k) <= KEY_LIMIT for k in keys))
        self.assertEqual(len({r.key for r in result.rules}), 2)
        same = check_extract([rule(base), rule(base)], [], batch_for([A, B]), INV, set())
        self.assertEqual(same.errors[0].code, "DUPLICATE_KEY")                  # the same raw key twice is still an error

    def test_enrich_accepts_the_echo_of_the_normalised_or_the_original_key(self):
        long = "sec2_" + "y" * 80
        accepted = check_extract([rule(long)], [], batch_for([A]), INV, set()).rules[0]
        allowed = {A, key_of("2. Pencatatan Aktivitas")}
        base = dict(EXAMPLES["ENRICH"]["items"][0])
        base.update(rule_ref="E1", primary_unit_id=A)
        base["conditions"] = []
        for echoed in (accepted.model_key, long):
            result, errors = check_enrich({**base, "local_key": echoed}, accepted, allowed, INV)
            self.assertEqual(errors, [], echoed)
        _, errors = check_enrich({**base, "local_key": "bukan_rule_ini"}, accepted, allowed, INV)
        self.assertEqual(errors[0].code, "WRONG_KEY")


class OmissionCheckTest(unittest.TestCase):
    def test_findings_are_per_item(self):
        batch = batch_for([A, B], "OMISSION")
        good = {"unit_id": A, "finding_kind": "PARTIAL_RULE", "candidate_keys": [], "description": "Ada kewajiban kedua",
                "basis_unit_id": A, "basis_kind": "SELF", "basis_anchor": "dicatat di tiket"}
        result = check_omission_items([good, {**good, "unit_id": "U999999"}, {**good, "finding_kind": "NOPE"},
                                       {k: v for k, v in good.items() if k != "basis_anchor"}], batch, INV)
        self.assertEqual(len(result.findings), 1)
        self.assertEqual(len(result.errors), 3)                                  # unknown unit, bad enum, no basis at all
        self.assertEqual(len(result.unsupported), 3)
        self.assertEqual(result.findings[0].basis_text, "dicatat di tiket")


class BatchingTest(unittest.TestCase):
    def test_batches_respect_unit_count_and_keep_document_order(self):
        targets = INV.targets()
        batches = make_batches(INV, "CLASSIFY", targets, 10, 10**6)
        self.assertEqual([len(b.targets) for b in batches], [10, 10, len(targets) - 20])
        flat = [k for b in batches for k in b.target_keys]
        self.assertEqual(flat, [u.unit_key for u in targets])
        self.assertEqual(len(set(flat)), len(flat))

    def test_token_budget_closes_a_batch_before_the_unit_limit(self):
        batches = make_batches(INV, "CLASSIFY", INV.targets(), 100, 400)
        self.assertGreater(len(batches), 2)
        for batch in batches:
            self.assertTrue(batch.estimated_tokens <= 400 or len(batch.targets) == 1)

    def test_a_target_larger_than_the_budget_gets_its_own_batch(self):
        small = INV.targets()[:3]
        big = type(small[0])(**{**small[1].__dict__, "text": "kata " * 3000})
        batches = make_batches(INV, "EXTRACT", [small[0], big, small[2]], 8, 1000)
        oversize = [b for b in batches if b.oversize]
        self.assertEqual(len(oversize), 1)
        self.assertEqual(len(oversize[0].targets), 1)
        self.assertEqual(oversize[0].targets[0].text, big.text)           # the unit is sent whole, never cut

    def test_context_is_attached_and_never_dropped_to_fit(self):
        batch = build_batch(INV, "EXTRACT", 1, [INV.get(C)])
        for key in INV.get(C).context_keys:
            self.assertIn(key, batch.context_keys)
        self.assertIn(HEADER, batch.context_keys)
        self.assertNotIn(C, batch.context_keys)
        tiny = make_batches(INV, "EXTRACT", [INV.get(C)], 8, 1)
        self.assertIn(HEADER, tiny[0].context_keys)

    def test_an_obligation_intro_brings_the_list_items_it_introduces(self):
        intro = key_of("Alasan pending harus memuat")
        items = [key_of("Apa yang ditunggu"), key_of("Siapa yang ditunggu"), key_of("Tanggal tindak lanjut")]
        batch = build_batch(INV, "EXTRACT", 1, [INV.get(intro)])
        for key in items:
            self.assertIn(key, batch.context_keys)
        self.assertNotIn(key_of("Tanggal tindak lanjut"), build_batch(INV, "CLASSIFY", 1, [INV.get(intro)]).context_keys)
        self.assertLessEqual(len(INV.dependents_of(INV.get(key_of("3.1 Subbagian Wajib")))), 12)

    def test_context_is_not_repeated_when_it_is_also_a_target(self):
        batch = build_batch(INV, "EXTRACT", 1, [INV.get(HEADER), INV.get(C)])
        self.assertNotIn(HEADER, batch.context_keys)
        self.assertEqual(len(batch.context_keys), len(set(batch.context_keys)))

    def test_split_and_restrict(self):
        batch = build_batch(INV, "CLASSIFY", 3, INV.targets()[:6])
        left, right = split_batch(INV, batch)
        self.assertEqual(left.target_keys + right.target_keys, batch.target_keys)
        self.assertEqual(split_batch(INV, build_batch(INV, "CLASSIFY", 1, [INV.get(A)])), [])
        only = restrict_batch(INV, batch, [batch.target_keys[1]])
        self.assertEqual(only.target_keys, (batch.target_keys[1],))

    def test_estimates_are_conservative_and_positive(self):
        self.assertGreaterEqual(estimate_tokens("x" * 300), 100)
        self.assertGreater(unit_tokens(INV.get(A)), estimate_tokens(INV.get(A).text))


if __name__ == "__main__":
    unittest.main()
