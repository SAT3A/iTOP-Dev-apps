"""Wire DTOs of compiler V2: schema probe against the Bedrock limits, example payloads, envelope parsing. Offline."""
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import v2_support  # noqa: E402,F401  (sets sys.path for policy.*)

from app.policy.bedrock.schema import MAX_OPTIONAL, MAX_UNIONS, check_wire_schema, schema_stats  # noqa: E402
from app.policy.v2.wire import (  # noqa: E402
    EXAMPLES, STAGES, EnvelopeError, ExtractRule, Label, ReasonCode, parse_envelope, schema_text, split_items, validate_item,
)


def objects(schema):
    found = []

    def walk(node):
        if isinstance(node, dict):
            if node.get("type") == "object":
                found.append(node)
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for item in node:
                walk(item)

    walk(schema)
    return found


class SchemaProbeTest(unittest.TestCase):
    def test_every_stage_schema_fits_the_bedrock_limits(self):
        for stage, spec in STAGES.items():
            with self.subTest(stage=stage):
                self.assertEqual(check_wire_schema(spec["schema"]), [])
                stats = schema_stats(spec["schema"])
                self.assertLessEqual(stats["optional"], MAX_OPTIONAL)
                self.assertLessEqual(stats["unions"], MAX_UNIONS)
                self.assertEqual((stats["optional"], stats["unions"], stats["problems"]), (0, 0, []))

    def test_objects_are_flat_closed_and_fully_listed(self):
        for stage, spec in STAGES.items():
            for node in objects(spec["schema"]):
                self.assertIs(node["additionalProperties"], False, stage)
                self.assertEqual(set(node["required"]), set(node["properties"]), stage)
                for name, prop in node["properties"].items():
                    self.assertNotIn("anyOf", prop, f"{stage}.{name}")
                    self.assertNotIn("$ref", prop, f"{stage}.{name}")

    def test_no_constraint_keywords_bedrock_rejects(self):
        banned = ("minLength", "maxLength", "minimum", "maximum", "pattern", "default", "uniqueItems", "maxItems")
        for stage in STAGES:
            text = schema_text(stage)
            for word in banned:
                self.assertNotIn(f'"{word}"', text, f"{stage}: {word}")
            for node in json.loads(text).values():
                pass
            self.assertLessEqual(max([n.get("minItems", 0) for n in self._arrays(json.loads(text))] or [0]), 1)

    @staticmethod
    def _arrays(schema):
        found = []

        def walk(node):
            if isinstance(node, dict):
                if node.get("type") == "array":
                    found.append(node)
                for value in node.values():
                    walk(value)
            elif isinstance(node, list):
                for item in node:
                    walk(item)

        walk(schema)
        return found

    def test_schema_properties_match_the_strict_item_models(self):
        for stage, spec in STAGES.items():
            item_schema = spec["schema"]
            if spec["root"]:
                item_schema = item_schema["properties"][spec["root"]]["items"]
            expected = set(spec["item"].model_fields)
            actual = set(item_schema["properties"])
            if stage == "ENRICH":
                actual -= {"schema_version"}                 # the envelope field is checked by parse_envelope, not by the item
            self.assertEqual(actual, expected, stage)

    def test_schema_is_small_not_the_whole_domain_model(self):
        from app.policy.bedrock.schema import to_wire_schema
        from app.policy.shared.contract import CompileOutput

        domain_size = len(json.dumps(to_wire_schema(CompileOutput)))
        for stage in STAGES:
            self.assertLess(len(schema_text(stage)), domain_size / 2, stage)

    def test_classify_enums_are_exactly_the_agreed_ones(self):
        self.assertEqual([m.value for m in Label], ["REQUIREMENT", "MIXED", "CONTEXT", "NON_REQUIREMENT", "UNCERTAIN"])
        self.assertEqual({m.value for m in ReasonCode}, {"OBLIGATION", "PROHIBITION", "CONDITIONAL", "DEFINITION", "EXAMPLE",
                                                         "TEMPLATE", "INTRODUCTION", "REFERENCE", "SCOPE", "PURPOSE", "OTHER"})
        props = STAGES["CLASSIFY"]["schema"]["properties"]["items"]["items"]["properties"]
        self.assertEqual(set(props), {"unit_id", "label", "reason_code"})


class ExamplesTest(unittest.TestCase):
    def test_documented_examples_are_valid_per_item(self):
        for stage, example in EXAMPLES.items():
            spec = STAGES[stage]
            self.assertEqual(example["schema_version"], "2.0")
            raws = example[spec["root"]] if spec["root"] else [{k: v for k, v in example.items() if k != "schema_version"}]
            for raw in raws:
                item, error = validate_item(spec["item"], raw, stage)
                self.assertIsNone(error, error)
                self.assertIsNotNone(item)
        self.assertEqual(split_items(EXAMPLES["EXTRACT"], "unresolved")[0]["kind"], "AMBIGUITY")


class StrictItemTest(unittest.TestCase):
    base = EXAMPLES["EXTRACT"]["rules"][0]

    def test_extra_fields_enums_and_bounds_are_rejected(self):
        for change in ({"surprise": 1}, {"obligation": "SOMETIMES"}, {"local_key": ""}, {"primary": []},
                       {"primary": [{"unit_id": "42", "anchor": "wajib dicatat"}]},
                       {"primary": [{"unit_id": "U000042", "anchor": "x"}]}, {"requirement": "x" * 501}):
            raw = {**self.base, **change}
            item, error = validate_item(ExtractRule, raw, "rule")
            self.assertIsNone(item, change)
            self.assertTrue(error, change)

    def test_a_long_or_odd_local_key_is_not_a_wire_error(self):
        for key in ("R 1", "sec12_" + "panjang_sekali_" * 8, "Kunci-Dengan Spasi!", "123"):
            item, error = validate_item(ExtractRule, {**self.base, "local_key": key}, "rule")
            self.assertIsNone(error, key)

    def test_no_coercion_of_types(self):
        item, error = validate_item(ExtractRule, {**self.base, "support_unit_ids": "U000041"}, "rule")
        self.assertIsNone(item)


class EnvelopeTest(unittest.TestCase):
    def test_valid_and_fenced_json(self):
        self.assertEqual(parse_envelope('{"schema_version":"2.0","items":[]}')["items"], [])
        self.assertEqual(parse_envelope('```json\n{"schema_version":"2.0","items":[]}\n```')["items"], [])

    def test_unusable_answers_are_errors_not_repaired(self):
        for text in ('{"schema_version":"2.0","items":[{"unit_id":"U00000', "[]", "", '{"items":[]}', '{"schema_version":"1.0"}'):
            with self.assertRaises(EnvelopeError, msg=text):
                parse_envelope(text)

    def test_items_must_be_an_array(self):
        with self.assertRaises(EnvelopeError):
            split_items({"schema_version": "2.0", "items": {}}, "items")


if __name__ == "__main__":
    unittest.main()
