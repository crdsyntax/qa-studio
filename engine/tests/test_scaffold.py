#!/usr/bin/env python3
"""Pruebas de inicializacion de proyectos nuevos (engine/scaffold.py y cli.py init)."""

from __future__ import annotations

import contextlib
import io
import sys
import tempfile
import unittest
from pathlib import Path

QA_ROOT = Path(__file__).resolve().parents[2]
if str(QA_ROOT) not in sys.path:
    sys.path.insert(0, str(QA_ROOT))

from engine import cli
from engine import project as project_module


def run_cli(argv: list[str]) -> tuple[int, str, str]:
    out = io.StringIO()
    err = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = cli.main(argv)
    return code, out.getvalue(), err.getvalue()


class ScaffoldProjectTest(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory(prefix="qa-scaffold-")
        self.root = Path(self.temp.name)

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_init_web_project_validates_and_lists(self) -> None:
        dest = self.root / "Demo-Web"
        code, out, err = run_cli(
            [
                "init",
                str(dest),
                "--id",
                "Demo-Web",
                "--name",
                "Aplicacion Demo Web",
                "--platform",
                "web",
                "--modules",
                "auth,contenido",
                "--base-url",
                "http://127.0.0.1:4173",
            ]
        )
        self.assertEqual(code, 0, err)
        self.assertIn("initialized", out)
        loaded = project_module.load_project(dest)
        self.assertEqual(loaded.id, "Demo-Web")
        self.assertEqual(loaded.platform, "web")
        self.assertEqual(loaded.base_url, "http://127.0.0.1:4173")

        code_list, out_list, err_list = run_cli(["--project", str(dest), "list"])
        self.assertEqual(code_list, 0, err_list)
        self.assertIn("listados=1", out_list)

        code_val, out_val, err_val = run_cli(["--project", str(dest), "cases", "validate"])
        self.assertEqual(code_val, 0, err_val)
        self.assertIn("errores=0", out_val)

    def test_init_android_project_validates(self) -> None:
        dest = self.root / "Demo-Android"
        code, _out, err = run_cli(
            [
                "init",
                str(dest),
                "--id",
                "Demo-Android",
                "--name",
                "Aplicacion Demo Android",
                "--platform",
                "android",
                "--modules",
                "login,perfil",
                "--package",
                "com.example.demo",
                "--serial",
                "DEMO-SERIAL-1",
            ]
        )
        self.assertEqual(code, 0, err)
        loaded = project_module.load_project(dest)
        self.assertEqual(loaded.platform, "android")
        self.assertEqual(loaded.package, "com.example.demo")
        self.assertEqual(loaded.default_serial, "DEMO-SERIAL-1")

    def test_init_refuses_overwriting_existing_project(self) -> None:
        dest = self.root / "Duplicado"
        first = run_cli(
            [
                "init",
                str(dest),
                "--id",
                "Duplicado",
                "--name",
                "Proyecto",
                "--platform",
                "web",
                "--modules",
                "core",
                "--base-url",
                "http://127.0.0.1:8080",
            ]
        )
        self.assertEqual(first[0], 0)
        second = run_cli(
            [
                "init",
                str(dest),
                "--id",
                "Duplicado",
                "--name",
                "Proyecto",
                "--platform",
                "web",
                "--modules",
                "core",
                "--base-url",
                "http://127.0.0.1:8080",
            ]
        )
        self.assertEqual(second[0], 2)
        self.assertIn("Ya existe", second[2])


if __name__ == "__main__":
    unittest.main()
