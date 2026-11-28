"""Casos manuales: skipped en la API, acciones deshabilitadas y modal de detalle."""

from __future__ import annotations

import json
import unittest
from pathlib import Path

from _support import StudioHarness

CONVERTED_MANUAL_REASON = (
    "Verificar aislamiento de cache local exige inspeccionar la base SQLite interna; "
    "no es observable de forma inequivoca desde la interfaz de usuario."
)


def add_manual_cases(_root: Path, projects_root: Path) -> None:
    plan_path = projects_root / "_fixture" / "functional" / "data" / "plan.json"
    plan = json.loads(plan_path.read_text(encoding="utf-8"))
    plan["cases"].extend(
        [
            {
                "id": "FIX-03",
                "title": "Caso manual ficticio",
                "module": "demo",
                "automation": "manual",
                "reason": "Requiere una respuesta del ERP que no se puede forzar desde la UI.",
            },
            {
                "id": "FIX-04",
                "title": "Caso no implementado ficticio",
                "module": "demo",
                "automation": "not_implemented",
            },
        ]
    )
    plan_path.write_text(json.dumps(plan, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def prepare_converted_manual_copy(_root: Path, projects_root: Path) -> None:
    project = projects_root / "_fixture"
    plan_path = project / "functional" / "data" / "plan.json"
    plan = json.loads(plan_path.read_text(encoding="utf-8"))
    entry = next(case for case in plan["cases"] if case["id"] == "FIX-02")
    for key in ("flow", "env", "note"):
        entry.pop(key, None)
    entry["automation"] = "manual"
    entry["reason"] = CONVERTED_MANUAL_REASON
    plan_path.write_text(json.dumps(plan, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (project / "functional" / "cases" / "demo" / "FIX-02.yaml").unlink()


class ManualCasesApiTest(unittest.TestCase):
    def setUp(self) -> None:
        self.harness = StudioHarness(mutate=add_manual_cases).start()

    def tearDown(self) -> None:
        self.harness.stop()

    def test_manual_row_exposes_reason_and_state(self) -> None:
        status, _headers, payload = self.harness.get("/api/projects/_fixture/cases")
        self.assertEqual(status, 200)
        by_id = {case["id"]: case for case in payload["cases"]}
        self.assertEqual(by_id["FIX-03"]["state"], "manual")
        self.assertIn("respuesta del ERP", by_id["FIX-03"]["reason"])
        self.assertEqual(by_id["FIX-04"]["state"], "not_implemented")

    def test_case_detail_exposes_reason(self) -> None:
        status, _headers, payload = self.harness.get("/api/projects/_fixture/cases/FIX-03")
        self.assertEqual(status, 200)
        self.assertEqual(payload["case"]["state"], "manual")
        self.assertIn("respuesta del ERP", payload["case"]["reason"])

    def test_compile_selected_manual_returns_skipped(self) -> None:
        status, _headers, payload = self.harness.post(
            "/api/projects/_fixture/cases/compile",
            {"case_ids": ["FIX-03"], "check": True},
        )
        self.assertEqual(status, 200)
        self.assertEqual(payload["exit_code"], 0)
        self.assertEqual(payload["skipped"], 1)
        row = payload["cases"][0]
        self.assertEqual(row["id"], "FIX-03")
        self.assertEqual(row["status"], "skipped")
        self.assertEqual(row["reason"], "caso manual: sin modelo que compilar")
        self.assertNotIn("ERROR", payload["output"])

    def test_compile_selected_not_implemented_returns_skipped(self) -> None:
        status, _headers, payload = self.harness.post(
            "/api/projects/_fixture/cases/compile",
            {"case_ids": ["FIX-04"], "check": True},
        )
        self.assertEqual(status, 200)
        self.assertEqual(payload["exit_code"], 0)
        self.assertEqual(payload["cases"][0]["reason"], "caso no implementado")

    def test_validate_reports_skipped_and_reasons(self) -> None:
        status, _headers, payload = self.harness.post(
            "/api/projects/_fixture/cases/validate", {"strict": True}
        )
        self.assertEqual(status, 200)
        self.assertEqual(payload["exit_code"], 0)
        self.assertEqual(payload["errors"], 0)
        self.assertEqual(payload["skipped"], 2)
        by_id = {item["id"]: item for item in payload["skipped_cases"]}
        self.assertIn("respuesta del ERP", by_id["FIX-03"]["reason"])
        self.assertEqual(by_id["FIX-04"]["reason"], "caso no implementado")

    def test_new_converts_manual_case_to_model(self) -> None:
        status, _headers, payload = self.harness.post(
            "/api/projects/_fixture/cases/new",
            {"id": "FIX-03", "module": "demo", "title": "Caso manual ficticio"},
        )
        self.assertEqual(status, 200)
        self.assertEqual(payload["exit_code"], 0)
        self.assertEqual(payload["items"][0]["state"], "created")
        status, _headers, payload = self.harness.get("/api/projects/_fixture/cases/FIX-03")
        self.assertEqual(status, 200)
        self.assertEqual(payload["case"]["state"], "not_implemented")
        self.assertEqual(payload["case"]["source"], "model")
        self.assertEqual(payload["case"]["reason"], "")

    def test_compile_mixed_manual_does_not_fail(self) -> None:
        status, _headers, payload = self.harness.post(
            "/api/projects/_fixture/cases/compile",
            {"case_ids": ["FIX-01", "FIX-03"], "check": True},
        )
        self.assertEqual(status, 200)
        self.assertEqual(payload["exit_code"], 0)
        self.assertEqual(payload["skipped"], 2)
        self.assertTrue(any(row["id"] == "FIX-03" and row["status"] == "skipped" for row in payload["cases"]))

    def test_compile_mixed_fails_for_automated_divergence(self) -> None:
        model = (
            self.harness.projects_root
            / "_fixture"
            / "functional"
            / "models"
            / "demo"
            / "FIX-05.yaml"
        )
        model.parent.mkdir(parents=True, exist_ok=True)
        model.write_text(
            "id: FIX-05\n"
            "title: Caso automatico sin YAML compilado\n"
            "module: demo\n"
            "priority: media\n"
            "steps:\n"
            "  - open: {}\n",
            encoding="utf-8",
        )
        status, _headers, payload = self.harness.post(
            "/api/projects/_fixture/cases/compile",
            {"case_ids": ["FIX-05", "FIX-03"], "check": True},
        )
        self.assertEqual(status, 200)
        self.assertEqual(payload["exit_code"], 1)
        self.assertEqual(payload["skipped"], 1)
        by_id = {row["id"]: row for row in payload["cases"]}
        self.assertEqual(by_id["FIX-05"]["status"], "missing")
        self.assertEqual(by_id["FIX-03"]["status"], "skipped")


class ConvertedManualCaseTest(unittest.TestCase):
    def setUp(self) -> None:
        self.harness = StudioHarness(
            mutate=prepare_converted_manual_copy,
        ).start()

    def tearDown(self) -> None:
        self.harness.stop()

    def test_converted_manual_case_reports_skipped(self) -> None:
        status, _headers, payload = self.harness.get(
            "/api/projects/_fixture/cases/FIX-02"
        )
        self.assertEqual(status, 200)
        self.assertEqual(payload["case"]["state"], "manual")
        self.assertEqual(payload["case"]["reason"], CONVERTED_MANUAL_REASON)
        status, _headers, payload = self.harness.post(
            "/api/projects/_fixture/cases/compile",
            {"case_ids": ["FIX-02"], "check": True},
        )
        self.assertEqual(status, 200)
        self.assertEqual(payload["exit_code"], 0)
        self.assertEqual(payload["skipped"], 1)
        self.assertEqual(payload["cases"][0]["status"], "skipped")
        self.assertNotIn("ERROR", payload["output"])
        self.assertNotIn(str(self.harness.root), payload["output"])

    def test_converted_manual_case_validate_includes_reason(self) -> None:
        status, _headers, payload = self.harness.post(
            "/api/projects/_fixture/cases/validate", {"strict": True}
        )
        self.assertEqual(status, 200)
        self.assertEqual(payload["exit_code"], 0)
        omitted = {item["id"]: item for item in payload["skipped_cases"]}
        self.assertIn("FIX-02", omitted)
        self.assertEqual(omitted["FIX-02"]["reason"], CONVERTED_MANUAL_REASON)


class CaseDialogAssetsTest(unittest.TestCase):
    def setUp(self) -> None:
        self.harness = StudioHarness().start()

    def tearDown(self) -> None:
        self.harness.stop()

    def test_page_contains_native_dialog(self) -> None:
        status, _headers, body = self.harness.get("/cases")
        self.assertEqual(status, 200)
        html = body.decode("utf-8") if isinstance(body, bytes) else body
        self.assertIn("<dialog", html)
        self.assertIn('id="case-dialog"', html)
        self.assertIn('aria-labelledby="case-dialog-title"', html)
        self.assertIn('id="case-dialog-title" tabindex="-1"', html)

    def test_script_opens_modal_and_returns_focus(self) -> None:
        status, _headers, body = self.harness.get("/app.js")
        self.assertEqual(status, 200)
        script = body.decode("utf-8") if isinstance(body, bytes) else body
        for symbol in (
            "showModal(",
            '"Escape"',
            "restoreCaseContext",
            "state.caseContext",
            "case-dialog",
            "Convertir en automatizado",
            "disabled aria-disabled",
            "case-reason",
            "Reintentar",
        ):
            self.assertIn(symbol, script)
        self.assertNotIn("case-detail", script)
        self.assertEqual(script.count("scrollIntoView"), 1)

    def test_view_case_does_not_navigate(self) -> None:
        status, _headers, body = self.harness.get("/app.js")
        self.assertEqual(status, 200)
        script = body.decode("utf-8") if isinstance(body, bytes) else body
        self.assertIn('data-action="view-case"', script)
        self.assertIn('type="button"', script)
        self.assertNotIn('data-action="view-case" href=', script)


if __name__ == "__main__":
    unittest.main()
