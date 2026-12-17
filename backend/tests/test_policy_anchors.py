"""Markdown-aware anchors (app/policy/shared/anchors.py): presentational markup is ignored, technical characters are not. Offline."""
import dataclasses
import sys
import unicodedata
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import v2_support  # noqa: E402,F401

from app.policy.shared.anchors import MIN_ALNUM, resolve_anchor, unit_plain, verify_anchor  # noqa: E402
from app.policy.shared.units import build_inventory  # noqa: E402
from app.policy.v2.units_check import check_extract  # noqa: E402
from app.policy.shared.batching import build_batch  # noqa: E402


def inventory_of(*paragraphs, heading="## Bagian\n\n"):
    return build_inventory(heading + "\n\n".join(paragraphs) + "\n")


def unit_of(inventory, fragment):
    found = [u for u in inventory.units if fragment in u.text]
    assert len(found) == 1, f"{fragment!r}: {len(found)}"
    return found[0]


class Case(unittest.TestCase):
    def match(self, paragraph, anchor, fragment=None, heading="## Bagian\n\n"):
        inventory = build_inventory(heading + paragraph + "\n")
        unit = unit_of(inventory, fragment or paragraph.split()[0])
        result = resolve_anchor(anchor, unit, inventory)
        if result.ok:
            self.assertIsNone(verify_anchor(inventory, unit, result))                    # offsets point into the canonical source
            self.assertEqual(inventory.src.text[result.abs_start:result.abs_end], unit.text[result.rel_start:result.rel_end])
        return result, unit, inventory


class PresentationalMarkupTest(Case):
    def test_emphasis_is_ignored(self):
        text = "Setiap aktivitas **wajib** dicatat di tiket dan _sangat_ penting serta ~~bukan~~ opsional."
        for anchor in ("wajib dicatat di tiket", "**wajib** dicatat di tiket", "dicatat di tiket dan sangat penting",
                       "dan _sangat_ penting serta", "penting serta bukan opsional", "aktivitas wajib dicatat"):
            result, unit, _ = self.match(text, anchor, "Setiap")
            self.assertTrue(result.ok, (anchor, result.message))
        self.assertEqual(self.match(text, "wajib dicatat di tiket", "Setiap")[0].mode, "markdown")
        self.assertEqual(self.match(text, "**wajib** dicatat di tiket", "Setiap")[0].mode, "exact")

    def test_link_and_image_syntax_keep_the_display_text(self):
        result, unit, _ = self.match("Lihat [panduan pencatatan tiket](https://x.invalid/a_b?q=(1)) untuk detail.",
                                     "panduan pencatatan tiket untuk detail", "Lihat")
        self.assertTrue(result.ok, result.message)
        self.assertEqual(unit.text[result.rel_start:result.rel_end],
                         "panduan pencatatan tiket](https://x.invalid/a_b?q=(1)) untuk detail")
        image, _, _ = self.match("![diagram alur kerja tiket](alur.png)", "diagram alur kerja tiket", "diagram")
        self.assertTrue(image.ok, image.message)
        auto, _, _ = self.match("Buka <https://x.invalid/panduan> lalu isi catatan tiket.", "Buka https://x.invalid/panduan lalu isi", "Buka")
        self.assertTrue(auto.ok, auto.message)

    def test_heading_list_and_quote_markers_are_ignored_in_the_anchor(self):
        heading = build_inventory("## 3. Prosedur Pencatatan Tiket\n\nIsi.\n")
        unit = unit_of(heading, "Prosedur")
        for anchor in ("## 3. Prosedur Pencatatan", "3. Prosedur Pencatatan Tiket", "# 3. Prosedur Pencatatan"):
            self.assertTrue(resolve_anchor(anchor, unit, heading).ok, anchor)
        listing = build_inventory("## A\n\n- Simpan catatan pekerjaan di tiket\n- [x] Tutup tiket setelah selesai\n")
        self.assertTrue(resolve_anchor("- Simpan catatan pekerjaan di tiket", unit_of(listing, "Simpan"), listing).ok)
        self.assertTrue(resolve_anchor("[x] Tutup tiket setelah selesai", unit_of(listing, "Tutup"), listing).ok)
        quote = build_inventory("## A\n\n> engineer sebaiknya membaca catatan\n> sebelumnya sebelum bekerja\n")
        unit = unit_of(quote, "engineer")
        self.assertTrue(resolve_anchor("membaca catatan sebelumnya sebelum bekerja", unit, quote).ok)
        self.assertTrue(resolve_anchor("> engineer sebaiknya membaca catatan", unit, quote).ok)

    def test_escape_backslash_before_a_markdown_character_is_markup(self):
        result, unit, _ = self.match(r"Tulis \*catatan\* lengkap di tiket sebelum menutup.", "Tulis *catatan* lengkap di tiket", "Tulis")
        self.assertTrue(result.ok, result.message)

    def test_whitespace_and_line_breaks_are_collapsed(self):
        result, unit, _ = self.match("Catatan harus memuat apa yang\ndikerjakan dan siapa pelakunya.",
                                     "memuat apa  yang dikerjakan\ndan siapa", "Catatan")
        self.assertTrue(result.ok, result.message)


class TechnicalCharactersAreKeptTest(Case):
    def test_wildcards_keep_their_asterisk(self):
        text = "Hapus berkas *.log setiap hari kerja dan arsipkan hasilnya."
        self.assertTrue(self.match(text, "berkas *.log setiap hari", "Hapus")[0].ok)
        refused, unit, inventory = self.match(text, "berkas .log setiap hari", "Hapus")
        self.assertFalse(refused.ok)
        self.assertIn(refused.code, ("ANCHOR_NOT_FOUND", "ANCHOR_WRONG_UNIT"))
        self.assertTrue(self.match("Gunakan nama host* untuk semua server produksi.", "nama host* untuk semua server", "Gunakan")[0].ok)
        self.assertFalse(self.match("Gunakan nama host* untuk semua server produksi.", "nama host untuk semua server", "Gunakan")[0].ok)

    def test_wildcard_pair_is_not_mistaken_for_emphasis_even_with_real_emphasis_around(self):
        text = "**Wajib** hapus *.log lalu pakai host* sebagai nama server utama."
        result, unit, _ = self.match(text, "Wajib hapus *.log lalu pakai host* sebagai", "Wajib")
        self.assertTrue(result.ok, result.message)
        plain = unit_plain(unit.text, unit.kind).text
        self.assertIn("*.log", plain)
        self.assertIn("host*", plain)

    def test_math_star_and_operators(self):
        self.assertTrue(self.match("Hitung 2 * 3 untuk mendapat total harian.", "Hitung 2 * 3 untuk mendapat", "Hitung")[0].ok)
        self.assertFalse(self.match("Hitung 2 * 3 untuk mendapat total harian.", "Hitung 2 3 untuk mendapat", "Hitung")[0].ok)
        for text, anchor in (("Pastikan nilai a >= b pada konfigurasi aplikasi.", "nilai a >= b pada konfigurasi"),
                             ("Tolak jika status != closed pada semua tiket.", "jika status != closed pada semua"),
                             ("Pisahkan kolom dengan | pada berkas ekspor harian.", "kolom dengan | pada berkas")):
            self.assertTrue(self.match(text, anchor, text.split()[0])[0].ok, anchor)
        self.assertFalse(self.match("Pastikan nilai a >= b pada konfigurasi aplikasi.", "nilai a b pada konfigurasi", "Pastikan")[0].ok)

    def test_regex_and_paths_are_verbatim(self):
        text = r"Nama harus cocok dengan ^[a-z]+$ dan \d+ untuk nomor, simpan di C:\path\* tiap bulan."
        for anchor in (r"cocok dengan ^[a-z]+$ dan \d+ untuk nomor", r"simpan di C:\path\* tiap bulan"):
            result, unit, _ = self.match(text, anchor, "Nama")
            self.assertTrue(result.ok, (anchor, result.message))
        self.assertFalse(self.match(text, r"cocok dengan ^[a-z]+ dan \d+ untuk nomor", "Nama")[0].ok)

    def test_code_span_content_is_verbatim_and_only_the_backticks_are_dropped(self):
        text = "Setel `status = 'pending'` sebelum menutup tiket atau `a >= b` pada skrip."
        for anchor in ("status = 'pending' sebelum menutup", "`status = 'pending'` sebelum menutup", "Setel status = 'pending'"):
            result, unit, _ = self.match(text, anchor, "Setel")
            self.assertTrue(result.ok, (anchor, result.message))
        self.assertFalse(self.match(text, "status pending sebelum menutup", "Setel")[0].ok)
        plain = unit_plain(text, "paragraph").text
        self.assertIn("status = 'pending'", plain)
        self.assertNotIn("`", plain)

    def test_inside_a_code_span_markup_is_not_markup(self):
        text = "Contoh `**tebal** dan _miring_` ditulis apa adanya dalam dokumen."
        self.assertTrue(self.match(text, "**tebal** dan _miring_ ditulis apa adanya", "Contoh")[0].ok)
        self.assertFalse(self.match(text, "tebal dan miring ditulis apa adanya", "Contoh")[0].ok)

    def test_fenced_code_is_verbatim(self):
        inventory = build_inventory("## A\n\n```\n# komentar *.log\nstatus = **x**\n```\n")
        unit = unit_of(inventory, "komentar")
        self.assertEqual(unit.kind, "code")
        self.assertTrue(resolve_anchor("# komentar *.log\nstatus = **x**", unit, inventory).ok)
        self.assertFalse(resolve_anchor("komentar log status = x", unit, inventory).ok)


class UnicodeTest(Case):
    def test_emoji_and_non_bmp_offsets_are_code_points(self):
        text = "Tim 🚀 wajib mencatat aktivitas 𝒜 harian di tiket terkait."
        result, unit, inventory = self.match(text, "🚀 wajib mencatat aktivitas 𝒜 harian", "Tim")
        self.assertTrue(result.ok, result.message)
        self.assertEqual(inventory.src.text[result.abs_start:result.abs_end], "🚀 wajib mencatat aktivitas 𝒜 harian")
        self.assertEqual(result.abs_end - result.abs_start, len("🚀 wajib mencatat aktivitas 𝒜 harian"))
        self.assertGreater(len("🚀".encode("utf-16-le")) // 2, len("🚀"))

    def test_nfc_and_nfd_are_equal_but_case_and_compatibility_forms_are_not_folded(self):
        composed = unicodedata.normalize("NFC", "Pelanggan wajib mengisi nama café lengkap di formulir.")
        decomposed = unicodedata.normalize("NFD", composed)
        for source, anchor in ((composed, decomposed), (decomposed, composed)):
            inventory = build_inventory("## A\n\n" + source + "\n")
            unit = inventory.units[1]
            result = resolve_anchor(anchor[anchor.index("mengisi"):], unit, inventory)
            self.assertTrue(result.ok, result.message)
            self.assertIsNone(verify_anchor(inventory, unit, result))
        inventory = build_inventory("## A\n\nPelanggan wajib mengisi nama lengkap di formulir.\n")
        unit = unit_of(inventory, "Pelanggan")
        self.assertFalse(resolve_anchor("WAJIB MENGISI NAMA LENGKAP", unit, inventory).ok)              # no casefold
        wide = build_inventory("## A\n\nGunakan kode ABC123 untuk semua pelanggan terdaftar.\n")
        self.assertFalse(resolve_anchor("kode ＡＢＣ１２３ untuk semua", unit_of(wide, "Gunakan"), wide).ok)   # no NFKC


class UniqueAnchorTest(Case):
    def test_an_anchor_found_twice_is_ambiguous(self):
        inventory = inventory_of("Catat hasil kerja harian. Catat hasil kerja harian lagi bila perlu.")
        unit = unit_of(inventory, "Catat")
        refused = resolve_anchor("Catat hasil kerja harian", unit, inventory)
        self.assertEqual((refused.ok, refused.code, refused.count), (False, "ANCHOR_AMBIGUOUS", 2))
        self.assertIn("lebih panjang", refused.message)
        self.assertTrue(resolve_anchor("harian lagi bila perlu", unit, inventory).ok)

    def test_ambiguity_rejects_only_that_rule(self):
        inventory = inventory_of("Catat hasil kerja harian. Catat hasil kerja harian lagi bila perlu.",
                                 "Engineer wajib menutup tiket yang sudah selesai dikerjakan.")
        a, b = (unit_of(inventory, "Catat").unit_key, unit_of(inventory, "Engineer").unit_key)
        rules = [{"local_key": "r1", "primary": [{"unit_id": a, "anchor": "Catat hasil kerja harian"}], "support_unit_ids": [],
                  "requirement": "Hasil kerja dicatat", "obligation": "MUST", "subject": "TICKET_STATE", "scope_text": "", "exception_text": ""},
                 {"local_key": "r2", "primary": [{"unit_id": b, "anchor": "wajib menutup tiket"}], "support_unit_ids": [],
                  "requirement": "Tiket ditutup", "obligation": "MUST", "subject": "TICKET_STATE", "scope_text": "", "exception_text": ""}]
        result = check_extract(rules, [], build_batch(inventory, "EXTRACT", 1, [inventory.get(a), inventory.get(b)]), inventory, set())
        self.assertEqual([r.model_key for r in result.rules], ["r2"])
        self.assertEqual([e.code for e in result.errors], ["ANCHOR_AMBIGUOUS"])
        self.assertEqual(result.anchors_rejected, 1)
        self.assertEqual(result.retry_keys, [a])
        link = result.rules[0].primary[0]
        self.assertEqual(inventory.src.text[link.abs_start:link.abs_end], link.matched)         # source slice, not model text
        self.assertEqual(inventory.get(b).text[link.rel_start:link.rel_end], link.matched)

    def test_an_anchor_that_belongs_to_another_unit_points_at_that_unit(self):
        inventory = inventory_of("Engineer wajib menutup tiket yang sudah selesai dikerjakan.",
                                 "Password dilarang ditulis di journal maupun di komentar tiket.")
        a, b = (unit_of(inventory, "Engineer").unit_key, unit_of(inventory, "Password").unit_key)
        rule = {"local_key": "r1", "primary": [{"unit_id": a, "anchor": "dilarang ditulis di journal"}], "support_unit_ids": [],
                "requirement": "Password tidak ditulis", "obligation": "MUST_NOT", "subject": "JOURNAL_ENTRY",
                "scope_text": "", "exception_text": ""}
        result = check_extract([rule], [], build_batch(inventory, "EXTRACT", 1, [inventory.get(a), inventory.get(b)]), inventory, set())
        self.assertEqual(result.rules, [])
        self.assertEqual(result.errors[0].code, "ANCHOR_WRONG_UNIT")
        self.assertIn(b, result.errors[0].message)
        self.assertEqual(result.errors[0].units, (a,))

    def test_minimum_length_after_projection_but_a_short_unit_may_be_cited_whole(self):
        inventory = inventory_of("Engineer wajib menutup tiket yang sudah selesai dikerjakan.", "Simpan.")
        unit = unit_of(inventory, "Engineer")
        self.assertEqual(resolve_anchor("**wajib**", unit, inventory).code, "ANCHOR_TOO_SHORT")
        self.assertGreaterEqual(MIN_ALNUM, 8)
        self.assertTrue(resolve_anchor("Simpan.", unit_of(inventory, "Simpan"), inventory).ok)
        self.assertEqual(resolve_anchor("x" * 401, unit, inventory).code, "ANCHOR_TOO_LONG")

    def test_verify_anchor_catches_an_offset_that_does_not_match_the_source(self):
        inventory = inventory_of("Engineer wajib menutup tiket yang sudah selesai dikerjakan.")
        unit = unit_of(inventory, "Engineer")
        good = resolve_anchor("wajib menutup tiket yang sudah", unit, inventory)
        self.assertIsNone(verify_anchor(inventory, unit, good))
        shifted = dataclasses.replace(good, abs_start=good.abs_start + 1, abs_end=good.abs_end + 1)
        self.assertIn("kanonik", verify_anchor(inventory, unit, shifted))


if __name__ == "__main__":
    unittest.main()
