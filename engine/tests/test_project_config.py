#!/usr/bin/env python3
"""Pruebas de carga, validacion y resolucion de rutas de project.json."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

QA_ROOT = Path(__file__).resolve().parents[2]
if str(QA_ROOT) not in sys.path:
    sys.path.insert(0, str(QA_ROOT))

from engine import ProjectError
from engine import project as project_module

FIXTURE_DIR = QA_ROOT / "projects" / "_fixture"


def base_config() -> dict:
    return {
        "id": "tmp-project",
        "name": "Proyecto temporal",
        "platform": "android",
        "package": "com.example.tmp",
        "appRoot": "app",
        "outputRoot": "out",
        "devices": [{"serial": "TMP-0001", "label": "Emulador", "role": "primary"}],
        "modules": ["demo"],
        "session": {"mode": "none"},
        "caseIdPattern": r"(TMP-\d+)",
        "paths": {
            "plan": "functional/data/plan.json",
            "tiers": "functional/data/tiers.json",
            "quarantine": "functional/data/quarantine.json",
            "moduleMap": "functional/data/module_map.json",
            "cases": "functional/cases",
            "flows": "functional/flows",
        },
    }


def write_project(root: Path, config: dict) -> Path:
    (root / "app").mkdir(parents=True, exist_ok=True)
    (root / "functional" / "cases" / "demo").mkdir(parents=True, exist_ok=True)
    (root / "functional" / "flows").mkdir(parents=True, exist_ok=True)
    (root / "functional" / "data").mkdir(parents=True, exist_ok=True)
    (root / "functional" / "cases" / "demo" / "TMP-01.yaml").write_text(
        "appId: com.example.tmp\n---\n- launchApp\n", encoding="utf-8"
    )
    (root / "functional" / "flows" / "launch.yaml").write_text(
        "appId: com.example.tmp\n---\n- launchApp\n", encoding="utf-8"
    )
    plan = {
        "cases": [
            {
                "id": "TMP-01",
                "title": "Caso temporal",
                "module": "demo",
                "automation": "auto",
                "flow": "cases/demo/TMP-01.yaml",
            }
        ]
    }
    tiers = {"tiers": {"smoke": {"cases": [{"id": "TMP-01", "justification": "unico caso"}]}}}
    for name, content in (
        ("plan.json", plan),
        ("tiers.json", tiers),
        ("quarantine.json", {"cases": []}),
        ("module_map.json", {"mappings": [{"prefix": "src/demo", "modules": ["demo"]}]}),
    ):
        (root / "functional" / "data" / name).write_text(
            json.dumps(content), encoding="utf-8"
        )
    path = root / "project.json"
    path.write_text(json.dumps(config), encoding="utf-8")
    return path


class ProjectLoadingTest(unittest.TestCase):
    def test_fixture_project_loads(self) -> None:
        fixture = project_module.load_project(FIXTURE_DIR)
        self.assertEqual(fixture.id, "_fixture")
        self.assertEqual(fixture.platform, "android")
        self.assertEqual(fixture.default_serial, "FIXTURE-ANDROID-01")
        self.assertEqual(fixture.modules, ("demo",))
        self.assertEqual(fixture.session_mode, "none")
        self.assertIsNone(fixture.session_flow)
        self.assertEqual(fixture.suite_root, (FIXTURE_DIR / "functional").resolve())
        self.assertEqual(fixture.cases_dir, (FIXTURE_DIR / "functional" / "cases").resolve())

    def test_paths_resolve_against_project_directory(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            config_path = write_project(root, base_config())
            loaded = project_module.load_project(config_path)
            self.assertEqual(loaded.root, root.resolve())
            self.assertEqual(loaded.plan_path, (root / "functional" / "data" / "plan.json").resolve())
            self.assertEqual(loaded.flows_dir, (root / "functional" / "flows").resolve())
            self.assertEqual(loaded.app_root, (root / "app").resolve())
            self.assertEqual(loaded.output_root, (root / "out").resolve())

    def test_directory_argument_is_accepted(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            write_project(root, base_config())
            loaded = project_module.load_project(root)
            self.assertEqual(loaded.id, "tmp-project")

    def test_output_root_may_not_exist(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            config_path = write_project(root, base_config())
            loaded = project_module.load_project(config_path)
            self.assertFalse(loaded.output_root.exists())

    def test_optional_keys_use_documented_defaults(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            config_path = write_project(root, base_config())
            loaded = project_module.load_project(config_path)
            self.assertEqual(loaded.run_prefix, "functional")
            self.assertEqual(loaded.case_timeout_s, 180)
            self.assertIsNone(loaded.step_timeout_ms)
            self.assertTrue(loaded.device_setup)
            self.assertEqual(loaded.report_title, "Pruebas funcionales en dispositivo real — Proyecto temporal")

    def test_ios_platform_loads_and_blocks_execution(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            config = base_config()
            config["platform"] = "ios"
            loaded = project_module.load_project(write_project(root, config))
            self.assertEqual(loaded.platform, "ios")
            self.assertEqual(loaded.device_setup, ())
            with self.assertRaises(ProjectError):
                project_module.require_platform(loaded)

    def test_android_platform_passes_execution_gate(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            loaded = project_module.load_project(write_project(root, base_config()))
            project_module.require_platform(loaded)


class ProjectValidationTest(unittest.TestCase):
    def test_missing_file(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            with self.assertRaises(ProjectError) as context:
                project_module.load_project(Path(temp) / "project.json")
        self.assertIn("No existe", str(context.exception))

    def test_invalid_json(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "project.json"
            path.write_text("{ no es json", encoding="utf-8")
            with self.assertRaises(ProjectError) as context:
                project_module.load_project(path)
        self.assertIn("JSON invalido", str(context.exception))

    def test_missing_required_key(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            config = base_config()
            del config["package"]
            with self.assertRaises(ProjectError) as context:
                project_module.load_project(write_project(root, config))
        self.assertIn("package", str(context.exception))

    def test_missing_required_path(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            config = base_config()
            del config["paths"]["plan"]
            with self.assertRaises(ProjectError) as context:
                project_module.load_project(write_project(root, config))
        self.assertIn("paths", str(context.exception))

    def test_nonexistent_app_root(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            config = base_config()
            config["appRoot"] = "no-existe"
            with self.assertRaises(ProjectError) as context:
                project_module.load_project(write_project(root, config))
        self.assertIn("appRoot", str(context.exception))

    def test_module_without_cases_directory(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            config = base_config()
            config["modules"] = ["demo", "fantasma"]
            with self.assertRaises(ProjectError) as context:
                project_module.load_project(write_project(root, config))
        self.assertIn("fantasma", str(context.exception))
        self.assertIn("directorio de casos", str(context.exception))

    def test_unknown_platform(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            config = base_config()
            config["platform"] = "windows"
            with self.assertRaises(ProjectError) as context:
                project_module.load_project(write_project(root, config))
        self.assertIn("Plataforma no soportada", str(context.exception))

    def test_preauthenticated_session_requires_existing_flow(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            config = base_config()
            config["session"] = {"mode": "preauthenticated", "flow": "functional/flows/ensure-session.yaml"}
            with self.assertRaises(ProjectError) as context:
                project_module.load_project(write_project(root, config))
        self.assertIn("sesion", str(context.exception).lower())

    def test_empty_devices_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            config = base_config()
            config["devices"] = []
            with self.assertRaises(ProjectError) as context:
                project_module.load_project(write_project(root, config))
        self.assertIn("devices", str(context.exception))

    def test_duplicated_serial_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            config = base_config()
            config["devices"] = [{"serial": "TMP-0001"}, {"serial": "TMP-0001"}]
            with self.assertRaises(ProjectError) as context:
                project_module.load_project(write_project(root, config))
        self.assertIn("repetido", str(context.exception))

    def test_case_id_pattern_requires_capture_group(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            config = base_config()
            config["caseIdPattern"] = r"TMP-\d+"
            with self.assertRaises(ProjectError) as context:
                project_module.load_project(write_project(root, config))
        self.assertIn("grupo de captura", str(context.exception))

    def test_plan_with_unknown_module_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            config_path = write_project(root, base_config())
            plan_path = root / "functional" / "data" / "plan.json"
            plan = json.loads(plan_path.read_text(encoding="utf-8"))
            plan["cases"][0]["module"] = "otro"
            plan_path.write_text(json.dumps(plan), encoding="utf-8")
            from engine import plan as plan_module

            loaded = project_module.load_project(config_path)
            with self.assertRaises(ProjectError) as context:
                plan_module.load_plan(loaded)
        self.assertIn("otro", str(context.exception))

    def test_plan_with_missing_flow_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            config_path = write_project(root, base_config())
            plan_path = root / "functional" / "data" / "plan.json"
            plan = json.loads(plan_path.read_text(encoding="utf-8"))
            plan["cases"][0]["flow"] = "cases/demo/NO-EXISTE.yaml"
            plan_path.write_text(json.dumps(plan), encoding="utf-8")
            from engine import plan as plan_module

            loaded = project_module.load_project(config_path)
            with self.assertRaises(ProjectError) as context:
                plan_module.load_plan(loaded)
        self.assertIn("NO-EXISTE", str(context.exception))


if __name__ == "__main__":
    unittest.main()
