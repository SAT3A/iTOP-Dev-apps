"""Checks on migration 0005 that need no database: it must agree with the contract, and its SQL must be
safe to pass through SQLAlchemy text() (no percent signs, no colon-name patterns)."""
import ast
import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.policy.shared.contract import (  # noqa: E402
    FLAG_BLOCKS_ACTIVATION, REFERENCE_TABLES, VERSION_TRANSITIONS, FlagType,
)

VERSIONS = Path(__file__).resolve().parents[1] / "migrations" / "versions"
MIGRATION = VERSIONS / "0005_policy_compiler.py"


def source():
    with open(MIGRATION, encoding="utf-8") as handle:
        return handle.read()


def constants():
    values = {}
    for node in ast.parse(source()).body:
        if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name):
            name = node.targets[0].id
            if name in ("REFERENCE_VALUES", "BLOCKS_ACTIVATION", "TRANSITIONS", "revision", "down_revision"):
                values[name] = ast.literal_eval(node.value)
    return values


class MigrationAgreesWithContractTest(unittest.TestCase):
    def test_reference_tables_and_codes_equal_the_enums(self):
        reference = constants()["REFERENCE_VALUES"]
        self.assertEqual(list(reference), list(REFERENCE_TABLES))
        for table, enum in REFERENCE_TABLES.items():
            with self.subTest(table=table):
                self.assertEqual([code for code, _, _ in reference[table]], [member.value for member in enum])
                for code, label, description in reference[table]:
                    self.assertTrue(label and description, code)

    def test_flag_blocking_and_transitions_equal_the_contract(self):
        found = constants()
        self.assertEqual(found["BLOCKS_ACTIVATION"], {flag.value: blocks for flag, blocks in FLAG_BLOCKS_ACTIVATION.items()})
        self.assertEqual(set(found["BLOCKS_ACTIVATION"]), {flag.value for flag in FlagType})
        expected = {(source.value, target.value) for source, targets in VERSION_TRANSITIONS.items() for target in targets}
        self.assertEqual(set(found["TRANSITIONS"]), expected)

    def test_revision_chain_is_linear(self):
        found = constants()
        self.assertEqual(found["revision"], "0005_policy_compiler")
        self.assertEqual(found["down_revision"], "0004_policy_source")
        revisions = {}
        for path in VERSIONS.glob("0*.py"):
            with open(path, encoding="utf-8") as handle:
                tree = ast.parse(handle.read())
            values = {n.targets[0].id: ast.literal_eval(n.value) for n in tree.body
                      if isinstance(n, ast.Assign) and isinstance(n.targets[0], ast.Name)
                      and n.targets[0].id in ("revision", "down_revision")}
            revisions[values["revision"]] = values["down_revision"]
        self.assertEqual(len(revisions), len(set(revisions.values())), "two revisions share a parent")
        self.assertEqual(sum(parent is None for parent in revisions.values()), 1)


class SqlSafetyTest(unittest.TestCase):
    def test_no_percent_signs(self):
        self.assertNotIn("%", source())

    def test_no_colon_name_patterns(self):
        hits = re.findall(r"(?<![:\w\\]):[A-Za-z_]\w*", source())
        self.assertEqual(hits, [])

    def test_downgrade_exists_and_is_not_a_stub(self):
        tree = ast.parse(source())
        downgrade = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "downgrade")
        self.assertGreater(len(downgrade.body), 10)


if __name__ == "__main__":
    unittest.main()
