"""Minimal .env loader (no extra dependency).

Startup settings are loaded once. Private journal permissions are read on demand.
Explicit process environment values take precedence over the file.
"""
import os
from pathlib import Path

ENV_FILE = Path(__file__).resolve().parents[1] / ".env"
PRIVATE_LOG_USERS = "TICKET_PRIVATE_LOG_USERS"


def parse_env(text):
    values = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[7:].lstrip()
        key, _, value = line.partition("=")
        key, value = key.strip(), value.strip()
        if not key.replace("_", "").isalnum() or key[0].isdigit():
            continue
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        elif " #" in value:
            value = value.split(" #", 1)[0].rstrip()
        values[key] = value
    return values


def private_log_users():
    # Never copy this setting from the file to os.environ. A stale grant
    # would otherwise survive an edit, removal or unreadable file.
    if PRIVATE_LOG_USERS in os.environ:
        return os.environ[PRIVATE_LOG_USERS]
    try:
        text = ENV_FILE.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeError):
        return ""
    return parse_env(text).get(PRIVATE_LOG_USERS, "")


def load_env(path=ENV_FILE):
    try:
        text = Path(path).read_text(encoding="utf-8-sig")
    except OSError:
        return []
    loaded = []
    for key, value in parse_env(text).items():
        if key != PRIVATE_LOG_USERS and value and key not in os.environ:
            os.environ[key] = value
            loaded.append(key)
    return loaded
