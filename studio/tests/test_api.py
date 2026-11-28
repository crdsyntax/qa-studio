"""Pruebas de los endpoints de lectura y de las acciones delgadas del Studio."""

from __future__ import annotations

import json
import unittest
import urllib.error
import urllib.request

from _support import StudioHarness


class ApiTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.harness = StudioHarness().start()

    def tearDown(self) -> None:
        self.harness.stop()

    def test_health(self) -> None:
        status, headers, payload = self.harness.get("/api/health")
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        self.assertTrue(payload["engine"]["cli"])
        self.assertIn("CONTENT-SECURITY-POLICY", {key.upper() for key in headers})

    def test_projects_listing(self) -> None:
        status, _headers, payload = self.harness.get("/api/projects")
        self.assertEqual(status, 200)
        project = next(item for item in payload["projects"] if item["id"] == "_fixture")
        self.assertEqual(project["name"], "Proyecto ficticio")
        self.assertEqual(project["platform"], "android")
        self.assertEqual(project["package"], "com.example.fixture")
        self.assertEqual(project["devices"][0]["serial"], "FIXTURE-ANDROID-01")
        self.assertTrue(project["appRoot"]["exists"])
        self.assertEqual(project["appRoot"]["display"], ".")
        self.assertEqual(project["cases"]["total"], 2)
        self.assertEqual(project["cases"]["smoke"], 1)
        self.assertIsNone(project["lastRun"])
        self.assertEqual(project["config"], "_fixture/project.json")
        serialized = json.dumps(payload)
        self.assertNotIn(str(self.harness.root), serialized)
        self.assertNotIn("javaHome", serialized)
        self.assertNotIn("maestro", serialized)

    def test_project_detail(self) -> None:
        status, _headers, payload = self.harness.get("/api/projects/_fixture")
        self.assertEqual(status, 200)
        self.assertEqual(payload["project"]["id"], "_fixture")
        status, _headers, payload = self.harness.get("/api/projects/does-not-exist")
        self.assertEqual(status, 404)
        self.assertEqual(payload["error"]["code"], "project")

    def test_cases_listing_and_filters(self) -> None:
        status, _headers, payload = self.harness.get("/api/projects/_fixture/cases")
        self.assertEqual(status, 200)
        self.assertEqual(payload["total"], 2)
        self.assertEqual([case["id"] for case in payload["cases"]], ["FIX-01", "FIX-02"])
        self.assertEqual(payload["cases"][0]["source"], "yaml")

        for query, expected in (
            ("?module=demo", 2),
            ("?state=implemented", 2),
            ("?source=yaml", 2),
            ("?q=FIX-02", 1),
            ("?q=inexistente", 0),
            ("?page=1&page_size=1", 2),
        ):
            status, _headers, payload = self.harness.get(
                f"/api/projects/_fixture/cases{query}"
            )
            self.assertEqual(status, 200, query)
            self.assertEqual(payload["total"], expected, query)
            if "page" in query:
                self.assertEqual(len(payload["cases"]), 1)
                self.assertEqual(payload["page"], 1)
                self.assertEqual(payload["page_size"], 1)
                self.assertEqual(payload["total_pages"], 2)

    def test_cases_pagination_navigation(self) -> None:
        status, _headers, p1 = self.harness.get("/api/projects/_fixture/cases?page=1&page_size=1")
        self.assertEqual(status, 200)
        self.assertEqual(p1["cases"][0]["id"], "FIX-01")
        status, _headers, p2 = self.harness.get("/api/projects/_fixture/cases?page=2&page_size=1")
        self.assertEqual(status, 200)
        self.assertEqual(p2["cases"][0]["id"], "FIX-02")

    def test_cases_filters_reject_unknown_values(self) -> None:
        for query in (
            "?exec=1",
            "?module=inventado",
            "?state=bogus",
            "?source=bogus",
            "?limit=0",
            "?limit=abc",
            "?page=0",
            "?page=abc",
            "?page_size=0",
            "?page_size=300",
        ):
            status, _headers, payload = self.harness.get(
                f"/api/projects/_fixture/cases{query}"
            )
            self.assertEqual(status, 400, query)
            self.assertIn(payload["error"]["code"], {"query", "module", "state", "source", "limit", "page", "page_size"})
        status, _headers, payload = self.harness.get(
            "/api/projects/_fixture/cases?module=inventado"
        )
        self.assertEqual(payload["error"]["field"], "module")

    def test_case_detail(self) -> None:
        status, _headers, payload = self.harness.get("/api/projects/_fixture/cases/FIX-01")
        self.assertEqual(status, 200)
        self.assertEqual(payload["case"]["id"], "FIX-01")
        self.assertEqual(payload["case"]["module"], "demo")
        self.assertEqual(payload["show"]["exit_code"], 0)
        self.assertIn("id=FIX-01", payload["show"]["output"])
        status, _headers, _payload = self.harness.get("/api/projects/_fixture/cases/FIX-999")
        self.assertEqual(status, 404)
        status, _headers, _payload = self.harness.get("/api/projects/_fixture/cases/FIX%2F01")
        self.assertEqual(status, 400)

    def test_project_validation(self) -> None:
        status, _headers, payload = self.harness.post("/api/projects/_fixture/validate")
        self.assertEqual(status, 200)
        self.assertTrue(payload["valid"])
        self.assertEqual(payload["exit_code"], 0)
        self.assertIn("listados=2", payload["output"])

    def test_cases_validate_and_compile_check(self) -> None:
        status, _headers, payload = self.harness.post(
            "/api/projects/_fixture/cases/validate", {"strict": True}
        )
        self.assertEqual(status, 200)
        self.assertEqual(payload["exit_code"], 0)
        self.assertEqual(payload["errors"], 0)
        self.assertEqual(payload["issues"], [])
        status, _headers, payload = self.harness.post(
            "/api/projects/_fixture/cases/compile", {"check": True}
        )
        self.assertEqual(status, 200)
        self.assertEqual(payload["exit_code"], 0)
        self.assertEqual(payload["cases"], [])

    def test_new_case_flow(self) -> None:
        body = {
            "id": "FIX-90",
            "module": "demo",
            "title": "Caso creado desde el Studio",
            "jira_parent": "FIX-9",
            "priority": "alta",
        }
        status, _headers, payload = self.harness.post("/api/projects/_fixture/cases/new", body)
        self.assertEqual(status, 200)
        self.assertEqual(payload["exit_code"], 0)
        self.assertEqual(payload["items"][0]["id"], "FIX-90")
        self.assertEqual(payload["items"][0]["state"], "created")
        self.assertTrue(payload["items"][0]["path"].endswith("models/demo/FIX-90.yaml"))

        status, _headers, payload = self.harness.get("/api/projects/_fixture/cases?q=FIX-90")
        self.assertEqual(status, 200)
        self.assertEqual(payload["total"], 1)
        case = payload["cases"][0]
        self.assertEqual(case["state"], "not_implemented")
        self.assertEqual(case["source"], "model")
        self.assertEqual(case["jira_parent"], "FIX-9")
        self.assertEqual(case["priority"], "alta")

        status, _headers, payload = self.harness.post("/api/projects/_fixture/cases/new", body)
        self.assertEqual(status, 200)
        self.assertNotEqual(payload["exit_code"], 0)
        self.assertTrue(payload["errors"])
        self.assertIn("ya existe", payload["errors"][0]["message"])

    def test_new_declarative_case_with_steps_in_sqlite(self) -> None:
        body = {
            "id": "FIX-91",
            "module": "demo",
            "title": "Caso declarativo con pasos y persistencia SQLite",
            "priority": "alta",
            "preconditions": ["session", "online"],
            "steps_yaml": "- tap: { testId: btn-demo }\n- assert: { testId: view-demo, state: visible }",
            "compile": True,
        }
        status, _headers, payload = self.harness.post("/api/projects/_fixture/cases/new", body)
        self.assertEqual(status, 200)
        self.assertEqual(payload["exit_code"], 0)

        status, _headers, payload = self.harness.get("/api/projects/_fixture/cases?q=FIX-91")
        self.assertEqual(status, 200)
        self.assertEqual(payload["total"], 1)
        case = payload["cases"][0]
        self.assertEqual(case["id"], "FIX-91")
        self.assertEqual(case["state"], "implemented")
        self.assertEqual(case["source"], "model")
        self.assertIn("btn-demo", case["content"])

    def test_new_case_rejects_invalid_input(self) -> None:
        base = {"id": "FIX-90", "module": "demo", "title": "Caso"}
        cases = [
            ({**base, "id": "FIX-90; rm -rf /"}, "id"),
            ({**base, "id": "OTRO-90"}, "id"),
            ({**base, "module": "../../etc"}, "module"),
            ({**base, "title": ""}, "title"),
            ({**base, "priority": "urgente"}, "priority"),
            ({**base, "jira_parent": "a b"}, "jira_parent"),
            ({**base, "no_plan": "si"}, "no_plan"),
            ({**base, "maestro": "/bin/sh"}, "maestro"),
        ]
        for body, field in cases:
            status, _headers, payload = self.harness.post(
                "/api/projects/_fixture/cases/new", body
            )
            self.assertEqual(status, 400, body)
            self.assertEqual(payload["error"]["field"], field, body)
        status, _headers, _payload = self.harness.post(
            "/api/projects/_fixture/cases/new", {"module": "demo", "title": "sin id"}
        )
        self.assertEqual(status, 400)

    def test_import_ids(self) -> None:
        status, _headers, payload = self.harness.post(
            "/api/projects/_fixture/cases/import",
            {"ids": ["FIX-91", "FIX-92"], "module": "demo", "dry_run": False},
        )
        self.assertEqual(status, 200)
        self.assertEqual(payload["exit_code"], 0)
        created = {item["id"]: item["state"] for item in payload["items"]}
        self.assertEqual(created, {"FIX-91": "created", "FIX-92": "created"})
        status, _headers, payload = self.harness.get("/api/projects/_fixture/cases")
        self.assertEqual(payload["total"], 4)

    def test_import_csv(self) -> None:
        csv = "id,title,module,parent,status,priority\nFIX-93,Caso CSV,demo,,not_implemented,media\n"
        status, _headers, payload = self.harness.post(
            "/api/projects/_fixture/cases/import", {"csv": csv}
        )
        self.assertEqual(status, 200)
        self.assertEqual(payload["exit_code"], 0)
        self.assertEqual(payload["items"][0]["id"], "FIX-93")

    def test_import_rejects_invalid_payloads(self) -> None:
        status, _headers, payload = self.harness.post(
            "/api/projects/_fixture/cases/import", {"csv": "id,title\nFIX-94,Caso\n"}
        )
        self.assertEqual(status, 400)
        self.assertEqual(payload["error"]["field"], "csv")
        status, _headers, payload = self.harness.post(
            "/api/projects/_fixture/cases/import", {"ids": ["FIX-94"]}
        )
        self.assertEqual(status, 400)
        self.assertEqual(payload["error"]["field"], "module")
        status, _headers, payload = self.harness.post(
            "/api/projects/_fixture/cases/import",
            {"ids": ["FIX-94"], "module": "demo", "csv": "id,title,module\nFIX-95,x,demo\n"},
        )
        self.assertEqual(status, 400)
        status, _headers, payload = self.harness.post(
            "/api/projects/_fixture/cases/import", {"ids": ["FIX 94"], "module": "demo"}
        )
        self.assertEqual(status, 400)
        self.assertEqual(payload["error"]["field"], "ids")

    def test_device_probe(self) -> None:
        status, _headers, payload = self.harness.get("/api/projects/_fixture/device")
        self.assertEqual(status, 200)
        device = payload["device"]
        self.assertTrue(device["adb"])
        self.assertTrue(device["available"])
        self.assertEqual(device["devices"][0]["serial"], "FIXTURE-ANDROID-01")
        self.assertTrue(device["devices"][0]["connected"])
        self.assertNotIn(str(self.harness.bin), json.dumps(payload))

    def test_registry_sync(self) -> None:
        status, _headers, payload = self.harness.post("/api/projects/_fixture/registry/sync")
        self.assertEqual(status, 200)
        self.assertEqual(payload["exit_code"], 0)
        self.assertIn("casos=2", payload["output"])

    def test_run_command_rejections(self) -> None:
        base = {"tier": "smoke", "dry_run": True}
        attempts = [
            ({**base, "maestro": "/bin/sh"}, "maestro"),
            ({**base, "out": "/tmp"}, "out"),
            ({**base, "serial": "OTRO"}, "serial"),
            ({**base, "devices": "x"}, "devices"),
            ({**base, "label": "x"}, "label"),
            ({**base, "tier": "smoke; rm -rf /"}, "tier"),
            ({**base, "tier": "todo"}, "tier"),
            ({**base, "screenshots": "siempre"}, "screenshots"),
            ({**base, "mode": "paralelo"}, "mode"),
            ({**base, "modules": ["../../etc"]}, "modules"),
            ({**base, "cases": ["FIX-01 --dry-run"]}, "cases"),
            ({**base, "dry_run": "si"}, "dry_run"),
        ]
        for body, field in attempts:
            status, _headers, payload = self.harness.post("/api/projects/_fixture/runs", body)
            self.assertEqual(status, 400, body)
            self.assertEqual(payload["error"]["field"], field, body)
        status, _headers, payload = self.harness.post(
            "/api/projects/_fixture/runs", {"tier": "module"}
        )
        self.assertEqual(status, 400)
        self.assertEqual(payload["error"]["field"], "modules")

    def test_invalid_json_and_content_type(self) -> None:
        request = urllib.request.Request(
            self.harness.base_url + "/api/projects/_fixture/cases/new",
            data=b'{"id": ',
            method="POST",
            headers={"Content-Type": "application/json"},
        )
        with self.assertRaises(urllib.error.HTTPError) as caught:
            urllib.request.urlopen(request, timeout=10)
        self.assertEqual(caught.exception.code, 400)
        caught.exception.close()
        request = urllib.request.Request(
            self.harness.base_url + "/api/projects/_fixture/cases/new",
            data=b"id=1",
            method="POST",
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
        with self.assertRaises(urllib.error.HTTPError) as caught:
            urllib.request.urlopen(request, timeout=10)
        self.assertEqual(caught.exception.code, 415)
        caught.exception.close()

    def test_paths_and_methods(self) -> None:
        status, _headers, _payload = self.harness.get("/api/projects/..%2F..%2Fetc/cases")
        self.assertEqual(status, 400)
        status, _headers, _payload = self.harness.get("/api/desconocido")
        self.assertEqual(status, 404)
        status, _headers, _payload = self.harness.get("/api/projects/_fixture/runs/no-existe")
        self.assertEqual(status, 404)
        status, _headers, _payload = self.harness.post("/api/projects/_fixture")
        self.assertEqual(status, 404)


if __name__ == "__main__":
    unittest.main()
