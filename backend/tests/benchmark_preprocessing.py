"""Opt-in. scripts/test_env.py -p benchmark_preprocessing.py"""

from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from math import ceil
from statistics import median
from threading import Event
from time import perf_counter
from unittest.mock import patch

import ticket_fixtures as fx
from test_preprocessing import Fixture, rows

from app.audit import jobs, reuse, snapshot, worker


def profile(stack, samples, target, name):
    original = getattr(target, name)

    def measured(*args, **kwargs):
        before = perf_counter()
        value = original(*args, **kwargs)
        samples[name].append((perf_counter() - before) * 1000)
        return value

    stack.enter_context(patch.object(target, name, measured))


class Demo(Fixture):
    def batch(self, name, expected):
        samples = defaultdict(list)
        outcomes = Counter()
        owners = set()

        def record(db, job, result=None, error=None, retry=False):
            owners.add(job["worker_id"])
            outcomes[result.outcome if result else error] += 1
            return finish(db, job, result, error, retry)

        finish = jobs.finish
        with ExitStack() as stack:
            stack.enter_context(patch.object(jobs, "finish", record))
            for module, names in [
                (worker, "connect grants process step"),
                (snapshot, "_read _assemble"),
                (jobs, "claim finish"),
                (
                    reuse,
                    "source_fingerprint _lookup process_ticket_snapshot storage_payload _insert _observe",
                ),
            ]:
                for fn in names.split():
                    profile(stack, samples, module, fn)
            start = perf_counter()
            if name == "F":
                with ThreadPoolExecutor(2) as pool:
                    n = sum(
                        pool.map(
                            lambda size: worker.run(Event(), maximum=size), [75, 76]
                        )
                    )
            else:
                n = worker.run(Event(), maximum=sum(expected.values()))
            elapsed = perf_counter() - start
        print(
            name,
            n,
            round(elapsed, 3),
            round(n / elapsed, 2),
            dict(outcomes),
            "calls",
            len(samples["process_ticket_snapshot"]),
            "facts",
            self.count(),
            "owners",
            len(owners),
            flush=True,
        )
        print(
            "ms median/p95",
            " ".join(
                f"{k}[{len(v)}]={median(v):.3f}/{sorted(v)[ceil(0.95 * len(v)) - 1]:.3f}"
                for k, v in samples.items()
                if v
            ),
            flush=True,
        )
        self.assertEqual(outcomes, Counter(expected))
        self.assertEqual(
            len(samples["process_ticket_snapshot"]),
            expected.get("CREATED", 0) + expected.get("REPROCESSED", 0),
        )
        self.assertFalse(
            self.db.execute(
                "SELECT 1 FROM audit_preprocessing_jobs WHERE status!='COMPLETED'"
            ).fetchone()
        )
        return owners

    def test_demo(self):
        data = rows(150)
        self.publish(data[:100])
        self.batch("A", {"CREATED": 100})
        self.publish(data[:100])
        self.assertFalse(
            self.db.execute(
                "SELECT 1 FROM audit_preprocessing_jobs WHERE generation>1"
            ).fetchone()
        )
        self.request()
        self.batch("B", {"REUSED": 100})
        self.publish(data)
        self.assertEqual(
            self.db.execute(
                "SELECT count(*) n FROM audit_preprocessing_jobs WHERE status='PENDING'"
            ).fetchone()["n"],
            50,
        )
        self.batch("C", {"CREATED": 50})
        jobs.enqueue(self.db, "SELECT id FROM tickets WHERE itop_ticket_id<700100")
        self.batch("C-check", {"REUSED": 100})
        for row in data[:5]:
            row["description"] = "edited"
        self.publish(data)
        self.batch("D", {"REPROCESSED": 5})
        self.assertEqual(self.count(), 155)
        data[0]["description"] = "interrupted"
        self.publish(data)
        claim = self.claim()
        result = worker.process(self.db, claim["ticket_id"])
        self.expire()
        self.batch("E", {"REUSED": 1})
        self.assertIsNone(jobs.finish(self.db, claim, result))
        self.assertEqual(self.count(), 156)
        heavy = rows(151)[-1]
        heavy["public_log"]["entries"] = fx.long_entries(403)
        self.publish([heavy])
        self.batch("407", {"CREATED": 1})

        self.request()
        owners = self.batch("F", {"REUSED": 151})
        self.assertEqual(self.count(), 157)
        self.assertEqual(len(owners), 2)
