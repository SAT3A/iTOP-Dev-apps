"""Run from backend with python -B tests/benchmark_journal_diagnostics.py."""

import json
import sys
from pathlib import Path
from statistics import median
from time import perf_counter_ns

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import ticket_fixtures as fx
from test_audit_processing import NOW, process_ticket_snapshot, sample

LOGO = (
    '<div class="gmail_signature"><img alt="Company logo" '
    'src="/static/mail/logo.png?key=logo"></div>'
)
FOOTER = (
    "\nBest regards,\nDemo Engineer\nExample Labs Ltd\n123 Demo Street\n"
    "Phone: +1 000 000 0000 | Fax: +1 000 000 0001\n"
    "Email: demo@example.invalid\n"
    "This email is confidential. If received in error, please delete this message.\n"
    "Email ini bersifat rahasia. Jika salah menerima, mohon hapus pesan ini."
)


def representative():
    body = (
        "[PENDING]\nOwner: Demo Team\nNext Action: retry HTTP 503\n"
        + "Investigation completed. " * 32
    )
    repeated = fx.entry(body + FOOTER, LOGO)
    public = [dict(repeated) for _ in range(399)] + [
        fx.entry("Password: syntheticAlpha"),
        fx.entry("Password: syntheticBravo"),
        fx.entry(
            "Please confirm.",
            '<a href="https://lab.invalid/?token=syntheticOnly">Guide</a>',
        ),
    ]
    private = [
        fx.entry(""),
        fx.entry("", '<img src="cid:demo">'),
        fx.entry("", "<br>"),
        fx.entry("Approved."),
        fx.entry("Reviewed."),
    ]
    return sample(public=public, private=private)


def main():
    snapshot = representative()
    times = []
    for i in range(21):
        start = perf_counter_ns()
        result = process_ticket_snapshot(snapshot, NOW)
        elapsed = (perf_counter_ns() - start) / 1e6
        if i:
            times.append(elapsed)
    assert [
        e.source_position for e in result.masked_normalized.public_journals
    ] == list(range(402))
    assert [
        e.source_position for e in result.masked_normalized.private_journals
    ] == list(range(5))
    assert result.facts.evidence["first_public_message_at"] == (
        "journals.public.entries[0].date",
    )
    print(
        json.dumps(
            {
                "version": result.metadata.normalizer_version,
                "median_ms": median(times),
                "p95_ms": sorted(times)[18],
                "stats": result.normalization_stats.model_dump(),
                "findings": [
                    d.source_position
                    for d in result.sensitive_data.detections
                    if d.type == "PASSWORD"
                ],
            }
        )
    )


if __name__ == "__main__":
    main()
