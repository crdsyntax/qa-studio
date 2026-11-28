"""Renderizado de las cinco pantallas, recursos estaticos y cabeceras de seguridad."""

from __future__ import annotations

import unittest

from _support import StudioHarness

SCREENS = {
    "projects": "Proyectos",
    "cases": "Casos",
    "intake": "Alta por ID",
    "device": "Dispositivo",
    "run": "Ejecución",
    "results": "Resultados",
    "settings": "Ajustes",
}


def header(headers: dict, name: str) -> str:
    for key, value in headers.items():
        if key.lower() == name.lower():
            return value
    return ""


class PagesTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.harness = StudioHarness().start()

    def tearDown(self) -> None:
        self.harness.stop()

    def test_five_screens_render(self) -> None:
        for view, label in SCREENS.items():
            status, headers, body = self.harness.get(f"/{view}")
            self.assertEqual(status, 200, view)
            self.assertIn("text/html", header(headers, "Content-Type"))
            text = body.decode("utf-8") if isinstance(body, bytes) else body
            self.assertIn(f'data-view="{view}"', text, view)
            self.assertIn(f'id="view-{view}"', text, view)
            self.assertIn(f'data-view-panel="{view}"', text, view)
            self.assertIn(label, text, view)
        status, _headers, body = self.harness.get("/")
        self.assertEqual(status, 200)
        self.assertIn('data-view="projects"', body.decode("utf-8"))
        status, _headers, body = self.harness.get("/projects")
        self.assertEqual(status, 200)
        self.assertIn('data-view="projects"', body.decode("utf-8"))

    def test_unknown_screen_returns_404(self) -> None:
        status, _headers, payload = self.harness.get("/inventada")
        self.assertEqual(status, 404)
        self.assertEqual(payload["error"]["code"], "not_found")

    def test_static_assets_are_local(self) -> None:
        status, headers, script = self.harness.get("/app.js")
        self.assertEqual(status, 200)
        self.assertIn("javascript", header(headers, "Content-Type"))
        script = script.decode("utf-8")
        for symbol in ("renderProjects", "loadCases", "submitNew", "submitRun", "loadRuns"):
            self.assertIn(symbol, script)
        self.assertIn("Dispositivo no detectado", script)
        self.assertIn("dry-run", script)
        status, headers, styles = self.harness.get("/styles.css")
        self.assertEqual(status, 200)
        self.assertIn("text/css", header(headers, "Content-Type"))
        self.assertIn("--accent", styles.decode("utf-8"))
        status, _headers, index = self.harness.get("/")
        self.assertEqual(status, 200)
        index = index.decode("utf-8")
        self.assertIn('<script src="/app.js" defer></script>', index)
        self.assertNotIn("http://", index)
        self.assertNotIn("https://", index)
        self.assertNotIn("<style", index)
        self.assertNotIn(' style="', index)

    def test_security_headers(self) -> None:
        status, headers, _body = self.harness.get("/")
        self.assertEqual(status, 200)
        csp = header(headers, "Content-Security-Policy")
        self.assertIn("default-src 'self'", csp)
        self.assertIn("script-src 'self'", csp)
        self.assertNotIn("unsafe-inline", csp)
        self.assertEqual(header(headers, "X-Content-Type-Options"), "nosniff")
        self.assertEqual(header(headers, "X-Frame-Options"), "DENY")
        self.assertEqual(header(headers, "Referrer-Policy"), "no-referrer")
        self.assertEqual(header(headers, "Cache-Control"), "no-store")


if __name__ == "__main__":
    unittest.main()
