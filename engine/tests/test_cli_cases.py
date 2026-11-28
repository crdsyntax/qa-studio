#!/usr/bin/env python3
"""Pruebas de los verbos `cases` y `registry` y del ciclo completo en _fixture."""

from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

TESTS_DIR = Path(__file__).resolve().parent
QA_ROOT = TESTS_DIR.parent.parent
if str(QA_ROOT) not in sys.path:
    sys.path.insert(0, str(QA_ROOT))

import _support
from engine import cli
from engine import compiler
from engine import device
from engine import project as project_module
from engine import registry
from engine import runner

FIXTURE_DIR = QA_ROOT / "projects" / "_fixture"


def run_cli(argv: list[str]) -> tuple[int, str, str]:
    output = io.StringIO()
    errors = io.StringIO()
    with contextlib.redirect_stdout(output), contextlib.redirect_stderr(errors):
        code = cli.main(argv)
    return code, output.getvalue(), errors.getvalue()


class CasesCliTest(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.config = _support.make_project(self.root)
        self.project = project_module.load_project(self.config)
        self.argv = ["--project", str(self.config)]

    def tearDown(self) -> None:
        self.temp.cleanup()

    def plan(self) -> dict:
        return json.loads(self.project.plan_path.read_text(encoding="utf-8"))

    def test_list_shows_plan_cases(self) -> None:
        code, output, _ = run_cli([*self.argv, "cases", "list"])
        self.assertEqual(code, 0)
        self.assertIn("TMP-01", output)
        self.assertIn("# total=1", output)

    def test_new_creates_model_and_plan_entry(self) -> None:
        code, output, _ = run_cli(
            [*self.argv, "cases", "new", "TMP-02", "--module", "demo", "--title", "Nuevo caso"]
        )
        self.assertEqual(code, 0)
        self.assertIn("created", output)
        model = self.root / "functional" / "models" / "demo" / "TMP-02.yaml"
        self.assertTrue(model.is_file())
        entry = next(case for case in self.plan()["cases"] if case["id"] == "TMP-02")
        self.assertEqual(entry["automation"], "not_implemented")
        self.assertEqual(entry["source"], "model")
        self.assertEqual(entry["model"], "functional/models/demo/TMP-02.yaml")

    def test_new_with_no_plan_does_not_touch_plan(self) -> None:
        before = self.project.plan_path.read_text(encoding="utf-8")
        code, _, _ = run_cli(
            [
                *self.argv,
                "cases",
                "new",
                "TMP-02",
                "--module",
                "demo",
                "--title",
                "Nuevo caso",
                "--no-plan",
            ]
        )
        self.assertEqual(code, 0)
        self.assertEqual(self.project.plan_path.read_text(encoding="utf-8"), before)
        self.assertTrue((self.root / "functional" / "models" / "demo" / "TMP-02.yaml").is_file())

    def test_new_dry_run_writes_nothing(self) -> None:
        before = self.project.plan_path.read_text(encoding="utf-8")
        code, output, _ = run_cli(
            [
                *self.argv,
                "cases",
                "new",
                "TMP-02",
                "--module",
                "demo",
                "--title",
                "Nuevo",
                "--dry-run",
            ]
        )
        self.assertEqual(code, 0)
        self.assertIn("dry-run", output)
        self.assertFalse((self.root / "functional" / "models" / "demo" / "TMP-02.yaml").exists())
        self.assertEqual(self.project.plan_path.read_text(encoding="utf-8"), before)

    def test_new_rejects_duplicate_id(self) -> None:
        code, _, errors = run_cli(
            [*self.argv, "cases", "new", "TMP-01", "--module", "demo", "--title", "Duplicado"]
        )
        self.assertEqual(code, 2)
        self.assertIn("ya existe", errors)

    def test_new_rejects_unknown_module(self) -> None:
        code, _, errors = run_cli(
            [*self.argv, "cases", "new", "TMP-02", "--module", "otro", "--title", "X"]
        )
        self.assertEqual(code, 2)
        self.assertIn("modulo", errors)

    def test_new_rejects_invalid_id_pattern(self) -> None:
        code, _, errors = run_cli(
            [*self.argv, "cases", "new", "TC-1", "--module", "demo", "--title", "X"]
        )
        self.assertEqual(code, 2)
        self.assertIn("patron", errors)

    def test_import_by_ids(self) -> None:
        code, output, _ = run_cli(
            [
                *self.argv,
                "cases",
                "import",
                "--ids",
                "TMP-10,TMP-11",
                "--module",
                "demo",
            ]
        )
        self.assertEqual(code, 0)
        self.assertEqual(output.count("created"), 2)
        ids = [case["id"] for case in self.plan()["cases"]]
        self.assertIn("TMP-10", ids)
        self.assertIn("TMP-11", ids)
        for case_id in ("TMP-10", "TMP-11"):
            self.assertTrue(
                (self.root / "functional" / "models" / "demo" / f"{case_id}.yaml").is_file()
            )

    def test_import_from_csv_with_manual_status(self) -> None:
        csv_path = self.root / "casos.csv"
        csv_path.write_text(
            "id,title,module,parent,status\n"
            "TMP-20,Caso manual,demo,TMP-1,manual\n",
            encoding="utf-8",
        )
        code, _, _ = run_cli([*self.argv, "cases", "import", "--csv", str(csv_path)])
        self.assertEqual(code, 0)
        entry = next(case for case in self.plan()["cases"] if case["id"] == "TMP-20")
        self.assertEqual(entry["automation"], "manual")
        model = (self.root / "functional" / "models" / "demo" / "TMP-20.yaml").read_text(
            encoding="utf-8"
        )
        self.assertIn("status: manual", model)
        self.assertIn("parent: TMP-1", model)

    def test_import_duplicate_in_batch_rejects_everything(self) -> None:
        code, _, errors = run_cli(
            [
                *self.argv,
                "cases",
                "import",
                "--ids",
                "TMP-10,TMP-10",
                "--module",
                "demo",
            ]
        )
        self.assertEqual(code, 2)
        self.assertIn("repetido", errors)
        self.assertFalse((self.root / "functional" / "models" / "demo" / "TMP-10.yaml").exists())

    def test_import_csv_requires_columns(self) -> None:
        csv_path = self.root / "casos.csv"
        csv_path.write_text("id,title\nTMP-20,Caso\n", encoding="utf-8")
        code, _, errors = run_cli([*self.argv, "cases", "import", "--csv", str(csv_path)])
        self.assertEqual(code, 2)
        self.assertIn("columnas", errors)

    def test_show_existing_and_unknown(self) -> None:
        code, output, _ = run_cli([*self.argv, "cases", "show", "TMP-01"])
        self.assertEqual(code, 0)
        self.assertIn("id=TMP-01", output)
        self.assertIn("state=implemented", output)
        code, _, errors = run_cli([*self.argv, "cases", "show", "TMP-99"])
        self.assertEqual(code, 2)
        self.assertIn("no existe", errors)

    def test_validate_clean_and_invalid(self) -> None:
        code, output, _ = run_cli([*self.argv, "cases", "validate"])
        self.assertEqual(code, 0)
        self.assertIn("errores=0", output)
        _support.write_model(self.root, _support.MODEL_TMP_02.replace("module: demo", "module: otro"))
        code, output, _ = run_cli([*self.argv, "cases", "validate"])
        self.assertEqual(code, 1)
        self.assertIn("module-unknown", output)
        self.assertIn(":3:", output)

    def test_validate_strict_fails_on_warning(self) -> None:
        _support.write_model(
            self.root,
            _support.MODEL_TMP_02.replace(
                "  - tap: {testId: demo-button}",
                '  - tap: {text: "Continuar", allowText: true, reason: "sin testID"}',
            ),
        )
        run_cli([*self.argv, "cases", "compile"])
        code, output, _ = run_cli([*self.argv, "cases", "validate"])
        self.assertEqual(code, 0)
        self.assertIn("advertencias=1", output)
        code, _, _ = run_cli([*self.argv, "cases", "validate", "--strict"])
        self.assertEqual(code, 1)

    def test_compile_check_and_divergence(self) -> None:
        _support.write_model(self.root, _support.MODEL_TMP_02)
        code, output, _ = run_cli([*self.argv, "cases", "compile", "--check"])
        self.assertEqual(code, 1)
        self.assertIn("missing", output)
        code, _, _ = run_cli([*self.argv, "cases", "compile"])
        self.assertEqual(code, 0)
        code, output, _ = run_cli([*self.argv, "cases", "compile", "--check"])
        self.assertEqual(code, 0)
        self.assertIn("ok", output)
        path = self.root / "functional" / "cases" / "demo" / "TMP-02.yaml"
        path.write_text(path.read_text(encoding="utf-8") + "# manual\n", encoding="utf-8")
        code, output, _ = run_cli([*self.argv, "cases", "compile", "--check"])
        self.assertEqual(code, 1)
        self.assertIn("stale", output)

    def test_compile_dry_run_does_not_write(self) -> None:
        _support.write_model(self.root, _support.MODEL_TMP_02)
        code, output, _ = run_cli([*self.argv, "cases", "compile", "--dry-run"])
        self.assertEqual(code, 0)
        self.assertIn("dry_run=1", output)
        self.assertFalse((self.root / "functional" / "cases" / "demo" / "TMP-02.yaml").exists())

    def test_compile_unknown_case_returns_error(self) -> None:
        code, _, errors = run_cli(
            [*self.argv, "cases", "compile", "--case", "TMP-99", "--check"]
        )
        self.assertEqual(code, 2)
        self.assertIn("no existe ningun modelo", errors)

    def add_plan_case(self, case_id: str, automation: str, reason: str = "") -> None:
        plan = self.plan()
        entry = {
            "id": case_id,
            "title": f"Caso {case_id}",
            "module": "demo",
            "automation": automation,
        }
        if reason:
            entry["reason"] = reason
        plan["cases"].append(entry)
        self.project.plan_path.write_text(
            json.dumps(plan, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )

    def test_compile_check_skips_manual_and_not_implemented(self) -> None:
        self.add_plan_case("TMP-03", "manual", "requiere inspeccion manual")
        self.add_plan_case("TMP-04", "not_implemented")
        code, output, errors = run_cli(
            [*self.argv, "cases", "compile", "--check", "--case", "TMP-03,TMP-04"]
        )
        self.assertEqual(code, 0, errors)
        self.assertIn("TMP-03", output)
        self.assertIn("TMP-04", output)
        self.assertIn("skipped", output)
        self.assertIn("caso manual: sin modelo que compilar", output)
        self.assertIn("caso no implementado", output)
        self.assertIn("skipped=2", output)
        self.assertNotIn("ERROR", errors)

    def test_compile_check_mixed_fails_only_for_real_divergence(self) -> None:
        self.add_plan_case("TMP-03", "manual", "requiere inspeccion manual")
        _support.write_model(self.root, _support.MODEL_TMP_02)
        code, output, _ = run_cli(
            [*self.argv, "cases", "compile", "--check", "--case", "TMP-02,TMP-03"]
        )
        self.assertEqual(code, 1)
        self.assertIn("TMP-02", output)
        self.assertIn("missing", output)
        self.assertIn("TMP-03", output)
        self.assertIn("skipped", output)
        code, _, _ = run_cli([*self.argv, "cases", "compile", "--case", "TMP-02,TMP-03"])
        self.assertEqual(code, 0)
        code, output, _ = run_cli(
            [*self.argv, "cases", "compile", "--check", "--case", "TMP-02,TMP-03"]
        )
        self.assertEqual(code, 0, output)
        self.assertIn("ok=1", output)
        self.assertIn("skipped=1", output)
        self.assertIn("divergentes=0", output)

    def test_compile_selected_unknown_case_still_fails(self) -> None:
        self.add_plan_case("TMP-03", "manual", "requiere inspeccion manual")
        code, _, errors = run_cli(
            [*self.argv, "cases", "compile", "--check", "--case", "TMP-03,TMP-99"]
        )
        self.assertEqual(code, 2)
        self.assertIn("no existe ningun modelo ni caso", errors)
        self.assertIn("TMP-99", errors)

    def test_validate_reports_skipped_cases_and_reason(self) -> None:
        self.add_plan_case("TMP-03", "manual", "requiere inspeccion manual")
        self.add_plan_case("TMP-04", "not_implemented")
        code, output, _ = run_cli([*self.argv, "cases", "validate"])
        self.assertEqual(code, 0)
        self.assertIn("omitido TMP-03 manual: requiere inspeccion manual", output)
        self.assertIn("omitido TMP-04 not_implemented: caso no implementado", output)
        self.assertIn("omitidos=2", output)
        self.assertIn("errores=0", output)

    def test_validate_strict_does_not_fail_for_skipped(self) -> None:
        self.add_plan_case("TMP-03", "manual", "requiere inspeccion manual")
        code, output, _ = run_cli([*self.argv, "cases", "validate", "--strict"])
        self.assertEqual(code, 0, output)
        self.assertIn("omitidos=1", output)

    def test_new_converts_manual_plan_case_without_model(self) -> None:
        self.add_plan_case("TMP-03", "manual", "requiere convertir")
        code, output, errors = run_cli(
            [*self.argv, "cases", "new", "TMP-03", "--module", "demo", "--title", "Caso manual"]
        )
        self.assertEqual(code, 0, errors)
        self.assertIn("created", output)
        self.assertTrue(
            (self.root / "functional" / "models" / "demo" / "TMP-03.yaml").is_file()
        )
        entry = next(case for case in self.plan()["cases"] if case["id"] == "TMP-03")
        self.assertEqual(entry["automation"], "not_implemented")
        self.assertEqual(entry["source"], "model")
        self.assertEqual(entry["model"], "functional/models/demo/TMP-03.yaml")
        self.assertNotIn("reason", entry)

    def test_new_still_rejects_duplicate_automated_case(self) -> None:
        _support.write_model(self.root, _support.MODEL_TMP_02)
        code, _, errors = run_cli(
            [*self.argv, "cases", "new", "TMP-02", "--module", "demo", "--title", "Duplicado"]
        )
        self.assertEqual(code, 2)
        self.assertIn("ya existe", errors)

    def test_registry_sync_and_search(self) -> None:
        _support.write_model(self.root, _support.MODEL_TMP_02)
        compiler.compile_models(self.project)
        code, output, _ = run_cli([*self.argv, "registry", "sync"])
        self.assertEqual(code, 0)
        self.assertIn("casos=2", output)
        self.assertTrue(registry.db_path(self.project).is_file())
        code, output, _ = run_cli([*self.argv, "registry", "search", "--text", "declarativo"])
        self.assertEqual(code, 0)
        self.assertIn("TMP-02", output)
        code, output, _ = run_cli([*self.argv, "registry", "search", "--json", "--id", "TMP-02"])
        self.assertEqual(code, 0)
        rows = json.loads(output)
        self.assertEqual(rows[0]["id"], "TMP-02")
        self.assertEqual(rows[0]["source"], "model")

    def test_registry_sync_reports_collision(self) -> None:
        _support.write_model(
            self.root,
            _support.MODEL_TMP_02.replace("TMP-02", "TMP-01"),
            case_id="TMP-01",
        )
        code, _, errors = run_cli([*self.argv, "registry", "sync"])
        self.assertEqual(code, 1)
        self.assertIn("id-collision", errors)

    def test_registry_sync_dry_run(self) -> None:
        code, output, _ = run_cli([*self.argv, "registry", "sync", "--dry-run"])
        self.assertEqual(code, 0)
        self.assertIn("dry_run=1", output)
        self.assertFalse(registry.db_path(self.project).exists())


class FixtureModelCycleTest(unittest.TestCase):
    """Ciclo completo en una copia del proyecto ficticio: alta, compilacion y corrida."""

    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.fixture = self.root / "fixture"
        shutil.copytree(FIXTURE_DIR, self.fixture)
        self.config = self.fixture / "project.json"
        self.project = project_module.load_project(self.config)
        self.maestro = _support.make_fake_maestro(self.root / "maestro")
        self.log = self.root / "maestro.log"
        os.environ["FAKE_MAESTRO_LOG"] = str(self.log)
        self.screen_patch = mock.patch(
            "engine.deviceinfo.screen_env_for",
            return_value={"env": {}, "source": "none", "collected_at": None, "warnings": []},
        )
        self.screen_patch.start()
        self.originals = (
            device.adb,
            device.probe_device,
            device.prepare_device,
            device.restore_device,
        )
        device.adb = lambda project, serial, *args: "device"
        device.probe_device = lambda project, serial: {
            "serial": serial,
            "model": "Fixture",
            "android": "14",
            "resolution": "1080x2400",
            "density_dpi": "440",
            "package": project.package,
            "version_name": "1.0.0-fixture",
            "version_code": "1",
        }
        device.prepare_device = lambda project, serial: {
            "applied": [],
            "errors": [],
            "previous": {},
            "duration_s": 0.0,
            "skipped": False,
        }
        device.restore_device = lambda project, serial, state: []

    def tearDown(self) -> None:
        (
            device.adb,
            device.probe_device,
            device.prepare_device,
            device.restore_device,
        ) = self.originals
        self.screen_patch.stop()
        os.environ.pop("FAKE_MAESTRO_LOG", None)
        self.temp.cleanup()

    def test_new_compile_and_run(self) -> None:
        argv = ["--project", str(self.config)]
        code, _, _ = run_cli(
            [*argv, "cases", "new", "FIX-03", "--module", "demo", "--title", "Caso desde modelo"]
        )
        self.assertEqual(code, 0)
        model_text = (
            "id: FIX-03\n"
            "title: Caso desde modelo\n"
            "module: demo\n"
            "jira: {key: FIX-03, parent: FIX-1}\n"
            "priority: media\n"
            "preconditions: []\n"
            "env: {}\n"
            "steps:\n"
            "  - open: {}\n"
            "  - assert: {testId: fixture-demo, state: visible}\n"
            "  - screenshot: fix-03\n"
            "teardown: []\n"
        )
        _support.write_model(self.fixture, model_text, module="demo", case_id="FIX-03")
        model_path = self.fixture / "functional" / "models" / "demo" / "FIX-03.yaml"
        self.assertTrue(model_path.is_file())
        code, output, _ = run_cli([*argv, "cases", "compile"])
        self.assertEqual(code, 0)
        self.assertIn("FIX-03", output)
        plan = json.loads(self.project.plan_path.read_text(encoding="utf-8"))
        entry = next(case for case in plan["cases"] if case["id"] == "FIX-03")
        self.assertEqual(entry["automation"], "auto")
        self.assertEqual(entry["flow"], "cases/demo/FIX-03.yaml")
        generated = (self.fixture / "functional" / entry["flow"]).read_text(encoding="utf-8")
        self.assertIn("# GENERATED", generated)
        self.assertIn("- launchApp", generated)
        code, _, _ = run_cli([*argv, "cases", "compile", "--check"])
        self.assertEqual(code, 0)

        out = self.root / "run"
        args = _support.run_args(out=str(out), maestro=str(self.maestro), attempts=1)
        code = runner.execute(self.project, args)
        self.assertEqual(code, 0)
        results = json.loads((out / "results.json").read_text(encoding="utf-8"))
        self.assertEqual(results["summary"]["automated"], 3)
        self.assertEqual(sorted(results["passed_ids"]), ["FIX-01", "FIX-02", "FIX-03"])


class MixedModelAndYamlProjectTest(unittest.TestCase):
    """Proyecto mixto autocontenido: casos YAML puros junto a modelos compilados no indexados en plan."""

    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.config = _support.make_project(self.root)
        # Caso YAML con variables de entorno en plan.json
        (self.root / "functional" / "cases" / "demo" / "TMP-55.yaml").write_text(
            "appId: com.example.tmp\nname: TMP-55 cache\n---\n- launchApp\n",
            encoding="utf-8",
        )
        plan_path = self.root / "functional" / "data" / "plan.json"
        plan = json.loads(plan_path.read_text(encoding="utf-8"))
        plan["cases"].append(
            {
                "id": "TMP-55",
                "title": "Caso YAML determinista",
                "module": "demo",
                "automation": "auto",
                "flow": "cases/demo/TMP-55.yaml",
                "env": {"ITEM_CODE": "001"},
            }
        )
        plan_path.write_text(json.dumps(plan, indent=2) + "\n", encoding="utf-8")
        # Modelo declarativo compilado sin registrar en plan.json (--no-plan)
        _support.write_model(
            self.root,
            _support.MODEL_TMP_02.replace("TMP-02", "TMP-818"),
            module="demo",
            case_id="TMP-818",
        )
        code, _, err = run_cli(["--project", str(self.config), "cases", "compile", "--no-plan"])
        if code != 0:
            raise AssertionError(err)

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_unindexed_model_is_compiled_and_visible_in_cases_show(self) -> None:
        code, output, _ = run_cli(["--project", str(self.config), "cases", "show", "TMP-818"])
        self.assertEqual(code, 0)
        self.assertIn("source=model", output)
        self.assertIn("in_plan=0", output)
        self.assertIn("state=implemented", output)
        self.assertIn("yaml=functional/cases/demo/TMP-818.yaml", output)

    def test_compilation_check_is_current(self) -> None:
        code, output, _ = run_cli(["--project", str(self.config), "cases", "compile", "--check"])
        self.assertEqual(code, 0, output)
        self.assertIn("TMP-818", output)
        self.assertIn("divergentes=0", output)

    def test_pure_yaml_case_skips_compilation_deterministically(self) -> None:
        first = run_cli(["--project", str(self.config), "cases", "compile", "--check", "--case", "TMP-55"])
        second = run_cli(["--project", str(self.config), "cases", "compile", "--check", "--case", "TMP-55"])
        self.assertEqual(first[0], 0, first[2])
        self.assertEqual(first, second)
        self.assertIn("TMP-55", first[1])
        self.assertIn("skipped", first[1])
        self.assertIn("caso YAML sin modelo declarativo", first[1])

    def test_project_validates_without_issues(self) -> None:
        code, output, _ = run_cli(["--project", str(self.config), "cases", "validate"])
        self.assertEqual(code, 0, output)
        self.assertNotIn("omitido TMP-55", output)
        self.assertIn("errores=0", output)

    def test_plan_list_excludes_unindexed_models(self) -> None:
        code, output, _ = run_cli(["--project", str(self.config), "list"])
        self.assertEqual(code, 0)
        self.assertIn("listados=2", output)
        self.assertNotIn("TMP-818", output)


if __name__ == "__main__":
    unittest.main()
