#!/usr/bin/env python3
"""Corrida simulada completa del proyecto ficticio con un maestro falso."""

from __future__ import annotations

import contextlib
import io
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

QA_ROOT = Path(__file__).resolve().parents[2]
if str(QA_ROOT) not in sys.path:
    sys.path.insert(0, str(QA_ROOT))

from engine import cli
from engine import device
from engine import project as project_module
from engine import runner

FIXTURE_DIR = QA_ROOT / "projects" / "_fixture"
FIXTURE = project_module.load_project(FIXTURE_DIR)

FAKE_MAESTRO = '''#!/usr/bin/env python3
import os
import sys
from pathlib import Path

args = sys.argv[1:]
log = os.environ.get("FAKE_MAESTRO_LOG")
if log:
    with open(log, "a", encoding="utf-8") as handle:
        handle.write(" ".join(args) + "\\n")
if "--version" in args:
    print("2.0.0-fake")
    raise SystemExit(0)
target = Path(args[-1])
output = Path(args[args.index("--output") + 1])
files = sorted(target.glob("*.yaml")) if target.is_dir() else [target]
items = [
    '<testcase id="%s" name="%s caso" classname="flow" time="2.5"></testcase>'
    % (item.stem, item.stem)
    for item in files
]
output.parent.mkdir(parents=True, exist_ok=True)
output.write_text(
    "<?xml version='1.0' encoding='UTF-8'?><testsuite tests='%d'>%s</testsuite>"
    % (len(items), "".join(items)),
    encoding="utf-8",
)
print("fake maestro", len(items))
'''


def make_fake_maestro(path: Path) -> Path:
    path.write_text(FAKE_MAESTRO, encoding="utf-8")
    path.chmod(0o755)
    return path


def run_args(**overrides) -> "object":
    import argparse

    values = {
        "verb": "run",
        "serial": "",
        "devices": "",
        "package": None,
        "maestro": None,
        "case": "",
        "module": "",
        "tier": "full",
        "changed_since": "",
        "include_quarantine": False,
        "label": "",
        "out": "",
        "batch": True,
        "screenshots": "on-fail",
        "case_timeout": 180,
        "module_timeout": 0,
        "step_timeout": None,
        "attempts": 1,
        "no_device_setup": False,
        "lint_waits": False,
        "list": False,
        "dry_run": False,
    }
    values.update(overrides)
    return argparse.Namespace(**values)


class FixtureRunTest(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.maestro = make_fake_maestro(self.root / "maestro")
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

    def _run(self, out: Path, **overrides) -> int:
        args = run_args(out=str(out), maestro=str(self.maestro), **overrides)
        return runner.execute(FIXTURE, args)

    def test_batch_run_writes_all_artifacts(self) -> None:
        out = self.root / "batch"
        code = self._run(out)
        self.assertEqual(code, 0)
        for name in ("results.json", "metrics.json", "resumen.csv", "report.md"):
            self.assertTrue((out / name).is_file(), name)
        results = __import__("json").loads((out / "results.json").read_text(encoding="utf-8"))
        self.assertEqual(results["summary"]["automated"], 2)
        self.assertEqual(sorted(results["passed_ids"]), ["FIX-01", "FIX-02"])
        self.assertEqual(results["metrics"]["mode"], "batch")
        self.assertEqual(results["metrics"]["cases_executed"], 2)
        self.assertEqual(results["session"]["status"], "skipped")
        self.assertEqual(results["device"]["package"], "com.example.fixture")
        report = (out / "report.md").read_text(encoding="utf-8")
        self.assertIn("Pruebas funcionales del proyecto ficticio", report)
        self.assertIn("## Resultados por caso", report)
        self.assertIn("FIX-01", report)
        csv_lines = (out / "resumen.csv").read_text(encoding="utf-8").strip().splitlines()
        self.assertEqual(len(csv_lines), 3)
        self.assertTrue((out / "raw" / "batch-demo" / "junit.xml").is_file())
        invocations = self.log.read_text(encoding="utf-8").strip().splitlines()
        self.assertTrue(any("--format junit" in line for line in invocations))

    def test_single_run_uses_one_process_per_case(self) -> None:
        out = self.root / "single"
        code = self._run(out, batch=False)
        self.assertEqual(code, 0)
        results = __import__("json").loads((out / "results.json").read_text(encoding="utf-8"))
        self.assertEqual(results["metrics"]["mode"], "single")
        self.assertEqual(sorted(results["passed_ids"]), ["FIX-01", "FIX-02"])
        invocations = self.log.read_text(encoding="utf-8").strip().splitlines()
        flows = [line for line in invocations if line.endswith(".yaml")]
        self.assertEqual(len(flows), 2)

    def test_smoke_tier_selects_one_case(self) -> None:
        out = self.root / "smoke"
        code = self._run(out, tier="smoke")
        self.assertEqual(code, 0)
        results = __import__("json").loads((out / "results.json").read_text(encoding="utf-8"))
        self.assertEqual(results["passed_ids"], ["FIX-01"])
        self.assertEqual(results["metrics"]["tier"], "smoke")

    def test_case_filter_selects_one_case(self) -> None:
        out = self.root / "case"
        code = self._run(out, case="fix-02")
        self.assertEqual(code, 0)
        results = __import__("json").loads((out / "results.json").read_text(encoding="utf-8"))
        self.assertEqual(results["passed_ids"], ["FIX-02"])

    def test_source_tree_is_not_modified(self) -> None:
        flow = FIXTURE_DIR / "functional" / "cases" / "demo" / "FIX-01.yaml"
        before = flow.read_text(encoding="utf-8")
        self._run(self.root / "immutable")
        self.assertEqual(flow.read_text(encoding="utf-8"), before)
        self.assertIn("takeScreenshot", before)
        self.assertFalse((FIXTURE_DIR / "reviews").exists())


class RunDirectoryTest(unittest.TestCase):
    def test_relative_out_resolves_against_output_root(self) -> None:
        resolved = runner.resolve_run_dir(FIXTURE, "sub-dir", "functional-20260101-0000")
        self.assertEqual(resolved, (FIXTURE.output_root / "sub-dir").resolve())

    def test_absolute_out_is_kept(self) -> None:
        target = Path(tempfile.gettempdir()) / "qa-engine-out"
        resolved = runner.resolve_run_dir(FIXTURE, str(target), "functional-20260101-0000")
        self.assertEqual(resolved, target.resolve())

    def test_default_out_uses_output_root_and_run_id(self) -> None:
        resolved = runner.resolve_run_dir(FIXTURE, "", "functional-20260101-0000")
        self.assertEqual(resolved, FIXTURE.output_root / "functional-20260101-0000")


class CliParityTest(unittest.TestCase):
    def test_engine_cli_lists_fixture(self) -> None:
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            code = cli.main(["--project", str(FIXTURE_DIR), "--list"])
        self.assertEqual(code, 0)
        self.assertIn("listados=2", buffer.getvalue())

    def test_wrapper_and_engine_list_are_identical(self) -> None:
        engine = QA_ROOT / "engine" / "cli.py"
        with tempfile.TemporaryDirectory() as temp:
            wrapper = Path(temp) / "run_functional.py"
            wrapper.write_text(
                "import sys\n"
                f"sys.path.insert(0, {str(QA_ROOT)!r})\n"
                "from engine.cli import main\n"
                f"sys.exit(main(['--project', {str(FIXTURE_DIR / 'project.json')!r}, *sys.argv[1:]]))\n",
                encoding="utf-8",
            )
            from_wrapper = subprocess.run(
                [sys.executable, str(wrapper), "--list"],
                capture_output=True,
                text=True,
                cwd=temp,
                timeout=60,
            )
            from_engine = subprocess.run(
                [sys.executable, str(engine), "--project", str(FIXTURE_DIR), "--list"],
                capture_output=True,
                text=True,
                cwd=temp,
                timeout=60,
            )
        self.assertEqual(from_wrapper.returncode, 0, from_wrapper.stderr)
        self.assertEqual(from_engine.returncode, 0, from_engine.stderr)
        self.assertEqual(from_wrapper.stdout, from_engine.stdout)
        self.assertIn("listados=2", from_engine.stdout)


if __name__ == "__main__":
    unittest.main()
