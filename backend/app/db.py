import os

import psycopg
from psycopg.rows import dict_row

from app.envfile import load_env

load_env()


def database_url():
    port = os.getenv("AUDIT_DB_PORT") or "15432"
    return os.getenv("DATABASE_URL", f"postgresql://audit:audit@127.0.0.1:{port}/audit")


def connect():
    return psycopg.connect(database_url(), row_factory=dict_row, connect_timeout=5)


def lock_audit_state(db):
    db.execute("SELECT pg_advisory_xact_lock(473812, 1)")

