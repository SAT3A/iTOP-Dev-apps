"""Policy source intake: search Outline by title, then export the chosen document as Markdown.

The result is a DRAFT policy version that holds the original Markdown (source of truth, baseline B02).
Compilation into atomic rules is a later step; nothing here changes an active policy.
"""
import hashlib
from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException, Query, Response
from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, Field

from app.db import connect
from app.integrations.outline import OutlineClient, OutlineError
from app.integrations.source_text import find_image_refs, make_preview, slugify


router = APIRouter()

VERSION_COLUMNS = ("id, policy_id, version_no, lifecycle_status, created_at, published_at, retired_at, "
                   "source_type, source_hash, source_meta")


class OutlineImport(BaseModel):
    model_config = ConfigDict(extra="forbid")

    document_id: str = Field(pattern=r"^[A-Za-z0-9-]{8,64}$")
    title: str = Field(min_length=2, max_length=250)


def outline_call(action):
    try:
        return action(OutlineClient())
    except OutlineError as error:
        raise HTTPException(error.status, str(error)) from None


def create_outline_policy(db, document):
    title = document["title"][:250]
    base = slugify(title) or f"outline-{document['id'][:8]}"
    for slug in (base, f"{base}-{document['id'][:8]}"):
        policy = db.execute("""
            INSERT INTO policies (slug, title, source_document_id) VALUES (%s, %s, %s)
            ON CONFLICT (slug) DO NOTHING RETURNING *
        """, (slug, title, document["id"])).fetchone()
        if policy:
            return policy
    raise HTTPException(409, "Slug policy bentrok dengan policy lain")


def with_preview(version, markdown):
    return {**version, **make_preview(markdown)}


@router.get("/outline/status")
def outline_status():
    try:
        return {"connected": True, **OutlineClient().auth_info()}
    except OutlineError as error:
        return {"connected": False, "message": str(error)}


@router.get("/outline/documents")
def search_outline(query: str = Query(min_length=2, max_length=200),
                   limit: int = Query(10, ge=1, le=25), offset: int = Query(0, ge=0)):
    documents = outline_call(lambda client: client.search_titles(query.strip(), limit, offset))
    imported = {}
    if documents:
        with connect() as db:
            rows = db.execute("""
                SELECT id, source_document_id FROM policies WHERE source_document_id = ANY(%s)
            """, ([document["id"] for document in documents],)).fetchall()
        imported = {row["source_document_id"]: row["id"] for row in rows}
    return [{**document, "policy_id": imported.get(document["id"])} for document in documents]


def verified_document(client, payload):
    """Title and metadata come from Outline's own search result, never from the request body."""
    for document in client.search_titles(payload.title.strip(), 25, 0):
        if document["id"] == payload.document_id:
            return document
    raise OutlineError("Judul tidak cocok dengan dokumen yang dipilih. Cari ulang lalu pilih dokumennya.", 422)


@router.post("/policies/import-outline", status_code=201)
def import_outline(payload: OutlineImport, response: Response):
    def fetch(client):
        document = verified_document(client, payload)
        return document, client.export_markdown(document["id"])

    document, markdown = outline_call(fetch)
    digest = hashlib.sha256(markdown.encode("utf-8")).hexdigest()
    meta = {
        "source": "app.integrations.outline", "document_id": document["id"], "title": document["title"],
        "url": document["url"], "outline_updated_at": document["updated_at"],
        "fetched_at": datetime.now(timezone.utc).isoformat(),
        "image_refs": find_image_refs(markdown),
    }
    with connect() as db:
        db.execute("SELECT pg_advisory_xact_lock(473812, 2)")
        policy = db.execute(
            "SELECT * FROM policies WHERE source_document_id = %s FOR UPDATE", (document["id"],),
        ).fetchone()
        if policy:
            if policy["archived_at"]:
                raise HTTPException(409, "Policy ini sudah diarsipkan")
            latest = db.execute(
                f"SELECT {VERSION_COLUMNS} FROM policy_versions WHERE policy_id = %s "
                "ORDER BY version_no DESC LIMIT 1", (policy["id"],),
            ).fetchone()
            if latest and latest["source_hash"] == digest:
                response.status_code = 200
                return {"policy": policy, "version": with_preview(latest, markdown), "created": False}
        else:
            policy = create_outline_policy(db, document)
        version = db.execute(f"""
            INSERT INTO policy_versions (policy_id, version_no, lifecycle_status, source_type,
                                         source_markdown, source_hash, source_meta)
            SELECT %s, COALESCE(MAX(version_no), 0) + 1, 'DRAFT', 'OUTLINE', %s, %s, %s
            FROM policy_versions WHERE policy_id = %s
            RETURNING {VERSION_COLUMNS}
        """, (policy["id"], markdown, digest, Jsonb(meta), policy["id"])).fetchone()
    return {"policy": policy, "version": with_preview(version, markdown), "created": True}


@router.get("/policies/{policy_id}/versions")
def list_versions(policy_id: int):
    with connect() as db:
        if not db.execute("SELECT 1 FROM policies WHERE id = %s", (policy_id,)).fetchone():
            raise HTTPException(404, "Policy not found")
        return db.execute(f"""
            SELECT {VERSION_COLUMNS} FROM policy_versions WHERE policy_id = %s ORDER BY version_no DESC
        """, (policy_id,)).fetchall()


@router.get("/policy-versions/{version_id}/source")
def get_source(version_id: int):
    """Metadata and a short preview only. The full Markdown stays in the database for the compiler."""
    with connect() as db:
        version = db.execute(f"""
            SELECT {VERSION_COLUMNS}, source_markdown FROM policy_versions WHERE id = %s
        """, (version_id,)).fetchone()
    if not version:
        raise HTTPException(404, "Version not found")
    markdown = version.pop("source_markdown") or ""
    return with_preview(version, markdown)
