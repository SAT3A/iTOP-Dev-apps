"""Authorized reuse of immutable ticket artifacts. No direct read-by-artifact interface."""

from datetime import datetime
from typing import Literal
from uuid import UUID, uuid4

import psycopg
from psycopg.types.json import Jsonb
from pydantic import AwareDatetime, Field, ValidationError

from app.auth import TokenError, verify_access_token
from app.db import connect
from app.fetch_tickets.inventory import private_access

from .facts import SOURCE_ZONE, calculate_temporal_facts
from .fingerprint import source_fingerprint
from .processed import Metadata, TemporalFacts
from .processing import process_ticket_snapshot
from .schemas import Availability, SnapshotModel
from .snapshot import get_ticket_snapshot
from .storage import StoragePayload, storage_payload


class FactStorageError(RuntimeError):
    pass


class Compatibility(SnapshotModel):
    snapshot_version: str
    processed_version: str
    normalizer_version: str
    extractor_version: str
    source_timezone: str


class TicketFactResult(SnapshotModel):
    artifact_id: UUID
    ticket_id: int
    compatibility: Compatibility
    created_at: AwareDatetime
    outcome: Literal["CREATED", "REUSED", "REPROCESSED"]
    payload: StoragePayload = Field(repr=False)
    temporal: TemporalFacts


def _versions(snapshot):
    fields = Metadata.model_fields
    return Compatibility(
        snapshot_version=snapshot.snapshot_metadata.schema_version,
        processed_version=fields["schema_version"].default,
        normalizer_version=fields["normalizer_version"].default,
        extractor_version=fields["extractor_version"].default,
        source_timezone=SOURCE_ZONE.key,
    )


class ArtifactKey(SnapshotModel):
    """No source text, token, or arbitrary metadata crosses the storage boundary."""

    ticket_id: int = Field(gt=0)
    fingerprint: str = Field(pattern=r"^[0-9a-f]{64}$", repr=False)
    versions: Compatibility
    captured_at: AwareDatetime
    synced_at: AwareDatetime
    public: Availability
    private: Availability

    @property
    def denied(self):
        return self.private == Availability.ACCESS_DENIED

    @property
    def identity(self):
        v = self.versions
        return (
            self.ticket_id,
            self.fingerprint,
            v.snapshot_version,
            v.processed_version,
            v.normalizer_version,
            v.extractor_version,
            v.source_timezone,
        )

    def validate_coverage(self, payload):
        if payload.sensitive_data.coverage.journals != {
            "public": self.public,
            "private": self.private,
        }:
            raise FactStorageError("Cakupan artefak tidak sesuai")


def _key(snapshot, fingerprint):
    return ArtifactKey(
        ticket_id=snapshot.ticket.id,
        fingerprint=fingerprint,
        versions=_versions(snapshot),
        captured_at=snapshot.snapshot_metadata.captured_at,
        synced_at=snapshot.snapshot_metadata.synced_at,
        public=snapshot.journals.public.availability,
        private=snapshot.journals.private.availability,
    )


def _reauthorize(key, token):
    user = verify_access_token(token)["sub"]
    if private_access(user) != (not key.denied):
        raise TokenError("Izin berubah, ulangi permintaan")


# Filter in SQL, including all observation queries. No lookup by bare artifact ID.
_VISIBLE = """f.ticket_id=%s AND
    ((f.static_facts #>> '{data_quality,private}')='ACCESS_DENIED')=%s"""


def _lookup(db, key):
    row = db.execute(
        """SELECT id, created_at, jsonb_build_object(
               'masked_text',masked_text,'static_facts',static_facts,
               'sensitive_data',sensitive_data,'stats',stats)::text AS payload
           FROM audit_ticket_facts f WHERE """
        + _VISIBLE
        + """
           AND source_fingerprint=%s AND snapshot_version=%s AND processed_version=%s
           AND normalizer_version=%s AND extractor_version=%s AND source_timezone=%s""",
        (
            key.ticket_id,
            key.denied,
            *key.identity[1:],
        ),
    ).fetchone()
    if row is None:
        return None
    payload = StoragePayload.model_validate_json(row["payload"], strict=True)
    key.validate_coverage(payload)
    return row["id"], row["created_at"], payload


def _insert(db, key, payload: StoragePayload):
    if type(payload) is not StoragePayload:
        raise TypeError("Wajib menggunakan StoragePayload")
    # Also validate nested dictionaries mutated after model construction.
    checked = StoragePayload.model_validate_json(payload.model_dump_json(), strict=True)
    key.validate_coverage(checked)
    data = checked.model_dump(mode="json")
    row = db.execute(
        """INSERT INTO audit_ticket_facts
            (id,original_ticket_id,ticket_id,source_fingerprint,snapshot_version,
             processed_version,normalizer_version,extractor_version,source_timezone,
             masked_text,static_facts,sensitive_data,stats)
           VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
           ON CONFLICT DO NOTHING RETURNING id,created_at""",
        (
            uuid4(),
            key.ticket_id,
            *key.identity,
            Jsonb(data["masked_text"]),
            Jsonb(data["static_facts"]),
            Jsonb(data["sensitive_data"]),
            Jsonb(data["stats"]),
        ),
    ).fetchone()
    if not row:
        raise FactStorageError("Konflik penulisan artefak")
    return row["id"], row["created_at"], checked


def _record(db, artifact, captured, synced):
    db.execute(
        """INSERT INTO audit_ticket_observations
        (artifact_id,captured_at,synced_at,last_seen_at,last_synced_at)
        VALUES (%s,%s,%s,%s,%s)""",
        (artifact, captured, synced, captured, synced),
    )


def _observe(db, key, artifact):
    """Compress consecutive observations in capture order, not worker finish order."""
    at, synced = key.captured_at, key.synced_at
    args = (key.ticket_id, key.denied, at)
    query = (
        """SELECT o.* FROM audit_ticket_observations o
        JOIN audit_ticket_facts f ON f.id=o.artifact_id WHERE """
        + _VISIBLE
    )
    prev = db.execute(
        query
        + """ AND o.captured_at<=%s
        ORDER BY o.captured_at DESC,o.id DESC LIMIT 1""",
        args,
    ).fetchone()
    if prev and prev["artifact_id"] == artifact:
        if at > prev["last_seen_at"]:
            db.execute(
                """UPDATE audit_ticket_observations SET last_seen_at=%s,
                last_synced_at=%s WHERE id=%s""",
                (at, synced, prev["id"]),
            )
        return
    # If A1 and A3 finished before B2, recover the trailing A from the interval.
    if prev and prev["last_seen_at"] > at:
        db.execute(
            """UPDATE audit_ticket_observations SET last_seen_at=captured_at,
            last_synced_at=synced_at WHERE id=%s""",
            (prev["id"],),
        )
        _record(db, prev["artifact_id"], prev["last_seen_at"], prev["last_synced_at"])
    following = db.execute(
        query
        + """ AND o.captured_at>%s
        ORDER BY o.captured_at,o.id LIMIT 1""",
        args,
    ).fetchone()
    if following and following["artifact_id"] == artifact:
        db.execute(
            """UPDATE audit_ticket_observations SET captured_at=%s,synced_at=%s
                    WHERE id=%s""",
            (at, synced, following["id"]),
        )
    else:
        _record(db, artifact, at, synced)


def _publish(key, token, evaluation_time, candidate=None, *, session=None, authorize=None):
    with (session or connect)() as db:
        db.execute("SELECT pg_advisory_xact_lock(%s::bigint)", (key.ticket_id,))
        (authorize or _reauthorize)(key, token)
        stored = _lookup(db, key)
        outcome = "REUSED"
        if stored is None:
            if candidate is None:
                return None
            previous = db.execute(
                "SELECT 1 FROM audit_ticket_facts f WHERE " + _VISIBLE + " LIMIT 1",
                (key.ticket_id, key.denied),
            ).fetchone()
            stored = _insert(db, key, candidate)
            outcome = "REPROCESSED" if previous else "CREATED"
        artifact, created, payload = stored
        _observe(db, key, artifact)
        result = TicketFactResult(
            artifact_id=artifact,
            ticket_id=key.ticket_id,
            created_at=created,
            compatibility=key.versions,
            outcome=outcome,
            payload=payload,
            temporal=calculate_temporal_facts(payload.static_facts, evaluation_time),
        )
        (authorize or _reauthorize)(key, token)
        return result


def get_or_process_ticket_facts(
    ticket_id: int, *, access_token: str, evaluation_time: datetime
) -> TicketFactResult:
    if not isinstance(evaluation_time, datetime) or evaluation_time.utcoffset() is None:
        raise ValueError("evaluation_time harus memiliki zona waktu")
    snapshot = get_ticket_snapshot(ticket_id, access_token=access_token)
    try:
        return _process(snapshot, access_token, evaluation_time)
    except (psycopg.Error, ValidationError, ValueError, TypeError, OverflowError):
        raise FactStorageError("Gagal memvalidasi atau menyimpan fakta tiket") from None


def _process(snapshot, access_token, evaluation_time, **internal):
    key = _key(snapshot, source_fingerprint(snapshot))
    args = (key, access_token, evaluation_time)
    hit = _publish(*args, **internal)
    if hit is not None:
        return hit
    # Both the snapshot transaction and initial lookup are closed here.
    processed = process_ticket_snapshot(snapshot, evaluation_time)
    candidate = storage_payload(processed)
    return _publish(*args, candidate, **internal)
