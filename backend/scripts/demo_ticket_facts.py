"""Start a fresh local PostgreSQL cluster solely for the synthetic inspector demo or regression tests."""

import argparse
import os
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]


def run():
    parser = argparse.ArgumentParser(
        description="Demo tiket sintetis pada PostgreSQL sementara"
    )
    parser.add_argument(
        "--pg-bin",
        type=Path,
        help="Folder bin PostgreSQL yang memuat initdb dan pg_ctl",
    )
    parser.add_argument(
        "--regression",
        action="store_true",
        help="Jalankan seluruh suite sebagai pengganti demo",
    )
    args = parser.parse_args()
    pg = args.pg_bin
    if pg is None:
        found = shutil.which("initdb")
        pg = Path(found).parent if found else Path("C:/Program Files/PostgreSQL/19/bin")
    suffix = ".exe" if os.name == "nt" else ""
    initdb, ctl = (pg.resolve() / (name + suffix) for name in ("initdb", "pg_ctl"))
    if not (initdb.is_file() and ctl.is_file()):
        parser.error("Tentukan --pg-bin untuk instalasi PostgreSQL lokal.")
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    with tempfile.TemporaryDirectory(prefix="ticket_inspection_") as folder:
        root = Path(folder)
        data = root / "cluster"
        password = secrets.token_urlsafe(32)
        # initdb requires a password file on Windows. This disposable bootstrap
        # secret belongs only to this new cluster. Remove it before startup.
        bootstrap = root / "bootstrap"
        bootstrap.write_text(password + "\n", encoding="ascii")
        subprocess.run(
            [
                initdb,
                "-D",
                data,
                "-U",
                "audit",
                "-A",
                "scram-sha-256",
                "--pwfile",
                bootstrap,
                "--encoding=UTF8",
                "--locale=C",
            ],
            check=True,
            stdout=subprocess.DEVNULL,
        )
        bootstrap.unlink()
        env = dict(
            os.environ,
            DATABASE_URL=f"postgresql://audit:{password}@127.0.0.1:{port}/audit",
            AUTH_JWT_SECRET=secrets.token_urlsafe(48),
            ITOP_SOURCE_TIMEZONE="Asia/Jakarta",
            ITOP_BASE_URL="https://synthetic.invalid",
            ITOP_REST_TOKEN="test-only",
            PYTHONDONTWRITEBYTECODE="1",
        )
        target = [] if args.regression else ["-p", "demo_ticket_facts.py"]
        try:
            subprocess.run(
                [
                    ctl,
                    "-D",
                    data,
                    "-l",
                    root / "server.log",
                    "-o",
                    f"-h 127.0.0.1 -p {port}",
                    "-w",
                    "start",
                ],
                check=True,
            )
            return subprocess.run(
                [sys.executable, "scripts/test_env.py", *target],
                check=False,
                env=env,
                cwd=BACKEND,
            ).returncode
        finally:
            if (data / "postmaster.pid").exists():
                subprocess.run(
                    [ctl, "-D", data, "-m", "fast", "-w", "stop"], check=True
                )


if __name__ == "__main__":
    sys.exit(run())
