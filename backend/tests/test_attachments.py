import os
import unittest
import zipfile
from contextlib import nullcontext
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

from app.db import connect
from app.tickets.extraction import Blocked, detect, download, extract, pdf_text
from app.integrations.itop import ItopMcp
from app.main import app
from app.tickets.worker import step


class ExtractionTests(unittest.TestCase):
    def test_docx_table(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "payload"
            with zipfile.ZipFile(path, "w") as doc:
                doc.writestr("word/document.xml", """<document xmlns="urn:word"><body>
                    <p><r><t>Main</t></r></p><tbl><tr><tc><p><r><t>Cell</t></r></p></tc></tr></tbl>
                    </body></document>""")
            self.assertEqual(extract(path, detect(path)), ("Main\nCell", "native", None))

    @patch.dict(os.environ, OCR_MIN_TEXT_LENGTH="50")
    @patch("app.tickets.extraction.ocr", return_value="OCR evidence")
    def test_hybrid(self, ocr):
        first, second = MagicMock(), MagicMock()
        first.get_text.return_value = "a"*50
        second.get_text.return_value = "    "
        second.rect.width = second.rect.height = 100
        self.assertEqual(pdf_text([first, second]), ("a"*50+"\n\nOCR evidence", "hybrid", 2))
        first.get_pixmap.assert_not_called()
        ocr.assert_called_once()

    @patch.dict(os.environ, ITOP_REST_TOKEN="fake", ITOP_BASE_URL="https://itopdev.mov.co.id")
    @patch("app.tickets.extraction.httpx.stream")
    def test_login_rejected(self, stream):
        response = stream.return_value.__enter__.return_value
        response.status_code = 200
        response.iter_bytes.return_value = [b"<html>login</html>"]
        with self.assertRaises(Blocked):
            download(1, None)


    @patch.dict(os.environ, ITOP_REST_TOKEN="fake")
    @patch("app.tickets.extraction.httpx.stream")
    def test_rest_download(self, stream):
        response = stream.return_value.__enter__.return_value
        response.status_code = 200
        response.iter_bytes.return_value = [
            b'{"code":0,"objects":{"Attachment::14466":{"code":0,"fields":{"contents":',
            b'{"data":"YWJj","filename":"example.pdf","mimetype":"application/pdf"}}}}}']
        with TemporaryDirectory() as folder:
            path = Path(folder) / "payload"
            self.assertEqual(download(14466, path)[:3], ("example.pdf", "application/pdf", 3))
            self.assertEqual(path.read_bytes(), b"abc")
        self.assertEqual(stream.call_args.kwargs["headers"], {"Auth-Token": "fake"})
        self.assertFalse(stream.call_args.kwargs["follow_redirects"])
        for status in (401, 403):
            response.status_code = status
            with self.assertRaises(Blocked):
                download(14466, None)
        response.status_code = 200
        response.iter_bytes.return_value = [b'{"code":1,"message":"denied"}']
        with self.assertRaises(Blocked):
            download(14466, None)

    @patch.dict(os.environ, ITOP_PAT_TOKEN="mcp-only", ITOP_REST_TOKEN="")
    @patch("app.tickets.extraction.httpx.stream")
    def test_no_implicit_token_reuse(self, stream):
        with self.assertRaises(Blocked):
            download(14466, None)
        stream.assert_not_called()


class QueueTests(unittest.TestCase):
    def test_sync_and_worker(self):
        with connect() as db:
            db.autocommit = True
            for table in ("tickets", "ticket_attachments", "ticket_syncs"):
                db.execute(f"CREATE TEMP TABLE {table} (LIKE public.{table} INCLUDING ALL)")
            # Isolate serial defaults as well as rows.
            for table in ("tickets","ticket_syncs"):
                db.execute(f"CREATE TEMP SEQUENCE tmp_{table}")
                db.execute(f"ALTER TABLE pg_temp.{table} ALTER COLUMN id SET DEFAULT nextval('tmp_{table}')")
            with patch("app.tickets.api.connect", return_value=nullcontext(db)), TestClient(app) as client:
                self.exercise(db, client)

    def exercise(self, db, client):
        today = db.execute("SELECT (now() AT TIME ZONE 'Asia/Jakarta')::date d").fetchone()["d"]
        source = object.__new__(ItopMcp)
        tickets = f"""class Incident:
  id, friendlyname, ref, title, operational_status, start_date
Incident (Total number of objects found: 2) {{
  20, "I-20", "I-20", "Office, LAN", "closed", "{today} 00:00:00"
  21, "I-21", "I-21", "Old", "closed", "2020-01-01 01:00:00"
}}"""
        files = """class Attachment:
  id, friendlyname, temp_id, item_class, item_id, creation_date
Attachment (Total number of objects found: 2) {
  12, "Incident ", "", "Incident", "20", "2024-05-01 10:22:00"
  13, "Incident ", "", "Incident", "20", "2024-05-01 10:22:00"
}"""
        with patch("app.tickets.worker.ItopMcp") as factory, patch.object(source, "tool") as tool:
            factory.return_value.session.return_value=nullcontext(source)
            tool.side_effect=[tickets, files, "Found: 0", files]
            self.assertEqual(client.post("/ticket-sync").status_code, 202)
            self.assertEqual(client.post("/ticket-sync").status_code, 409)
            step(db)
            self.assertEqual(client.get("/ticket-sync/1").json()["status"], "completed")
            self.assertEqual(len(client.get("/tickets").json()), 2)
            for period in ("today", "7d", "30d"):
                self.assertEqual(len(client.get("/tickets?period="+period).json()), 1)
            self.assertEqual(len(client.get("/tickets?has_attachment=false").json()), 1)
            with patch("app.tickets.worker.download", side_effect=Blocked("access")):
                step(db)
                self.assertFalse(step(db))
            blocked=client.get("/attachments/statistics").json()["blocked"]
            url="/attachments/"+blocked["id"]
            self.assertEqual(client.post(url+"/retry").status_code, 202)
            with patch("app.tickets.worker.download", return_value=("a.png","image/png",10,"hash")), \
                    patch("app.tickets.worker.detect",return_value="image/png"), \
                    patch("app.tickets.worker.extract",return_value=("result","ocr",1)) as extractor:
                step(db)
                step(db)
                extractor.assert_called_once()
            self.assertEqual(client.get(url).json()["extracted_text"], "result")
            next_id = client.post("/ticket-sync").json()["id"]
            step(db)
            self.assertIn("last_update",tool.call_args_list[2].args[1]["oql"])
            self.assertEqual(client.get(f"/ticket-sync/{next_id}").json()["status"], "completed")
            self.assertFalse(step(db))
            self.assertEqual(len(client.get("/tickets/1/attachments").json()), 2)
            self.assertEqual(client.get("/tickets?has_attachment=true").json()[0]["completed"], 2)
