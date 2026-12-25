"""Timing of the in-memory projection only. No database or token required."""

import json
import sys
from pathlib import Path
from statistics import median
from time import perf_counter_ns

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from compact_fixtures import PENDING, SIGNATURE, many_images, quoted, repeated, result

from app.audit.compact import build_compact_input


def cases():
    yield "small", result(["Check service"], ["Demo update"]), {}
    yield "ten", result(["Investigate service response time."] * 10), {}
    yield (
        "unique25",
        result([f"Public {i}" for i in range(12)], [f"Private {i}" for i in range(13)]),
        {},
    )
    yield "images", many_images(), {}
    yield "repeated", repeated(), {}
    yield "unique402", result([f"Node {i} — HTTP 503" for i in range(402)]), {}
    yield "quoted", quoted(), {"omit_quotes": True}
    yield (
        "footer",
        result(["A"], [PENDING], description="Request\n" + SIGNATURE),
        {"cleanup": True},
    )


if __name__ == "__main__":
    for name, source, options in cases():
        for _ in range(3):
            build_compact_input(source, **options)
        samples = []
        for _ in range(40):
            start = perf_counter_ns()
            output = build_compact_input(source, **options)
            samples.append((perf_counter_ns() - start) / 1e6)
        stats = output.stats.model_dump(exclude={"journals", "empty_reasons"})
        print(
            json.dumps(
                dict(
                    name=name,
                    median_ms=round(median(samples), 3),
                    p95_ms=round(sorted(samples)[37], 3),
                    **stats,
                )
            )
        )
