#!/usr/bin/env python3
"""Pruebas del registro SQLite: inventario, deduplicacion y busquedas."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
if str(TESTS_DIR.parent.parent) not in sys.path:
    sys.path.insert(0, str(TESTS_DIR.parent.parent))

import _support
from engine import casemodel
from engine import compiler
from engine import registry
from engine import project as project_module


class RegistryTest(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.config = _support.make_project(self.root)
        self.project = project_module.load_project(self.config)

    def tearDown(self) -> None:
        self.temp.cleanup()

    def add_model(self, text: str = _support.MODEL_TMP_02, case_id: str = "TMP-02") -> Path:
        path = _support.write_model(self.root, text, case_id=case_id)
        return path

    def test_inventory_contains_plan_case(self) -> None:
        inventory = registry.collect(self.project)
        self.assertEqual([entry.id for entry in inventory.entries], ["TMP-01"])
        entry = inventory.entries[0]
        self.assertEqual(entry.source, "yaml")
        self.assertEqual(entry.state, "implemented")
        self.assertEqual(entry.in_plan, 1)
        self.assertEqual(entry.yaml_path, "functional/cases/demo/TMP-01.yaml")

    def test_model_only_case_is_indexed_but_not_in_plan(self) -> None:
        self.add_model()
        compiler.compile_models(self.project)
        inventory = registry.collect(self.project)
        entry = next(item for item in inventory.entries if item.id == "TMP-02")
        self.assertEqual(entry.source, "model")
        self.assertEqual(entry.in_plan, 0)
        self.assertEqual(entry.state, "implemented")
        self.assertEqual(entry.priority, "alta")
        self.assertEqual(entry.jira_parent, "TMP-1")
        self.assertEqual(entry.model_path, "functional/models/demo/TMP-02.yaml")
        self.assertIn("TMP-02", entry.yaml_path)
        self.assertEqual(inventory.errors, [])

    def test_model_without_compiled_yaml_warns(self) -> None:
        self.add_model()
        inventory = registry.collect(self.project)
        self.assertIn("compile-missing", {issue.rule for issue in inventory.issues})
        self.assertEqual(inventory.errors, [])

    def test_sync_writes_database_and_is_idempotent(self) -> None:
        self.add_model()
        compiler.compile_models(self.project)
        registry.sync(self.project)
        path = registry.db_path(self.project)
        self.assertTrue(path.is_file())
        first = registry.search(self.project)
        registry.sync(self.project)
        second = registry.search(self.project)
        self.assertEqual(first, second)
        self.assertEqual(len(first), 2)

    def test_sync_schema_metadata(self) -> None:
        registry.sync(self.project)
        import sqlite3

        connection = sqlite3.connect(registry.db_path(self.project))
        try:
            version = connection.execute(
                "SELECT value FROM meta WHERE key = 'schema_version'"
            ).fetchone()[0]
            count = connection.execute("SELECT COUNT(*) FROM cases").fetchone()[0]
        finally:
            connection.close()
        self.assertEqual(version, registry.SCHEMA_VERSION)
        self.assertEqual(count, 1)

    def test_model_collision_with_existing_yaml_is_error(self) -> None:
        self.add_model(
            _support.MODEL_TMP_02.replace("TMP-02", "TMP-01").replace(
                "title: Caso declarativo de ejemplo", "title: Colision"
            ),
            case_id="TMP-01",
        )
        inventory = registry.collect(self.project)
        self.assertIn("id-collision", {issue.rule for issue in inventory.errors})
        with self.assertRaises(registry.RegistryError):
            registry.sync(self.project)
        self.assertFalse(registry.db_path(self.project).exists())

    def test_duplicate_yaml_ids_are_error(self) -> None:
        other = self.root / "functional" / "cases" / "otro"
        other.mkdir(parents=True)
        (other / "TMP-01.yaml").write_text(
            "appId: com.example.tmp\n---\n- launchApp\n", encoding="utf-8"
        )
        inventory = registry.collect(self.project)
        self.assertIn("id-collision", {issue.rule for issue in inventory.errors})

    def test_duplicate_model_ids_are_error(self) -> None:
        self.add_model()
        other = self.root / "functional" / "models" / "otro" / "TMP-02.yaml"
        other.parent.mkdir(parents=True)
        other.write_text(_support.MODEL_TMP_02, encoding="utf-8")
        inventory = registry.collect(self.project)
        self.assertIn("model-id-collision", {issue.rule for issue in inventory.errors})

    def test_orphan_generated_yaml_is_error(self) -> None:
        target = self.root / "functional" / "cases" / "demo" / "TMP-99.yaml"
        target.write_text(
            "# GENERATED: huerfano\n# model: x\n# model-sha256: deadbeef\n"
            "appId: com.example.tmp\n---\n- launchApp\n",
            encoding="utf-8",
        )
        inventory = registry.collect(self.project)
        self.assertIn("orphan-generated", {issue.rule for issue in inventory.errors})

    def test_compile_drift_is_detected(self) -> None:
        self.add_model()
        compiler.compile_models(self.project)
        path = self.root / "functional" / "cases" / "demo" / "TMP-02.yaml"
        text = path.read_text(encoding="utf-8")
        path.write_text(text.replace("model-sha256:", "model-sha256: 0"), encoding="utf-8")
        inventory = registry.collect(self.project)
        self.assertIn("compile-drift", {issue.rule for issue in inventory.errors})

    def test_plan_source_model_requires_model(self) -> None:
        import json

        plan = json.loads(self.project.plan_path.read_text(encoding="utf-8"))
        plan["cases"].append(
            {
                "id": "TMP-77",
                "title": "Sin modelo",
                "module": "demo",
                "automation": "not_implemented",
                "source": "model",
                "model": "functional/models/demo/TMP-77.yaml",
            }
        )
        self.project.plan_path.write_text(json.dumps(plan), encoding="utf-8")
        inventory = registry.collect(self.project)
        self.assertIn("model-missing", {issue.rule for issue in inventory.errors})

    def test_states_not_implemented_and_manual(self) -> None:
        self.add_model(casemodel.skeleton_text("TMP-05", "Esqueleto", "demo"), case_id="TMP-05")
        self.add_model(
            casemodel.skeleton_text("TMP-06", "Manual", "demo", status="manual"), case_id="TMP-06"
        )
        self.add_model(
            "id: TMP-08\n"
            "title: Manual documentado\n"
            "module: demo\n"
            "priority: media\n"
            "status: manual\n"
            'note: "validacion manual en navegador"\n'
            "steps: []\n",
            case_id="TMP-08",
        )
        inventory = registry.collect(self.project)
        by_id = {entry.id: entry for entry in inventory.entries}
        self.assertEqual(by_id["TMP-05"].state, "not_implemented")
        self.assertEqual(by_id["TMP-06"].state, "manual")
        self.assertEqual(by_id["TMP-08"].state, "manual")
        self.assertEqual(by_id["TMP-08"].reason, "validacion manual en navegador")

    def test_state_conflict_warns(self) -> None:
        import json

        plan = json.loads(self.project.plan_path.read_text(encoding="utf-8"))
        plan["cases"].append(
            {
                "id": "TMP-07",
                "title": "Manual en plan",
                "module": "demo",
                "automation": "auto",
                "flow": "cases/demo/TMP-01.yaml",
                "source": "model",
                "model": "functional/models/demo/TMP-07.yaml",
            }
        )
        self.project.plan_path.write_text(json.dumps(plan), encoding="utf-8")
        self.add_model(
            _support.MODEL_TMP_02.replace("TMP-02", "TMP-07").replace("priority: alta", "priority: alta\nstatus: manual"),
            case_id="TMP-07",
        )
        inventory = registry.collect(self.project)
        self.assertIn("state-conflict", {issue.rule for issue in inventory.issues})

    def test_search_by_id_module_state_and_text(self) -> None:
        self.add_model()
        self.add_model(
            _support.MODEL_TMP_02.replace("TMP-02", "TMP-03").replace(
                "Caso declarativo de ejemplo", "Caso de escalas"
            ).replace("module: demo", "module: demo"),
            case_id="TMP-03",
        )
        self.add_model(casemodel.skeleton_text("TMP-04", "Pendiente", "demo"), case_id="TMP-04")
        registry.sync(self.project)
        self.assertEqual([row["id"] for row in registry.search(self.project, case_id="TMP-03")], ["TMP-03"])
        self.assertEqual(
            [row["id"] for row in registry.search(self.project, module="demo")],
            ["TMP-01", "TMP-02", "TMP-03", "TMP-04"],
        )
        self.assertEqual(
            [row["id"] for row in registry.search(self.project, state="not_implemented")],
            ["TMP-04"],
        )
        self.assertEqual(
            [row["id"] for row in registry.search(self.project, text="escalas")],
            ["TMP-03"],
        )
        self.assertEqual(len(registry.search(self.project, limit=2)), 2)

    def test_last_results_and_duration(self) -> None:
        _support.write_results(
            self.root,
            "run-old",
            "2026-01-01T00:00:00Z",
            [{"id": "TMP-01", "status": "fail", "duration_s": 99.0}],
        )
        _support.write_results(
            self.root,
            "run-new",
            "2026-02-01T00:00:00Z",
            [{"id": "TMP-01", "status": "pass", "duration_s": 12.5}],
        )
        inventory = registry.collect(self.project)
        entry = inventory.entries[0]
        self.assertEqual(entry.last_status, "pass")
        self.assertEqual(entry.last_duration_s, 12.5)
        self.assertEqual(entry.last_run_id, "run-new")
        registry.sync(self.project)
        row = registry.show(self.project, "TMP-01")
        self.assertEqual(row["last_status"], "pass")

    def test_explicit_results_path(self) -> None:
        path = _support.write_results(
            self.root,
            "manual-run",
            "2026-03-01T00:00:00Z",
            [{"id": "TMP-01", "status": "fail", "duration_s": 3.0}],
        )
        inventory = registry.collect(self.project, results=[path / "results.json"])
        self.assertEqual(inventory.entries[0].last_status, "fail")

    def test_show_unknown_returns_none(self) -> None:
        registry.sync(self.project)
        self.assertIsNone(registry.show(self.project, "NOPE-1"))

    def test_sync_is_dry_and_does_not_write(self) -> None:
        registry.collect(self.project)
        self.assertFalse(registry.db_path(self.project).exists())


if __name__ == "__main__":
    unittest.main()
