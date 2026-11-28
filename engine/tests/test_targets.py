"""Contrato targets[] y ejecucion del destino web."""

from __future__ import annotations

import contextlib
import io
import json
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _support  # noqa: E402

_ENGINE_ROOT = Path(__file__).resolve().parents[1]
if str(_ENGINE_ROOT) not in sys.path:
    sys.path.insert(0, str(_ENGINE_ROOT))

from engine import ProjectError  # noqa: E402
from engine import casemodel  # noqa: E402
from engine import compiler  # noqa: E402
from engine import device  # noqa: E402
from engine import project as project_module  # noqa: E402
from engine import runner  # noqa: E402
from engine import workspace  # noqa: E402


def make_multi_project(root: Path) -> Path:
    path = _support.make_project(root)
    config = json.loads(path.read_text(encoding="utf-8"))
    config.pop("platform", None)
    config.pop("package", None)
    config.pop("devices", None)
    config["targets"] = [
        {
            "id": "android",
            "platform": "android",
            "package": "com.example.tmp",
            "devices": [{"serial": "TMP-0001", "label": "Emulador"}],
        },
        {
            "id": "web",
            "label": "Web local",
            "platform": "web",
            "baseUrl": "http://127.0.0.1:8080",
            "browser": "chromium",
            "headless": True,
            "viewport": "1280x800",
        },
    ]
    path.write_text(json.dumps(config), encoding="utf-8")
    return path


class TargetsContractTest(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.config = make_multi_project(self.root)

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def test_targets_are_loaded_and_primary_is_first(self) -> None:
        loaded = project_module.load_project(self.config)
        self.assertEqual([item.id for item in loaded.targets], ["android", "web"])
        self.assertEqual(loaded.platform, "android")
        self.assertEqual(loaded.target_id, "android")
        self.assertEqual(loaded.default_serial, "TMP-0001")
        web = loaded.targets[1]
        self.assertEqual(web.base_url, "http://127.0.0.1:8080")
        self.assertEqual(web.viewport, "1280x800")
        self.assertEqual(web.devices, ())

    def test_select_target_binds_platform_fields(self) -> None:
        loaded = project_module.select_target(
            project_module.load_project(self.config), "web"
        )
        self.assertEqual(loaded.platform, "web")
        self.assertEqual(loaded.target_id, "web")
        self.assertEqual(loaded.base_url, "http://127.0.0.1:8080")
        self.assertEqual(loaded.browser, "chromium")
        self.assertTrue(loaded.headless)
        self.assertEqual(loaded.default_serial, "web")
        self.assertEqual(loaded.device_setup, ())
        self.assertEqual(loaded.adb_binary, "adb")

    def test_unknown_target_is_rejected(self) -> None:
        loaded = project_module.load_project(self.config)
        with self.assertRaises(ProjectError):
            project_module.select_target(loaded, "ios")

    def test_duplicate_target_id_is_rejected(self) -> None:
        data = json.loads(self.config.read_text(encoding="utf-8"))
        data["targets"][1]["id"] = "android"
        self.config.write_text(json.dumps(data), encoding="utf-8")
        with self.assertRaises(ProjectError):
            project_module.load_project(self.config)

    def test_web_requires_base_url(self) -> None:
        data = json.loads(self.config.read_text(encoding="utf-8"))
        data["targets"][1].pop("baseUrl")
        self.config.write_text(json.dumps(data), encoding="utf-8")
        with self.assertRaises(ProjectError):
            project_module.load_project(self.config)

    def test_web_rejects_unknown_browser(self) -> None:
        data = json.loads(self.config.read_text(encoding="utf-8"))
        data["targets"][1]["browser"] = "firefox"
        self.config.write_text(json.dumps(data), encoding="utf-8")
        with self.assertRaises(ProjectError):
            project_module.load_project(self.config)

    def test_android_target_requires_devices(self) -> None:
        data = json.loads(self.config.read_text(encoding="utf-8"))
        data["targets"][0]["devices"] = []
        self.config.write_text(json.dumps(data), encoding="utf-8")
        with self.assertRaises(ProjectError):
            project_module.load_project(self.config)

    def test_legacy_project_exposes_single_target(self) -> None:
        legacy = project_module.load_project(_support.make_project(self.root / "legacy"))
        self.assertEqual(len(legacy.targets), 1)
        self.assertEqual(legacy.targets[0].id, "android")
        self.assertEqual(legacy.target_id, "android")
        self.assertEqual(legacy.base_url, "")

    def test_platform_gate_allows_web_and_blocks_ios(self) -> None:
        loaded = project_module.select_target(
            project_module.load_project(self.config), "web"
        )
        project_module.require_platform(loaded)
        blocked = types.SimpleNamespace(platform="ios")
        with self.assertRaises(ProjectError):
            project_module.require_platform(blocked)  # type: ignore[arg-type]


class WebModelTest(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.config = make_multi_project(self.root)

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def _model(self, url: str = "/contenido"):
        path = self.root / "functional" / "models" / "demo" / "TMP-03.yaml"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            "id: TMP-03\n"
            "title: Caso web con ruta\n"
            "module: demo\n"
            "priority: media\n"
            f"url: {url}\n"
            "steps:\n"
            "  - open: {}\n",
            encoding="utf-8",
        )
        model, issues = casemodel.load_model(path)
        self.assertIsNotNone(model)
        self.assertEqual(issues, [])
        return model

    def test_model_route_compiles_to_absolute_url(self) -> None:
        project = project_module.select_target(
            project_module.load_project(self.config), "web"
        )
        model = self._model()
        self.assertEqual(casemodel.validate_model(model, project), [])
        text = compiler.compile_model(project, model)
        self.assertIn("url: http://127.0.0.1:8080/contenido", text)

    def test_model_route_accepts_absolute_url(self) -> None:
        project = project_module.select_target(
            project_module.load_project(self.config), "web"
        )
        model = self._model("https://example.test/ruta")
        text = compiler.compile_model(project, model)
        self.assertIn("url: https://example.test/ruta", text)

    def test_model_route_is_warned_on_android(self) -> None:
        project = project_module.load_project(self.config)
        model = self._model()
        issues = casemodel.validate_model(model, project)
        self.assertIn("url-platform", [issue.rule for issue in issues])

    def test_invalid_model_route_is_rejected(self) -> None:
        project = project_module.select_target(
            project_module.load_project(self.config), "web"
        )
        model = self._model("contenido")
        issues = casemodel.validate_model(model, project)
        self.assertIn("url-format", [issue.rule for issue in issues])


class HeaderAdaptationTest(unittest.TestCase):
    def test_app_id_becomes_url_for_web(self) -> None:
        project = types.SimpleNamespace(
            platform="web", base_url="http://example.test", package="com.example"
        )
        text, changed = workspace.apply_target_header(
            "appId: com.example\nname: caso\n---\n- launchApp\n", project  # type: ignore[arg-type]
        )
        self.assertTrue(changed)
        self.assertIn("url: http://example.test\n", text)
        self.assertNotIn("appId", text)

    def test_url_becomes_app_id_for_android(self) -> None:
        project = types.SimpleNamespace(
            platform="android", base_url="http://example.test", package="com.example"
        )
        text, changed = workspace.apply_target_header(
            "url: http://example.test\n---\n- launchApp\n", project  # type: ignore[arg-type]
        )
        self.assertTrue(changed)
        self.assertIn("appId: com.example\n", text)
        self.assertNotIn("url:", text)

    def test_header_is_inserted_when_missing(self) -> None:
        project = types.SimpleNamespace(
            platform="web", base_url="http://example.test", package="com.example"
        )
        text, changed = workspace.apply_target_header(
            "name: caso\n---\n- launchApp\n", project  # type: ignore[arg-type]
        )
        self.assertTrue(changed)
        self.assertTrue(text.startswith("url: http://example.test\n"))

    def test_correct_header_is_not_rewritten(self) -> None:
        project = types.SimpleNamespace(
            platform="web", base_url="http://example.test", package="com.example"
        )
        original = "url: http://example.test\n---\n- launchApp\n"
        text, changed = workspace.apply_target_header(original, project)  # type: ignore[arg-type]
        self.assertFalse(changed)
        self.assertEqual(text, original)

    def test_case_specific_url_is_preserved(self) -> None:
        project = types.SimpleNamespace(
            platform="web", base_url="http://example.test", package="com.example"
        )
        original = "url: http://example.test/contenido\n---\n- launchApp\n"
        text, changed = workspace.apply_target_header(original, project)  # type: ignore[arg-type]
        self.assertFalse(changed)
        self.assertEqual(text, original)


class WebRunTest(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.config = make_multi_project(self.root)
        self.maestro_log = self.root / "maestro.log"
        self.maestro = _support.make_fake_maestro(self.root / "maestro")
        self.project = project_module.select_target(
            project_module.load_project(self.config), "web"
        )

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def _execute(self, **overrides):
        args = _support.run_args(
            maestro=str(self.maestro), out="web-run", batch=False, attempts=1,
            screenshots="never", **overrides
        )
        with mock.patch.dict("os.environ", {"FAKE_MAESTRO_LOG": str(self.maestro_log)}):
            return runner.execute(self.project, args)

    def test_web_run_uses_platform_flags_and_records_target(self) -> None:
        code = self._execute()
        self.assertEqual(code, 0)
        log = self.maestro_log.read_text(encoding="utf-8")
        self.assertIn("--platform web", log)
        self.assertIn("--headless", log)
        self.assertIn("--screen-size 1280x800", log)
        self.assertNotIn("--device", log)
        run_dir = self.root / "out" / "web-run"
        result = json.loads((run_dir / "results.json").read_text(encoding="utf-8"))
        self.assertEqual(result["platform"], "web")
        self.assertEqual(result["target"], "web")
        self.assertEqual(result["url"], "http://127.0.0.1:8080")
        self.assertEqual(result["metrics"]["device"]["platform"], "web")
        report = (run_dir / "report.md").read_text(encoding="utf-8")
        self.assertIn("Destino: `web` (web)", report)
        self.assertNotIn("Android ", report)

    def test_web_run_never_calls_adb(self) -> None:
        with mock.patch.object(
            device, "adb", side_effect=AssertionError("adb no debe invocarse")
        ):
            code = self._execute()
        self.assertEqual(code, 0)

    def test_dry_run_reports_target_and_web_command(self) -> None:
        args = _support.run_args(dry_run=True, list=False)
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            code = runner.execute(self.project, args)
        self.assertEqual(code, 0)
        output = buffer.getvalue()
        self.assertIn("target=web", output)
        self.assertIn("platform=web", output)
        self.assertIn("url=http://127.0.0.1:8080", output)
        self.assertIn("--platform web", output)
        self.assertNotIn("--device", output)


if __name__ == "__main__":
    unittest.main()
