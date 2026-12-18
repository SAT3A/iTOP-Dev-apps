"""Single-consumer PostgreSQL queue for DEV."""
import argparse
import os
import time
from pathlib import Path
from tempfile import TemporaryDirectory

from app.db import connect
from app.tickets.extraction import Blocked, Unsupported, detect, download, extract
from app.tickets.inventory import synchronize
from app.integrations.itop import ItopMcp, SourceError


def temporary():
    root = os.getenv("ATTACHMENT_TEMP_DIR") or None
    if root:
        Path(root).mkdir(parents=True, exist_ok=True)
    return TemporaryDirectory(dir=root)


def process(db, row):
    key = row["id"]
    with temporary() as folder:
        path = Path(folder) / "payload"
        name, mime, size, digest = download(row["itop_attachment_id"], path)
        db.execute("""UPDATE ticket_attachments SET extraction_status='processing',
            file_name=%s, mime_type=%s, file_size=%s, file_hash=%s WHERE id=%s""",
                   (name, mime, size, digest, key))
        mime = detect(path)
        cached = db.execute("""SELECT extracted_text,extraction_method,page_count
            FROM ticket_attachments WHERE file_hash=%s AND extraction_status='completed' LIMIT 1""",
                            (digest,)).fetchone()
        if cached:
            text, method, pages = cached["extracted_text"], cached["extraction_method"], cached["page_count"]
        else:
            text, method, pages = extract(path, mime)
        text = text.replace(chr(0), "").strip()
        if not text:
            raise ValueError("Tidak ada teks yang terbaca.")
        db.execute("""UPDATE ticket_attachments SET mime_type=%s, extracted_text=%s, extraction_method=%s,
            page_count=%s, extraction_status='completed', extracted_at=now(), error_message=NULL WHERE id=%s""",
                   (mime, text, method, pages, key))


def step(db):
    job = db.execute("""UPDATE ticket_syncs SET status='running', started_at=now(),
        ticket_count=0, attachment_count=0 WHERE status='queued' RETURNING *""").fetchone()
    if job:
        try:
            with ItopMcp().session() as source:
                synchronize(db, source, job)
        except Exception as error:
            message = str(error) if isinstance(error, SourceError) else type(error).__name__
            db.execute("UPDATE ticket_syncs SET status='failed',finished_at=now(),error_summary=%s WHERE id=%s",
                       (message, job["id"]))
        return True
    row = db.execute("""UPDATE ticket_attachments SET extraction_status='downloading'
        WHERE id=(SELECT id FROM ticket_attachments WHERE extraction_status='pending'
          AND NOT EXISTS (SELECT 1 FROM ticket_attachments WHERE extraction_status='blocked')
          ORDER BY created_at, itop_attachment_id LIMIT 1) RETURNING id,itop_attachment_id""").fetchone()
    if not row:
        return False
    try:
        process(db, row)
    except Exception as error:
        state = "blocked" if isinstance(error, Blocked) else "unsupported" if isinstance(error, Unsupported) else "failed"
        message = str(error) if isinstance(error, (Blocked, Unsupported)) else type(error).__name__
        db.execute("UPDATE ticket_attachments SET extraction_status=%s,error_message=%s WHERE id=%s",
                   (state, message, row["id"]))
    return True


def run():
    with connect() as db:
        db.autocommit = True
        if not db.execute("SELECT pg_try_advisory_lock(473812, 2) AS ok").fetchone()["ok"]:
            raise SystemExit("Worker sudah aktif.")
        db.execute("UPDATE ticket_syncs SET status='queued' WHERE status='running'")
        db.execute("""UPDATE ticket_attachments SET extraction_status='pending'
            WHERE extraction_status IN ('downloading','processing')""")
        while True:
            if not step(db):
                time.sleep(3)


if __name__ == "__main__":
    from dotenv import load_dotenv
    load_dotenv()
    parser = argparse.ArgumentParser()
    parser.add_argument("--probe", type=int)
    args = parser.parse_args()
    if args.probe:
        try:
            with temporary() as folder:
                path = Path(folder) / "payload"
                _, _, size, _ = download(args.probe, path)
                mime = detect(path)
                text, method, pages = extract(path, mime)
                if not text.strip():
                    raise SystemExit("File terbaca tetapi hasil ekstraksi kosong.")
                print(mime, size, "bytes", method, pages, "pages", len(text.strip()), "characters")
        except (Blocked, Unsupported) as error:
            raise SystemExit(str(error)) from None
    else:
        run()
