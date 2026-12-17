"""Read-only client for the Outline knowledge base API.

Three methods only: auth.info, documents.search_titles and documents.export.
Outline content is untrusted data: it is stored and displayed as text, never executed.
"""
import os
import re
from urllib.parse import urlparse

import httpx


DOCUMENT_ID = re.compile(r"^[A-Za-z0-9-]{8,64}$")  # UUID or urlId
MAX_MARKDOWN_BYTES = 1_000_000


class OutlineError(Exception):
    """Error with a message that is safe to show to the user (never contains the API key)."""

    def __init__(self, message, status=502):
        super().__init__(message)
        self.status = status


class OutlineClient:
    def __init__(self, base_url=None, api_key=None, transport=None, timeout=20.0):
        base = (base_url if base_url is not None else os.getenv("OUTLINE_URL", "")).strip().rstrip("/")
        self._key = api_key if api_key is not None else os.getenv("OUTLINE_API_KEY", "")
        if not base or not self._key:
            raise OutlineError("Integrasi Outline belum dikonfigurasi (OUTLINE_URL dan OUTLINE_API_KEY).", 503)
        parsed = urlparse(base)
        allow_http = parsed.scheme == "http" and os.getenv("OUTLINE_ALLOW_HTTP") == "1"
        if not parsed.netloc or (parsed.scheme != "https" and not allow_http):
            raise OutlineError("OUTLINE_URL harus berupa URL HTTPS.", 503)
        self._base = base
        self._transport = transport
        self._timeout = timeout

    def _post(self, method, payload=None, accept="application/json"):
        try:
            with httpx.Client(base_url=self._base, timeout=self._timeout, transport=self._transport,
                              follow_redirects=False) as client:
                response = client.post(f"/api/{method}", json=payload or {}, headers={
                    "Authorization": f"Bearer {self._key}", "Accept": accept,
                })
        except httpx.TimeoutException:
            raise OutlineError("Outline tidak merespons (timeout).", 504) from None
        except httpx.HTTPError:
            raise OutlineError("Outline tidak bisa dihubungi.", 502) from None
        if response.status_code in (401, 403):
            raise OutlineError("Outline menolak API key atau scope-nya.", 502)
        if response.status_code == 404:
            raise OutlineError("Dokumen Outline tidak ditemukan atau tidak bisa diakses.", 404)
        if response.status_code == 429:
            raise OutlineError("Outline membatasi request (rate limit). Coba lagi sebentar lagi.", 503)
        if response.status_code >= 400:
            raise OutlineError(f"Outline mengembalikan HTTP {response.status_code}.", 502)
        return response

    def _json(self, response):
        try:
            body = response.json()
        except ValueError:
            raise OutlineError("Respons Outline bukan JSON yang valid.", 502) from None
        if not isinstance(body, dict) or body.get("ok") is False or "data" not in body:
            raise OutlineError("Respons Outline tidak sesuai format yang diharapkan.", 502)
        return body

    def auth_info(self):
        data = self._json(self._post("auth.info"))["data"]
        if not isinstance(data, dict):
            raise OutlineError("Respons auth.info tidak sesuai format yang diharapkan.", 502)
        user, team = data.get("user") or {}, data.get("team") or {}
        return {
            "user": user.get("name") if isinstance(user, dict) else None,
            "workspace": team.get("name") if isinstance(team, dict) else None,
        }

    def search_titles(self, query, limit=10, offset=0):
        body = self._json(self._post("documents.search_titles", {
            "query": query, "limit": limit, "offset": offset,
        }))
        if not isinstance(body["data"], list):
            raise OutlineError("Respons pencarian Outline tidak sesuai format yang diharapkan.", 502)
        documents = []
        for item in body["data"]:
            document = item.get("document", item) if isinstance(item, dict) else None
            if not isinstance(document, dict) or not isinstance(document.get("id"), str) \
                    or not isinstance(document.get("title"), str):
                continue
            documents.append({
                "id": document["id"], "title": document["title"],
                "updated_at": document.get("updatedAt"), "url": document.get("url"),
            })
        return documents

    def export_markdown(self, document_id):
        """Return the document as Markdown text. Accepts a raw text/markdown body or JSON {"data": "..."}."""
        if not DOCUMENT_ID.fullmatch(document_id or ""):
            raise OutlineError("ID dokumen Outline tidak valid.", 422)
        response = self._post("documents.export", {"id": document_id}, accept="text/markdown")
        content_type = response.headers.get("content-type", "").lower()
        if "json" in content_type:
            data = self._json(response)["data"]
            if not isinstance(data, str):
                raise OutlineError("Respons export Outline tidak berisi teks Markdown.", 502)
            text = data
        else:
            text = response.text
        if not text.strip():
            raise OutlineError("Dokumen Outline kosong atau tidak memiliki isi Markdown.", 422)
        if len(text.encode("utf-8")) > MAX_MARKDOWN_BYTES:
            raise OutlineError("Dokumen Outline melebihi batas ukuran 1 MB.", 413)
        return text
