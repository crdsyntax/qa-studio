#!/usr/bin/env python3
"""Pruebas del subconjunto YAML sin dependencias externas."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
if str(TESTS_DIR.parent.parent) not in sys.path:
    sys.path.insert(0, str(TESTS_DIR.parent.parent))

from engine import yamllite


class ParseTest(unittest.TestCase):
    def test_block_mapping_and_sequence(self) -> None:
        document = yamllite.loads(
            "id: TMP-01\n"
            "title: Caso\n"
            "preconditions:\n"
            "  - session\n"
            "  - entorno-demo\n"
            "steps:\n"
            "  - tap: {testId: demo}\n"
        )
        self.assertEqual(document.data["id"], "TMP-01")
        self.assertEqual(document.data["preconditions"], ["session", "entorno-demo"])
        self.assertEqual(document.data["steps"], [{"tap": {"testId": "demo"}}])

    def test_flow_mapping_and_sequence(self) -> None:
        document = yamllite.loads(
            "jira: { key: TC-796, parent: TC-9 }\n"
            "states: [visible, notVisible]\n"
            "empty: {}\n"
            "none: []\n"
        )
        self.assertEqual(document.data["jira"], {"key": "TC-796", "parent": "TC-9"})
        self.assertEqual(document.data["states"], ["visible", "notVisible"])
        self.assertEqual(document.data["empty"], {})
        self.assertEqual(document.data["none"], [])

    def test_quotes_comments_and_scalars(self) -> None:
        document = yamllite.loads(
            "texto: \"hola: mundo # no es comentario\" # comentario real\n"
            "simple: 'comilla simple'\n"
            "entero: 42\n"
            "booleano: true\n"
            "nulo: null\n"
        )
        self.assertEqual(document.data["texto"], "hola: mundo # no es comentario")
        self.assertEqual(document.data["simple"], "comilla simple")
        self.assertEqual(document.data["entero"], 42)
        self.assertIs(document.data["booleano"], True)
        self.assertIsNone(document.data["nulo"])

    def test_nested_sequence_of_mappings(self) -> None:
        document = yamllite.loads(
            "steps:\n"
            "  - runFlow:\n"
            "      flow: demo-add-item\n"
            "      env:\n"
            "        ITEM_CODE: \"108\"\n"
            "  - back\n"
        )
        self.assertEqual(
            document.data["steps"],
            [{"runFlow": {"flow": "demo-add-item", "env": {"ITEM_CODE": "001"}}}, "back"],
        )

    def test_line_map_points_to_keys_and_items(self) -> None:
        document = yamllite.loads("id: X\nsteps:\n  - tap: {testId: demo}\n")
        self.assertEqual(document.line_of("id"), 1)
        self.assertEqual(document.line_of("steps"), 2)
        self.assertEqual(document.line_of("steps", 0), 3)

    def test_syntax_error_reports_line(self) -> None:
        with self.assertRaises(yamllite.YamlError) as context:
            yamllite.loads("id: X\n  mal: sangria\n")
        self.assertGreater(context.exception.line, 0)

    def test_empty_document(self) -> None:
        self.assertIsNone(yamllite.loads("").data)


class DumpTest(unittest.TestCase):
    def test_roundtrip_is_stable(self) -> None:
        data = {
            "id": "TMP-02",
            "title": "Caso con valor 2025",
            "env": {"VALUE": "42"},
            "steps": [
                {"tap": {"testId": "demo"}},
                {"assert": {"testId": "result", "state": "visible"}},
                {"runFlow": {"file": "../../flows/clear-state.yaml", "env": {"A": "b"}}},
                "back",
            ],
            "teardown": ["clear-state"],
        }
        first = yamllite.dumps(data)
        second = yamllite.dumps(yamllite.loads(first).data)
        self.assertEqual(first, second)
        self.assertEqual(yamllite.loads(first).data, data)

    def test_numeric_strings_are_quoted(self) -> None:
        text = yamllite.dumps({"code": "001", "number": 2025, "empty": "", "flag": "true"})
        self.assertIn('code: "001"', text)
        self.assertIn("number: 2025", text)
        self.assertIn('empty: ""', text)
        self.assertIn('flag: "true"', text)

    def test_empty_containers(self) -> None:
        self.assertEqual(
            yamllite.dumps({"a": {}, "b": []}), "a: {}\nb: []\n"
        )


if __name__ == "__main__":
    unittest.main()
