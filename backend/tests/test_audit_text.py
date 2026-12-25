import unittest
from unittest.mock import patch

from app.audit.masking import mask_sensitive
from app.audit.normalization import normalize_text
from app.audit.processing import _select


class TextTests(unittest.TestCase):
    def test_plain_empty_and_null(self):
        for raw, expected in [
            (None, None),
            ("", ""),
            ("   ", ""),
            ("Plain prose.", "Plain prose."),
            ("  a   b   ", "a b"),
            ("A\r\n\r\n\r\nB\rC", "A\n\nB\nC"),
        ]:
            with self.subTest(raw=raw):
                self.assertEqual(normalize_text(raw).text, expected)

    def test_visible_html_and_entities(self):
        raw = (
            "<p>CPU&nbsp; &gt; 90% &amp; A</p><style>hidden</style>"
            '<p>Go<br><a href="https://example.invalid">here</a></p>'
            '<img src="https://example.invalid/pic"><script>hidden()</script>'
        )
        with patch("socket.socket.connect", side_effect=AssertionError("network")):
            self.assertEqual(normalize_text(raw).text, "CPU > 90% & A\n\nGo\nhere")
        self.assertEqual(normalize_text("A&nbsp;&amp;&#32;B").text, "A & B")

    def test_lists_table_and_pre(self):
        raw = (
            '<ul><li>Check</li><li>Report</li></ul><ol start="3"><li>Test</li></ol>'
            "<table><tr><th>Host</th><th>Port</th></tr><tr><td>lab</td><td>443</td></tr></table>"
            "<pre>if x:\n    check(  x  )</pre>"
        )
        text = normalize_text(raw).text
        for part in (
            "- Check\n- Report",
            "3. Test",
            "Host | Port",
            "lab | 443",
            "if x:\n    check(  x  )",
        ):
            self.assertIn(part, text)

    def test_unclosed_html(self):
        self.assertEqual(
            normalize_text("<p>Still <b>visible<script>discard").text, "Still visible"
        )
        self.assertEqual(normalize_text("<div><br></div>").text, "")
        self.assertEqual(normalize_text("<ul><li>&nbsp;</li></ul>").text, "")

    def test_operators_and_technical_values(self):
        text = (
            "CPU < 70% and Memory > 80% <= 99% >= 5%\n"
            "a <b && c > d\n"
            "arn:aws:ec2:ap-southeast-1:000000000000:instance/i-0123456789abcdef0\n"
            "ERROR  HTTP 503  192.0.2.1:443  R-036724\n"
            "2026-10-15 11:14:17  lab.example.invalid\n"
            "https://example.invalid/test?port=443&mode=check&copy=1"
        )
        self.assertEqual(normalize_text(text).text, text)
        self.assertEqual(mask_sensitive(text).text, text)

    def test_technical_whitespace(self):
        text = (
            'Traceback (most recent call last):\n  File "lab.py", line 1\n'
            '    run(  x  )\nERROR  retry\ncurl  -H "two  spaces"  https://example.invalid\n'
            "config:\n    timeout:  5"
        )
        self.assertEqual(normalize_text(text).text, text)

    def test_fallback_and_no_concatenation(self):
        for message in (None, "", " \t", "<div><br></div>"):
            source, _, clean = _select(
                {"message": message, "message_html": "<p>Use this</p>"}
            )
            self.assertEqual((source, clean.text), ("MESSAGE_HTML", "Use this"))
        self.assertEqual(_select({"message_html": "<p>HTML</p>"})[0], "MESSAGE_HTML")
        self.assertEqual(_select({"message_html": "<p>&nbsp;</p>"})[0], "EMPTY")
        source, raw, clean = _select({"message": "Once", "message_html": "<b>Once</b>"})
        self.assertEqual((source, raw, clean.text), ("MESSAGE", "Once", "Once"))

    def test_recognized_signatures(self):
        for signoff in ("Regards,", "Salam hormat,", "Terima kasih,"):
            raw = (
                "Restart approved.\n\n"
                + signoff
                + "\nDemo User\nPT Synthetic Lab\nEmail: demo@example.invalid\nPhone: 00000000"
            )
            result = normalize_text(raw)
            self.assertTrue(result.removed_footer)
            self.assertEqual(result.text, "Restart approved.")

    def test_disclaimers(self):
        for disclaimer in (
            "This email is confidential and intended only for the recipient.",
            "Disclaimer: This message may contain confidential information.",
            "Email ini bersifat rahasia dan hanya ditujukan untuk penerima.",
            "Please consider the environment before printing this email.",
        ):
            self.assertEqual(
                normalize_text("Keep this\n" + disclaimer).text, "Keep this"
            )

    def test_ambiguous_signatures_are_preserved(self):
        for raw in (
            "Regards,\nDemo User",
            "Regards,\nPlease restart at 12:00.",
            "Approved\nRegards,\nDemo User\nRestart Production\nuser@example.invalid",
            "Hubungi demo@example.invalid untuk troubleshooting.",
            "This email is confidential. Restart approved.",
            "Regards\nHTTP 503 on 192.0.2.7",
        ):
            self.assertEqual(normalize_text(raw).text, raw)


class MaskTests(unittest.TestCase):
    def check_mask(self, text, secret, expected, count=1):
        result = mask_sensitive(text)
        self.assertTrue(secret not in result.text)
        self.assertEqual(len(result.detections), 1)
        detection = result.detections[0]
        self.assertEqual((detection.type, detection.occurrences), (expected, count))
        self.assertTrue(secret not in detection.model_dump_json())

    def test_password_and_api_key_assignments(self):
        value = "synthetic" + "value"
        self.check_mask(f"password={value}\nPassword: {value}", value, "PASSWORD", 2)
        self.check_mask(f'"password": "{value} extra"', value, "PASSWORD")
        self.check_mask(f"api_key='{value}'", value, "API_KEY")
        self.check_mask(f"X-API-Key: {value}", value, "API_KEY")
        self.check_mask(f"Database Password: {value}", value, "DATABASE_PASSWORD")
        self.check_mask(f"password=start&{value}", value, "PASSWORD")
        self.check_mask(f"token=Bearer {value}", value, "TOKEN")

    def test_aws_and_bearer(self):
        example = "AKIA" + "X" * 16
        self.check_mask(example, example, "AWS_ACCESS_KEY")
        value = "sample" * 6
        self.check_mask(
            "AWS_SECRET_ACCESS_KEY=" + value, value, "AWS_SECRET_ACCESS_KEY"
        )
        self.check_mask("Authorization: Bearer " + value, value, "BEARER_TOKEN")

    def test_private_key_and_database_uri(self):
        value = "synthetic" * 2
        self.check_mask(
            f"-----BEGIN RSA PRIVATE KEY-----\n{value}\n-----END RSA PRIVATE KEY-----",
            value,
            "PRIVATE_KEY",
        )
        self.check_mask(
            "postgresql://demo:" + value + "@db.invalid:5432/lab",
            value,
            "DATABASE_PASSWORD",
        )

    def test_url_secret_and_non_secret_parameters(self):
        result = mask_sensitive(
            "https://lab.invalid/path?token=synthetic&port=443&code=503"
        )
        self.assertTrue(
            result.text
            == "https://lab.invalid/path?token=[REDACTED_TOKEN]&port=443&code=503"
        )
        self.assertEqual(result.detections[0].type, "URL_SECRET")
