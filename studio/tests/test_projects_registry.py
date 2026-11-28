"""Pruebas del contenido hibrido: creacion de proyectos y vinculo/desvinculo externo."""

from __future__ import annotations

import json
import unittest

from _support import StudioHarness


class HybridProjectsApiTest(unittest.TestCase):
    def setUp(self) -> None:
        self.harness = StudioHarness().start()

    def tearDown(self) -> None:
        self.harness.stop()

    def test_create_catalog_web_project_and_validate(self) -> None:
        status, _headers, payload = self.harness.post(
            "/api/projects",
            {
                "id": "Portal-Web",
                "name": "Portal Corporativo",
                "platform": "web",
                "modules": ["landing", "contacto"],
                "base_url": "http://127.0.0.1:3100",
                "viewport": "1440x900",
            },
        )
        self.assertEqual(status, 201, payload)
        self.assertEqual(payload["project"]["id"], "Portal-Web")
        self.assertEqual(payload["project"]["origin"], "catalog")
        self.assertEqual(payload["project"]["platform"], "web")
        self.assertEqual(payload["project"]["cases"]["total"], 1)
        self.assertNotIn(str(self.harness.root), json.dumps(payload))

        status, _headers, val_payload = self.harness.post("/api/projects/Portal-Web/validate", {})
        self.assertEqual(status, 200)
        self.assertTrue(val_payload["valid"])

    def test_create_external_project_register_and_unregister(self) -> None:
        ext_dir = self.harness.root / "external-repo" / "qa"
        status, _headers, payload = self.harness.post(
            "/api/projects",
            {
                "id": "Externo-Android",
                "name": "App Externa Android",
                "platform": "android",
                "modules": ["auth", "pagos"],
                "package": "com.externo.app",
                "serial": "EXT-001",
                "external_dir": str(ext_dir),
            },
        )
        self.assertEqual(status, 201, payload)
        self.assertEqual(payload["project"]["origin"], "external")
        self.assertTrue((ext_dir / "project.json").is_file())

        # Desvincular no borra archivos en disco
        status, _headers, unreg = self.harness.post(
            "/api/projects/Externo-Android/unregister", {}
        )
        self.assertEqual(status, 200, unreg)
        self.assertTrue(unreg["unregistered"])
        self.assertTrue((ext_dir / "project.json").is_file())

        status, _headers, listing = self.harness.get("/api/projects")
        ids = {item["id"] for item in listing["projects"]}
        self.assertNotIn("Externo-Android", ids)

        # Volver a vincular mediante /api/projects/register
        status, _headers, relinked = self.harness.post(
            "/api/projects/register", {"path": str(ext_dir)}
        )
        self.assertEqual(status, 201, relinked)
        self.assertEqual(relinked["project"]["id"], "Externo-Android")
        self.assertEqual(relinked["project"]["origin"], "external")
        self.assertTrue(relinked["valid"])

    def test_unregister_catalog_project_is_rejected(self) -> None:
        status, _headers, payload = self.harness.post("/api/projects/_fixture/unregister", {})
        self.assertEqual(status, 400)
        self.assertEqual(payload["error"]["code"], "origin")


if __name__ == "__main__":
    unittest.main()
