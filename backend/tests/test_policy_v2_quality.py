"""Quality rules of compiler V2 (prompt compiler-v2.2): SCOPE/PURPOSE, no invented duties, inherited obligations, verifiable
omission basis, atomicity, provenance. Synthetic document; offline; nothing calls AWS."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from v2_support import OfflineV2Client, default_classify, default_enrich, default_extract, run  # noqa: E402

from app.policy.shared.assemble import build_plan, normalize_output  # noqa: E402
from app.policy.shared.contract import NotRequirementReason  # noqa: E402
from app.policy.legacy.prompts import (  # noqa: E402
    PROMPT_VERSION_V2, classify_system, extract_system_v2, omission_system_v2,
)
from app.policy.legacy.source_check import validate_compile_output  # noqa: E402
from app.policy.shared.splitter import split_markdown  # noqa: E402
from app.policy.shared.units import build_inventory  # noqa: E402
from app.policy.v2.assemble import NOT_REQUIREMENT_REASON  # noqa: E402
from app.policy.v2.wire import ReasonCode  # noqa: E402

MD2 = """# Dokumen Uji Kualitas

## 1. Tujuan

Ticket memiliki informasi yang jelas dan konsisten untuk semua engineer.

Dokumen ini menjelaskan tujuan pencatatan pekerjaan harian.

## 2. Ruang Lingkup

Dokumen ini mencakup:

- Ticket incident dan request
- Ticket change dan problem
- Ticket maintenance rutin

Setiap engineer wajib mengikuti dokumen ini pada semua ticket.

## 3. Pencatatan

Engineer harus mencatat hal berikut:

- Investigasi awal pekerjaan
- Hasil akhir pekerjaan
- Rencana tindak lanjut berikutnya

Catat hasil kerja harian. Catat hasil kerja harian lagi bila perlu.

## 4. Bersarang

Engineer harus mengisi komponen berikut:

- Komponen utama laporan
  - Bagian ringkasan temuan
    - Ringkasan dampak layanan
"""
SRC2 = split_markdown(MD2)
INV2 = build_inventory(MD2)


def key(fragment):
    found = [u for u in INV2.units if fragment in u.text]
    assert len(found) == 1, (fragment, len(found))
    return found[0].unit_key


PURPOSE_UNIT = key("Ticket memiliki informasi")
PURPOSE_SENTENCE = key("Dokumen ini menjelaskan tujuan")
SCOPE_ITEMS = [key("Ticket incident"), key("Ticket change"), key("Ticket maintenance")]
EXPLICIT = key("Setiap engineer wajib")
INTRO = key("Engineer harus mencatat hal berikut")
ITEMS = [key("Investigasi awal"), key("Hasil akhir"), key("Rencana tindak lanjut")]
REPEATED = key("Catat hasil kerja harian")
NEST_INTRO = key("Engineer harus mengisi komponen")
NEST = [key("Komponen utama"), key("Bagian ringkasan"), key("Ringkasan dampak")]


def text_of(unit_key):
    return INV2.get(unit_key).text


def classify(mapping):
    """mapping: unit key -> (label, reason); other targets keep the offline default."""
    def maker(payload):
        answer = default_classify(payload)
        for item in answer["items"]:
            if item["unit_id"] in mapping:
                item["label"], item["reason_code"] = mapping[item["unit_id"]]
        return answer
    return maker


def rule(local_key, unit, requirement, anchor=None, support=(), **extra):
    anchor = anchor or " ".join(text_of(unit).split()[:6])
    return {"local_key": local_key, "primary": [{"unit_id": unit, "anchor": anchor}], "support_unit_ids": list(support),
            "requirement": requirement, "obligation": "MUST", "subject": "TICKET_STATE", "scope_text": "", "exception_text": "", **extra}


def extract(specs, unresolved=None):
    """specs: list of rule dicts; every other target is reported as unresolved so nothing is silently lost."""
    def maker(payload):
        targets = [t["unit_id"] for t in payload["units"]["targets"]]
        mine = [r for r in specs if r["primary"][0]["unit_id"] in targets]
        handled = {r["primary"][0]["unit_id"] for r in mine}
        rest = [{"unit_ids": [t], "kind": "AMBIGUITY", "description": "Tidak ada kewajiban tertulis"} for t in targets if t not in handled]
        return {"schema_version": "2.0", "rules": mine, "unresolved": rest if unresolved is None else unresolved}
    return maker


def omission(findings):
    def maker(payload):
        targets = {t["unit_id"] for t in payload["units"]["targets"]}
        return {"schema_version": "2.0", "findings": [f for f in findings if f["unit_id"] in targets]}
    return maker


def finding(unit, basis_unit, basis_kind, anchor, kind="MISSING_RULE"):
    return {"unit_id": unit, "finding_kind": kind, "candidate_keys": [], "description": "Kewajiban tertulis belum menjadi rule",
            "basis_unit_id": basis_unit, "basis_kind": basis_kind, "basis_anchor": anchor}


def go(overrides, **changes):
    changes.setdefault("pool", ("m1",))
    changes.setdefault("omission_units", 100)
    changes.setdefault("extract_units", 20)
    return run(OfflineV2Client(overrides), markdown=MD2, **changes)


class VersionAndWireTest(unittest.TestCase):
    def test_prompt_version_and_new_reasons(self):
        self.assertEqual(PROMPT_VERSION_V2, "compiler-v2.3")
        self.assertIn("SCOPE", classify_system())
        self.assertIn("PURPOSE", classify_system())
        self.assertIn("never exempt", classify_system())
        self.assertTrue({"SCOPE", "PURPOSE"} <= {m.value for m in ReasonCode})

    def test_new_reasons_map_to_existing_v1_reasons_and_keep_the_original_in_the_report(self):
        v1_reasons = {m.value for m in NotRequirementReason}
        self.assertTrue(set(NOT_REQUIREMENT_REASON.values()) <= v1_reasons)           # nothing new for the DB reference table
        self.assertEqual((NOT_REQUIREMENT_REASON["SCOPE"], NOT_REQUIREMENT_REASON["PURPOSE"]), ("OTHER", "INTRODUCTION"))
        pipe, client, result = go({"ClassifyOutput": classify({PURPOSE_SENTENCE: ("NON_REQUIREMENT", "PURPOSE")})})
        entry = next(u for u in result.report["units"] if u["u"] == PURPOSE_SENTENCE)
        self.assertEqual((entry["l"], entry["r"]), ("NON_REQUIREMENT", "PURPOSE"))
        reasons = {i.quote: i.reason.value for s in result.output.sections for i in s.not_requirements}
        self.assertEqual(reasons[text_of(PURPOSE_SENTENCE)], "INTRODUCTION")

    def test_prompts_carry_the_new_rules(self):
        extract_text = extract_system_v2()
        for phrase in ("NO INVENTED DUTIES", "SELF-CONTAINED", "ONE ATOMIC RULE PER AUDITABLE CRITERION", "INHERITANCE"):
            self.assertIn(phrase, extract_text)
        omission_text = omission_system_v2()
        for phrase in ("basis_unit_id", "basis_kind", "basis_anchor", "Do NOT guess", "SELF", "SECTION_INTRO"):
            self.assertIn(phrase, omission_text)


class PurposeTest(unittest.TestCase):
    def test_a_purpose_statement_is_not_turned_into_a_duty(self):
        specs = [rule("tujuan", PURPOSE_UNIT, "Ticket harus memiliki informasi yang jelas dan konsisten")]
        pipe, client, result = go({"ClassifyOutput": classify({PURPOSE_UNIT: ("REQUIREMENT", "OBLIGATION")}),
                                   "ExtractOutput": extract(specs)})
        self.assertEqual(result.report["rejections"]["by_code"].get("UNSUPPORTED_OBLIGATION", 0), 2)       # asked twice, then stopped
        self.assertEqual(pipe.ledger.entries[PURPOSE_UNIT].rules, [])
        self.assertEqual(pipe.ledger.entries[PURPOSE_UNIT].state, "UNRESOLVED")
        quotes = [r.source.quote for s in result.output.sections for r in s.rules]
        self.assertNotIn(text_of(PURPOSE_UNIT), quotes)
        self.assertTrue(any(PURPOSE_UNIT in u.description for u in result.output.unresolved))

    def test_the_same_purpose_without_an_added_duty_word_is_not_blocked_by_this_check(self):
        specs = [rule("tujuan", PURPOSE_UNIT, "Ticket memiliki informasi yang jelas dan konsisten")]
        pipe, client, result = go({"ClassifyOutput": classify({PURPOSE_UNIT: ("REQUIREMENT", "OBLIGATION")}),
                                   "ExtractOutput": extract(specs)})
        self.assertEqual(result.report["rejections"]["by_code"], {})                      # the check only polices ADDED duty words

    def test_a_requirement_with_a_duty_word_from_the_unit_or_its_inherited_chain_is_accepted(self):
        specs = [rule("wajib", EXPLICIT, "Setiap engineer wajib mengikuti dokumen ini pada semua ticket")]
        pipe, client, result = go({"ExtractOutput": extract(specs)})
        self.assertEqual(pipe.ledger.entries[EXPLICIT].state, "RULE_LINKED")

    def test_the_deterministic_guard_on_cue_units_proposed_as_purpose_stays(self):
        pipe, client, result = go({"ClassifyOutput": classify({EXPLICIT: ("NON_REQUIREMENT", "PURPOSE")})},
                                  )
        output, _ = normalize_output(result.output, MD2)
        check = validate_compile_output(MD2, output)
        plan = build_plan(MD2, output, check, "QUA", [], None, result.omission_findings)
        self.assertTrue(any("kata kewajiban" in u["description"] or "WRONG_CLASSIFICATION" in u["description"] for u in plan.unresolved))


class ScopeTest(unittest.TestCase):
    def overrides(self, findings):
        mapping = {k: ("CONTEXT", "SCOPE") for k in SCOPE_ITEMS}
        return {"ClassifyOutput": classify(mapping), "OmissionOutput": omission(findings)}

    def test_scope_items_are_not_unresolved_because_omission_guessed(self):
        guesses = [finding(k, k, "SELF", text_of(k)) for k in SCOPE_ITEMS]
        pipe, client, result = go(self.overrides(guesses))
        for k in SCOPE_ITEMS:
            self.assertEqual(pipe.ledger.entries[k].state, "CONTEXT_LINKED", k)
            self.assertEqual(pipe.ledger.entries[k].reason, "SCOPE")
        unsupported = result.report["metrics"]["omission_unsupported_findings"]
        self.assertEqual(unsupported["count"], 3)
        self.assertEqual(unsupported["by_code"], {"NO_OBLIGATION_BASIS": 3})
        self.assertEqual(unsupported["units"], sorted(SCOPE_ITEMS))                     # listed per unit key, not hidden
        self.assertEqual(result.omission_findings, [])
        self.assertFalse(any(k in u.description for u in result.output.unresolved for k in SCOPE_ITEMS))

    def test_a_scope_item_with_a_written_obligation_basis_stays_a_finding(self):
        grounded = [finding(SCOPE_ITEMS[0], EXPLICIT, "SECTION_INTRO", "wajib mengikuti dokumen ini")]
        pipe, client, result = go(self.overrides(grounded))
        self.assertEqual(result.report["metrics"]["omission_unsupported_findings"]["by_code"], {"BASIS_NOT_INHERITED": 1})
        # EXPLICIT comes AFTER the list, so it is not inherited by it: the finding is refused for that reason, not for lack of a cue

    def test_explicit_requirement_in_the_same_section_is_still_extracted(self):
        pipe, client, result = go(self.overrides([]))
        self.assertEqual(pipe.ledger.entries[EXPLICIT].state, "RULE_LINKED")
        self.assertEqual(len(pipe.ledger.entries[EXPLICIT].rules), 1)

    def test_scope_never_exempts_a_unit_with_an_explicit_obligation_word(self):
        pipe, client, result = go({"ClassifyOutput": classify({EXPLICIT: ("REQUIREMENT", "SCOPE")})})
        self.assertEqual(pipe.ledger.entries[EXPLICIT].state, "RULE_LINKED")


class InheritedObligationTest(unittest.TestCase):
    def specs(self, with_support=True, requirement="Engineer harus mencatat {}"):
        support = [INTRO] if with_support else []
        return [rule(f"item{n}", k, requirement.format(text_of(k).lower()), support=support) for n, k in enumerate(ITEMS, 1)]

    def overrides(self, specs, findings=()):
        mapping = {k: ("REQUIREMENT", "OBLIGATION") for k in ITEMS}
        return {"ClassifyOutput": classify(mapping), "ExtractOutput": extract(specs), "OmissionOutput": omission(list(findings))}

    def test_list_items_without_a_duty_word_become_rules_through_the_introduction(self):
        self.assertFalse(any(INV2.get(k).cue for k in ITEMS))
        pipe, client, result = go(self.overrides(self.specs()))
        for k in ITEMS:
            self.assertEqual(pipe.ledger.entries[k].state, "RULE_LINKED", k)
        rules = {r.source.quote: r for s in result.output.sections for r in s.rules}
        for k in ITEMS:
            self.assertIn(text_of(k), rules)                                              # compatibility quote = the item (first primary)
        output, _ = normalize_output(result.output, MD2)
        self.assertTrue(validate_compile_output(MD2, output).ok)
        plan = build_plan(MD2, output, validate_compile_output(MD2, output), "QUA", [], None, [])
        self.assertEqual(plan.dropped, [])

    def test_provenance_records_the_inherited_unit_with_role_relation_and_distance(self):
        pipe, client, result = go(self.overrides(self.specs()))
        link = next(l for l in result.report["links"] if l["primary"][0]["unit"] == ITEMS[0])
        inherited = [s for s in link["support"] if s["role"] == "INHERITED"]
        intro = next(s for s in inherited if s["unit"] == INTRO)
        self.assertEqual((intro["relation"], intro["distance"], intro["cited"]), ("parent_list_intro", 1, True))
        self.assertTrue(all(s["role"] in ("INHERITED", "SUPPORT") for s in link["support"]))
        self.assertEqual(link["primary"][0]["unit"], ITEMS[0])                           # the item is the primary, never the intro

    def test_an_inherited_obligation_that_the_model_did_not_cite_is_still_recorded(self):
        pipe, client, result = go(self.overrides(self.specs(with_support=False)))
        link = next(l for l in result.report["links"] if l["primary"][0]["unit"] == ITEMS[1])
        intro = next(s for s in link["support"] if s["unit"] == INTRO)
        self.assertEqual((intro["role"], intro["cited"], intro["basis"]), ("INHERITED", False, "obligation_cue"))

    def test_a_duty_word_that_nothing_in_the_chain_writes_is_refused(self):
        self.assertFalse(any(l["relation"] != "heading" and INV2.get(l["unit"]).cue for l in INV2.inheritance(INV2.get(PURPOSE_UNIT))))
        specs = [rule("x", PURPOSE_UNIT, "Ticket wajib memiliki informasi yang jelas")]
        pipe, client, result = go({"ClassifyOutput": classify({PURPOSE_UNIT: ("REQUIREMENT", "OBLIGATION")}), "ExtractOutput": extract(specs)})
        self.assertEqual(pipe.ledger.entries[PURPOSE_UNIT].rules, [])
        self.assertEqual(result.report["rejections"]["by_code"]["UNSUPPORTED_OBLIGATION"], 2)

    def test_omission_finding_with_the_introduction_as_basis_is_accepted(self):
        good = finding(ITEMS[0], INTRO, "PARENT_LIST_INTRO", "harus mencatat hal berikut", "PARTIAL_RULE")
        pipe, client, result = go(self.overrides(self.specs(), [good]))
        self.assertEqual(len(result.omission_findings), 1)
        self.assertEqual(result.omission_findings[0]["unit"], ITEMS[0])
        self.assertEqual(result.report["metrics"]["omission_unsupported_findings"]["count"], 0)

    def test_findings_without_a_valid_basis_are_dropped_per_item_and_counted_per_unit(self):
        bad = [finding(ITEMS[0], INTRO, "HEADING", "harus mencatat hal berikut"),                       # wrong kind for that unit
               finding(ITEMS[1], key("Komponen utama"), "PARENT_LIST_INTRO", "Komponen utama laporan"),  # not inherited by this unit
               finding(ITEMS[2], ITEMS[2], "SELF", "kata yang tidak ada di unit ini"),                  # anchor not in the basis unit
               finding(REPEATED, REPEATED, "SELF", "Catat hasil kerja harian"),                         # anchor matches twice
               finding(ITEMS[0], "U999999", "SELF", "apa saja di sini"),                                # unknown basis unit
               finding(ITEMS[1], ITEMS[1], "SELF", "x"),                                                # invalid anchor
               finding(ITEMS[0], INTRO, "PARENT_LIST_INTRO", "harus mencatat hal berikut", "PARTIAL_RULE")]   # the one good finding
        pipe, client, result = go(self.overrides(self.specs(), bad))
        unsupported = result.report["metrics"]["omission_unsupported_findings"]
        self.assertEqual(len(result.omission_findings), 1)
        self.assertEqual(unsupported["count"], 6)
        codes = unsupported["by_code"]
        for code in ("BASIS_KIND_MISMATCH", "BASIS_NOT_INHERITED", "ANCHOR_NOT_FOUND", "ANCHOR_AMBIGUOUS", "BASIS_UNKNOWN"):
            self.assertEqual(codes.get(code), 1, code)
        self.assertEqual(codes.get("INVALID_ITEM", 0) + codes.get("ANCHOR_TOO_SHORT", 0), 1)       # the one-character anchor
        self.assertEqual(sum(codes.values()), 6)
        self.assertEqual(set(unsupported["units"]), {ITEMS[0], ITEMS[1], ITEMS[2], REPEATED})
        self.assertEqual(result.report["metrics"]["omission_findings"], 1)

    def test_omission_input_carries_the_inherited_chain(self):
        pipe, client, result = go(self.overrides(self.specs()))
        from app.policy.v2.offline import sections_of

        call = next(c for c in client.calls if c["schema_name"] == "OmissionOutput")
        units = sections_of(call["prompt"])["units"]
        item = next(t for t in units["targets"] if t["unit_id"] == ITEMS[0])
        self.assertEqual(item["inherits"][0], {"unit_id": INTRO, "relation": "parent_list_intro"})
        context_ids = {c["unit_id"] for c in units["context"]} | {t["unit_id"] for t in units["targets"]}
        self.assertTrue(all(link["unit_id"] in context_ids for t in units["targets"] for link in t.get("inherits", [])))


class NestedListTest(unittest.TestCase):
    def test_three_levels_inherit_parents_nearest_first(self):
        chain = lambda k: [(l["unit"], l["relation"], l["distance"]) for l in INV2.inheritance(INV2.get(k))]
        self.assertEqual(INV2.get(NEST[0]).parent_unit_key, INV2.get(NEST_INTRO).parent_unit_key)
        self.assertEqual(chain(NEST[0])[0], (NEST_INTRO, "parent_list_intro", 1))
        self.assertEqual(chain(NEST[1])[:2], [(NEST[0], "parent_item", 1), (NEST_INTRO, "parent_list_intro", 2)])
        self.assertEqual(chain(NEST[2])[:3], [(NEST[1], "parent_item", 1), (NEST[0], "parent_item", 2), (NEST_INTRO, "parent_list_intro", 3)])
        self.assertEqual(INV2.get(NEST[2]).parent_unit_key, NEST[1])
        self.assertEqual(INV2.get(NEST[1]).parent_unit_key, NEST[0])
        relations = {l["relation"] for l in INV2.inheritance(INV2.get(NEST[2]))}
        self.assertTrue({"parent_item", "parent_list_intro", "heading", "section_intro"} <= relations or "heading" in relations)

    def test_a_sibling_is_never_inherited(self):
        keys = {l["unit"] for l in INV2.inheritance(INV2.get(ITEMS[2]))}
        self.assertFalse(keys & {ITEMS[0], ITEMS[1]})

    def test_the_deepest_item_provenance_lists_every_parent_and_the_cited_introduction(self):
        specs = [rule("dalam", NEST[2], "Engineer harus mengisi ringkasan dampak layanan", support=[NEST_INTRO, NEST[1]])]
        mapping = {k: ("REQUIREMENT", "OBLIGATION") for k in NEST}
        pipe, client, result = go({"ClassifyOutput": classify(mapping), "ExtractOutput": extract(specs)})
        link = next(l for l in result.report["links"] if l["primary"][0]["unit"] == NEST[2])
        by_unit = {s["unit"]: s for s in link["support"]}
        self.assertEqual((by_unit[NEST[1]]["relation"], by_unit[NEST[1]]["distance"]), ("parent_item", 1))
        self.assertEqual((by_unit[NEST_INTRO]["relation"], by_unit[NEST_INTRO]["distance"]), ("parent_list_intro", 3))
        self.assertTrue(by_unit[NEST_INTRO]["cited"])


class AtomicityTest(unittest.TestCase):
    def test_a_list_with_an_introduction_gives_one_rule_per_item(self):
        specs = [rule(f"i{n}", k, f"Engineer harus mencatat {text_of(k).lower()}", support=[INTRO]) for n, k in enumerate(ITEMS, 1)]
        mapping = {k: ("REQUIREMENT", "OBLIGATION") for k in ITEMS}
        pipe, client, result = go({"ClassifyOutput": classify(mapping), "ExtractOutput": extract(specs)})
        item_rules = [r for s in result.output.sections for r in s.rules if r.source.quote in {text_of(k) for k in ITEMS}]
        self.assertEqual(len(item_rules), 3)
        self.assertEqual(len({r.source.quote for r in item_rules}), 3)

    def test_one_unit_with_two_duties_gives_two_rules_and_and_or_is_not_flattened_by_the_backend(self):
        two = [rule("a", EXPLICIT, "Setiap engineer wajib mengikuti dokumen ini", "wajib mengikuti dokumen"),
               rule("b", EXPLICIT, "Dokumen ini berlaku pada semua ticket yang wajib dicatat", "pada semua ticket")]
        pipe, client, result = go({"ExtractOutput": extract(two)})
        self.assertEqual(len(pipe.ledger.entries[EXPLICIT].rules), 2)

        def cannot_represent(payload):
            targets = [t["unit_id"] for t in payload["units"]["targets"]]
            return {"schema_version": "2.0", "rules": [],
                    "unresolved": [{"unit_ids": [t], "kind": "AMBIGUITY", "description": "Kondisi AND/OR tidak bisa satu rule"} for t in targets]}
        pipe, client, result = go({"ExtractOutput": cannot_represent})
        self.assertEqual(result.report["metrics"]["rules_accepted"], 0)
        self.assertEqual(pipe.ledger.entries[EXPLICIT].state, "UNRESOLVED")                    # a human decides, nothing is invented


class SelfContainedRequirementTest(unittest.TestCase):
    """Only a plainly cut-off requirement can be detected deterministically (ends with ':' or under 3 words). Whether a
    requirement stands on its own in the semantic sense cannot be tested without a model or SME labels."""

    def test_fragments_are_flagged_not_rejected(self):
        specs = [rule("k1", ITEMS[0], "Engineer harus mencatat:", support=[INTRO]),
                 rule("k2", ITEMS[1], "Hasil akhir", support=[INTRO]),
                 rule("k3", ITEMS[2], "Engineer harus mencatat rencana tindak lanjut berikutnya", support=[INTRO])]
        mapping = {k: ("REQUIREMENT", "OBLIGATION") for k in ITEMS}
        pipe, client, result = go({"ClassifyOutput": classify(mapping), "ExtractOutput": extract(specs)})
        by_quote = {r.source.quote: r for s in result.output.sections for r in s.rules}
        flagged = lambda k: any("potongan" in a for a in by_quote[text_of(k)].ambiguities)
        self.assertTrue(flagged(ITEMS[0]))
        self.assertTrue(flagged(ITEMS[1]))
        self.assertFalse(flagged(ITEMS[2]))


class V1StillWorksTest(unittest.TestCase):
    def test_v1_prompt_version_and_contract_are_untouched(self):
        from app.policy.legacy.prompts import PROMPT_VERSION

        self.assertEqual(PROMPT_VERSION, "bedrock-4")


if __name__ == "__main__":
    unittest.main()
