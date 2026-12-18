"""Minimal .env loader (no extra dependency).

Reads backend/.env once. Variables already set in the process environment win,
so a value exported in the shell still overrides the file. Empty values (KEY=) are ignored.
"""
import os
from pathlib import Path


ENV_FILE = Path(__file__).resolve().parents[1] / ".env"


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


def load_env(path=ENV_FILE):
    try:
        text = Path(path).read_text(encoding="utf-8-sig")
    except OSError:
        return []
    loaded = []
    for key, value in parse_env(text).items():
        if value and key not in os.environ:
            os.environ[key] = value
            loaded.append(key)
    return loaded
