"""Safely migrate audit_test and run the local backend against that database."""

import argparse
import os
import subprocess
import sys
from pathlib import Path
from urllib.parse import unquote, urlsplit, urlunsplit

import psycopg

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from audit_db import database_url


def database_name(url):
    return unquote(urlsplit(url).path.lstrip("/"))


def require_test_database(url):
    name = database_name(url)
    if not name.endswith("_test"):
        raise SystemExit(
            "Safety stop: refusing Alembic/backend unless DATABASE_URL ends in _test."
        )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--enrich-batch-size", type=int, choices=range(1, 9), default=4)
    args = parser.parse_args()

    configured_url = database_url()
    if database_name(configured_url) != "audit":
        raise SystemExit(
            "Safety stop: configured base database is not audit; refusing to proceed."
        )

    configured_parts = urlsplit(configured_url)
    test_url = urlunsplit(configured_parts._replace(path="/audit_test"))
    require_test_database(test_url)
    if database_name(test_url) != "audit_test":
        raise SystemExit("Safety stop: generated database is not audit_test.")

    admin_url = urlunsplit(configured_parts._replace(path="/postgres"))
    with psycopg.connect(admin_url, autocommit=True) as conn:
        exists = conn.execute(
            "SELECT 1 FROM pg_database WHERE datname = %s", ("audit_test",)
        ).fetchone()
        if exists:
            print("Database audit_test tersedia.", flush=True)
        else:
            conn.execute("CREATE DATABASE audit_test")
            print("Database audit_test dibuat.", flush=True)

    child_env = os.environ.copy()
    child_env.update(
        {
            "DATABASE_URL": test_url,
            "COMPILER_PIPELINE": "v2",
            "COMPILER_ENRICH_BATCH_SIZE": str(args.enrich_batch_size),
            "V2_MAX_CALLS": "60",
            "V2_DEADLINE_SECONDS": "900",
            "V2_CIRCUIT_BREAKER": "1",
            "BEDROCK_BOTO_TOTAL_ATTEMPTS": "1",
        }
    )
    require_test_database(child_env["DATABASE_URL"])

    migration = [sys.executable, "-m", "alembic", "upgrade", "head"]
    migration_result = subprocess.run(migration, env=child_env, check=False)
    if migration_result.returncode:
        return migration_result.returncode

    require_test_database(child_env.get("DATABASE_URL", ""))
    with psycopg.connect(child_env["DATABASE_URL"]) as conn:
        active_runs = conn.execute(
            "SELECT count(*) FROM compile_runs WHERE status IN ('QUEUED', 'RUNNING')"
        ).fetchone()[0]
        if active_runs:
            raise SystemExit(
                f"Safety stop: ada {active_runs} run QUEUED/RUNNING di audit_test. "
                "Selesaikan/konfirmasi run itu sebelum menyalakan backend; skrip tidak mengubahnya."
            )
        revision = conn.execute("SELECT version_num FROM alembic_version").fetchone()
        print(f"Migrasi audit_test selesai (revision {revision[0]}).", flush=True)

    require_test_database(child_env.get("DATABASE_URL", ""))
    print(
        "\n=== BACKEND KHUSUS AUDIT_TEST ===\n"
        "UI hanya melihat data uji di audit_test; database audit tidak dipakai.\n"
        "Jangan klik Compile tanpa izin: Compile dari UI akan memanggil Bedrock NYATA "
        "dan dapat menimbulkan biaya.\n"
        f"COMPILER_PIPELINE=v2; COMPILER_ENRICH_BATCH_SIZE={args.enrich_batch_size}; "
        "batas panggilan=60; batas waktu=900 detik.\n"
        "Tekan Ctrl+C untuk berhenti normal hanya saat tidak ada kompilasi berjalan.\n",
        flush=True,
    )

    require_test_database(child_env.get("DATABASE_URL", ""))
    return subprocess.run(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "main:app",
            "--host",
            "127.0.0.1",
            "--port",
            "8000",
        ],
        env=child_env,
        check=False,
    ).returncode


if __name__ == "__main__":
    raise SystemExit(main())
