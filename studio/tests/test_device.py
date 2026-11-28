"""Endpoints y pantalla de dispositivo del Studio con adb falso."""

from __future__ import annotations

import json
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from _support import StudioHarness


def snapshot_payload(collected_at: str) -> dict:
    return {
        "collected_at": collected_at,
        "project": "_fixture",
        "info": {
            "connection": {
                "serial": "FIXTURE-ANDROID-01",
                "state": "device",
                "transport": "usb",
                "model": "Fixture Phone",
                "product": "Fixture_Phone",
                "transport_id": "2",
            },
            "identity": {
                "manufacturer": "Fixture",
                "model": "Fixture Phone",
                "brand": "Fixture",
                "device": "fixture",
                "android_release": "14",
                "sdk": 34,
                "build_id": "FIXTURE.240101.001",
                "abi": "arm64-v8a",
                "cpu_cores": 8,
                "locale": "es-MX",
                "timezone": "America/Mexico_City",
            },
            "display": {
                "physical_width": 1080,
                "physical_height": 2400,
                "override_width": None,
                "override_height": None,
                "width": 1080,
                "height": 2400,
                "physical_density": 440,
                "override_density": None,
                "density": 440,
                "orientation": "portrait",
                "dp_width": 392.7,
                "dp_height": 872.7,
                "nav_mode": "gesture",
                "font_scale": 1.0,
                "display_refresh_rate": 60.0,
            },
            "battery": {
                "level": 41,
                "status": "discharging",
                "temperature": 29.8,
                "voltage": 3875,
                "charging": False,
            },
            "storage": {
                "data_total_mb": 112640.0,
                "data_free_mb": 65536.4,
                "mem_total_mb": 7541.5,
                "mem_available_mb": 3108.6,
            },
            "app": {
                "installed": True,
                "versionName": "0.5.11",
                "versionCode": "26",
                "minSdk": 24,
                "targetSdk": 34,
                "debuggable": True,
                "first_install": "2026-10-02 09:14:51",
                "last_update": "2026-11-16 18:02:07",
            },
            "environment": {
                "screen_on": True,
                "stay_awake": True,
                "window_animation_scale": 0.0,
                "transition_animation_scale": 0.0,
                "animator_duration_scale": 0.0,
                "heads_up_enabled": False,
                "foreground_activity": "com.example.fixture/.MainActivity",
            },
            "tools": {
                "adb_version": "1.0.41",
                "maestro_present": True,
                "maestro_version": "2.0.0-fake",
                "java_home": None,
            },
        },
        "warnings": [],
    }


def iso(moment: datetime) -> str:
    return moment.replace(microsecond=0).isoformat().replace("+00:00", "Z")


class DeviceInfoApiTest(unittest.TestCase):
    def setUp(self) -> None:
        self.harness = StudioHarness().start()

    def tearDown(self) -> None:
        self.harness.stop()

    def _snapshot_path(self) -> Path:
        return self.harness.projects_root / "_fixture" / "device-info.json"

    def test_live_info_has_all_sections(self) -> None:
        status, _headers, payload = self.harness.get(
            "/api/projects/_fixture/device/info?refresh=1"
        )
        self.assertEqual(status, 200, payload)
        self.assertTrue(payload["available"])
        self.assertEqual(payload["source"], "live")
        self.assertIsNotNone(payload["collected_at"])
        info = payload["info"]
        self.assertEqual(info["connection"]["state"], "device")
        self.assertEqual(info["identity"]["model"], "Fixture Phone")
        self.assertEqual(info["identity"]["sdk"], 34)
        self.assertEqual(info["display"]["width"], 1080)
        self.assertEqual(info["display"]["dp_width"], 392.7)
        self.assertEqual(info["battery"]["level"], 78)
        self.assertTrue(info["battery"]["charging"])
        self.assertTrue(info["app"]["installed"])
        self.assertEqual(info["app"]["versionName"], "1.0.0-fixture")
        self.assertTrue(info["environment"]["screen_on"])
        self.assertEqual(info["tools"]["adb_version"], "1.0.41")
        self.assertTrue(info["tools"]["maestro_present"])
        self.assertEqual(payload["warnings"], [])
        serialized = json.dumps(payload)
        self.assertNotIn(str(self.harness.bin), serialized)
        self.assertNotIn("device-info.json.tmp", serialized)

    def test_info_validation_and_legacy_probe(self) -> None:
        status, _headers, payload = self.harness.get(
            "/api/projects/_fixture/device/info?refresh=2"
        )
        self.assertEqual(status, 400)
        self.assertEqual(payload["error"]["field"], "refresh")
        status, _headers, payload = self.harness.get("/api/projects/_fixture/device")
        self.assertEqual(status, 200)
        self.assertTrue(payload["device"]["available"])

    def test_snapshot_then_cache_and_stale_refresh(self) -> None:
        status, _headers, payload = self.harness.post(
            "/api/projects/_fixture/device/snapshot", {}
        )
        self.assertEqual(status, 200, payload)
        self.assertTrue(payload["saved"])
        self.assertEqual(payload["path"], "device-info.json")
        self.assertTrue(self._snapshot_path().is_file())
        status, _headers, cached = self.harness.get(
            "/api/projects/_fixture/device/info?refresh=0"
        )
        self.assertEqual(status, 200)
        self.assertEqual(cached["source"], "cache")
        self.assertLess(cached["age_s"], 60)
        self.assertEqual(cached["info"]["identity"]["brand"], "Fixture")
        data = json.loads(self._snapshot_path().read_text(encoding="utf-8"))
        self.assertEqual(set(data), {"collected_at", "project", "info", "warnings"})
        old = dict(data)
        old["collected_at"] = iso(datetime.now(timezone.utc) - timedelta(seconds=3600))
        self._snapshot_path().write_text(json.dumps(old), encoding="utf-8")
        status, _headers, refreshed = self.harness.get(
            "/api/projects/_fixture/device/info?refresh=0"
        )
        self.assertEqual(status, 200)
        self.assertEqual(refreshed["source"], "live")


class DeviceDisconnectedTest(unittest.TestCase):
    def setUp(self) -> None:
        self.harness = StudioHarness(adb_mode="absent").start()

    def tearDown(self) -> None:
        self.harness.stop()

    def _snapshot_path(self) -> Path:
        return self.harness.projects_root / "_fixture" / "device-info.json"

    def test_without_device_and_without_cache(self) -> None:
        status, _headers, payload = self.harness.get(
            "/api/projects/_fixture/device/info?refresh=1"
        )
        self.assertEqual(status, 200)
        self.assertFalse(payload["available"])
        self.assertEqual(payload["source"], "none")
        self.assertIsNone(payload["collected_at"])
        info = payload["info"]
        self.assertNotEqual(info["connection"]["state"], "device")
        for section in ("identity", "display", "battery", "storage", "app", "environment"):
            self.assertIsNone(info[section], section)
        self.assertTrue(payload["warnings"])

    def test_without_device_with_cache(self) -> None:
        collected = iso(datetime.now(timezone.utc) - timedelta(seconds=600))
        self._snapshot_path().write_text(
            json.dumps(snapshot_payload(collected)), encoding="utf-8"
        )
        status, _headers, payload = self.harness.get(
            "/api/projects/_fixture/device/info?refresh=1"
        )
        self.assertEqual(status, 200)
        self.assertFalse(payload["available"])
        self.assertEqual(payload["source"], "cache")
        self.assertGreaterEqual(payload["age_s"], 599)
        self.assertEqual(payload["info"]["display"]["density"], 440)
        self.assertTrue(payload["warnings"])

    def test_snapshot_requires_connected_device(self) -> None:
        status, _headers, payload = self.harness.post(
            "/api/projects/_fixture/device/snapshot", {}
        )
        self.assertEqual(status, 409)
        self.assertEqual(payload["error"]["code"], "device")
        self.assertFalse(self._snapshot_path().exists())

    def test_real_run_is_blocked_but_dry_run_allowed(self) -> None:
        status, _headers, payload = self.harness.post(
            "/api/projects/_fixture/runs", {"tier": "smoke", "dry_run": False}
        )
        self.assertEqual(status, 409)
        self.assertEqual(payload["error"]["code"], "device")
        status, _headers, payload = self.harness.post(
            "/api/projects/_fixture/runs", {"tier": "smoke", "dry_run": True}
        )
        self.assertEqual(status, 202, payload)


class DevicePageTest(unittest.TestCase):
    def setUp(self) -> None:
        self.harness = StudioHarness().start()

    def tearDown(self) -> None:
        self.harness.stop()

    def test_device_page_markup(self) -> None:
        status, _headers, body = self.harness.get("/device")
        self.assertEqual(status, 200)
        text = body.decode("utf-8") if isinstance(body, bytes) else body
        self.assertIn('data-view="device"', text)
        self.assertIn('id="view-device"', text)
        self.assertIn("Dispositivo", text)
        for action in ("device-refresh", "device-save", "device-copy"):
            self.assertIn(f'data-action="{action}"', text)
        self.assertIn('id="run-submit"', text)
        self.assertIn('id="device-info-cards"', text)
        self.assertIn('id="device-warnings"', text)

    def test_script_renders_device_and_blocks_real_run(self) -> None:
        status, _headers, script = self.harness.get("/app.js")
        self.assertEqual(status, 200)
        text = script.decode("utf-8")
        for symbol in (
            "loadDeviceInfo",
            "renderDeviceInfo",
            "saveDeviceSnapshot",
            "copyDeviceJson",
            "device-info-cards",
            "run-submit"
        ):
            self.assertIn(symbol, text)
        for label in (
            "Conexión",
            "Identidad",
            "Pantalla",
            "Batería",
            "Almacenamiento",
            "Entorno",
            "Herramientas"
        ):
            self.assertIn(label, text)
        self.assertIn("Dispositivo no detectado", text)
        self.assertIn("La ejecución real está bloqueada", text)


class AdbWifiWorkflowTest(unittest.TestCase):
    def setUp(self) -> None:
        # Inicia sin dispositivo USB conectado para verificar flujo completo por Depuracion Wi-Fi.
        self.harness = StudioHarness(adb_mode="absent").start()

    def tearDown(self) -> None:
        self.harness.stop()

    def test_wifi_pair_connect_run_and_disconnect(self) -> None:
        status, _h, adb_initial = self.harness.get("/api/projects/_fixture/device/adb")
        self.assertEqual(status, 200, adb_initial)
        self.assertTrue(adb_initial["adb_available"])
        self.assertTrue(adb_initial["mdns_available"])
        self.assertEqual(len(adb_initial["mdns"]), 2)

        # Rechaza codigo de vinculacion invalido y contrasena incorrecta
        bad_code_st, _h, _p = self.harness.post(
            "/api/projects/_fixture/device/pair",
            {"endpoint": "192.0.2.45:37123", "code": "abc"},
        )
        self.assertEqual(bad_code_st, 400)

        wrong_pin_st, _h, _p = self.harness.post(
            "/api/projects/_fixture/device/pair",
            {"endpoint": "192.0.2.45:37123", "code": "000000"},
        )
        self.assertEqual(wrong_pin_st, 422)

        # Vinculacion exitosa + conexion Wi-Fi inmediata
        pair_st, _h, pair_res = self.harness.post(
            "/api/projects/_fixture/device/pair",
            {
                "endpoint": "192.0.2.45:37123",
                "code": "482910",
                "connect_endpoint": "192.0.2.45:41892",
            },
        )
        self.assertEqual(pair_st, 200, pair_res)
        self.assertTrue(pair_res["paired"])
        self.assertTrue(pair_res["connection"]["connected"])

        # Aunque el USB declarado (FIXTURE-ANDROID-01) esta ausente, device/info detecta el equipo Wi-Fi
        info_st, _h, info_res = self.harness.get(
            "/api/projects/_fixture/device/info?refresh=1"
        )
        self.assertEqual(info_st, 200, info_res)
        self.assertTrue(info_res["available"])
        self.assertEqual(info_res["info"]["connection"]["serial"], "192.0.2.45:41892")
        self.assertEqual(info_res["info"]["connection"]["transport"], "tcpip")

        # Ejecuta una corrida real del proyecto sobre el dispositivo Wi-Fi (sin romper allowlist de runs)
        run_st, _h, run_res = self.harness.post(
            "/api/projects/_fixture/runs",
            {"tier": "smoke", "dry_run": False},
        )
        self.assertEqual(run_st, 202, run_res)
        finished = self.harness.wait_job(run_res["job"]["id"])
        self.assertEqual(finished["state"], "done", finished)

        # Seleccion explicita de dispositivo activo valida conexion real
        sel_st, _h, sel_res = self.harness.post(
            "/api/projects/_fixture/device/select",
            {"serial": "192.0.2.45:41892"},
        )
        self.assertEqual(sel_st, 200, sel_res)
        self.assertTrue(sel_res["selected"])
        bad_sel_st, _h, _ = self.harness.post(
            "/api/projects/_fixture/device/select",
            {"serial": "NO-CONECTADO"},
        )
        self.assertEqual(bad_sel_st, 409)

        # Guarda el endpoint Wi-Fi como predeterminado y luego desconecta
        def_st, _h, def_res = self.harness.post(
            "/api/projects/_fixture/device/default",
            {"serial": "192.0.2.45:41892", "label": "Fixture Wi-Fi"},
        )
        self.assertEqual(def_st, 200, def_res)
        self.assertEqual(def_res["adb"]["default_serial"], "192.0.2.45:41892")

        disc_st, _h, disc_res = self.harness.post(
            "/api/projects/_fixture/device/disconnect",
            {"endpoint": "192.0.2.45:41892"},
        )
        self.assertEqual(disc_st, 200, disc_res)
        self.assertTrue(disc_res["disconnected"])

    def test_usb_to_wifi_tcpip_switch(self) -> None:
        usb_harness = StudioHarness(adb_mode="connected").start()
        self.addCleanup(usb_harness.stop)
        st, _h, res = usb_harness.post(
            "/api/projects/_fixture/device/tcpip",
            {"serial": "FIXTURE-ANDROID-01", "port": 5555},
        )
        self.assertEqual(st, 200, res)
        self.assertTrue(res["tcpip_enabled"])
        self.assertEqual(res["endpoint"], "192.0.2.45:5555")
        self.assertTrue(res["connected"])


if __name__ == "__main__":
    unittest.main()
