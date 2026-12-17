"""Run backend tests against a disposable database by default."""

import argparse
import os
import secrets
import subprocess
import sys
from pathlib import Path
from urllib.parse import unquote, urlsplit, urlunsplit

import psycopg
from psycopg import sql

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from audit_db import database_url


def database_name(url):
    return unquote(urlsplit(url).path.lstrip("/"))


def require_database(url, expected):
    name = database_name(url)
    if name != expected:
        raise SystemExit(
            f"Safety stop: expected database {expected!r}, got {name!r}."
        )


def admin_url(base_parts):
    return urlunsplit(base_parts._replace(path="/postgres"))


def create_database(base_parts, name):
    with psycopg.connect(admin_url(base_parts), autocommit=True) as conn:
        conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))


def drop_disposable_database(base_parts, name):
    if not name.startswith("audit_t_"):
        raise SystemExit(
            "Safety stop: refusing to drop a database outside the audit_t_ prefix."
        )
    with psycopg.connect(admin_url(base_parts), autocommit=True) as conn:
        conn.execute(
            sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(
                sql.Identifier(name)
            )
        )


def main():
    parser = argparse.ArgumentParser(
        description="Run backend tests in a disposable audit_t_<8hex> database."
    )
    parser.add_argument(
        "--shared-test-db",
        action="store_true",
        help="Use persistent audit_test (unsafe with append-only v3 tables).",
    )
    parser.add_argument(
        "--keep",
        action="store_true",
        help="Keep a disposable database for investigation and print its name.",
    )
    args, unittest_args = parser.parse_known_args()
    if unittest_args[:1] == ["--"]:
        unittest_args = unittest_args[1:]
    if args.shared_test_db and args.keep:
        parser.error("--keep only applies to disposable databases, not audit_test")

    base_url = database_url()
    base_parts = urlsplit(base_url)
    if database_name(base_url) != "audit":
        raise SystemExit(
            "Safety stop: configured base database is not audit; refusing to proceed."
        )

    if args.shared_test_db:
        name = "audit_test"
        print(
            "\n!!! PERINGATAN BESAR: --shared-test-db memakai audit_test bersama. "
            "Tes dapat meninggalkan data permanen karena tabel append-only v3; "
            "data itu tidak bisa dibersihkan dengan DELETE. !!!\n",
            file=sys.stderr,
            flush=True,
        )
        with psycopg.connect(admin_url(base_parts), autocommit=True) as conn:
            exists = conn.execute(
                "SELECT 1 FROM pg_database WHERE datname = %s", (name,)
            ).fetchone()
            if not exists:
                conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
        created = False
    else:
        name = "audit_t_" + secrets.token_hex(4)
        if not name.startswith("audit_t_") or len(name) != len("audit_t_") + 8:
            raise SystemExit("Safety stop: generated disposable database name is invalid.")
        create_database(base_parts, name)
        created = True
        print(f"Created disposable test database {name}.", flush=True)

    test_url = urlunsplit(base_parts._replace(path="/" + name))
    require_database(test_url, name)
    child_env = os.environ.copy()
    child_env["DATABASE_URL"] = test_url
    require_database(child_env["DATABASE_URL"], name)

    if unittest_args and not unittest_args[0].startswith("-"):
        test_command = [sys.executable, "-m", "unittest", *unittest_args]
    else:
        test_command = [
            sys.executable,
            "-m",
            "unittest",
            "discover",
            "-s",
            "tests",
            *unittest_args,
        ]
    commands = (
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        test_command,
    )
    exit_code = 0
    try:
        for command in commands:
            require_database(child_env.get("DATABASE_URL", ""), name)
            result = subprocess.run(command, env=child_env)
            if result.returncode:
                exit_code = result.returncode
                break
    finally:
        if created:
            if args.keep:
                print(f"Kept disposable test database: {name}", flush=True)
            else:
                drop_disposable_database(base_parts, name)
                print(f"Dropped disposable test database {name}.", flush=True)
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
