"""Pruebas de engine/devicenav.py con adb falso, sin dispositivo real."""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from _support import make_project

from engine import casemodel
from engine import cli
from engine import compiler
from engine import devicenav
from engine import project as project_module

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "appscan"
FAKE_ADB = FIXTURES / "fake_adb.py"


def nav_args(action: str, **overrides) -> argparse.Namespace:
    values = {
        "action": action,
        "serial": "",
        "id": "",
        "text": "",
        "at": "",
        "index": -1,
        "record": "",
        "value": "",
        "start": "",
        "end": "",
        "duration": 300,
        "as_json": True,
        "record_action": "",
        "session": "",
        "module": "",
        "title": "",
        "priority": "",
        "force": False,
        "package": None,
        "label": "",
        "out": "",
    }
    values.update(overrides)
    return argparse.Namespace(**values)


class DeviceNavTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.config = make_project(self.root)
        self.project = project_module.load_project(self.config)
        self.log = self.root / "adb.log"
        self.env = {
            "ADB_BIN": str(FAKE_ADB),
            "FAKE_APPSCAN_FIXTURES": str(FIXTURES),
            "FAKE_APPSCAN_SERIAL": "TMP-0001",
            "FAKE_APPSCAN_LOG": str(self.log),
        }

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def run_nav(self, args: argparse.Namespace) -> tuple[int, str, str]:
        stdout = io.StringIO()
        stderr = io.StringIO()
        with mock.patch.dict(os.environ, self.env, clear=False):
            with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                code = devicenav.main(self.project, args)
        return code, stdout.getvalue(), stderr.getvalue()

    def commands(self) -> list[str]:
        if not self.log.exists():
            return []
        return self.log.read_text(encoding="utf-8").splitlines()

    def test_tap_by_id_resolves_center(self) -> None:
        code, stdout, stderr = self.run_nav(nav_args("tap", id="search"))
        self.assertEqual(code, 0, stderr)
        payload = json.loads(stdout)
        self.assertEqual((payload["x"], payload["y"]), (420, 250))
        self.assertIn("-s TMP-0001 shell input tap 420 250", self.commands())

    def test_tap_duplicate_id_requires_index(self) -> None:
        code, _stdout, stderr = self.run_nav(nav_args("tap", id="row"))
        self.assertEqual(code, 1)
        self.assertIn("2 elementos coinciden", stderr)
        code, stdout, _stderr = self.run_nav(nav_args("tap", id="row", index=1))
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(stdout)["y"], 800)

    def test_tap_by_coordinates(self) -> None:
        code, _stdout, stderr = self.run_nav(nav_args("tap", at="10,20"))
        self.assertEqual(code, 0, stderr)
        self.assertIn("-s TMP-0001 shell input tap 10 20", self.commands())

    def test_tap_rejects_at_and_selector(self) -> None:
        code, _stdout, stderr = self.run_nav(nav_args("tap", at="10,20", id="search"))
        self.assertEqual(code, 2)
        self.assertIn("--at no se combina", stderr)

    def test_input_taps_field_and_encodes_spaces(self) -> None:
        code, stdout, stderr = self.run_nav(
            nav_args("input", id="search", value="hola mundo")
        )
        self.assertEqual(code, 0, stderr)
        payload = json.loads(stdout)
        self.assertEqual(payload["selector"], {"kind": "testId", "value": "com.example.demo:id/search"})
        commands = self.commands()
        self.assertIn("-s TMP-0001 shell input tap 420 250", commands)
        self.assertIn("-s TMP-0001 shell input text hola%smundo", commands)

    def test_back_and_swipe(self) -> None:
        code, _stdout, stderr = self.run_nav(nav_args("back"))
        self.assertEqual(code, 0, stderr)
        code, _stdout, stderr = self.run_nav(
            nav_args("swipe", start="10,20", end="30,40", duration=400)
        )
        self.assertEqual(code, 0, stderr)
        commands = self.commands()
        self.assertIn("-s TMP-0001 shell input keyevent 4", commands)
        self.assertIn("-s TMP-0001 shell input swipe 10 20 30 40 400", commands)

    def test_record_start_requires_installed_package(self) -> None:
        env = dict(self.env, FAKE_APPSCAN_PACKAGE_ABSENT="1")
        stdout = io.StringIO()
        stderr = io.StringIO()
        with mock.patch.dict(os.environ, env, clear=False):
            with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                code = devicenav.main(
                    self.project,
                    nav_args(
                        "record",
                        record_action="start",
                        label="demo",
                        id="TMP-901",
                        module="demo",
                    ),
                )
        self.assertEqual(code, 1)
        self.assertIn("no esta instalado", stderr.getvalue())

    def test_record_generates_valid_model(self) -> None:
        code, stdout, stderr = self.run_nav(
            nav_args(
                "record",
                record_action="start",
                label="demo",
                id="TMP-901",
                module="demo",
                title="Caso grabado",
                priority="alta",
            )
        )
        self.assertEqual(code, 0, stderr)
        session = json.loads(stdout)["session"]
        self.assertTrue(Path(session).is_file())

        self.assertEqual(
            self.run_nav(nav_args("tap", id="search", record=session))[0], 0
        )
        self.assertEqual(
            self.run_nav(
                nav_args("input", id="search", value="001", record=session)
            )[0],
            0,
        )
        self.assertEqual(self.run_nav(nav_args("back", record=session))[0], 0)
        self.assertEqual(
            self.run_nav(nav_args("tap", at="10,20", record=session))[0], 0
        )
        self.assertEqual(
            self.run_nav(
                nav_args(
                    "swipe",
                    start="10,20",
                    end="30,40",
                    duration=400,
                    record=session,
                )
            )[0],
            0,
        )

        code, stdout, stderr = self.run_nav(
            nav_args("record", record_action="stop", session=session)
        )
        self.assertEqual(code, 0, stderr)
        result = json.loads(stdout)
        self.assertEqual(result["skipped"], 1)
        model_path = Path(result["model"])
        self.assertTrue(model_path.is_file())
        self.assertEqual(model_path.name, "TMP-901.yaml")

        model, issues = casemodel.load_model(model_path)
        self.assertEqual(issues, [])
        self.assertIsNotNone(model)
        errors = [
            issue
            for issue in casemodel.validate_model(model, self.project)
            if issue.severity == "error"
        ]
        self.assertEqual(errors, [])
        self.assertEqual(model.steps[0], {"open": {}})
        self.assertEqual(model.steps[1], {"tap": {"testId": "com.example.demo:id/search"}})
        self.assertEqual(
            model.steps[2],
            {"type": {"testId": "com.example.demo:id/search", "value": "{{VALUE_1}}"}},
        )
        self.assertEqual(model.steps[3], "back")
        self.assertEqual(
            model.steps[4],
            {"swipe": {"start": "10,20", "end": "30,40", "duration": 400}},
        )
        self.assertEqual(model.env, {"VALUE_1": "001"})
        self.assertIn("acciones por coordenadas", model.note)

        compiled = compiler.compile_model(self.project, model)
        self.assertIn("inputText", compiled)
        self.assertIn("001", compiled)
        self.assertIn("swipe", compiled)

    def test_record_stop_requires_id(self) -> None:
        code, stdout, stderr = self.run_nav(
            nav_args("record", record_action="start", label="sin-id")
        )
        self.assertEqual(code, 0, stderr)
        session = json.loads(stdout)["session"]
        code, _stdout, stderr = self.run_nav(
            nav_args("record", record_action="stop", session=session)
        )
        self.assertEqual(code, 2)
        self.assertIn("falta el id", stderr)

    def test_record_stop_does_not_overwrite_without_force(self) -> None:
        existing = self.root / "functional" / "models" / "demo" / "TMP-902.yaml"
        existing.write_text("id: TMP-902\n", encoding="utf-8")
        code, stdout, stderr = self.run_nav(
            nav_args(
                "record",
                record_action="start",
                label="demo",
                id="TMP-902",
                module="demo",
            )
        )
        self.assertEqual(code, 0, stderr)
        session = json.loads(stdout)["session"]
        self.assertEqual(self.run_nav(nav_args("tap", id="search", record=session))[0], 0)
        code, _stdout, stderr = self.run_nav(
            nav_args("record", record_action="stop", session=session)
        )
        self.assertEqual(code, 1)
        self.assertIn("ya existe el modelo", stderr)
        code, _stdout, stderr = self.run_nav(
            nav_args(
                "record", record_action="stop", session=session, force=True
            )
        )
        self.assertEqual(code, 0, stderr)

    def run_cli(self, args: list[str]) -> tuple[int, str, str]:
        stdout = io.StringIO()
        stderr = io.StringIO()
        with mock.patch.dict(os.environ, self.env, clear=False):
            with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                code = cli.main(args)
        return code, stdout.getvalue(), stderr.getvalue()

    def test_cli_device_tap(self) -> None:
        code, stdout, stderr = self.run_cli(
            [
                "--project",
                str(self.config),
                "device",
                "tap",
                "--id",
                "search",
                "--json",
            ]
        )
        self.assertEqual(code, 0, stderr)
        payload = json.loads(stdout)
        self.assertEqual(payload["action"], "tap")

    def test_cli_record_start_and_stop(self) -> None:
        code, stdout, stderr = self.run_cli(
            [
                "--project",
                str(self.config),
                "device",
                "record",
                "start",
                "--label",
                "cli",
                "--id",
                "TMP-903",
                "--module",
                "demo",
                "--json",
            ]
        )
        self.assertEqual(code, 0, stderr)
        session = json.loads(stdout)["session"]
        code, _stdout, stderr = self.run_cli(
            [
                "--project",
                str(self.config),
                "device",
                "tap",
                "--id",
                "search",
                "--record",
                session,
                "--json",
            ]
        )
        self.assertEqual(code, 0, stderr)
        code, stdout, stderr = self.run_cli(
            [
                "--project",
                str(self.config),
                "device",
                "record",
                "stop",
                "--session",
                session,
                "--json",
            ]
        )
        self.assertEqual(code, 0, stderr)
        model = Path(json.loads(stdout)["model"])
        self.assertTrue(model.is_file())


if __name__ == "__main__":
    unittest.main()
