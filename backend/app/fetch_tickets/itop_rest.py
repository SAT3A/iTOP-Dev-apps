"""KURIR: cara ngobrol sama REST API iTop (read-only: core/get & core/check_credentials).
Nggak tau apa-apa soal tiket. Cuma kirim request ke iTop, terima hasil.
"""

import json
import os
import re
from concurrent.futures import ThreadPoolExecutor
from time import sleep
from urllib.parse import urlsplit

import httpx


class ItopError(Exception):
    pass


class ItopApi:
    def __init__(self, base_url=None, token=None, timeout=30):
        base = (base_url or os.getenv("ITOP_BASE_URL") or "https://itopdev.mov.co.id").rstrip("/")
        self.token = token or os.getenv("ITOP_REST_TOKEN", "")
        if urlsplit(base).scheme != "https" or not self.token:
            raise ItopError("Set ITOP_BASE_URL (HTTPS) dan ITOP_REST_TOKEN")
        self.url = base + "/webservices/rest.php"
        self.http = httpx.Client(timeout=timeout)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.http.close()

    def _post(self, payload):
        """Kirim payload operasi ke REST API iTop dan validasi code == 0."""
        try:
            response = self.http.post(
                self.url,
                params={"version": "1.3"},
                data={"auth_token": self.token, "json_data": json.dumps(payload)},
            )
            response.raise_for_status()
            body = response.json()
        except httpx.HTTPStatusError as error:
            raise ItopError(f"iTop HTTP {error.response.status_code}") from None
        except (httpx.RequestError, ValueError):
            raise ItopError("Request ke iTop gagal / respons bukan JSON") from None
        if not isinstance(body, dict):
            raise ItopError("Respons iTop bukan objek JSON")
        if body.get("code") != 0:
            # Server messages can contain user data or the original payload.
            code = body.get("code")
            raise ItopError(f"iTop error {code if isinstance(code, int) else 'unknown'}")
        return body

    def check_credentials(self, username, password):
        """Cek validitas username/password user lewat core/check_credentials."""
        body = self._post(
            {
                "operation": "core/check_credentials",
                "user": username,
                "password": password,
            }
        )
        return body.get("authorized") is True

    def get(self, oql, fields, limit=100, page=1):
        """Satu halaman hasil OQL. Return (total, rows)."""
        ticket_class = re.match(r"\s*SELECT\s+(\w+)", oql, re.IGNORECASE)
        if not ticket_class:
            raise ItopError("OQL harus diawali SELECT <Class>")
        payload = {
            "operation": "core/get",  # sengaja dikunci: read-only
            "class": ticket_class[1],
            "key": oql,
            "output_fields": fields,
            "limit": limit,
            "page": page,
        }
        body = self._post(payload)
        found = re.fullmatch(r"Found: (\d+)", body.get("message", ""))
        if not found:
            raise ItopError("Format total iTop tidak dikenal")
        objects = body.get("objects") or {}
        if not isinstance(objects, dict):
            raise ItopError("Format daftar objek tidak valid")
        rows = []
        for obj in objects.values():
            if obj.get("code", 0) != 0 or not isinstance(obj.get("fields"), dict):
                raise ItopError("iTop tidak mengembalikan field objek")
            rows.append({**obj["fields"], "id": int(obj["key"])})
        return int(found[1]), rows

    def _read_page(self, oql, fields, size, page):
        """Retry only read failures. Halving the size preserves the exact offset."""
        try:
            return self.get(oql, fields, size, page)
        except ItopError as exc:
            if str(exc).startswith("iTop HTTP 4") and str(exc) != "iTop HTTP 429":
                raise
            sleep(2)
            try:
                return self.get(oql, fields, size, page)
            except ItopError as retry:
                if (
                    size < 2
                    or size % 2
                    or not str(retry).startswith(
                        ("iTop HTTP 5", "Request ke iTop gagal", "Format total iTop")
                    )
                ):
                    raise
            half = size // 2
            total, left = self._read_page(oql, fields, half, page * 2 - 1)
            if total <= (page * 2 - 1) * half:
                return total, left
            second, right = self._read_page(oql, fields, half, page * 2)
            if total != second:
                raise ItopError("Jumlah data berubah saat paging, ulangi")
            return total, left + right

    def get_all(self, oql, fields, page_size=100):
        """Read at most three pages concurrently, validate IDs and completeness."""
        seen = set()
        expected, first = self._read_page(oql, fields, page_size, 1)
        if expected > len(first) and len(first) < page_size:
            raise ItopError("Halaman pertama tidak lengkap")

        def validated(total, rows):
            if total != expected:
                raise ItopError("Jumlah data berubah saat paging, ulangi")
            for row in rows:
                if row["id"] in seen or len(seen) >= expected:
                    raise ItopError("ID duplikat atau jumlah melebihi total iTop")
                seen.add(row["id"])
                yield row

        yield from validated(expected, first)
        pages = (expected + page_size - 1) // page_size
        with ThreadPoolExecutor(max_workers=3) as workers:
            for start in range(2, pages + 1, 3):
                jobs = [
                    workers.submit(self._read_page, oql, fields, page_size, p)
                    for p in range(start, min(start + 3, pages + 1))
                ]
                for job in jobs:
                    yield from validated(*job.result())
        if len(seen) != expected:
            raise ItopError("Jumlah hasil iTop tidak lengkap")
