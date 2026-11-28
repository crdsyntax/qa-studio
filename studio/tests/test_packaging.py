"""Pruebas del modo escritorio (desktop.py), rutas XDG y empaquetador Debian (.deb)."""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from _support import QA_ROOT

sys.path.insert(0, str(QA_ROOT / "packaging"))
import build_deb  # noqa: E402
from studio import config as studio_config  # noqa: E402
from studio import desktop  # noqa: E402


class DesktopAndDebPackagingTest(unittest.TestCase):
    def test_default_projects_root_falls_back_to_xdg_when_readonly(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            xdg = Path(temp) / "xdg"
            fake_readonly = Path("/usr/lib/qa-studio-nonwritable-test")
            with mock.patch.dict(
                os.environ,
                {"XDG_DATA_HOME": str(xdg), "QA_STUDIO_PROJECTS": ""},
                clear=False,
            ):
                with mock.patch("os.access", return_value=False):
                    resolved = studio_config.default_projects_root(fake_readonly)
            self.assertEqual(resolved, xdg / "qa-studio" / "projects")

    def test_desktop_cli_version_and_self_check(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            completed_ver = subprocess.run(
                [sys.executable, str(QA_ROOT / "studio" / "desktop.py"), "--version"],
                capture_output=True,
                text=True,
                timeout=15,
            )
            self.assertEqual(completed_ver.returncode, 0, completed_ver.stderr)
            self.assertIn("QA Studio", completed_ver.stdout)

            completed_check = subprocess.run(
                [
                    sys.executable,
                    str(QA_ROOT / "studio" / "desktop.py"),
                    "--projects-root",
                    temp,
                    "--self-check",
                ],
                capture_output=True,
                text=True,
                timeout=20,
            )
            self.assertEqual(completed_check.returncode, 0, completed_check.stderr)
            self.assertIn("self-check ok", completed_check.stdout)
            self.assertIn("ua_ok=True", completed_check.stdout)
            self.assertEqual(desktop.APP_ID, "qa-studio")

    def test_build_deb_produces_valid_archive(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            deb_file = build_deb.build_deb(Path(temp), version="0.1.0")
            self.assertTrue(deb_file.is_file())
            self.assertGreater(deb_file.stat().st_size, 10_000)

            info = subprocess.run(
                ["dpkg-deb", "--info", str(deb_file)],
                capture_output=True,
                text=True,
                timeout=15,
            )
            self.assertEqual(info.returncode, 0, info.stderr)
            self.assertIn("Package: qa-studio", info.stdout)
            self.assertIn("python3-gi", info.stdout)
            self.assertIn("gir1.2-webkit2-4.1", info.stdout)

            contents = subprocess.run(
                ["dpkg-deb", "--contents", str(deb_file)],
                capture_output=True,
                text=True,
                timeout=15,
            )
            self.assertEqual(contents.returncode, 0, contents.stderr)
            listing = contents.stdout
            for expected in (
                "./usr/bin/qa-studio",
                "./usr/lib/qa-studio/engine/cli.py",
                "./usr/lib/qa-studio/studio/desktop.py",
                "./usr/lib/qa-studio/studio/server.py",
                "./usr/lib/qa-studio/studio/web/index.html",
                "./usr/share/applications/qa-studio.desktop",
                "./usr/share/icons/hicolor/scalable/apps/qa-studio.svg",
            ):
                self.assertIn(expected, listing)
            self.assertNotIn("__pycache__", listing)
            self.assertNotIn("/tests/", listing)
            self.assertNotIn("registry.db", listing)


if __name__ == "__main__":
    unittest.main()
