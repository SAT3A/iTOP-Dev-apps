"""Local extraction. Untrusted filenames are display metadata only."""
import base64
import hashlib
import json
import os
import subprocess
import zipfile
from pathlib import Path
from xml.etree import ElementTree

import httpx


class Blocked(Exception):
    """Stop the download queue on access or connectivity errors."""


class Unsupported(Exception):
    pass


def download(remote_id, path):
    base = os.getenv("ITOP_BASE_URL", "https://itopdev.mov.co.id").rstrip("/")
    token = os.getenv("ITOP_REST_TOKEN")
    if base != "https://itopdev.mov.co.id" or not token:
        raise Blocked("Download perlu ITOP_REST_TOKEN dengan akses REST/JSON ke Attachment di iTop DEV.")
    maximum = int(os.getenv("ATTACHMENT_MAX_SIZE_MB", "25")) * 1024**2
    request = {"operation": "core/get", "class": "Attachment",
               "key": int(remote_id), "output_fields": "contents"}
    # REST wraps binary data in base64. Bound the decoded HTTP body before parsing JSON.
    envelope_limit = 4 * ((maximum + 2) // 3) + 1024**2
    body = bytearray()
    try:
        with httpx.stream("POST", base + "/webservices/rest.php", params={"version": "1.3"},
                          data={"json_data": json.dumps(request)},
                          headers={"Auth-Token": token}, timeout=45,
                          follow_redirects=False) as response:
            if response.status_code in (401, 403):
                raise Blocked(f"REST iTop HTTP {response.status_code}. Periksa izin REST/JSON dan akses Attachment.")
            if response.status_code != 200:
                raise Blocked(f"REST iTop HTTP {response.status_code}. Periksa endpoint DEV.")
            for chunk in response.iter_bytes(65536):
                if len(body) + len(chunk) > envelope_limit:
                    raise Unsupported("Respons REST melebihi batas ukuran.")
                body.extend(chunk)
    except httpx.HTTPError:
        raise Blocked("Koneksi REST iTop gagal. Periksa jaringan dan TLS.") from None
    try:
        result = json.loads(body)
    except (ValueError, UnicodeError):
        raise Blocked("Respons REST bukan JSON. Periksa autentikasi iTop.") from None
    if not isinstance(result, dict) or result.get("code") != 0:
        code = result.get("code") if isinstance(result, dict) else None
        number = code if isinstance(code, int) else "?"
        raise Blocked(f"REST core/get gagal (kode {number}). Periksa izin dan konfigurasi REST/JSON.")
    objects = result.get("objects") or {}
    record = objects.get(f"Attachment::{int(remote_id)}") if isinstance(objects, dict) else None
    if not record or record.get("code", 0) != 0:
        raise ValueError("Attachment tidak ditemukan atau tidak dapat dibaca.")
    file = record.get("fields", {}).get("contents")
    if not isinstance(file, dict) or not isinstance(file.get("data"), str):
        raise Blocked("REST tidak mengembalikan contents.data. Periksa akses ke isi file.")
    try:
        binary = base64.b64decode(file["data"], validate=True)
    except ValueError:
        raise Blocked("Format data attachment tidak valid.") from None
    if not binary:
        raise ValueError("File kosong.")
    if len(binary) > maximum:
        raise Unsupported("Ukuran file melebihi batas.")
    path.write_bytes(binary)
    name = str(file.get("filename") or f"Attachment {remote_id}").replace(chr(0), "")[:512]
    return name, str(file.get("mimetype") or ""), len(binary), hashlib.sha256(binary).hexdigest()


def detect(path):
    with path.open("rb") as f:
        header = f.read(1024)
    if b"%PDF-" in header:
        return "application/pdf"
    if header.startswith(bytes.fromhex("89504e470d0a1a0a")):
        return "image/png"
    if header.startswith(bytes.fromhex("ffd8ff")):
        return "image/jpeg"
    if zipfile.is_zipfile(path):
        with zipfile.ZipFile(path) as archive:
            if "word/document.xml" in archive.namelist():
                return "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    raise Unsupported("Format file belum didukung.")


def docx_text(path):
    with zipfile.ZipFile(path) as archive:
        if archive.getinfo("word/document.xml").file_size > 32 * 1024**2:
            raise Unsupported("Dokumen terlalu besar.")
        xml = archive.read("word/document.xml")
    if b"<!DOCTYPE" in xml:
        raise Unsupported("XML dokumen tidak didukung.")
    root = ElementTree.fromstring(xml)
    # Body paragraphs, including those nested in table cells.
    return "\n".join("".join(node.text or "" for node in p.iterfind(".//{*}t"))
                     for p in root.iterfind(".//{*}p"))


def ocr(image):
    if os.getenv("OCR_ENABLED", "true").lower() not in ("true", "1"):
        raise Unsupported("OCR dinonaktifkan.")
    result = subprocess.run(["tesseract", "stdin", "stdout", "-l", os.getenv("OCR_LANGUAGE", "eng+ind")],
                            input=image, capture_output=True, timeout=90, check=True)
    return result.stdout.decode("utf-8").strip()


def pdf_text(pages):
    threshold = int(os.getenv("OCR_MIN_TEXT_LENGTH", "50"))
    dpi = int(os.getenv("OCR_RENDER_DPI", "300"))
    texts, methods = [], set()
    for page in pages:
        text = page.get_text().strip()
        method = "native"
        if len("".join(text.split())) < threshold:
            if page.rect.width * page.rect.height * (dpi / 72) ** 2 > 32_000_000:
                raise Unsupported("Resolusi halaman melebihi batas.")
            candidate = ocr(page.get_pixmap(dpi=dpi, alpha=False).tobytes("png"))
            if len(candidate) >= len(text):
                text, method = candidate, "ocr"
        methods.add(method)
        texts.append(text)
    return "\n\n".join(texts), "hybrid" if len(methods) > 1 else next(iter(methods), "native"), len(texts)


def extract(path, mime):
    if mime == "application/pdf":
        import pymupdf
        with pymupdf.open(path, filetype="pdf") as doc:
            if doc.needs_pass or len(doc) > 250:
                raise Unsupported("PDF terkunci atau lebih dari 250 halaman.")
            return pdf_text(doc)
    if mime.startswith("image/"):
        return ocr(path.read_bytes()), "ocr", 1
    return docx_text(path), "native", None
