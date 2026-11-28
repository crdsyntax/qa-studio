"""Pruebas de qa/engine/deviceinfo.py sin dispositivo ni adb reales."""

from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from _support import make_project

from engine import adb_wifi
from engine import cli
from engine import device as device_module
from engine import devicecli
from engine import deviceinfo
from engine import project as project_module
from engine import workspace as workspace_module

FIXTURE_DIR = Path(__file__).resolve().parent / "fixtures" / "deviceinfo"


def fixture(name: str) -> str:
    return (FIXTURE_DIR / name).read_text(encoding="utf-8")


class ParserTest(unittest.TestCase):
    def test_devices_usb_and_tcpip(self) -> None:
        usb = deviceinfo.parse_devices_l(fixture("devices_l.txt"))
        entry = usb["DEMO000000000001"]
        self.assertEqual(entry["state"], "device")
        self.assertEqual(entry["transport"], "usb")
        self.assertEqual(entry["model"], "DemoPhone_X1")
        self.assertEqual(entry["product"], "DemoPhone_X1")
        self.assertEqual(entry["transport_id"], "3")
        tcpip = deviceinfo.parse_devices_l(fixture("devices_l_tcpip.txt"))
        entry = tcpip["192.0.2.40:5555"]
        self.assertEqual(entry["transport"], "tcpip")
        self.assertEqual(entry["transport_id"], "5")

    def test_devices_unauthorized(self) -> None:
        devices = deviceinfo.parse_devices_l(fixture("devices_l_unauthorized.txt"))
        self.assertEqual(devices["DEMO000000000001"]["state"], "unauthorized")

    def test_getprop_and_cpu_cores(self) -> None:
        properties = deviceinfo.parse_getprop(fixture("getprop.txt"))
        self.assertEqual(properties["ro.product.manufacturer"], "DemoPhone")
        self.assertEqual(properties["ro.build.version.sdk"], "34")
        self.assertEqual(
            deviceinfo.parse_cpu_cores(fixture("cpuinfo.txt")),
            8,
        )

    def test_wm_size_with_and_without_override(self) -> None:
        plain = deviceinfo.parse_wm_size(fixture("wm_size_physical.txt"))
        self.assertEqual((plain["width"], plain["height"]), (1080, 2400))
        self.assertIsNone(plain["override_width"])
        override = deviceinfo.parse_wm_size(fixture("wm_size_override.txt"))
        self.assertEqual((override["physical_width"], override["physical_height"]), (1080, 2400))
        self.assertEqual((override["override_width"], override["override_height"]), (1080, 2160))
        self.assertEqual((override["width"], override["height"]), (1080, 2160))

    def test_wm_density_with_and_without_override(self) -> None:
        plain = deviceinfo.parse_wm_density(fixture("wm_density_physical.txt"))
        self.assertEqual(plain["density"], 440)
        self.assertIsNone(plain["override_density"])
        override = deviceinfo.parse_wm_density(fixture("wm_density_override.txt"))
        self.assertEqual(override["physical_density"], 440)
        self.assertEqual(override["density"], 420)

    def test_orientation_from_input_and_window(self) -> None:
        self.assertEqual(
            deviceinfo.parse_orientation(fixture("dumpsys_input.txt")), "landscape"
        )
        self.assertEqual(
            deviceinfo.parse_orientation(fixture("dumpsys_window.txt")), "landscape"
        )
        self.assertIsNone(deviceinfo.parse_orientation("sin datos"))

    def test_battery_charging_and_discharging(self) -> None:
        charging = deviceinfo.parse_battery(fixture("dumpsys_battery_charging.txt"))
        self.assertEqual(charging["level"], 78)
        self.assertEqual(charging["status"], "charging")
        self.assertTrue(charging["charging"])
        self.assertEqual(charging["temperature"], 31.2)
        self.assertEqual(charging["voltage"], 4210)
        discharging = deviceinfo.parse_battery(fixture("dumpsys_battery_discharging.txt"))
        self.assertEqual(discharging["status"], "discharging")
        self.assertFalse(discharging["charging"])
        self.assertEqual(discharging["level"], 41)

    def test_storage_and_memory(self) -> None:
        disk = deviceinfo.parse_df(fixture("df_data.txt"))
        self.assertEqual(disk["data_total_mb"], 112640.0)
        self.assertEqual(disk["data_free_mb"], 65536.4)
        memory = deviceinfo.parse_meminfo(fixture("meminfo.txt"))
        self.assertEqual(memory["mem_total_mb"], 7541.5)
        self.assertEqual(memory["mem_available_mb"], 3108.6)

    def test_package_present_and_absent(self) -> None:
        present = deviceinfo.parse_package(fixture("dumpsys_package.txt"), "com.example.demo")
        self.assertTrue(present["installed"])
        self.assertEqual(present["versionName"], "0.5.11")
        self.assertEqual(present["versionCode"], "26")
        self.assertEqual(present["minSdk"], 24)
        self.assertEqual(present["targetSdk"], 34)
        self.assertTrue(present["debuggable"])
        self.assertEqual(present["first_install"], "2026-10-02 09:14:51")
        absent = deviceinfo.parse_package(fixture("dumpsys_package_absent.txt"), "com.example.demo")
        self.assertFalse(absent["installed"])
        self.assertIsNone(absent["versionName"])

    def test_environment_parsers(self) -> None:
        self.assertTrue(deviceinfo.parse_power(fixture("dumpsys_power.txt"))["screen_on"])
        self.assertEqual(
            deviceinfo.parse_foreground(fixture("dumpsys_activity.txt")),
            "com.example.demo/.MainActivity",
        )
        self.assertEqual(
            deviceinfo.parse_refresh_rate(fixture("dumpsys_display.txt")), 60.0
        )
        self.assertEqual(deviceinfo.parse_adb_version(fixture("adb_version.txt")), "1.0.41")
        self.assertEqual(deviceinfo.parse_navigation_mode("2"), "gesture")
        self.assertIsNone(deviceinfo.parse_navigation_mode("null"))


class CollectTest(unittest.TestCase):
    def _project(self, maestro: bool = True) -> tuple[project_module.Project, Path]:
        temp = tempfile.TemporaryDirectory(prefix="qa-deviceinfo-")
        self.addCleanup(temp.cleanup)
        root = Path(temp.name) / "proyecto"
        make_project(root)
        tools = root / "bin"
        tools.mkdir()
        adb = tools / "adb"
        shutil.copy(FIXTURE_DIR / "fake_adb.py", adb)
        adb.chmod(0o755)
        config = json.loads((root / "project.json").read_text(encoding="utf-8"))
        config["adb"] = {"binary": str(adb)}
        config["package"] = "com.example.demo"
        config["devices"] = [{"serial": "DEMO000000000001", "label": "Equipo ficticio"}]
        if maestro:
            script = tools / "maestro"
            script.write_text("#!/usr/bin/env python3\nprint('2.0.0-fake')\n", encoding="utf-8")
            script.chmod(0o755)
            config["maestro"] = {"binary": str(script)}
        config["deviceInfo"] = {"snapshot": "device-info.json", "cache_ttl_s": 300}
        (root / "project.json").write_text(json.dumps(config), encoding="utf-8")
        return project_module.load_project(root), root

    def _env(self, **values: str):
        base = {
            "FAKE_DEVICE_FIXTURES": str(FIXTURE_DIR),
            "FAKE_DEVICE_MODE": "device",
        }
        base.update(values)
        return mock.patch.dict(os.environ, base)

    def test_collect_reports_every_section(self) -> None:
        project, _root = self._project()
        with self._env():
            payload = deviceinfo.collect(project)
        info = payload["info"]
        self.assertEqual(payload["project"], "tmp-project")
        self.assertTrue(payload["collected_at"].endswith("Z"))
        self.assertEqual(info["connection"]["state"], "device")
        self.assertEqual(info["connection"]["transport"], "usb")
        self.assertEqual(info["connection"]["transport_id"], "3")
        self.assertEqual(info["identity"]["manufacturer"], "DemoPhone")
        self.assertEqual(info["identity"]["android_release"], "14")
        self.assertEqual(info["identity"]["sdk"], 34)
        self.assertEqual(info["identity"]["cpu_cores"], 8)
        self.assertEqual(info["identity"]["locale"], "es-MX")
        self.assertEqual(info["identity"]["timezone"], "America/Mexico_City")
        display = info["display"]
        self.assertEqual((display["width"], display["height"]), (1080, 2400))
        self.assertEqual(display["density"], 440)
        self.assertEqual(display["orientation"], "landscape")
        self.assertEqual(display["dp_width"], 392.7)
        self.assertEqual(display["dp_height"], 872.7)
        self.assertEqual(display["nav_mode"], "gesture")
        self.assertEqual(display["font_scale"], 1.0)
        self.assertEqual(display["display_refresh_rate"], 60.0)
        self.assertEqual(info["battery"]["level"], 78)
        self.assertTrue(info["battery"]["charging"])
        self.assertEqual(info["storage"]["data_total_mb"], 112640.0)
        self.assertEqual(info["storage"]["mem_total_mb"], 7541.5)
        self.assertTrue(info["app"]["installed"])
        self.assertEqual(info["app"]["versionName"], "0.5.11")
        self.assertEqual(info["app"]["targetSdk"], 34)
        self.assertTrue(info["environment"]["screen_on"])
        self.assertTrue(info["environment"]["stay_awake"])
        self.assertEqual(info["environment"]["window_animation_scale"], 0.0)
        self.assertFalse(info["environment"]["heads_up_enabled"])
        self.assertEqual(
            info["environment"]["foreground_activity"], "com.example.demo/.MainActivity"
        )
        self.assertEqual(info["tools"]["adb_version"], "1.0.41")
        self.assertTrue(info["tools"]["maestro_present"])
        self.assertEqual(info["tools"]["maestro_version"], "2.0.0-fake")
        self.assertIsNone(info["tools"]["java_home"])
        serialized = json.dumps(payload)
        self.assertNotIn(str(project.root), serialized)
        self.assertEqual(payload["warnings"], [])

    def test_collect_uses_overrides(self) -> None:
        project, _root = self._project()
        with self._env(FAKE_DEVICE_SIZE_OVERRIDE="1", FAKE_DEVICE_DENSITY_OVERRIDE="1"):
            payload = deviceinfo.collect(project)
        display = payload["info"]["display"]
        self.assertEqual((display["physical_width"], display["physical_height"]), (1080, 2400))
        self.assertEqual((display["override_width"], display["override_height"]), (1080, 2160))
        self.assertEqual(display["physical_density"], 440)
        self.assertEqual(display["override_density"], 420)
        self.assertEqual(display["density"], 420)
        self.assertEqual(display["dp_width"], 411.4)

    def test_collect_orientation_from_window_when_input_fails(self) -> None:
        project, _root = self._project()
        with self._env(FAKE_DEVICE_WINDOW_ONLY="1"):
            payload = deviceinfo.collect(project)
        self.assertEqual(payload["info"]["display"]["orientation"], "landscape")
        self.assertTrue(
            any("dumpsys input" in warning["command"] for warning in payload["warnings"])
        )

    def test_collect_absent_device_keeps_sections_none(self) -> None:
        project, _root = self._project()
        with self._env(FAKE_DEVICE_MODE="absent"):
            payload = deviceinfo.collect(project)
        connection = payload["info"]["connection"]
        self.assertEqual(connection["serial"], "DEMO000000000001")
        self.assertIsNone(connection["state"])
        for section in deviceinfo.SECTIONS:
            if section in ("connection", "tools"):
                continue
            self.assertIsNone(payload["info"][section], section)
        self.assertIsNotNone(payload["info"]["tools"])
        self.assertTrue(payload["warnings"])

    def test_collect_unauthorized_device(self) -> None:
        project, _root = self._project()
        with self._env(FAKE_DEVICE_MODE="unauthorized"):
            payload = deviceinfo.collect(project, "DEMO000000000001")
        self.assertEqual(payload["info"]["connection"]["state"], "unauthorized")
        self.assertIsNone(payload["info"]["identity"])
        self.assertEqual(payload["info"]["battery"], None)

    def test_collect_offline_device(self) -> None:
        project, _root = self._project()
        with self._env(FAKE_DEVICE_MODE="offline"):
            payload = deviceinfo.collect(project, "DEMO000000000001")
        self.assertEqual(payload["info"]["connection"]["state"], "offline")
        self.assertIsNone(payload["info"]["display"])
        self.assertIsNone(payload["info"]["storage"])

    def test_collect_missing_adb(self) -> None:
        project, _root = self._project()
        with mock.patch.object(device_module, "adb_binary", return_value="/no/existe/adb"):
            payload = deviceinfo.collect(project)
        self.assertIsNone(payload["info"]["connection"])
        self.assertIsNone(payload["info"]["identity"])
        self.assertIsNone(payload["info"]["tools"]["adb_version"])
        self.assertGreaterEqual(len(payload["warnings"]), 2)

    def test_collect_command_timeout(self) -> None:
        project, _root = self._project()
        with self._env(FAKE_DEVICE_SLOW="wm"):
            payload = deviceinfo.collect(project, timeout=0.2)
        self.assertIsNone(payload["info"]["display"])
        commands = [warning["command"] for warning in payload["warnings"]]
        self.assertIn("adb shell wm size", commands)
        self.assertTrue(
            any("codigo 124" in warning["error"] for warning in payload["warnings"])
        )

    def test_package_absent_is_reported(self) -> None:
        project, root = self._project()
        config = json.loads((root / "project.json").read_text(encoding="utf-8"))
        config["package"] = "com.ausente.app"
        (root / "project.json").write_text(json.dumps(config), encoding="utf-8")
        project = project_module.load_project(root)
        with self._env():
            payload = deviceinfo.collect(project)
        self.assertFalse(payload["info"]["app"]["installed"])
        self.assertIsNone(payload["info"]["app"]["versionName"])

    def test_snapshot_roundtrip_and_cache_ttl(self) -> None:
        project, root = self._project()
        with self._env():
            payload = deviceinfo.collect(project)
        path = deviceinfo.save_snapshot(project, payload)
        self.assertEqual(path, root / "device-info.json")
        loaded = deviceinfo.load_snapshot(project)
        self.assertEqual(loaded["info"]["display"]["width"], 1080)
        self.assertTrue(deviceinfo.is_fresh(loaded, 300))
        self.assertFalse(deviceinfo.is_fresh(loaded, -1))
        old = dict(loaded)
        old["collected_at"] = (
            datetime.now(timezone.utc) - timedelta(seconds=900)
        ).replace(microsecond=0).isoformat().replace("+00:00", "Z")
        path.write_text(json.dumps(old), encoding="utf-8")
        self.assertFalse(deviceinfo.is_fresh(deviceinfo.load_snapshot(project), 300))
        self.assertGreaterEqual(deviceinfo.age_seconds(old), 899)

    def test_screen_env_and_merge_preserves_user_values(self) -> None:
        project, root = self._project()
        with self._env():
            payload = deviceinfo.collect(project)
        deviceinfo.save_snapshot(project, payload)
        env = deviceinfo.screen_env(payload["info"])
        self.assertEqual(
            env,
            {
                "DEVICE_SCREEN_WIDTH": "1080",
                "DEVICE_SCREEN_HEIGHT": "2400",
                "DEVICE_DENSITY_DPI": "440",
                "DEVICE_DP_WIDTH": "392.7",
                "DEVICE_DP_HEIGHT": "872.7",
                "DEVICE_ORIENTATION": "landscape",
            },
        )
        cases = [
            {
                "id": "TMP-01",
                "module": "demo",
                "flow": "cases/demo/TMP-01.yaml",
                "env": {"DEVICE_SCREEN_WIDTH": "999", "USER_VALUE": "x"},
            }
        ]
        merged = deviceinfo.merge_env(cases, env)
        self.assertEqual(merged[0]["env"]["DEVICE_SCREEN_WIDTH"], "999")
        self.assertEqual(merged[0]["env"]["USER_VALUE"], "x")
        self.assertEqual(merged[0]["env"]["DEVICE_DP_HEIGHT"], "872.7")
        self.assertEqual(cases[0]["env"], {"DEVICE_SCREEN_WIDTH": "999", "USER_VALUE": "x"})
        destination = root / "espacio"
        workspace_module.build_workspace(
            project, destination, merged, screenshots="never", step_timeout_ms=None
        )
        text = (destination / "cases" / "demo" / "TMP-01.yaml").read_text(encoding="utf-8")
        self.assertIn('DEVICE_SCREEN_WIDTH: "999"', text)
        self.assertIn('DEVICE_DP_WIDTH: "392.7"', text)
        self.assertIn('USER_VALUE: "x"', text)

    def test_workspace_merges_into_existing_env_header(self) -> None:
        project, root = self._project()
        flow = root / "functional" / "cases" / "demo" / "TMP-01.yaml"
        flow.write_text(
            'appId: com.example.tmp\nname: TMP-01 historico\nenv:\n  USER_VALUE: "1"\n---\n- launchApp\n',
            encoding="utf-8",
        )
        cases = [
            {
                "id": "TMP-01",
                "module": "demo",
                "flow": "cases/demo/TMP-01.yaml",
                "env": {"USER_VALUE": "1", "DEVICE_SCREEN_WIDTH": "1080", "DEVICE_ORIENTATION": "portrait"},
            }
        ]
        destination = root / "espacio-env"
        workspace_module.build_workspace(
            project, destination, cases, screenshots="never", step_timeout_ms=None
        )
        text = (destination / "cases" / "demo" / "TMP-01.yaml").read_text(encoding="utf-8")
        self.assertEqual(text.count("USER_VALUE:"), 1)
        self.assertIn('DEVICE_SCREEN_WIDTH: "1080"', text)
        self.assertIn('DEVICE_ORIENTATION: "portrait"', text)

    def test_screen_env_prefers_fresh_cache_without_device(self) -> None:
        project, _root = self._project()
        with self._env():
            payload = deviceinfo.collect(project)
        deviceinfo.save_snapshot(project, payload)
        with self._env(FAKE_DEVICE_MODE="absent"):
            result = deviceinfo.screen_env_for(project)
        self.assertEqual(result["source"], "cache")
        self.assertEqual(result["env"]["DEVICE_SCREEN_WIDTH"], "1080")
        self.assertEqual(result["warnings"], [])

    def test_screen_env_without_live_or_fresh_cache_is_empty(self) -> None:
        project, _root = self._project()
        with self._env(FAKE_DEVICE_MODE="absent"):
            result = deviceinfo.screen_env_for(project)
        self.assertEqual(result["env"], {})
        self.assertEqual(result["source"], "none")
        self.assertTrue(result["warnings"])

    def test_cli_live_save_and_cached(self) -> None:
        project, root = self._project()
        with self._env(), contextlib.redirect_stdout(io.StringIO()) as stdout:
            code = devicecli.main(project, ["info", "--json", "--save"])
        self.assertEqual(code, 0)
        payload = json.loads(stdout.getvalue())
        self.assertEqual(payload["info"]["connection"]["state"], "device")
        self.assertTrue((root / "device-info.json").is_file())
        with contextlib.redirect_stdout(io.StringIO()) as stdout:
            code = devicecli.main(project, ["info", "--cached", "--json"])
        self.assertEqual(code, 0)
        cached = json.loads(stdout.getvalue())
        self.assertEqual(cached["info"]["identity"]["brand"], "DemoPhone")
        with self._env(FAKE_DEVICE_MODE="absent"):
            with contextlib.redirect_stdout(io.StringIO()) as stdout:
                code = devicecli.main(project, ["info", "--json"])
        self.assertEqual(code, 0)
        fallback = json.loads(stdout.getvalue())
        self.assertEqual(fallback["info"]["connection"]["state"], "device")

    def test_cli_without_device_and_without_cache_returns_one(self) -> None:
        project, _root = self._project()
        with self._env(FAKE_DEVICE_MODE="absent"):
            with contextlib.redirect_stdout(io.StringIO()):
                code = devicecli.main(project, ["info", "--json"])
        self.assertEqual(code, 1)
        with contextlib.redirect_stdout(io.StringIO()):
            code = devicecli.main(project, ["info", "--cached"])
        self.assertEqual(code, 1)

    def test_cli_rejects_invalid_project(self) -> None:
        temp = tempfile.TemporaryDirectory(prefix="qa-deviceinfo-")
        self.addCleanup(temp.cleanup)
        missing = Path(temp.name) / "no-existe"
        with contextlib.redirect_stderr(io.StringIO()):
            code = cli.main(["--project", str(missing), "device", "info", "--json"])
        self.assertEqual(code, 2)


class ProjectConfigTest(unittest.TestCase):
    def test_device_info_defaults(self) -> None:
        temp = tempfile.TemporaryDirectory(prefix="qa-deviceinfo-")
        self.addCleanup(temp.cleanup)
        root = Path(temp.name) / "proyecto"
        make_project(root)
        project = project_module.load_project(root)
        self.assertEqual(project.device_info_snapshot, root / "device-info.json")
        self.assertEqual(project.device_info_ttl_s, 300)

    def test_device_info_explicit(self) -> None:
        temp = tempfile.TemporaryDirectory(prefix="qa-deviceinfo-")
        self.addCleanup(temp.cleanup)
        root = Path(temp.name) / "proyecto"
        make_project(root)
        config = json.loads((root / "project.json").read_text(encoding="utf-8"))
        config["deviceInfo"] = {"snapshot": "snap/estado.json", "cache_ttl_s": 45}
        (root / "project.json").write_text(json.dumps(config), encoding="utf-8")
        project = project_module.load_project(root)
        self.assertEqual(project.device_info_snapshot, root / "snap" / "estado.json")
        self.assertEqual(project.device_info_ttl_s, 45)


class AdbWifiUnitTest(unittest.TestCase):
    def test_endpoint_and_pairing_validation(self) -> None:
        self.assertEqual(
            adb_wifi.normalize_endpoint("192.0.2.45", default_port=5555),
            "192.0.2.45:5555",
        )
        self.assertEqual(
            adb_wifi.normalize_endpoint("192.0.2.45:41892", default_port=5555),
            "192.0.2.45:41892",
        )
        self.assertEqual(
            adb_wifi.normalize_endpoint("[fe80::1]:5555"),
            "[fe80::1]:5555",
        )
        with self.assertRaises(adb_wifi.AdbWifiError):
            adb_wifi.normalize_endpoint("192.0.2.45", default_port=None)
        with self.assertRaises(adb_wifi.AdbWifiError):
            adb_wifi.validate_serial("-s")
        self.assertEqual(adb_wifi.validate_pairing_code("482 910"), "482910")
        with self.assertRaises(adb_wifi.AdbWifiError):
            adb_wifi.validate_pairing_code("12345")

    def test_mdns_wlan_and_tls_transport_parsers(self) -> None:
        mdns_raw = (
            "List of discovered mdns services\n"
            "adb-DEMO000000000001-abc\t_adb-tls-pairing._tcp.\t192.0.2.45:37123\n"
            "adb-DEMO000000000001-abc\t_adb-tls-connect._tcp.\t192.0.2.45:41892\n"
        )
        parsed = adb_wifi.parse_mdns_services(mdns_raw)
        self.assertEqual(len(parsed), 2)
        self.assertEqual(parsed[0]["kind"], "pairing")
        self.assertEqual(parsed[1]["kind"], "connect")
        self.assertEqual(
            deviceinfo.serial_transport("adb-DEMO000000000001-abc._adb-tls-connect._tcp"),
            "tcpip",
        )
        ip_out = "3: wlan0: <UP>\n    inet 192.0.2.88/24 brd 192.0.2.255 scope global wlan0\n"
        self.assertEqual(adb_wifi.parse_wlan_ip(ip_out), "192.0.2.88")


if __name__ == "__main__":
    unittest.main()
