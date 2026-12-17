import unittest

import hashlib

from policy.document_manifest import assets_summary, build_manifest, verify_snapshot
from app.policy.shared.splitter import normalize_newlines


class DocumentManifestTests(unittest.TestCase):
    def test_sections_skip_code_fences_and_preserve_heading_paths(self):
        markdown = "# Pertama\n## Anak\n### Rincian\n\n```md\n# Bukan Heading\n```\n# Kedua\nTeks"
        manifest = build_manifest(markdown)
        self.assertEqual([row["heading"] for row in manifest["sections"]], ["Pertama", "Anak", "Kedua"])
        self.assertEqual(manifest["sections"][0]["heading_path"], "Pertama")
        self.assertEqual(manifest["sections"][1]["heading_path"], "Pertama > Anak")
        self.assertEqual(manifest["sections"][2]["heading_path"], "Kedua")
        self.assertEqual(manifest["source_hash"], __import__("hashlib").sha256(normalize_newlines(markdown).encode()).hexdigest())

    def test_assets_are_sanitized_and_fences_ignored(self):
        markdown = ('# A\n![Diagram](../img/chart.png)\n[Dokumen](https://docs.example/policy.pdf?token=rahasia)\n'
                    '<img src="/assets/diagram.svg">\n```md\n![fake](https://bad.example/x.png)\n```')
        manifest = build_manifest(markdown)
        self.assertEqual(len(manifest["assets"]), 3)
        self.assertEqual([asset["kind"] for asset in manifest["assets"]], ["image", "attachment", "image"])
        serialized = repr(manifest)
        self.assertNotIn("?token=", serialized)
        self.assertNotIn("rahasia", serialized)
        self.assertNotIn("docs.example/policy.pdf", serialized)
        self.assertEqual(assets_summary(manifest), {"status": "ASSETS_PENDING", "references": 3, "pending": 3})

    def test_no_asset_summary(self):
        manifest = build_manifest("# Kebijakan\nTeks sintetis.")
        self.assertEqual(manifest["assets"], [])
        self.assertEqual(assets_summary(manifest), {"status": "NO_ASSETS", "references": 0, "pending": 0})

    def test_snapshot_verification_distinguishes_raw_and_normalized_hashes(self):
        source = "\ufeff# Sintetis\r\nIsi dokumen.\r\n"
        raw_hash = hashlib.sha256(source.encode("utf-8")).hexdigest()
        normalized_hash = hashlib.sha256(normalize_newlines(source).encode("utf-8")).hexdigest()
        self.assertEqual(verify_snapshot(source, raw_hash), (True, False))
        self.assertEqual(verify_snapshot(source, normalized_hash), (False, True))


if __name__ == "__main__":
    unittest.main()
