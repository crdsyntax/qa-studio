"""Destinos multiplataforma en la API del Studio."""

from __future__ import annotations

import time
import unittest

from _support import FIXTURE_SOURCE, StudioHarness

WEB_SOURCE = FIXTURE_SOURCE.parent / "_fixture-web"
PROJECT = "_fixture-web"


class WebTargetTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.harness = StudioHarness(source=WEB_SOURCE, project_name=PROJECT).start()

    def tearDown(self) -> None:
        self.harness.stop()

    def wait_job(self, job_id: str, timeout: float = 20.0) -> dict:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            status, _headers, payload = self.harness.get(f"/api/jobs/{job_id}")
            self.assertEqual(status, 200)
            if payload["state"] in ("done", "failed"):
                return payload
            time.sleep(0.1)
        self.fail("el trabajo no termino")

    def test_project_summary_exposes_targets_and_platforms(self) -> None:
        status, _headers, payload = self.harness.get("/api/projects")
        self.assertEqual(status, 200)
        project = next(item for item in payload["projects"] if item["id"] == PROJECT)
        self.assertEqual(project["platforms"], ["android", "web"])
        self.assertEqual([target["id"] for target in project["targets"]], ["android", "web"])
        self.assertEqual(project["targets"][1]["baseUrl"], "http://127.0.0.1:9")
        self.assertEqual([device["serial"] for device in project["devices"]], ["FIXTURE-ANDROID-01"])

    def test_web_probe_does_not_require_adb(self) -> None:
        status, _headers, payload = self.harness.get(
            f"/api/projects/{PROJECT}/device?target=web"
        )
        self.assertEqual(status, 200)
        device = payload["device"]
        self.assertEqual(device["platform"], "web")
        self.assertTrue(device["available"])
        self.assertEqual(device["url"], "http://127.0.0.1:9")

    def test_web_device_info_reports_target_sections(self) -> None:
        status, _headers, payload = self.harness.get(
            f"/api/projects/{PROJECT}/device/info?target=web"
        )
        self.assertEqual(status, 200)
        self.assertEqual(payload["platform"], "web")
        self.assertEqual(payload["target"], "web")
        self.assertEqual(payload["source"], "target")
        self.assertTrue(payload["info"]["tools"]["maestro_present"])
        self.assertEqual(payload["browser"], "chromium")

    def test_unknown_target_is_rejected(self) -> None:
        status, _headers, payload = self.harness.post(
            f"/api/projects/{PROJECT}/runs", {"target": "navegador", "dry_run": True}
        )
        self.assertEqual(status, 400)
        self.assertEqual(payload["error"]["field"], "target")

    def test_web_snapshot_is_not_applicable(self) -> None:
        status, _headers, payload = self.harness.post(
            f"/api/projects/{PROJECT}/device/snapshot", {"target": "web"}
        )
        self.assertEqual(status, 409)
        self.assertEqual(payload["error"]["code"], "device")

    def test_web_dry_run_is_accepted_without_adb(self) -> None:
        status, _headers, payload = self.harness.post(
            f"/api/projects/{PROJECT}/runs",
            {"target": "web", "tier": "smoke", "dry_run": True},
        )
        self.assertEqual(status, 202)
        self.assertEqual(payload["job"]["target"], "web")
        self.assertEqual(payload["job"]["platform"], "web")

    def test_web_run_executes_and_publishes_history(self) -> None:
        status, _headers, payload = self.harness.post(
            f"/api/projects/{PROJECT}/runs",
            {"target": "web", "tier": "smoke", "screenshots": "never"},
        )
        self.assertEqual(status, 202)
        job = self.wait_job(payload["job"]["id"])
        self.assertEqual(job["state"], "done", job.get("error"))
        self.assertEqual(job["exit_code"], 0)
        status, _headers, runs = self.harness.get(f"/api/projects/{PROJECT}/runs")
        self.assertEqual(status, 200)
        self.assertTrue(runs["runs"])
        latest = runs["runs"][0]
        self.assertEqual(latest["platform"], "web")
        self.assertEqual(latest["target"], "web")


class AndroidTargetGateTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.harness = StudioHarness(
            source=WEB_SOURCE, project_name=PROJECT, adb_mode="absent"
        ).start()

    def tearDown(self) -> None:
        self.harness.stop()

    def test_android_target_is_blocked_without_device(self) -> None:
        status, _headers, payload = self.harness.post(
            f"/api/projects/{PROJECT}/runs", {"target": "android", "tier": "smoke"}
        )
        self.assertEqual(status, 409)
        self.assertEqual(payload["error"]["code"], "device")

    def test_web_target_still_runs_without_adb(self) -> None:
        status, _headers, payload = self.harness.post(
            f"/api/projects/{PROJECT}/runs",
            {"target": "web", "tier": "smoke", "dry_run": True},
        )
        self.assertEqual(status, 202)


if __name__ == "__main__":
    unittest.main()
