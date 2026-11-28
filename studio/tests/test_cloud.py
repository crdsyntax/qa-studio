"""Pruebas del panel de base de datos en la nube y del cliente dbhub."""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from _support import StudioHarness

from studio import cloud

TOKEN = "token-de-prueba-qa-studio"
SQLITE_MAGIC = b"SQLite format 3\x00"


class HubHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"

    def log_message(self, fmt, *args):  # noqa: A003 - firma de la clase base
        return

    @property
    def hub(self) -> "TestHub":
        return self.server.hub  # type: ignore[attr-defined]

    def _json(self, status: int, payload: dict) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _error(self, status: int, code: str, message: str, extra: dict | None = None) -> None:
        payload = {"error": {"code": code, "message": message}}
        if extra:
            payload.update(extra)
        self._json(status, payload)

    def _authorized(self) -> bool:
        return self.headers.get("Authorization", "") == f"Bearer {TOKEN}"

    def do_GET(self):  # noqa: N802
        if not self._authorized():
            self._error(401, "unauthorized", "token invalido o ausente")
            return
        path = self.path.split("?", 1)[0].strip("/")
        if path in ("v1/health", "v1/health/"):
            self._json(200, {"status": "ok", "service": "dbhub", "version": 1})
            return
        if path.rstrip("/") == "v1/databases":
            self._json(200, {"databases": list(self.hub.meta.values())})
            return
        parts = path.rstrip("/").split("/")
        if len(parts) == 3 and parts[0] == "v1" and parts[1] == "databases":
            name = parts[2]
            target = self.hub.root / name
            entry = self.hub.meta.get(name)
            if entry is None or not target.is_file():
                self._error(404, "not_found", "base inexistente")
                return
            data = target.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("X-Db-Sha256", entry["sha256"])
            self.send_header("X-Db-Version", str(entry["version"]))
            self.send_header("X-Db-Bytes", str(entry["bytes"]))
            self.send_header("X-Db-Updated-At", entry["updated_at"])
            self.end_headers()
            self.wfile.write(data)
            return
        self._error(404, "not_found", "ruta desconocida")

    def do_PUT(self):  # noqa: N802
        if not self._authorized():
            self._error(401, "unauthorized", "token invalido o ausente")
            return
        parts = self.path.split("?", 1)[0].strip("/").rstrip("/").split("/")
        if not (len(parts) == 3 and parts[0] == "v1" and parts[1] == "databases"):
            self._error(404, "not_found", "ruta desconocida")
            return
        name = parts[2]
        length = int(self.headers.get("Content-Length", "0") or 0)
        data = self.rfile.read(length)
        if not data.startswith(SQLITE_MAGIC):
            self._error(422, "not_sqlite", "el cuerpo no es una base SQLite")
            return
        entry = self.hub.meta.get(name)
        current = entry["version"] if entry else 0
        base = int(self.headers.get("X-Db-Base-Version", "0") or 0)
        if base != current:
            self._error(
                409,
                "conflict",
                "la base cambio desde la ultima sincronizacion",
                {"current": entry or {"name": name, "version": 0}},
            )
            return
        self.hub.store(name, data)
        self._json(200, self.hub.meta[name])


class TestHub:
    def __init__(self) -> None:
        self.temp = tempfile.TemporaryDirectory(prefix="dbhub-test-")
        self.root = Path(self.temp.name) / "databases"
        self.root.mkdir(parents=True)
        self.meta: dict[str, dict] = {}
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), HubHandler)
        self.server.daemon_threads = True
        self.server.hub = self  # type: ignore[attr-defined]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    @property
    def base_url(self) -> str:
        host, port = self.server.server_address[:2]
        return f"http://{host}:{port}"

    def store(self, name: str, data: bytes) -> dict:
        target = self.root / name
        target.write_bytes(data)
        entry = {
            "name": name,
            "bytes": len(data),
            "sha256": hashlib.sha256(data).hexdigest(),
            "version": int(self.meta.get(name, {}).get("version", 0)) + 1,
            "updated_at": "2026-11-28T00:00:00Z",
            "updated_by": "test",
        }
        self.meta[name] = entry
        return entry

    def stop(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.temp.cleanup()


def make_registry(path: Path, marker: str = "inicial") -> bytes:
    connection = sqlite3.connect(path)
    try:
        connection.execute("CREATE TABLE IF NOT EXISTS cases (id TEXT PRIMARY KEY, title TEXT)")
        connection.execute("DELETE FROM cases")
        connection.execute("INSERT INTO cases (id, title) VALUES (?, ?)", ("TC-01", marker))
        connection.commit()
    finally:
        connection.close()
    return path.read_bytes()


def config_for(hub: TestHub) -> dict:
    return {
        "mode": "cloud",
        "base_url": hub.base_url,
        "token": TOKEN,
        "ca_pem": "",
        "auto_sync": False,
        "projects": {},
    }


class CloudConfigTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory(prefix="qa-studio-cloud-")
        self.root = Path(self.temp.name)
        self.config_path = self.root / "config" / "cloud.json"

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_default_config_is_local_and_private(self) -> None:
        config = cloud.load_config(self.config_path)
        self.assertEqual(config["mode"], "local")
        self.assertFalse(config["auto_sync"])
        self.assertEqual(config["projects"], {})
        self.assertTrue(self.config_path.is_file())
        self.assertEqual(self.config_path.stat().st_mode & 0o777, 0o600)
        saved = json.loads(self.config_path.read_text(encoding="utf-8"))
        self.assertEqual(saved["mode"], "local")
        self.assertEqual(saved["token"], "")

    def test_remote_name_slug(self) -> None:
        self.assertEqual(cloud.remote_name("Portal Web"), "qa-studio-portal-web.db")
        self.assertEqual(cloud.remote_name("  Demo--App_1 "), "qa-studio-demo-mobile.db")
        self.assertEqual(cloud.remote_name("Proyecto_Ágil/2026"), "qa-studio-proyecto-gil-2026.db")
        long_name = cloud.remote_name("x" * 120)
        self.assertTrue(long_name.startswith("qa-studio-"))
        self.assertTrue(long_name.endswith(".db"))
        self.assertLessEqual(len(long_name), 64)
        with self.assertRaises(cloud.CloudError):
            cloud.remote_name("///")

    def test_rejects_insecure_base_url(self) -> None:
        with self.assertRaises(cloud.CloudError):
            cloud.normalize_base_url("http://example.com:8443")
        self.assertEqual(
            cloud.normalize_base_url("http://127.0.0.1:9000/"),
            "http://127.0.0.1:9000",
        )


class CloudSyncTests(unittest.TestCase):
    def setUp(self) -> None:
        self.hub = TestHub()
        self.temp = tempfile.TemporaryDirectory(prefix="qa-studio-cloud-sync-")
        self.root = Path(self.temp.name)
        self.config_path = self.root / "config" / "cloud.json"
        self.db_path = self.root / "proyecto" / "registry.db"
        self.db_path.parent.mkdir(parents=True)
        self.initial = make_registry(self.db_path, "inicial")

    def tearDown(self) -> None:
        self.hub.stop()
        self.temp.cleanup()

    def test_test_connection_and_invalid_token(self) -> None:
        config = config_for(self.hub)
        result = cloud.test_connection(config)
        self.assertTrue(result["ok"])
        self.assertEqual(result["service"], "dbhub")
        self.assertEqual(result["databases"], [])
        bad = dict(config, token="incorrecto")
        with self.assertRaises(cloud.CloudError) as caught:
            cloud.test_connection(bad)
        self.assertEqual(caught.exception.status, 401)

    def test_push_and_pull_roundtrip(self) -> None:
        config = cloud.save_config(config_for(self.hub), self.config_path)
        first = cloud.push("Demo", config, self.db_path, config_path=self.config_path)
        self.assertEqual(first["version"], 1)
        self.assertEqual(first["remote_name"], "qa-studio-demo.db")
        remote = self.hub.meta["qa-studio-demo.db"]
        self.assertEqual(remote["sha256"], hashlib.sha256(self.initial).hexdigest())

        second = cloud.push("Demo", config, self.db_path, config_path=self.config_path)
        self.assertEqual(second["version"], 2)

        same = cloud.pull("Demo", config, self.db_path, config_path=self.config_path)
        self.assertFalse(same["changed"])
        self.assertEqual(same["sha256"], remote["sha256"])

        fresh = cloud.load_config(self.config_path)
        fresh["projects"]["Demo"] = {
            "last_version": 0,
            "last_sha256": "",
            "last_synced_at": "",
        }
        cloud.save_config(fresh, self.config_path)
        other = make_registry(self.root / "remota.db", "version remota")
        self.hub.store("qa-studio-demo.db", other)
        pulled = cloud.pull("Demo", fresh, self.db_path, config_path=self.config_path)
        self.assertTrue(pulled["changed"])
        self.assertTrue(Path(pulled["backup"]).is_file())
        self.assertIn(".pre-pull-", Path(pulled["backup"]).name)
        self.assertEqual(hashlib.sha256(self.db_path.read_bytes()).hexdigest(), pulled["sha256"])
        self.assertEqual(self.db_path.read_bytes(), other)

    def test_pull_with_local_changes_is_a_conflict(self) -> None:
        config = cloud.save_config(config_for(self.hub), self.config_path)
        cloud.push("Demo", config, self.db_path, config_path=self.config_path)
        make_registry(self.db_path, "cambio local")
        before = self.db_path.read_bytes()
        with self.assertRaises(cloud.CloudError) as caught:
            cloud.pull("Demo", config, self.db_path, config_path=self.config_path)
        self.assertEqual(caught.exception.status, 409)
        self.assertEqual(caught.exception.code, "conflict")
        self.assertIn("cambio", str(caught.exception).lower())
        self.assertEqual(self.db_path.read_bytes(), before)

    def test_push_with_stale_version_is_a_conflict(self) -> None:
        config = cloud.save_config(config_for(self.hub), self.config_path)
        cloud.push("Demo", config, self.db_path, config_path=self.config_path)
        other = make_registry(self.root / "otra.db", "otra copia")
        self.hub.store("qa-studio-demo.db", other)
        with self.assertRaises(cloud.CloudError) as caught:
            cloud.push("Demo", config, self.db_path, config_path=self.config_path)
        self.assertEqual(caught.exception.status, 409)
        self.assertEqual(caught.exception.code, "conflict")
        self.assertEqual(caught.exception.current.get("version"), 2)

    def test_status_never_returns_token(self) -> None:
        config = cloud.save_config(config_for(self.hub), self.config_path)
        cloud.push("Demo", config, self.db_path, config_path=self.config_path)
        payload = cloud.status(
            "Demo",
            config,
            self.db_path,
            remote_entries={"qa-studio-demo.db": self.hub.meta["qa-studio-demo.db"]},
        )
        serialized = json.dumps(payload)
        self.assertNotIn(TOKEN, serialized)
        self.assertTrue(payload["config"]["has_token"])
        self.assertEqual(payload["project"]["remote"]["version"], 1)
        self.assertFalse(payload["project"]["conflict"])


class CloudApiTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory(prefix="qa-studio-cloud-api-")
        self.config_path = Path(self.temp.name) / "cloud.json"
        self.previous = os.environ.get("QA_STUDIO_CLOUD_CONFIG")
        os.environ["QA_STUDIO_CLOUD_CONFIG"] = str(self.config_path)
        cloud.save_config(
            {
                "mode": "local",
                "base_url": cloud.DEFAULT_BASE_URL,
                "token": TOKEN,
                "ca_pem": "",
                "auto_sync": False,
                "projects": {},
            },
            self.config_path,
        )
        self.harness = StudioHarness().start()

    def tearDown(self) -> None:
        self.harness.stop()
        if self.previous is None:
            os.environ.pop("QA_STUDIO_CLOUD_CONFIG", None)
        else:
            os.environ["QA_STUDIO_CLOUD_CONFIG"] = self.previous
        self.temp.cleanup()

    def test_status_hides_token_and_lists_projects(self) -> None:
        status, _headers, payload = self.harness.get("/api/cloud/status")
        self.assertEqual(status, 200, payload)
        self.assertTrue(payload["cloud"]["has_token"])
        self.assertNotIn("token", payload["cloud"])
        self.assertNotIn(TOKEN, json.dumps(payload))
        self.assertEqual(payload["cloud"]["mode"], "local")
        ids = [project["id"] for project in payload["projects"]]
        self.assertIn("_fixture", ids)

    def test_config_route_validates_mode(self) -> None:
        status, _headers, payload = self.harness.post("/api/cloud/config", {"mode": "nube"})
        self.assertEqual(status, 400)
        self.assertEqual(payload["error"]["code"], "mode")
        status, _headers, payload = self.harness.post(
            "/api/cloud/config", {"mode": "local", "auto_sync": True}
        )
        self.assertEqual(status, 200, payload)
        self.assertTrue(payload["cloud"]["auto_sync"])
        self.assertEqual(cloud.load_config(self.config_path)["mode"], "local")

    def test_push_in_local_mode_is_rejected(self) -> None:
        status, _headers, payload = self.harness.post("/api/cloud/push?project=_fixture", {})
        self.assertEqual(status, 409)
        self.assertEqual(payload["error"]["code"], "mode")

    def test_push_requires_project(self) -> None:
        status, _headers, payload = self.harness.post("/api/cloud/push", {})
        self.assertEqual(status, 400)
        self.assertEqual(payload["error"]["code"], "project")


if __name__ == "__main__":
    unittest.main()
