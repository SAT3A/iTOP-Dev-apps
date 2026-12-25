"""Opt-in synthetic measurement. Run scripts/test_env.py -p benchmark_fact_storage.py."""

from collections import defaultdict
from math import ceil
from statistics import median
from time import perf_counter_ns
from unittest.mock import patch
from urllib.parse import urlsplit

import ticket_fixtures as fx
from test_audit_processing import NOW
from test_ticket_snapshot import SnapshotAccess, insert_case

from app.audit import reuse
from app.db import connect, database_url

N = 20


def timed(samples, name, function, *args, **kwargs):
    start = perf_counter_ns()
    value = function(*args, **kwargs)
    samples[name].append((perf_counter_ns() - start) / 1e6)
    return value


def serialize(processed):
    payload = reuse.storage_payload(processed)
    payload.model_dump_json()
    return payload


def persist(db, key, payload):
    with db.transaction():
        row = reuse._insert(db, key, payload)
        reuse._observe(db, key, row[0])
    return row[0]


def size(db, artifact_id):
    return db.execute(
        """
        SELECT pg_column_size(f.masked_text) AS masked, pg_column_size(f.static_facts) AS facts,
            pg_column_size(f.sensitive_data) AS sensitive,pg_column_size(f.stats) AS stats,
            pg_column_size(f) AS artifact, pg_column_size(o) AS observation
        FROM audit_ticket_facts f JOIN audit_ticket_observations o ON o.artifact_id=f.id
        WHERE f.id=%s""",
        (artifact_id,),
    ).fetchone()


class Measurement(SnapshotAccess):
    def test_synthetic(self):
        self.assertRegex(urlsplit(database_url()).path, r"^/audit_t_[0-9a-f]{8}$")
        with connect() as db:
            self.assertRegex(db.info.dbname, r"^audit_t_[0-9a-f]{8}$")
            db.autocommit = True
            for i, case in enumerate(("pending", "event")):
                local_id = 50000 + i
                insert_case(db, case, local_id)
                self.measure(db, case, local_id)
            self.batch(db)

    def fetch(self, local_id):
        return reuse.get_or_process_ticket_facts(
            local_id, access_token=self.reviewer, evaluation_time=NOW
        )

    def measure(self, db, case, local_id):
        samples = defaultdict(list)
        for i in range(N + 1):
            m = samples if i else defaultdict(list)
            db.execute(
                "UPDATE tickets SET title=%s WHERE id=%s",
                (f"Measurement {i}", local_id),
            )
            s = timed(m, "snapshot", self.read, local_id)
            k = timed(m, "fingerprint", reuse.source_fingerprint, s)
            key = reuse._key(s, k)
            p = timed(m, "processing", reuse.process_ticket_snapshot, s, NOW)
            payload = timed(m, "serialization", serialize, p)
            artifact = timed(m, "persistence", persist, db, key, payload)
            timed(m, "lookup", reuse._lookup, db, key)
            timed(
                m, "temporal", reuse.calculate_temporal_facts, payload.static_facts, NOW
            )
            db.execute(
                "UPDATE tickets SET title=%s WHERE id=%s",
                (f"Full service {i}", local_id),
            )
            self.assertEqual(
                timed(m, "miss", self.fetch, local_id).outcome, "REPROCESSED"
            )
            self.assertEqual(timed(m, "hit", self.fetch, local_id).outcome, "REUSED")
        print(case, "bytes", size(db, artifact), flush=True)
        for key, values in samples.items():
            print(
                case,
                key,
                round(median(values), 5),
                round(sorted(values)[ceil(N * 0.95) - 1], 5),
                flush=True,
            )

    def batch(self, db):
        ids = list(range(60000, 60100))
        with db.transaction():
            for i in ids:
                cases = fx.ticket_cases()
                cases["pending"][1].update(id=i, ref=f"R-{i}")
                with patch.object(fx, "ticket_cases", return_value=cases):
                    insert_case(db, "pending", i)
        for stage, n in (("initial", 100), ("same", 0), ("five", 5)):
            if stage == "five":
                db.execute(
                    "UPDATE tickets SET description='Edited synthetic' WHERE id=ANY(%s)",
                    (ids[:5],),
                )
            with patch.object(
                reuse, "process_ticket_snapshot", wraps=reuse.process_ticket_snapshot
            ) as spy:
                for i in ids:
                    self.fetch(i)
            result = db.execute(
                """SELECT count(distinct f.id) AS artifacts,count(o.id) AS observations
                FROM audit_ticket_facts f LEFT JOIN audit_ticket_observations o ON f.id=o.artifact_id
                WHERE f.ticket_id=ANY(%s)""",
                (ids,),
            ).fetchone()
            print(stage, spy.call_count, result, flush=True)
            self.assertEqual(spy.call_count, n)
            total = 105 if stage == "five" else 100
            self.assertEqual(result, {"artifacts": total, "observations": total})
