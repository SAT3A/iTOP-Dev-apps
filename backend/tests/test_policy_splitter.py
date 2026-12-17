import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.policy.shared.splitter import locate, split_markdown  # noqa: E402

DOC = """Pengantar sebelum heading.

# Judul

Isi judul.

## 1. Satu

Kalimat satu.

```
## ini bukan heading
# juga bukan
```

### Sub-bagian

Masih bagian satu.

## 2. Dua

~~~
## di dalam fence tilde
~~~

Penutup.
"""


class SplitTest(unittest.TestCase):
    def test_sections_headings_and_ids(self):
        result = split_markdown(DOC)
        self.assertEqual([s.section_id for s in result.sections], ["sec-0", "sec-1", "sec-2", "sec-3"])
        self.assertEqual([s.heading for s in result.sections], [None, "Judul", "1. Satu", "2. Dua"])
        self.assertEqual([s.level for s in result.sections], [None, 1, 2, 2])
        self.assertEqual(result.sections[2].anchor, "1-satu")

    def test_headings_inside_fences_and_h3_do_not_split(self):
        result = split_markdown(DOC)
        one = result.sections[2]
        self.assertIn("## ini bukan heading", one.text)
        self.assertIn("### Sub-bagian", one.text)
        self.assertIn("## di dalam fence tilde", result.sections[3].text)

    def test_sections_tile_the_document(self):
        result = split_markdown(DOC)
        self.assertEqual(result.sections[0].start_offset, 0)
        for left, right in zip(result.sections, result.sections[1:]):
            self.assertEqual(left.end_offset, right.start_offset)
        self.assertEqual(result.sections[-1].end_offset, len(result.text))
        self.assertEqual("".join(s.text for s in result.sections), result.text)

    def test_line_numbers(self):
        result = split_markdown(DOC)
        lines = DOC.split("\n")
        for section in result.sections:
            first = lines[section.start_line - 1]
            self.assertTrue(section.text.startswith(first))
        self.assertEqual(result.sections[1].start_line, 3)
        self.assertEqual(result.line_of(result.sections[2].start_offset), result.sections[2].start_line)

    def test_crlf_bom_and_hash_are_stable(self):
        plain = split_markdown(DOC)
        windows = split_markdown("\ufeff" + DOC.replace("\n", "\r\n"))
        self.assertEqual(plain.normalized_hash, windows.normalized_hash)
        self.assertEqual([s.content_hash for s in plain.sections], [s.content_hash for s in windows.sections])

    def test_content_hash_changes_only_for_the_edited_section(self):
        before = split_markdown(DOC)
        after = split_markdown(DOC.replace("Kalimat satu.", "Kalimat satu diubah."))
        self.assertEqual([a.content_hash == b.content_hash for a, b in zip(before.sections, after.sections)],
                         [True, True, False, True])

    def test_edge_cases(self):
        self.assertEqual(split_markdown("").sections, ())
        self.assertEqual(split_markdown("\n\n  \n").sections, ())
        only_text = split_markdown("hanya teks\nbaris dua")
        self.assertEqual(len(only_text.sections), 1)
        self.assertIsNone(only_text.sections[0].heading)
        twin = split_markdown("# A\n\n# A\n\n## 1. x\ntext\n")
        self.assertEqual(len(twin.sections), 3)
        self.assertEqual(twin.sections[0].end_line, 1)

    def test_heading_syntax(self):
        result = split_markdown("## C#\ntext\n## Judul ##\nx\n##tanpa-spasi\ny\n####### tujuh\nz\n")
        self.assertEqual([s.heading for s in result.sections], ["C#", "Judul"])
        self.assertIn("##tanpa-spasi", result.sections[1].text)

    def test_unclosed_fence_swallows_the_rest(self):
        result = split_markdown("## A\n```\ncode\n## B\n")
        self.assertEqual(len(result.sections), 1)

    def test_inline_triple_backticks_do_not_open_a_fence(self):
        result = split_markdown("## A\nteks ```inline``` teks\n## B\nisi\n")
        self.assertEqual([s.heading for s in result.sections], ["A", "B"])


class LocateTest(unittest.TestCase):
    TEXT = "Satu dua tiga.\n\nEmpat   lima\nenam.\n\nSatu dua tiga."

    def test_exact(self):
        match = locate(self.TEXT, "dua tiga")
        self.assertEqual((match.start, match.end, match.mode), (5, 13, "exact"))

    def test_whitespace_tolerant(self):
        match = locate(self.TEXT, "Empat lima enam.")
        self.assertEqual(match.mode, "whitespace")
        self.assertEqual(self.TEXT[match.start:match.end], "Empat   lima\nenam.")

    def test_range_restriction_and_first_occurrence(self):
        second = self.TEXT.rindex("Satu")
        self.assertEqual(locate(self.TEXT, "Satu dua tiga.").start, 0)
        self.assertEqual(locate(self.TEXT, "Satu dua tiga.", 5).start, second)
        self.assertIsNone(locate(self.TEXT, "Empat", 0, 10))

    def test_not_found_and_blank(self):
        self.assertIsNone(locate(self.TEXT, "tidak ada"))
        self.assertIsNone(locate(self.TEXT, "   "))
        self.assertIsNone(locate(self.TEXT, ""))

    def test_quote_must_match_words_not_just_whitespace(self):
        self.assertIsNone(locate(self.TEXT, "Empat limaenam"))


class RealSopSmokeTest(unittest.TestCase):
    """Runs only when the SOP file exists at the repo root (it is git-ignored)."""

    PATH = Path(__file__).resolve().parents[2] / "it-operations-ticket-documentation-handover-policy.md"

    def test_real_sop_splits_cleanly(self):
        if not self.PATH.exists():
            self.skipTest("SOP file not present")
        with open(self.PATH, encoding="utf-8-sig") as handle:
            result = split_markdown(handle.read())
        self.assertGreaterEqual(len(result.sections), 40)
        self.assertEqual(len({s.section_id for s in result.sections}), len(result.sections))
        self.assertEqual("".join(s.text for s in result.sections), result.text[result.sections[0].start_offset:])


if __name__ == "__main__":
    unittest.main()
