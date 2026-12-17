"""Translate the contract JSON Schemas into the subset Amazon Bedrock structured outputs accepts.

Why: the contract (app/policy/shared/contract.py) is written for validation in Python, so it has constraints and optional fields
Bedrock rejects (documented limits: at most 12 optional properties and 16 union-typed properties per schema, no
minLength/maxLength/minimum/maximum, minItems only 0 or 1, additionalProperties false on every object, no recursion).

The wire schema only shapes what the model may write. It is NOT the validation: every model answer is still parsed
with the full contract model, which enforces all the constraints removed here.
"""
import copy
import json

MAX_OPTIONAL = 12
MAX_UNIONS = 16
UNSUPPORTED = ("minLength", "maxLength", "minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum",
               "multipleOf", "maxItems", "uniqueItems", "default", "title", "examples")


def _clean(node):
    if isinstance(node, dict):
        cleaned = {key: _clean(value) for key, value in node.items() if key not in UNSUPPORTED}
        if cleaned.get("minItems", 0) > 1:
            cleaned["minItems"] = 1
        if cleaned.get("type") == "object" and "properties" in cleaned:
            cleaned["required"] = list(cleaned["properties"])
            cleaned["additionalProperties"] = False
        return cleaned
    if isinstance(node, list):
        return [_clean(item) for item in node]
    return node


def to_wire_schema(model):
    """Wire schema for a pydantic model: every property required, constraints Bedrock rejects removed."""
    return _clean(copy.deepcopy(model.model_json_schema()))


def schema_stats(schema):
    optional = unions = 0
    problems = set()

    def walk(node):
        nonlocal optional, unions
        if isinstance(node, dict):
            if node.get("type") == "object" and "properties" in node:
                required = set(node.get("required", []))
                optional += len([name for name in node["properties"] if name not in required])
                unions += sum(1 for value in node["properties"].values()
                              if "anyOf" in value or isinstance(value.get("type"), list))
                if node.get("additionalProperties") is not False:
                    problems.add("additionalProperties")
            for key in UNSUPPORTED:
                if key in node and key not in ("title", "examples"):
                    problems.add(key)
            if node.get("minItems", 0) > 1:
                problems.add("minItems")
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for item in node:
                walk(item)

    walk(schema)
    return {"optional": optional, "unions": unions, "problems": sorted(problems), "bytes": len(json.dumps(schema))}


def check_wire_schema(schema):
    stats = schema_stats(schema)
    errors = []
    if stats["optional"] > MAX_OPTIONAL:
        errors.append(f"{stats['optional']} properti opsional (batas {MAX_OPTIONAL})")
    if stats["unions"] > MAX_UNIONS:
        errors.append(f"{stats['unions']} properti union (batas {MAX_UNIONS})")
    if stats["problems"]:
        errors.append("fitur tidak didukung: " + ", ".join(stats["problems"]))
    return errors
