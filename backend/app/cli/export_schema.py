"""Regenerate the JSON Schema files in docs/ from the contract models.

Run from backend:  python -m app.cli.export_schema
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.policy.shared.contract import CompileOutput, DocumentMap, OmissionReport  # noqa: E402

DOCS = Path(__file__).resolve().parents[3] / "docs"
SCHEMAS = {
    "policy-compile-output.schema.json": CompileOutput,
    "policy-document-map.schema.json": DocumentMap,
    "policy-omission-report.schema.json": OmissionReport,
}


def render(model):
    return json.dumps(model.model_json_schema(), indent=2, ensure_ascii=False) + "\n"


if __name__ == "__main__":
    DOCS.mkdir(parents=True, exist_ok=True)
    for name, model in SCHEMAS.items():
        (DOCS / name).write_text(render(model), encoding="utf-8", newline="\n")
        print(f"Wrote {DOCS / name}")
