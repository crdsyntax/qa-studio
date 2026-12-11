"""Pruebas de engine/appscan.py con adb falso, sin dispositivo real."""

from __future__ import annotations

import argparse
import contextlib
import dataclasses
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from _support import make_project

from engine import appscan
from engine import cli
from engine import project as project_module

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "appscan"
FAKE_ADB = FIXTURES / "fake_adb.py"


def fixture(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


class ParseHierarchyTest(unittest.TestCase):
    def setUp(self) -> None:
        self.parsed = appscan.parse_hierarchy(fixture("hierarchy.xml"))
        self.by_text = {
            element["text"]: element
            for element in self.parsed["elements"]
            if element["text"]
        }

    def test_bounds_and_centers(self) -> None:
        bounds = appscan.parse_bounds("[40,200][800,300]")
        self.assertEqual(bounds["width"], 760)
        self.assertEqual(bounds["height"], 100)
        self.assertEqual(bounds["center_x"], 420)
        self.assertEqual(bounds["center_y"], 250)
        self.assertIsNone(appscan.parse_bounds("invalido"))

    def test_only_useful_nodes_are_flagged(self) -> None:
        self.assertEqual(len(self.parsed["elements"]), 7)
        useful = [item for item in self.parsed["elements"] if item["useful"]]
        self.assertEqual(len(useful), 6)
        self.assertFalse(self.parsed["elements"][0]["useful"])

    def test_search_prefers_resource_id(self) -> None:
        search = self.by_text["Buscar"]
        self.assertTrue(search["input"])
        self.assertEqual(search["test_id"], "search")
        self.assertEqual(search["recommended"], {"kind": "testId", "value": "search"})

    def test_content_desc_is_text_fallback(self) -> None:
        button = self.parsed["elements"][2]
        self.assertEqual(button["content_desc"], "confirmar")
        self.assertEqual(
            button["recommended"], {"kind": "text", "value": "confirmar"}
        )

    def test_duplicate_short_id_recommends_full_resource_id(self) -> None:
        row = self.by_text["Fila A"]
        self.assertEqual(row["test_id"], "row")
        self.assertEqual(
            row["recommended"],
            {"kind": "testId", "value": "com.example.demo:id/row"},
        )

    def test_dynamic_text_is_low_confidence(self) -> None:
        price = self.by_text["$ 1.250,00"]
        selectors = [item for item in price["selectors"] if item["kind"] == "text"]
        self.assertEqual(selectors[0]["confidence"], "low")

    def test_clickable_without_selector_falls_back_to_bounds(self) -> None:
        image = self.parsed["elements"][-1]
        self.assertEqual(
            image["recommended"],
            {"kind": "bounds", "value": "90,1050", "confidence": "low"},
        )


class ScanPipelineTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.config = make_project(self.root)
        self.project = project_module.load_project(self.config)
        self.env = {
            "ADB_BIN": str(FAKE_ADB),
            "FAKE_APPSCAN_FIXTURES": str(FIXTURES),
            "FAKE_APPSCAN_SERIAL": "TMP-0001",
        }

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_collect_reads_installed_app_and_hierarchy(self) -> None:
        with mock.patch.dict(os.environ, self.env, clear=False):
            payload, xml_text, png = appscan.collect(
                self.project, "TMP-0001", "com.example.demo"
            )
        self.assertEqual(payload["app"]["version_name"], "0.5.11")
        self.assertEqual(payload["app"]["foreground_activity"], "com.example.demo/.MainActivity")
        self.assertEqual(payload["screen"]["width"], 1080)
        self.assertEqual(payload["screen"]["height"], 2400)
        self.assertEqual(payload["screen"]["density_dpi"], 440)
        self.assertEqual(payload["screen"]["orientation"], "portrait")
        self.assertEqual(payload["stats"]["with_test_id"], 3)
        self.assertIn("<hierarchy", xml_text)
        self.assertTrue(png.startswith(appscan.PNG_MAGIC))

    def test_collect_rejects_absent_package(self) -> None:
        env = dict(self.env, FAKE_APPSCAN_PACKAGE_ABSENT="1")
        with mock.patch.dict(os.environ, env, clear=False):
            with self.assertRaisesRegex(Exception, "no esta instalado"):
                appscan.collect(self.project, "TMP-0001", "com.example.demo")

    def test_collect_rejects_package_prefix_collision(self) -> None:
        env = dict(self.env, FAKE_APPSCAN_PACKAGE_PREFIX="1")
        with mock.patch.dict(os.environ, env, clear=False):
            with self.assertRaisesRegex(Exception, "no esta instalado"):
                appscan.collect(self.project, "TMP-0001", "com.example.demo")

    def test_write_scan_persists_artifacts(self) -> None:
        with mock.patch.dict(os.environ, self.env, clear=False):
            payload, xml_text, png = appscan.collect(
                self.project, "TMP-0001", "com.example.demo"
            )
        target = appscan.write_scan(
            self.project, payload, xml_text, png, "", "pantalla-inicial"
        )
        self.assertTrue((target / "scan.json").is_file())
        self.assertTrue((target / "hierarchy.xml").is_file())
        self.assertTrue((target / "screen.png").is_file())
        self.assertTrue((target / "scan.md").is_file())
        data = json.loads((target / "scan.json").read_text(encoding="utf-8"))
        self.assertEqual(data["schema"], appscan.SCHEMA)
        self.assertEqual(data["artifacts"]["screenshot"], "screen.png")
        report = (target / "scan.md").read_text(encoding="utf-8")
        self.assertIn("testId", report)
        self.assertIn("adb -s TMP-0001 shell input tap", report)

    def test_cli_scan_json(self) -> None:
        with mock.patch.dict(os.environ, self.env, clear=False):
            stdout = io.StringIO()
            with contextlib.redirect_stdout(stdout):
                code = cli.main(
                    [
                        "--project",
                        str(self.config),
                        "device",
                        "scan",
                        "--package",
                        "com.example.demo",
                        "--json",
                    ]
                )
        self.assertEqual(code, 0)
        payload = json.loads(stdout.getvalue())
        self.assertEqual(payload["app"]["package"], "com.example.demo")
        self.assertTrue(Path(payload["scan_dir"]).is_dir())

    def test_cli_scan_reports_missing_package_with_exit_1(self) -> None:
        env = dict(self.env, FAKE_APPSCAN_PACKAGE_ABSENT="1")
        with mock.patch.dict(os.environ, env, clear=False):
            stderr = io.StringIO()
            with contextlib.redirect_stderr(stderr):
                code = cli.main(
                    [
                        "--project",
                        str(self.config),
                        "device",
                        "scan",
                        "--package",
                        "com.ausente.app",
                    ]
                )
        self.assertEqual(code, 1)
        self.assertIn("no esta instalado", stderr.getvalue())

    def test_scan_rejects_web_target(self) -> None:
        web = dataclasses.replace(self.project, platform="web")
        args = argparse.Namespace(serial="", package="com.example.demo", label="", out="", launch=False, as_json=False)
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            code = appscan.main(web, args)
        self.assertEqual(code, 2)
        self.assertIn("solo aplica a destinos Android", stderr.getvalue())


if __name__ == "__main__":
    unittest.main()
