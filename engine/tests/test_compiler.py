#!/usr/bin/env python3
"""Pruebas del compilador modelo -> YAML de Maestro."""

from __future__ import annotations

import json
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
from engine import project as project_module


class CompilerTest(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.config = _support.make_project(self.root)
        self.project = project_module.load_project(self.config)
        self.model_file = _support.write_model(self.root, _support.MODEL_TMP_02)
        model, issues = casemodel.load_model(self.model_file)
        self.assertEqual(issues, [])
        self.model = model

    def tearDown(self) -> None:
        self.temp.cleanup()

    def compile(self) -> str:
        return compiler.compile_model(self.project, self.model)

    def test_output_has_generated_header_and_hash(self) -> None:
        text = self.compile()
        self.assertTrue(text.startswith("# GENERATED"))
        self.assertIn("# model: functional/models/demo/TMP-02.yaml", text)
        self.assertIn(f"# model-sha256: {compiler.model_digest(self.model)}", text)
        self.assertIn("appId: com.example.tmp", text)
        self.assertIn("name: TMP-02 Caso declarativo de ejemplo", text)
        self.assertTrue(compiler.is_generated(text))
        self.assertEqual(compiler.generated_model_hash(text), compiler.model_digest(self.model))

    def test_compilation_is_deterministic(self) -> None:
        self.assertEqual(self.compile(), self.compile())

    def test_actions_map_to_maestro_primitives(self) -> None:
        text = self.compile()
        self.assertIn("- launchApp", text)
        self.assertIn("- tapOn:\n    id: demo-button", text)
        self.assertIn('- inputText: "42"', text)
        self.assertIn("- assertVisible:\n    id: demo-result", text)
        self.assertIn("- runFlow: ../../flows/ensure-online.yaml", text)
        self.assertIn("- runFlow: ../../flows/clear-state.yaml", text)

    def test_env_is_injected_and_variables_resolved(self) -> None:
        text = self.compile()
        self.assertIn("env:\n  VALUE: \"42\"", text)
        self.assertNotIn("{{VALUE}}", text)

    def test_each_action_vocabulary_compiles(self) -> None:
        text = _support.MODEL_TMP_02
        extra = (
            "  - waitFor: {testId: demo-result, state: notVisible, timeout: 1500}\n"
            "  - scroll: {testId: demo-result, direction: UP}\n"
            "  - swipe: {direction: LEFT}\n"
            "  - back\n"
            "  - screenshot: demo-shot\n"
            "  - setOffline: {}\n"
            "  - setOnline: {}\n"
        )
        text = text.replace("teardown: [clear-state]", extra + "teardown: [clear-state]")
        _support.write_model(self.root, text)
        model, issues = casemodel.load_model(self.model_file)
        self.assertEqual([issue for issue in issues if issue.severity == "error"], [])
        output = compiler.compile_model(self.project, model)
        self.assertIn("notVisible:\n      id: demo-result", output)
        self.assertIn("timeout: 1500", output)
        self.assertIn("direction: UP", output)
        self.assertIn("swipe:\n    direction: LEFT", output)
        self.assertIn("- back", output)
        self.assertIn("- takeScreenshot: demo-shot", output)
        self.assertIn("- runFlow: ../../flows/set-offline.yaml", output)
        self.assertIn("- runFlow: ../../flows/ensure-online.yaml", output)

    def test_text_selector_compiles_to_text_assert(self) -> None:
        text = _support.MODEL_TMP_02.replace(
            "  - assert: {testId: demo-result, state: visible}",
            '  - assert: {text: "Escalas de precio", allowText: true, reason: "texto estable"}',
        )
        _support.write_model(self.root, text)
        model, _ = casemodel.load_model(self.model_file)
        output = compiler.compile_model(self.project, model)
        self.assertIn("- assertVisible: Escalas de precio", output)

    def test_check_reports_missing_then_ok_then_stale(self) -> None:
        results, _ = compiler.check_models(self.project)
        self.assertEqual(results[0].status, "missing")
        compiler.compile_models(self.project)
        results, _ = compiler.check_models(self.project)
        self.assertEqual(results[0].status, "ok")
        path = compiler.compiled_path(self.project, self.model)
        path.write_text(path.read_text(encoding="utf-8") + "# alterado\n", encoding="utf-8")
        results, _ = compiler.check_models(self.project)
        self.assertEqual(results[0].status, "stale")

    def test_check_does_not_write(self) -> None:
        compiler.check_models(self.project)
        self.assertFalse(compiler.compiled_path(self.project, self.model).exists())

    def test_skeleton_is_skipped(self) -> None:
        _support.write_model(
            self.root,
            casemodel.skeleton_text("TMP-05", "Esqueleto", "demo"),
            case_id="TMP-05",
        )
        results, issues = compiler.compile_models(self.project)
        by_id = {result.model.id: result for result in results}
        self.assertEqual(by_id["TMP-05"].status, "skipped")
        self.assertEqual(issues, [])
        self.assertFalse(compiler.compiled_path(self.project, by_id["TMP-05"].model).exists())

    def test_invalid_model_is_not_written(self) -> None:
        _support.write_model(
            self.root,
            _support.MODEL_TMP_02.replace("state: visible", "state: inventado"),
        )
        results, issues = compiler.compile_models(self.project)
        invalid = [result for result in results if result.status == "invalid"]
        self.assertEqual(len(invalid), 1)
        self.assertTrue(any(issue.severity == "error" for issue in issues))
        self.assertFalse(compiler.compiled_path(self.project, self.model).exists())

    def test_compile_updates_existing_plan_entry(self) -> None:
        plan = json.loads(self.project.plan_path.read_text(encoding="utf-8"))
        plan["cases"].append(
            {
                "id": "TMP-02",
                "title": "Caso declarativo de ejemplo",
                "module": "demo",
                "automation": "not_implemented",
                "source": "model",
                "model": "functional/models/demo/TMP-02.yaml",
            }
        )
        self.project.plan_path.write_text(json.dumps(plan), encoding="utf-8")
        compiler.compile_models(self.project)
        updated = json.loads(self.project.plan_path.read_text(encoding="utf-8"))
        entry = next(case for case in updated["cases"] if case["id"] == "TMP-02")
        self.assertEqual(entry["automation"], "auto")
        self.assertEqual(entry["flow"], "cases/demo/TMP-02.yaml")
        self.assertEqual(entry["source"], "model")
        self.assertEqual(entry["env"], {"VALUE": "42"})

    def test_compile_with_register_adds_plan_entry(self) -> None:
        compiler.compile_models(self.project, register=True)
        plan = json.loads(self.project.plan_path.read_text(encoding="utf-8"))
        ids = [case["id"] for case in plan["cases"]]
        self.assertIn("TMP-02", ids)
        entry = next(case for case in plan["cases"] if case["id"] == "TMP-02")
        self.assertEqual(entry["automation"], "auto")

    def test_compile_without_register_leaves_plan_untouched(self) -> None:
        before = self.project.plan_path.read_text(encoding="utf-8")
        compiler.compile_models(self.project)
        self.assertEqual(self.project.plan_path.read_text(encoding="utf-8"), before)

    def test_dry_run_writes_nothing(self) -> None:
        before = self.project.plan_path.read_text(encoding="utf-8")
        compiler.compile_models(self.project, dry_run=True)
        self.assertFalse(compiler.compiled_path(self.project, self.model).exists())
        self.assertEqual(self.project.plan_path.read_text(encoding="utf-8"), before)

    def test_manual_model_is_skipped(self) -> None:
        _support.write_model(
            self.root,
            _support.MODEL_TMP_02.replace("priority: alta", "priority: alta\nstatus: manual"),
        )
        results, _ = compiler.compile_models(self.project)
        by_id = {result.model.id: result for result in results}
        self.assertEqual(by_id["TMP-02"].status, "skipped")


if __name__ == "__main__":
    unittest.main()
