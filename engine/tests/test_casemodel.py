#!/usr/bin/env python3
"""Pruebas del esquema declarativo de caso."""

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
from engine import project as project_module


def rules(issues: list[casemodel.Issue], severity: str = "") -> set[str]:
    return {
        issue.rule
        for issue in issues
        if not severity or issue.severity == severity
    }


class ModelSchemaTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.temp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.temp.name)
        _support.make_project(cls.root)
        cls.project = project_module.load_project(cls.root)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.temp.cleanup()

    def parse(self, text: str):
        model, issues = casemodel.parse_model_text(self.root / "model.yaml", text)
        self.assertIsNotNone(model)
        return model, issues

    def test_valid_model_loads_all_fields(self) -> None:
        model, issues = self.parse(_support.MODEL_TMP_02)
        self.assertEqual(issues, [])
        self.assertEqual(model.id, "TMP-02")
        self.assertEqual(model.module, "demo")
        self.assertEqual(model.priority, "alta")
        self.assertEqual(model.jira_parent, "TMP-1")
        self.assertEqual(model.env, {"VALUE": "42"})
        self.assertEqual(len(model.steps), 4)
        self.assertEqual(model.state, "implemented")
        self.assertEqual(casemodel.validate_model(model, self.project), [])

    def test_required_fields(self) -> None:
        model, _ = self.parse("module: demo\npriority: alta\nsteps: [back]\n")
        issues = casemodel.validate_model(model, self.project)
        self.assertIn("schema-required", rules(issues, "error"))
        missing = " ".join(issue.message for issue in issues)
        self.assertIn("'id'", missing)
        self.assertIn("'title'", missing)

    def test_priority_is_required_and_enumerated(self) -> None:
        model, _ = self.parse("id: TMP-03\ntitle: X\nmodule: demo\npriority: urgente\n")
        issues = casemodel.validate_model(model, self.project)
        self.assertIn("priority-value", rules(issues, "error"))

    def test_unknown_module(self) -> None:
        text = _support.MODEL_TMP_02.replace("module: demo", "module: fantasma")
        model, _ = self.parse(text)
        self.assertIn("module-unknown", rules(casemodel.validate_model(model, self.project)))

    def test_id_pattern(self) -> None:
        text = _support.MODEL_TMP_02.replace("TMP-02", "TC-1")
        model, _ = self.parse(text)
        self.assertIn("case-id-pattern", rules(casemodel.validate_model(model, self.project)))

    def test_unknown_action(self) -> None:
        text = _support.MODEL_TMP_02.replace("  - tap: {testId: demo-button}", "  - click: {testId: demo-button}")
        model, _ = self.parse(text)
        self.assertIn("step-action", rules(casemodel.validate_model(model, self.project)))

    def test_invalid_state(self) -> None:
        text = _support.MODEL_TMP_02.replace("state: visible", "state: oculto")
        model, _ = self.parse(text)
        self.assertIn("state-value", rules(casemodel.validate_model(model, self.project)))

    def test_wait_for_rejects_enabled(self) -> None:
        text = _support.MODEL_TMP_02.replace(
            "  - assert: {testId: demo-result, state: visible}",
            "  - waitFor: {testId: demo-result, state: enabled}",
        )
        model, _ = self.parse(text)
        self.assertIn("wait-state", rules(casemodel.validate_model(model, self.project)))

    def test_swipe_direction(self) -> None:
        text = _support.MODEL_TMP_02.replace(
            "  - tap: {testId: demo-button}", "  - swipe: {direction: SIDEWAYS}"
        )
        model, _ = self.parse(text)
        self.assertIn("direction-value", rules(casemodel.validate_model(model, self.project)))

    def test_swipe_coordinates_are_valid(self) -> None:
        text = _support.MODEL_TMP_02.replace(
            "  - tap: {testId: demo-button}",
            '  - swipe: {start: "80%,50%", end: "20%,50%", duration: 400}',
        )
        model, _ = self.parse(text)
        issues = casemodel.validate_model(model, self.project)
        self.assertEqual([issue for issue in issues if issue.severity == "error"], [])

    def test_swipe_coordinates_require_both_points(self) -> None:
        text = _support.MODEL_TMP_02.replace(
            "  - tap: {testId: demo-button}", '  - swipe: {start: "80%,50%"}'
        )
        model, _ = self.parse(text)
        self.assertIn("step-required", rules(casemodel.validate_model(model, self.project)))

    def test_swipe_rejects_direction_and_coordinates(self) -> None:
        text = _support.MODEL_TMP_02.replace(
            "  - tap: {testId: demo-button}",
            '  - swipe: {direction: LEFT, start: "80%,50%", end: "20%,50%"}',
        )
        model, _ = self.parse(text)
        self.assertIn("swipe-selector", rules(casemodel.validate_model(model, self.project)))

    def test_swipe_rejects_invalid_point(self) -> None:
        text = _support.MODEL_TMP_02.replace(
            "  - tap: {testId: demo-button}",
            '  - swipe: {start: "80", end: "20,50"}',
        )
        model, _ = self.parse(text)
        self.assertIn("swipe-point", rules(casemodel.validate_model(model, self.project)))

    def test_swipe_duration_requires_coordinates(self) -> None:
        text = _support.MODEL_TMP_02.replace(
            "  - tap: {testId: demo-button}",
            "  - swipe: {direction: LEFT, duration: 400}",
        )
        model, _ = self.parse(text)
        self.assertIn(
            "swipe-duration", rules(casemodel.validate_model(model, self.project))
        )

    def test_selector_requires_test_id(self) -> None:
        text = _support.MODEL_TMP_02.replace(
            "  - tap: {testId: demo-button}", "  - tap: {state: visible}"
        )
        model, _ = self.parse(text)
        issues = casemodel.validate_model(model, self.project)
        self.assertIn("selector-required", rules(issues, "error"))

    def test_text_without_allow_text_is_error(self) -> None:
        text = _support.MODEL_TMP_02.replace(
            "  - tap: {testId: demo-button}",
            '  - tap: {text: "Continuar"}',
        )
        model, _ = self.parse(text)
        issues = casemodel.validate_model(model, self.project)
        self.assertIn("selector-text-justification", rules(issues, "error"))

    def test_text_without_reason_is_error(self) -> None:
        text = _support.MODEL_TMP_02.replace(
            "  - tap: {testId: demo-button}",
            '  - tap: {text: "Continuar", allowText: true}',
        )
        model, _ = self.parse(text)
        issues = casemodel.validate_model(model, self.project)
        self.assertIn("selector-text-justification", rules(issues, "error"))

    def test_text_with_justification_is_warning(self) -> None:
        text = _support.MODEL_TMP_02.replace(
            "  - tap: {testId: demo-button}",
            '  - tap: {text: "Continuar", allowText: true, reason: "boton sin testID estable"}',
        )
        model, _ = self.parse(text)
        issues = casemodel.validate_model(model, self.project)
        self.assertIn("selector-text", rules(issues, "warning"))
        self.assertNotIn("selector-text-justification", rules(issues, "error"))

    def test_test_id_and_text_are_ambiguous(self) -> None:
        text = _support.MODEL_TMP_02.replace(
            "  - tap: {testId: demo-button}",
            '  - tap: {testId: demo, text: "Demo", allowText: true, reason: "x"}',
        )
        model, _ = self.parse(text)
        self.assertIn("selector-ambiguous", rules(casemodel.validate_model(model, self.project)))

    def test_enabled_state_requires_test_id(self) -> None:
        text = _support.MODEL_TMP_02.replace(
            "  - tap: {testId: demo-button}",
            '  - assert: {text: "Continuar", allowText: true, reason: "x", state: enabled}',
        )
        model, _ = self.parse(text)
        self.assertIn("state-selector", rules(casemodel.validate_model(model, self.project)))

    def test_undefined_variable(self) -> None:
        text = _support.MODEL_TMP_02.replace("VALUE: \"42\"", "OTRA: \"42\"")
        model, _ = self.parse(text)
        issues = casemodel.validate_model(model, self.project)
        self.assertIn("variable-undefined", rules(issues, "error"))

    def test_variable_cycle(self) -> None:
        text = _support.MODEL_TMP_02.replace('VALUE: "42"', 'VALUE: "{{OTRA}}"\n  OTRA: "{{VALUE}}"')
        model, _ = self.parse(text)
        issues = casemodel.validate_model(model, self.project)
        self.assertIn("variable-cycle", rules(issues, "error"))

    def test_env_resolution(self) -> None:
        text = _support.MODEL_TMP_02.replace('VALUE: "42"', 'BASE: "4"\n  VALUE: "{{BASE}}2"')
        model, _ = self.parse(text)
        env, issues = casemodel.resolve_env(model)
        self.assertEqual(issues, [])
        self.assertEqual(env["VALUE"], "42")

    def test_teardown_requires_existing_flow(self) -> None:
        text = _support.MODEL_TMP_02.replace("teardown: [clear-state]", "teardown: [no-existe]")
        model, _ = self.parse(text)
        self.assertIn("teardown-missing-flow", rules(casemodel.validate_model(model, self.project)))

    def test_run_flow_requires_existing_flow(self) -> None:
        text = _support.MODEL_TMP_02.replace(
            "  - tap: {testId: demo-button}", "  - runFlow: inexistente"
        )
        model, _ = self.parse(text)
        self.assertIn("flow-missing", rules(casemodel.validate_model(model, self.project)))

    def test_unknown_precondition_is_warning(self) -> None:
        text = _support.MODEL_TMP_02.replace("preconditions: [session]", "preconditions: [session, rara]")
        model, _ = self.parse(text)
        self.assertIn("precondition-unknown", rules(casemodel.validate_model(model, self.project), "warning"))

    def test_unknown_top_level_key_is_warning(self) -> None:
        model, _ = self.parse(_support.MODEL_TMP_02 + "prioridad: alta\n")
        self.assertIn("schema-unknown-key", rules(casemodel.validate_model(model, self.project), "warning"))

    def test_unknown_action_key(self) -> None:
        text = _support.MODEL_TMP_02.replace(
            "  - tap: {testId: demo-button}", "  - tap: {testID: demo-button}"
        )
        model, _ = self.parse(text)
        issues = casemodel.validate_model(model, self.project)
        self.assertIn("step-unknown-key", rules(issues))

    def test_issue_reports_file_and_line(self) -> None:
        text = _support.MODEL_TMP_02.replace("module: demo", "module: fantasma")
        model, _ = self.parse(text)
        issue = next(
            item
            for item in casemodel.validate_model(model, self.project)
            if item.rule == "module-unknown"
        )
        self.assertEqual(issue.path, self.root / "model.yaml")
        self.assertGreater(issue.line, 0)
        self.assertIn(":3:", issue.format())


class SkeletonTest(unittest.TestCase):
    def test_skeleton_has_no_steps_and_derives_not_implemented(self) -> None:
        model, issues = casemodel.parse_model_text(
            Path("model.yaml"), casemodel.skeleton_text("TMP-09", "Titulo", "demo", parent="TMP-1")
        )
        self.assertEqual(issues, [])
        self.assertEqual(model.id, "TMP-09")
        self.assertEqual(model.steps, [])
        self.assertEqual(model.state, "not_implemented")
        self.assertEqual(model.jira_parent, "TMP-1")
        self.assertNotIn("status", model.raw)

    def test_manual_status_is_preserved(self) -> None:
        text = casemodel.skeleton_text("TMP-10", "Titulo", "demo", status="manual")
        model, _ = casemodel.parse_model_text(Path("model.yaml"), text)
        self.assertEqual(model.status, "manual")
        self.assertEqual(model.state, "manual")


if __name__ == "__main__":
    unittest.main()
