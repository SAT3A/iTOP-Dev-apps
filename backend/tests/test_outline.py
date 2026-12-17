import json
import os
import sys
import unittest
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.integrations.outline import OutlineClient, OutlineError  # noqa: E402
from app.integrations.source_text import find_image_refs, make_preview, slugify  # noqa: E402

KEY = "ol_api_test_key_value"
DOC_ID = "c0584876-b33a-4e18-ac22-b01d25a7eb7a"


def client(handler):
    return OutlineClient("https://wiki.example.test", KEY, transport=httpx.MockTransport(handler))


def reply(data, status=200):
    return httpx.Response(status, json={"ok": status < 400, "data": data})


class OutlineClientTest(unittest.TestCase):
    def test_auth_info(self):
        def handler(request):
            self.assertEqual(request.url.path, "/api/auth.info")
            self.assertEqual(request.headers["authorization"], f"Bearer {KEY}")
            return reply({"user": {"name": "Svc", "email": "x@y.z"}, "team": {"name": "MOV"}})

        self.assertEqual(client(handler).auth_info(), {"user": "Svc", "workspace": "MOV"})

    def test_search_titles(self):
        seen = {}

        def handler(request):
            seen["path"] = request.url.path
            seen["body"] = json.loads(request.content)
            return reply([{"id": DOC_ID, "title": "IT Operations Ticket Documentation & Handover Policy",
                           "updatedAt": "2026-12-01T00:00:00Z"}, {"title": "tanpa id"}])

        result = client(handler).search_titles("IT Operations", 5, 0)
        self.assertEqual(seen["path"], "/api/documents.search_titles")
        self.assertEqual(seen["body"]["query"], "IT Operations")
        self.assertEqual([item["id"] for item in result], [DOC_ID])

    def test_export_accepts_raw_markdown(self):
        def handler(request):
            self.assertEqual(request.url.path, "/api/documents.export")
            self.assertEqual(request.headers["accept"], "text/markdown")
            self.assertEqual(json.loads(request.content), {"id": DOC_ID})
            return httpx.Response(200, text="# Policy\n\n## 1. Approval",
                                  headers={"content-type": "text/markdown; charset=utf-8"})

        self.assertEqual(client(handler).export_markdown(DOC_ID), "# Policy\n\n## 1. Approval")

    def test_export_accepts_json_data(self):
        text = client(lambda request: reply("# Policy")).export_markdown(DOC_ID)
        self.assertEqual(text, "# Policy")

    def test_export_rejects_bad_input_and_content(self):
        def never(request):
            raise AssertionError("must not call Outline")

        with self.assertRaises(OutlineError) as caught:
            client(never).export_markdown("../../etc/passwd")
        self.assertEqual(caught.exception.status, 422)
        with self.assertRaises(OutlineError):
            client(lambda request: reply("  ")).export_markdown(DOC_ID)
        with self.assertRaises(OutlineError):
            client(lambda request: reply({"not": "text"})).export_markdown(DOC_ID)
        with self.assertRaises(OutlineError) as caught:
            client(lambda request: httpx.Response(200, text="x" * 1_000_001)).export_markdown(DOC_ID)
        self.assertEqual(caught.exception.status, 413)

    def test_http_errors_are_mapped_without_leaking_the_key(self):
        for status, expected in ((401, 502), (403, 502), (404, 404), (429, 503), (500, 502)):
            with self.subTest(status=status), self.assertRaises(OutlineError) as caught:
                client(lambda request, s=status: httpx.Response(s, json={"ok": False})).export_markdown(DOC_ID)
            self.assertEqual(caught.exception.status, expected)
            self.assertNotIn(KEY, str(caught.exception))

    def test_requires_https_and_configuration(self):
        os.environ.pop("OUTLINE_ALLOW_HTTP", None)
        with self.assertRaises(OutlineError):
            OutlineClient("http://wiki.example.test", KEY)
        with self.assertRaises(OutlineError):
            OutlineClient("", "")


class SourceTextTest(unittest.TestCase):
    def test_find_image_refs(self):
        markdown = ('![flow](/api/attachments.redirect?id=abc " =300x200")\n'
                    '<img src="https://x.test/a.png">\n![flow](/api/attachments.redirect?id=abc)')
        self.assertEqual(find_image_refs(markdown),
                         ["/api/attachments.redirect?id=abc", "https://x.test/a.png"])

    def test_slugify(self):
        self.assertEqual(slugify("IT Operations Ticket Documentation & Handover Policy"),
                         "it-operations-ticket-documentation-handover-policy")
        self.assertEqual(slugify("???"), "")

    def test_make_preview(self):
        short = make_preview("# A\nb")
        self.assertFalse(short["preview_truncated"])
        self.assertEqual(short["line_count"], 2)
        long = make_preview("\n".join(f"line {i}" for i in range(100)))
        self.assertTrue(long["preview_truncated"])
        self.assertEqual(len(long["preview"].split("\n")), 25)
        self.assertLessEqual(len(make_preview("x" * 5000)["preview"]), 1500)


if __name__ == "__main__":
    unittest.main()
