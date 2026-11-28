"""Corridas simuladas, cola por dispositivo e historial normalizado."""

from __future__ import annotations

import json
import os
import unittest
from pathlib import Path

from _support import StudioHarness

LEGACY_RUN = {
    "run_id": "functional-20260101-0000",
    "started_at": "2026-01-01T00:00:00Z",
    "finished_at": "2026-01-01T00:05:00Z",
    "duration_s": 10.0,
    "device": {"model": "Fixture Phone", "android": "14"},
    "summary": {},
    "cases": [
        {
            "id": "FIX-01",
            "module": "demo",
            "automation": "auto",
            "status": "pass",
            "duration_s": 1.0,
            "artifacts": ["raw/FIX-01/case.log"],
        },
        {
            "id": "FIX-02",
            "module": "demo",
            "automation": "auto",
            "status": "pass_flaky",
            "duration_s": 2.0,
        },
        {
            "id": "FIX-03",
            "module": "demo",
            "automation": "auto",
            "status": "fail",
            "duration_s": 3.0,
            "failure": {"step": "tap", "message": "elemento no visible"},
        },
        {
            "id": "FIX-04",
            "module": "demo",
            "automation": "auto",
            "status": "blocked",
            "duration_s": 4.0,
            "reason": "sesion expirada",
        },
        {
            "id": "FIX-05",
            "module": "demo",
            "automation": "manual",
            "status": "manual",
            "duration_s": 0.0,
        },
        {
            "id": "FIX-06",
            "module": "demo",
            "automation": "not_implemented",
            "status": "not_implemented",
            "duration_s": 0.0,
        },
    ],
    "quarantined_cases": [
        {"id": "FIX-07", "title": "Caso inestable", "module": "demo", "reason": "inestable"}
    ],
}


class RunApiTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.harness = StudioHarness().start()

    def tearDown(self) -> None:
        self.harness.stop()

    def _submit(self, body: dict) -> dict:
        status, _headers, payload = self.harness.post("/api/projects/_fixture/runs", body)
        self.assertEqual(status, 202, payload)
        return payload

    def test_dry_run_does_not_publish(self) -> None:
        payload = self._submit({"tier": "smoke", "dry_run": True})
        self.assertEqual([case["id"] for case in payload["selection"]["cases"]], ["FIX-01"])
        self.assertEqual(payload["job"]["cases"][0]["status"], "planned")
        job = self.harness.wait_job(payload["job"]["id"])
        self.assertEqual(job["state"], "done")
        self.assertEqual(job["exit_code"], 0)
        self.assertEqual(job["run_name"], "")
        self.assertEqual(job["cases"][0]["status"], "planned")
        status, _headers, history = self.harness.get("/api/projects/_fixture/runs")
        self.assertEqual(status, 200)
        self.assertEqual(history["runs"], [])
        self.assertFalse(any(self.harness.output_root().glob("functional-*")))

    def test_simulated_run_reaches_history(self) -> None:
        payload = self._submit(
            {
                "tier": "smoke",
                "dry_run": False,
                "screenshots": "never",
                "mode": "batch",
            }
        )
        job = self.harness.wait_job(payload["job"]["id"], timeout=40)
        self.assertEqual(job["state"], "done", job)
        self.assertEqual(job["exit_code"], 0)
        self.assertIsNotNone(job["summary"])
        self.assertEqual(job["summary"]["pass"], 1)
        self.assertEqual(job["summary"]["total"], 1)
        self.assertEqual(job["cases"][0]["id"], "FIX-01")
        self.assertEqual(job["cases"][0]["status"], "pass")
        self.assertIn("FIX-01", "\n".join(line["text"] for line in job["lines"]))
        self.assertTrue(job["run_name"].startswith("functional-"))

        status, _headers, history = self.harness.get("/api/projects/_fixture/runs")
        self.assertEqual(status, 200)
        self.assertEqual(len(history["runs"]), 1)
        run = history["runs"][0]
        self.assertEqual(run["name"], job["run_name"])
        self.assertEqual(run["summary"]["pass"], 1)
        self.assertEqual(run["summary"]["automated"], 1)
        self.assertEqual(run["durations"]["count"], 1)
        self.assertEqual(run["durations"]["mean_s"], 2.5)
        self.assertEqual(run["durations"]["median_s"], 2.5)
        self.assertEqual(run["durations"]["p95_s"], 2.5)
        self.assertEqual(run["duration_source"], "metrics.json")

        status, _headers, detail = self.harness.get(
            f"/api/projects/_fixture/runs/{run['name']}"
        )
        self.assertEqual(status, 200)
        self.assertEqual(detail["run"]["cases"][0]["id"], "FIX-01")
        self.assertTrue(detail["run"]["report_exists"])
        status, headers, report = self.harness.get(
            f"/api/projects/_fixture/runs/{run['name']}/file?path=report.md"
        )
        self.assertEqual(status, 200)
        self.assertIn("text/markdown", headers.get("Content-Type", ""))
        self.assertIn(b"Pruebas funcionales del proyecto ficticio", report)

    def test_failed_run_publishes_results(self) -> None:
        os.environ["FAKE_MAESTRO_FAIL"] = "1"
        payload = self._submit(
            {"tier": "smoke", "dry_run": False, "screenshots": "never"}
        )
        job = self.harness.wait_job(payload["job"]["id"], timeout=60)
        self.assertEqual(job["state"], "failed")
        self.assertEqual(job["exit_code"], 1)
        self.assertTrue(job["run_name"].startswith("functional-"))
        self.assertEqual(job["summary"]["fail"], 1)
        self.assertEqual(job["cases"][0]["status"], "fail")
        status, _headers, history = self.harness.get("/api/projects/_fixture/runs")
        self.assertEqual(status, 200)
        self.assertEqual(len(history["runs"]), 1)
        self.assertEqual(history["runs"][0]["summary"]["fail"], 1)
        self.assertEqual(history["runs"][0]["durations"]["count"], 1)
        self.assertGreater(history["runs"][0]["durations"]["mean_s"], 0.0)

    def test_runs_are_serialized_per_device(self) -> None:
        os.environ["FAKE_MAESTRO_DELAY"] = "0.8"
        first = self._submit({"tier": "smoke", "dry_run": False, "screenshots": "never"})
        second = self._submit({"tier": "smoke", "dry_run": False, "screenshots": "never"})
        status, _headers, snapshot = self.harness.get(f"/api/jobs/{second['job']['id']}")
        self.assertEqual(status, 200)
        self.assertEqual(snapshot["state"], "queued", snapshot)
        self.assertEqual(snapshot["position"], 1)
        first_done = self.harness.wait_job(first["job"]["id"], timeout=40)
        second_done = self.harness.wait_job(second["job"]["id"], timeout=40)
        self.assertEqual(first_done["state"], "done")
        self.assertEqual(second_done["state"], "done")
        status, _headers, history = self.harness.get("/api/projects/_fixture/runs")
        self.assertEqual(len(history["runs"]), 2)
        self.assertNotEqual(history["runs"][0]["name"], history["runs"][1]["name"])

    def test_unknown_job_is_rejected(self) -> None:
        status, _headers, payload = self.harness.get("/api/jobs/inexistente")
        self.assertEqual(status, 404)
        self.assertEqual(payload["error"]["code"], "job")
        status, _headers, _payload = self.harness.get("/api/projects/_fixture/runs?limit=0")
        self.assertEqual(status, 400)


class LegacyHistoryTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.harness = StudioHarness().start()
        self.run_dir = self.harness.output_root() / "functional-20260101-0000-legacy"
        (self.run_dir / "raw" / "FIX-01").mkdir(parents=True)
        (self.run_dir / "results.json").write_text(
            json.dumps(LEGACY_RUN, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        (self.run_dir / "raw" / "FIX-01" / "case.log").write_text(
            "fallo simulado\n", encoding="utf-8"
        )
        (self.run_dir / "report.md").write_text("# Reporte legado\n", encoding="utf-8")

    def tearDown(self) -> None:
        self.harness.stop()

    def test_history_without_metrics_json(self) -> None:
        status, _headers, payload = self.harness.get("/api/projects/_fixture/runs")
        self.assertEqual(status, 200)
        self.assertEqual(len(payload["runs"]), 1)
        run = payload["runs"][0]
        summary = run["summary"]
        self.assertEqual(summary["total"], 6)
        self.assertEqual(summary["pass"], 1)
        self.assertEqual(summary["pass_flaky"], 1)
        self.assertEqual(summary["fail"], 1)
        self.assertEqual(summary["blocked"], 1)
        self.assertEqual(summary["manual"], 1)
        self.assertEqual(summary["not_implemented"], 1)
        self.assertEqual(summary["quarantined"], 1)
        self.assertEqual(summary["pass_rate_pct"], 50.0)
        self.assertEqual(run["durations"]["count"], 4)
        self.assertEqual(run["durations"]["mean_s"], 2.5)
        self.assertEqual(run["durations"]["median_s"], 2.5)
        self.assertEqual(run["durations"]["p95_s"], 3.8)
        self.assertEqual(run["duration_source"], "results.json")
        self.assertEqual(run["total_s"], 10.0)

    def test_history_detail_and_evidence(self) -> None:
        status, _headers, payload = self.harness.get(
            "/api/projects/_fixture/runs/functional-20260101-0000-legacy"
        )
        self.assertEqual(status, 200)
        run = payload["run"]
        self.assertEqual(len(run["cases"]), 6)
        failed = next(case for case in run["cases"] if case["id"] == "FIX-03")
        self.assertEqual(failed["failure"]["message"], "elemento no visible")
        self.assertEqual(run["quarantined_cases"][0]["id"], "FIX-07")
        status, headers, body = self.harness.get(
            "/api/projects/_fixture/runs/functional-20260101-0000-legacy/file?path=raw/FIX-01/case.log"
        )
        self.assertEqual(status, 200)
        self.assertIn("text/plain", headers.get("Content-Type", ""))
        self.assertIn(b"fallo simulado", body)
        for evil in ("../project.json", "..%2Fproject.json", "/etc/passwd", "raw/../../project.json"):
            status, _headers, _body = self.harness.get(
                "/api/projects/_fixture/runs/functional-20260101-0000-legacy/file?path=" + evil
            )
            self.assertIn(status, (400, 404), evil)


if __name__ == "__main__":
    unittest.main()
