import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.policy.bedrock.config import BedrockConfigError, load_config, split_models  # noqa: E402
from app.policy.bedrock.schema import MAX_OPTIONAL, MAX_UNIONS, check_wire_schema, schema_stats, to_wire_schema  # noqa: E402
from app.policy.shared.contract import CompileOutput, DocumentMap, OmissionReport  # noqa: E402

FIXTURES = Path(__file__).resolve().parents[1] / "policy" / "fixtures"


class WireSchemaTest(unittest.TestCase):
    def test_contract_schemas_fit_the_bedrock_limits_after_translation(self):
        for model in (CompileOutput, DocumentMap, OmissionReport):
            with self.subTest(model=model.__name__):
                wire = to_wire_schema(model)
                self.assertEqual(check_wire_schema(wire), [])
                stats = schema_stats(wire)
                self.assertLessEqual(stats["optional"], MAX_OPTIONAL)
                self.assertLessEqual(stats["unions"], MAX_UNIONS)

    def test_the_untranslated_contract_would_be_rejected(self):
        raw = CompileOutput.model_json_schema()
        self.assertGreater(schema_stats(raw)["optional"], MAX_OPTIONAL)
        self.assertTrue(check_wire_schema(raw))

    def test_every_object_is_closed_and_fully_required(self):
        wire = to_wire_schema(CompileOutput)
        objects = [node for node in [wire, *wire["$defs"].values()] if node.get("type") == "object"]
        self.assertTrue(objects)
        for node in objects:
            self.assertIs(node["additionalProperties"], False)
            self.assertEqual(set(node["required"]), set(node["properties"]))

    def test_translation_does_not_change_the_contract_and_validation_still_decides(self):
        before = json.dumps(CompileOutput.model_json_schema(), sort_keys=True)
        to_wire_schema(CompileOutput)
        self.assertEqual(before, json.dumps(CompileOutput.model_json_schema(), sort_keys=True))
        with open(FIXTURES / "ticket_documentation_compile_output.json", encoding="utf-8") as handle:
            CompileOutput.model_validate(json.load(handle))
        with self.assertRaises(Exception):
            CompileOutput.model_validate({"schema_version": "1.0", "sections": []})


class ConfigTest(unittest.TestCase):
    def test_pool_parsing(self):
        self.assertEqual(split_models(" a, b ,a,,c "), ["a", "b", "c"])
        self.assertEqual(split_models(""), [])
        self.assertEqual(split_models(None), [])

    def test_default_roles_use_the_first_model_and_the_rest_are_fallbacks(self):
        config = load_config({"BEDROCK_REGION": "r", "BEDROCK_MODEL_IDS": "a,b,c"})
        self.assertEqual(config.chain("EXTRACT"), ["a", "b", "c"])

    def test_role_mapping_puts_the_chosen_model_first(self):
        config = load_config({"BEDROCK_REGION": "r", "BEDROCK_MODEL_IDS": "a,b,c",
                              "BEDROCK_MODEL_EXTRACT": "b", "BEDROCK_MODEL_OMISSION": "c"})
        self.assertEqual(config.chain("MAP"), ["a", "b", "c"])
        self.assertEqual(config.chain("EXTRACT"), ["b", "a", "c"])
        self.assertEqual(config.chain("OMISSION"), ["c", "a", "b"])

    def test_missing_or_inconsistent_configuration_is_refused(self):
        cases = [{}, {"BEDROCK_REGION": "r"}, {"BEDROCK_MODEL_IDS": "a"},
                 {"BEDROCK_REGION": "r", "BEDROCK_MODEL_IDS": "a", "BEDROCK_MODEL_MAP": "zzz"}]
        for env in cases:
            with self.subTest(env=env), self.assertRaises(BedrockConfigError):
                load_config(env)

    def test_legacy_single_model_variable_still_works(self):
        self.assertEqual(load_config({"BEDROCK_REGION": "r", "BEDROCK_MODEL_ID": "x"}).pool, ("x",))


if __name__ == "__main__":
    unittest.main()
