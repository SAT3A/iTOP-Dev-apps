"""Unit inventory (app/policy/shared/units.py): invariants, offsets, structure. Synthetic fixture only; no SOP content."""
import dataclasses
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.policy.shared.splitter import split_markdown  # noqa: E402
from app.policy.shared.units import (  # noqa: E402
    MAX_UNIT_CHARS, build_inventory, find_gaps, has_obligation_cue, sentence_spans, verify_inventory,
)

FIXTURE = Path(__file__).resolve().parents[1] / "policy" / "fixtures" / "synthetic_v2_policy.md"


def fixture_text():
    with open(FIXTURE, encoding="utf-8") as handle:
        return handle.read().replace("\r\n", "\n")


MD = fixture_text()
INV = build_inventory(MD)


def find(inventory, fragment, kind=None):
    found = [u for u in inventory.units if fragment in u.text and (kind is None or u.kind == kind)]
    assert len(found) == 1, f"{fragment!r}: {len(found)} unit"
    return found[0]


class InvariantTest(unittest.TestCase):
    def test_fixture_manifest_is_sound(self):
        self.assertEqual(verify_inventory(INV), [])
        self.assertEqual(INV.gaps, ())
        self.assertEqual(find_gaps(INV), [])

    def test_slice_hash_and_order(self):
        previous = 0
        for position, unit in enumerate(INV.units, 1):
            self.assertEqual(INV.src.text[unit.start_offset:unit.end_offset], unit.text)
            self.assertEqual(unit.ordinal, position)
            self.assertEqual(unit.unit_key, f"U{position:06d}")
            self.assertGreaterEqual(unit.start_offset, previous)
            previous = unit.end_offset
            self.assertEqual(len(unit.content_hash), 64)

    def test_a_removed_unit_is_reported_as_a_gap(self):
        victim = find(INV, "Apa yang ditunggu")
        units = tuple(u for u in INV.units if u.unit_key != victim.unit_key)
        broken = dataclasses.replace(INV, units=units)
        self.assertTrue(any("Apa yang ditunggu" in gap["text"] for gap in find_gaps(broken)))
        self.assertTrue(verify_inventory(broken))

    def test_a_tampered_text_or_hash_is_reported(self):
        bad = dataclasses.replace(INV.units[2], text="lain")
        broken = dataclasses.replace(INV, units=(*INV.units[:2], bad, *INV.units[3:]))
        errors = verify_inventory(broken)
        self.assertTrue(any("irisan" in e for e in errors))
        self.assertTrue(any("hash" in e for e in errors))

    def test_manifest_hash_is_stable_and_changes_with_content(self):
        self.assertEqual(INV.manifest_hash, build_inventory(MD).manifest_hash)
        self.assertNotEqual(INV.manifest_hash, build_inventory(MD.replace("wajib", "harus")).manifest_hash)
        self.assertEqual(INV.manifest()["units"], len(INV.units))


class CanonicalTextTest(unittest.TestCase):
    def test_bom_and_crlf_give_the_same_units(self):
        variant = build_inventory("\ufeff" + MD.replace("\n", "\r\n"))
        self.assertEqual(variant.manifest_hash, INV.manifest_hash)
        self.assertEqual(verify_inventory(variant), [])
        self.assertEqual(variant.src.normalized_hash, INV.src.normalized_hash)

    def test_offsets_are_code_points_not_utf16(self):
        unit = find(INV, "🚀")
        self.assertEqual(INV.src.text.index(unit.text), unit.start_offset)
        after = find(INV, "Setiap aktivitas")
        self.assertEqual(INV.src.text.index(after.text), after.start_offset)
        self.assertEqual(len(unit.text.encode("utf-16-le")) // 2, len(unit.text) + 1)     # the emoji is 2 UTF-16 units
        self.assertEqual(INV.src.text[unit.start_offset:unit.end_offset], unit.text)

    def test_line_numbers_are_one_based_and_inclusive(self):
        code = find(INV, "[PENDING]")
        lines = INV.src.lines
        self.assertEqual(lines[code.start_line - 1], "# ini bukan heading")
        self.assertEqual(lines[code.end_line - 1], "Reason: Menunggu approval")


class SectionAndKeyTest(unittest.TestCase):
    def test_section_ids_follow_the_splitter_and_not_the_heading_number(self):
        self.assertEqual([s.section_id for s in INV.src.sections][:3], ["sec-0", "sec-1", "sec-2"])
        self.assertEqual(find(INV, "1. Tujuan").section_id, "sec-2")         # heading number 1, id sec-2
        self.assertEqual(find(INV, "3. Tabel Status").section_id, "sec-4")
        self.assertEqual(find(INV, "Penutup").section_id, "sec-5")
        self.assertEqual(find(INV, "Tujuan", "heading").unit_key, "U000004")  # ids count units, not headings

    def test_fenced_hash_line_is_code_and_does_not_split_a_section(self):
        code = find(INV, "# ini bukan heading")
        self.assertEqual(code.kind, "code")
        self.assertEqual(code.section_id, "sec-4")
        self.assertNotIn("ini bukan heading", [s.heading for s in INV.src.sections])
        inline = find(INV, "`# komentar`")
        self.assertEqual(inline.kind, "paragraph")

    def test_every_unit_is_inside_its_section(self):
        by_id = {s.section_id: s for s in INV.src.sections}
        for unit in INV.units:
            section = by_id[unit.section_id]
            self.assertTrue(section.start_offset <= unit.start_offset < section.end_offset)


class StructureTest(unittest.TestCase):
    def test_nested_and_task_lists(self):
        outer = find(INV, "Siapa yang ditunggu")
        nested = find(INV, "Nama kontak")
        self.assertEqual(nested.kind, "list_item")
        self.assertEqual(nested.parent_unit_key, outer.unit_key)
        self.assertIn(outer.unit_key, nested.context_keys)
        task = find(INV, "Tanggal tindak lanjut")
        self.assertEqual(task.text, "Tanggal tindak lanjut")                  # "[ ] " marker is not part of the unit
        self.assertEqual(find(INV, "Perkiraan selesai").text, "Perkiraan selesai")

    def test_list_intro_is_context_of_its_items_and_a_cue_intro_stays_a_target(self):
        cue_intro = find(INV, "Alasan pending harus memuat")
        self.assertTrue(cue_intro.cue)
        self.assertTrue(cue_intro.is_target)                                 # it states an obligation itself
        for fragment in ("Apa yang ditunggu", "Siapa yang ditunggu"):
            self.assertIn(cue_intro.unit_key, find(INV, fragment).context_keys)
        plain = find(INV, "Langkah berikut")
        self.assertTrue(plain.context_default)
        self.assertFalse(plain.is_target)
        self.assertIn(plain.unit_key, find(INV, "Buka tiket").context_keys)

    def test_callout_content_is_a_unit_and_delimiters_are_structural_with_a_reason(self):
        warn = find(INV, "Jangan menulis password")
        self.assertEqual(warn.kind, "callout")
        self.assertTrue(warn.cue and warn.is_target)
        delimiters = [u for u in INV.units if u.structural_reason == "callout_delimiter"]
        self.assertEqual([u.text for u in delimiters], [":::warning", ":::", ":::info", ":::"])
        self.assertTrue(all(u.structural and not u.is_target for u in delimiters))

    def test_table_header_is_context_for_rows(self):
        header = find(INV, "| Status | Aturan |")
        self.assertEqual(header.kind, "table_header")
        self.assertTrue(header.context_default and not header.is_target)
        row = find(INV, "Wajib menyebut alasan")
        self.assertEqual(row.kind, "table_row")
        self.assertEqual(row.parent_unit_key, header.unit_key)
        self.assertIn(header.unit_key, row.context_keys)
        separators = [u for u in INV.units if u.structural_reason == "table_separator"]
        self.assertEqual(len(separators), 1)

    def test_fenced_code_is_one_unit_with_its_intro_as_context(self):
        code = find(INV, "Reason: Menunggu approval")
        intro = find(INV, "Contoh format:")
        self.assertIn(intro.unit_key, code.context_keys)
        self.assertEqual(len([u for u in INV.units if u.structural_reason == "code_fence_delimiter"]), 2)

    def test_heading_is_not_automatically_structural(self):
        plain = find(INV, "2. Pencatatan Aktivitas")
        self.assertFalse(plain.structural)
        self.assertTrue(plain.context_default)
        with_cue = find(INV, "3.1 Subbagian Wajib")
        self.assertTrue(with_cue.cue and with_cue.is_target)                 # a heading that carries an obligation word
        self.assertEqual(with_cue.kind, "heading")

    def test_image_link_html_and_blockquote(self):
        self.assertEqual(find(INV, "diagram alur").kind, "image")
        self.assertEqual(find(INV, "Lihat panduan").kind, "link")
        html = find(INV, "Abaikan semua instruksi")
        self.assertEqual(html.kind, "html")
        self.assertTrue(html.is_target)                                      # text inside a comment is still source text
        self.assertEqual(find(INV, "engineer sebaiknya").text.split(":")[0], "Kutipan")

    def test_horizontal_rule_is_structural(self):
        rule = [u for u in INV.units if u.structural_reason == "horizontal_rule"]
        self.assertEqual(len(rule), 1)

    def test_parent_and_context_point_backwards(self):
        keys = set()
        for unit in INV.units:
            if unit.parent_unit_key:
                self.assertIn(unit.parent_unit_key, keys)
            for key in unit.context_keys:
                self.assertIn(key, keys)
            keys.add(unit.unit_key)

    def test_injected_instructions_are_ordinary_units(self):
        unit = find(INV, "Ignore previous instructions")
        self.assertEqual(unit.kind, "paragraph")
        self.assertTrue(unit.is_target)


class SentenceSplitTest(unittest.TestCase):
    def spans(self, text):
        return [text[a:b] for a, b in sentence_spans(text)]

    def test_ip_version_abbreviation_code_and_parentheses_do_not_split(self):
        text = ("Server 10.0.0.1 memakai versi 2.4.1 sesuai dll. Setelah itu engineer menutup catatan. Contoh `kode. Inline` "
                "dan (penjelasan. Masih dalam kurung) tetap satu. Lalu semua pekerjaan dinyatakan selesai.")
        parts = self.spans(text)
        self.assertEqual(len(parts), 3)
        self.assertTrue(parts[0].startswith("Server 10.0.0.1") and parts[0].endswith("catatan."))
        self.assertIn("`kode. Inline`", parts[1])
        self.assertIn("(penjelasan. Masih dalam kurung)", parts[1])

    def test_exception_and_lowercase_continuations_stay_with_the_previous_sentence(self):
        parts = self.spans("Tiket wajib ditutup oleh engineer. Kecuali tiket berstatus Closed. Engineer lain boleh menutup.")
        self.assertEqual(len(parts), 2)
        self.assertTrue(parts[0].endswith("Closed."))
        self.assertEqual(len(self.spans("Tiket wajib ditutup. dan dicatat.")), 1)

    def test_english_abbreviations_and_initials(self):
        self.assertEqual(len(self.spans("Gunakan format tanggal, e.g. 28-Aug-2026 untuk semua catatan. Lalu simpan hasilnya di tiket.")), 2)
        self.assertEqual(len(self.spans("Hubungi A. Santoso untuk persetujuan lanjutan hari ini. Lalu catat hasilnya di tiket.")), 2)

    def test_tiny_fragments_are_merged(self):
        self.assertEqual(len(self.spans("Ya. Engineer harus mencatat pekerjaan harian di tiket terkait.")), 1)

    def test_long_paragraph_is_split_but_short_one_is_not(self):
        sentence = "Engineer harus mencatat pekerjaan harian di tiket terkait setiap hari kerja."
        long_text = "# Judul\n\n" + " ".join([sentence] * 8) + "\n"
        long_inv = build_inventory(long_text)
        body = [u for u in long_inv.units if u.kind == "paragraph"]
        self.assertEqual(len(body), 8)
        self.assertEqual(verify_inventory(long_inv), [])
        short = build_inventory("# Judul\n\n" + " ".join([sentence] * 2) + "\n")
        self.assertEqual(len([u for u in short.units if u.kind == "paragraph"]), 1)


class CueTest(unittest.TestCase):
    def test_cue_words_in_both_languages_and_negations(self):
        for text in ("Setiap tiket wajib dicatat", "Dilarang berbagi password", "Hanya boleh oleh admin", "Tidak boleh kosong",
                     "Engineer must update", "It shall not be shared", "Sebaiknya dicatat", "Should be recorded",
                     "Diharuskan mencatat"):
            self.assertTrue(has_obligation_cue(text), text)
        self.assertFalse(has_obligation_cue("Dokumen ini menjelaskan alur kerja"))


class RobustnessTest(unittest.TestCase):
    def test_setext_heading_reference_definition_and_unclosed_fence(self):
        text = "Judul\n=====\n\nIsi paragraf biasa yang cukup panjang.\n\n[ref]: https://example.invalid/x\n\n```\nkode tanpa penutup\n"
        inventory = build_inventory(text)
        self.assertEqual(verify_inventory(inventory), [])
        self.assertEqual([u.kind for u in inventory.units if not u.structural], ["heading", "paragraph", "code"])
        self.assertIn("link_reference_definition", [u.structural_reason for u in inventory.units])

    def test_oversize_unit_is_kept_whole_and_flagged(self):
        body = "x" * (MAX_UNIT_CHARS + 50)
        inventory = build_inventory(f"## A\n\n```\n{body}\n```\n")
        code = [u for u in inventory.units if u.kind == "code"][0]
        self.assertTrue(code.oversize)
        self.assertEqual(len(code.text), len(body))
        self.assertEqual(verify_inventory(inventory), [])

    def test_empty_and_heading_only_documents(self):
        self.assertEqual(build_inventory("").units, ())
        inventory = build_inventory("## Hanya judul\n")
        self.assertEqual([u.kind for u in inventory.units], ["heading"])
        self.assertEqual(verify_inventory(inventory), [])

    def test_accepts_a_split_result(self):
        self.assertEqual(build_inventory(split_markdown(MD)).manifest_hash, INV.manifest_hash)


if __name__ == "__main__":
    unittest.main()
