"""Manual Task 05 inspection. Never take a JWT from argv or dump the snapshot."""

import argparse
import getpass
import json
import re
import sys
import warnings
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from time import perf_counter
from uuid import UUID
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.auth import TokenError
from app.db import connect

VIEWS = (
    "summary",
    "compact",
    "compact-stats",
    "compact-evidence",
    "diagnostics",
    "static",
    "temporal",
    "masked",
    "sensitive",
    "stats",
    "evidence",
    "all",
)
WIB = ZoneInfo("Asia/Jakarta")


class Parser(argparse.ArgumentParser):
    def error(self, message):
        # argparse normally echoes unknown options including their values.
        self.exit(
            2,
            "Argumen tidak valid. Gunakan --help. ID dan repeat harus positif. Waktu wajib memiliki offset.\n",
        )


def positive(value):
    number = int(value)
    if not 0 < number < 2**63:
        raise ValueError
    return number


def aware(value):
    dt = datetime.fromisoformat(value)
    if dt.utcoffset() is None:
        raise ValueError
    return dt.astimezone(UTC)


def parse_args(argv=None):
    parser = Parser(
        description="Inspeksi fakta lokal. Dapat menulis artefak dan observasi audit.",
        allow_abbrev=False,
    )
    parser.add_argument(
        "--ticket-id", type=positive, required=True, help="tickets.id lokal"
    )
    parser.add_argument(
        "--view",
        choices=VIEWS,
        default="summary",
        help="masked, all dan compact dapat memuat teks privat",
    )
    parser.add_argument(
        "--repeat", type=positive, default=1, help="Jumlah pemanggilan dalam satu sesi"
    )
    parser.add_argument(
        "--evaluation-time",
        type=aware,
        help="ISO 8601 dengan offset, misalnya 2026-12-25T10:00:00+07:00",
    )
    parser.add_argument(
        "--include-chronology",
        action="store_true",
        help="Urutan sumber dan waktu yang didukung bukti",
    )
    parser.add_argument(
        "--cleanup", action="store_true", help="Pangkas footer yang dikenali"
    )
    parser.add_argument(
        "--omit-quotes",
        action="store_true",
        help="Hilangkan kutipan identik terverifikasi",
    )
    parser.add_argument(
        "--force-grouped",
        action="store_true",
        help="Tetap kelompokkan walau JSON lebih besar",
    )
    args = parser.parse_args(argv)
    if not args.view.startswith("compact") and any(
        (args.include_chronology, args.cleanup, args.omit_quotes, args.force_grouped)
    ):
        parser.error("Opsi ini hanya untuk compact")
    return args


def ready():
    with connect() as db:
        db.execute("SET TRANSACTION READ ONLY")
        return db.execute("""SELECT to_regclass('audit_ticket_facts') IS NOT NULL
            AND to_regclass('audit_ticket_observations') IS NOT NULL AS ready""").fetchone()[
            "ready"
        ]


@dataclass
class Measurement:
    reference: str = "tidak tersedia"
    calls: int | None = None


@contextmanager
def measure():
    """Observe only two code objects in this single-threaded CLI. No argument capture."""
    from app.audit.processing import process_ticket_snapshot
    from app.audit.snapshot import get_ticket_snapshot

    metrics = Measurement()
    monitor = sys.monitoring
    slot = next((i for i in range(6) if monitor.get_tool(i) is None), None)
    if slot is None:
        yield metrics
        return

    def started(code, offset):
        metrics.calls += 1

    def finished(code, offset, snapshot):
        ref = snapshot.ticket.ticket_ref
        if re.fullmatch(r"[A-Za-z]{1,12}-?[0-9]{1,20}", ref):
            metrics.reference = ref

    monitor.use_tool_id(slot, "inspect_ticket_facts")
    hooks = (
        (process_ticket_snapshot.__code__, monitor.events.PY_START, started),
        (get_ticket_snapshot.__code__, monitor.events.PY_RETURN, finished),
    )
    try:
        for code, event, callback in hooks:
            monitor.register_callback(slot, event, callback)
            monitor.set_local_events(slot, code, event)
        metrics.calls = 0
        yield metrics
    finally:
        for code, event, _ in hooks:
            monitor.set_local_events(slot, code, 0)
            monitor.register_callback(slot, event, None)
        monitor.free_tool_id(slot)


def display(value):
    if isinstance(value, datetime):
        return value.astimezone(WIB).isoformat()
    if isinstance(value, UUID):
        return str(value)
    raise TypeError


def detail(result, view):
    payload = result.payload
    if view == "evidence":
        return {
            "payload": {"static_facts": {"evidence": payload.static_facts.evidence}},
            "temporal": {"evidence": result.temporal.evidence},
        }
    model = {
        "static": payload.static_facts,
        "temporal": result.temporal,
        "masked": payload.masked_text,
        "sensitive": payload.sensitive_data,
        "stats": payload.stats,
        "all": result,
    }[view]
    return model.model_dump()


def summary(result, metrics, elapsed):
    payload = result.payload
    facts = payload.static_facts
    q = facts.data_quality
    v = result.compatibility
    print(
        f"Tiket {result.ticket_id} | {metrics.reference} | {facts.ticket.ticket_class} | {facts.ticket.status or '-'}"
    )
    print(f"Artefak {result.artifact_id} | {result.outcome}")
    print(
        f"Versi snapshot {v.snapshot_version} | hasil {v.processed_version} | normalisasi {v.normalizer_version} | ekstraksi {v.extractor_version} | {v.source_timezone}"
    )
    print(
        f"Dibuat {display(result.created_at)} | Evaluasi {display(result.temporal.evaluation_time)}"
    )
    for kind in ("public", "private"):
        state = getattr(q, kind)
        count = getattr(facts.journals, kind + "_journal_count")
        suffix = f" ({count} entri)" if count is not None else ""
        print(f"Jurnal {kind} {state.value}{suffix}")
    print(
        f"Pola sensitif pada sumber yang diperiksa {payload.sensitive_data.total_occurrences}"
    )
    print(
        f"Agregat lengkap {q.aggregate_complete} | upstream {q.upstream_completeness} | tanggal hilang {len(q.missing_dates)} | tanggal invalid {len(q.invalid_dates)} | alasan kualitas {len(q.reasons)}"
    )
    print(
        f"Waktu layanan {elapsed:.2f} ms | panggilan preprocessing {metrics.calls if metrics.calls is not None else '-'}"
    )


def comparison(rows):
    print(
        "Iterasi | Outcome | Artifact ID | ms | Umur (s) | Inaktif (s) | ID berubah | Pipeline",
        file=sys.stderr,
    )
    for row in rows:
        print(
            " | ".join("-" if item is None else str(item) for item in row),
            file=sys.stderr,
        )
    print(
        "Pembacaan ulang dapat memperbarui metadata observasi. Pipeline = jumlah panggilan terukur.",
        file=sys.stderr,
    )


def inspect(args, token):
    from app.audit.reuse import get_or_process_ticket_facts

    total_start = perf_counter()
    rows = []
    previous = None
    documents = []
    if args.view in ("masked", "all", "compact"):
        print(
            "Perhatian: teks tersamarkan masih dapat memuat informasi privat.",
            file=sys.stderr,
        )
    for i in range(1, args.repeat + 1):
        when = args.evaluation_time or datetime.now(UTC)
        with measure() as metrics:
            start = perf_counter()
            result = get_or_process_ticket_facts(
                args.ticket_id, access_token=token, evaluation_time=when
            )
            elapsed = (perf_counter() - start) * 1000
        changed = None if previous is None else previous != result.artifact_id
        previous = result.artifact_id
        rows.append(
            (
                i,
                result.outcome,
                previous,
                f"{elapsed:.2f}",
                result.temporal.ticket_age_seconds,
                result.temporal.inactivity_seconds,
                changed,
                metrics.calls,
            )
        )
        if args.view == "summary":
            summary(result, metrics, elapsed)
        elif args.view.startswith("compact"):
            from app.audit.compact import build_compact_input

            compact = build_compact_input(
                result,
                include_chronology=args.include_chronology,
                cleanup=args.cleanup,
                omit_quotes=args.omit_quotes,
                force_grouped=args.force_grouped,
            )
            view = {
                "compact": compact.payload,
                "compact-stats": compact.stats,
                "compact-evidence": compact.evidence,
            }[args.view]
            documents.append(view.model_dump(mode="json"))
        else:
            documents.append(detail(result, args.view))
    if documents:
        print(
            json.dumps(
                documents if args.repeat > 1 else documents[0],
                default=display,
                indent=2,
                allow_nan=False,
            )
        )
    if args.repeat > 1:
        comparison(rows)
    if args.view == "summary" or args.repeat > 1:
        print(
            f"Total inspeksi setelah input {(perf_counter() - total_start) * 1000:.2f} ms",
            file=sys.stderr,
        )


def main(argv=None):
    args = parse_args(argv)
    try:
        from app.audit.snapshot import TicketNotFound

        if args.view != "diagnostics" and not ready():
            print(
                "Tabel audit belum tersedia. Periksa migrasi 0011_ticket_facts.",
                file=sys.stderr,
            )
            return 3
        with warnings.catch_warnings():
            warnings.simplefilter("error", getpass.GetPassWarning)
            token = getpass.getpass("JWT aplikasi (tanpa Bearer): ").strip()
        if not token:
            raise TokenError
        try:
            if args.view == "diagnostics":
                from app.audit.diagnostics import get_journal_diagnostics

                reports = [
                    get_journal_diagnostics(
                        args.ticket_id,
                        access_token=token,
                        evaluation_time=args.evaluation_time or datetime.now(UTC),
                    )
                    for _ in range(args.repeat)
                ]
                print(json.dumps(reports[0] if args.repeat == 1 else reports, indent=2))
            else:
                inspect(args, token)
        except TicketNotFound:
            print("Tiket lokal tidak ditemukan.", file=sys.stderr)
            return 4
        return 0
    except TokenError:
        print("JWT tidak valid, kedaluwarsa, atau izin berubah.", file=sys.stderr)
        return 5
    except (getpass.GetPassWarning, EOFError, KeyboardInterrupt):
        print(
            "Input dibatalkan atau terminal tidak mendukung input tersembunyi.",
            file=sys.stderr,
        )
        return 6
    except Exception:  # noqa: BLE001 - never forward raw exception details to the terminal
        # Driver and validation exceptions can include source data and connection details.
        print(
            "Inspeksi gagal. Periksa konfigurasi, koneksi dan kontrak data.",
            file=sys.stderr,
        )
        return 1


if __name__ == "__main__":
    sys.exit(main())
