"""Offline smoke test for the worker image. No network, PAT or database needed."""
from pathlib import Path
from tempfile import TemporaryDirectory

from app.tickets.extraction import detect, extract


def check():
    import pymupdf

    with TemporaryDirectory() as folder, pymupdf.open() as source:
        payload = Path(folder) / "payload"
        page = source.new_page(width=480, height=155)
        page.insert_text((32, 85), "NETWORK EVIDENCE 2026", fontsize=28)
        pixels = page.get_pixmap(dpi=180)
        for fmt in ("png", "jpeg"):
            payload.write_bytes(pixels.tobytes(fmt))
            text, method, _ = extract(payload, detect(payload))
            assert method == "ocr" and "NETWORK" in text.upper(), fmt
        with pymupdf.open() as pdf:
            first = pdf.new_page()
            first.insert_text((30, 70), "Native document with enough characters to bypass the OCR step.")
            scan = pdf.new_page(width=480, height=155)
            scan.insert_image(scan.rect, stream=pixels.tobytes("png"))
            payload.write_bytes(pdf.tobytes())
        text, method, pages = extract(payload, detect(payload))
        assert method == "hybrid" and pages == 2 and "NETWORK" in text.upper() and "Native" in text
        print("PNG, JPEG, mixed PDF OK")


if __name__ == "__main__":
    check()
