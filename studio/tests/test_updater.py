"""Pruebas del subsistema de actualizaciones (studio/updater.py y endpoints /api/update*)."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from _support import QA_ROOT, StudioHarness

sys.path.insert(0, str(QA_ROOT / "packaging"))
import build_deb  # noqa: E402
import publish_update  # noqa: E402
from studio import updater  # noqa: E402
from studio.config import StudioConfig  # noqa: E402
from studio.server import create_server  # noqa: E402


class LocalReleaseServer:
    """Servidor HTTP efimero que emula el Cloudflare Worker de actualizaciones."""

    def __init__(self, artifacts: dict[str, bytes]) -> None:
        self.artifacts = artifacts

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, _fmt, *_args) -> None:
                return

            def do_GET(self) -> None:  # noqa: N802
                name = self.path.lstrip("/")
                data = artifacts.get(name)
                if data is None:
                    self.send_response(404)
                    self.end_headers()
                    return
                ctype = (
                    "application/json; charset=utf-8"
                    if name.endswith(".json")
                    else "application/vnd.debian.binary-package"
                )
                self.send_response(200)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    @property
    def base_url(self) -> str:
        host, port = self.httpd.server_address[:2]
        return f"http://{host}:{port}"

    def __enter__(self) -> "LocalReleaseServer":
        self.thread.start()
        return self

    def __exit__(self, *_exc) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()


_SIGNER_PATHS: dict[str, Path] = {}


def _signer_paths() -> tuple[Path, Path]:
    if not _SIGNER_PATHS:
        directory = Path(tempfile.mkdtemp(prefix="qa-studio-testsign-"))
        key = directory / "key.pem"
        pub = directory / "pub.pem"
        subprocess.run(
            ["openssl", "genpkey", "-algorithm", "ED25519", "-out", str(key)],
            check=True,
            capture_output=True,
        )
        subprocess.run(
            ["openssl", "pkey", "-in", str(key), "-pubout", "-out", str(pub)],
            check=True,
            capture_output=True,
        )
        _SIGNER_PATHS["key"] = key
        _SIGNER_PATHS["pub"] = pub
        updater.UPDATE_SIGNING_PUBKEY = pub.read_text(encoding="utf-8")
    return _SIGNER_PATHS["key"], _SIGNER_PATHS["pub"]


def sign_release(data: bytes) -> bytes:
    key, _ = _signer_paths()
    with tempfile.TemporaryDirectory(prefix="qa-studio-testsign-") as tmp:
        manifest = Path(tmp) / "manifest"
        signature = Path(tmp) / "signature"
        manifest.write_bytes(data)
        subprocess.run(
            [
                "openssl",
                "pkeyutl",
                "-sign",
                "-inkey",
                str(key),
                "-rawin",
                "-in",
                str(manifest),
                "-out",
                str(signature),
            ],
            check=True,
            capture_output=True,
        )
        return signature.read_bytes()


class UpdaterUnitTest(unittest.TestCase):
    def test_semver_comparison_and_url_policy(self) -> None:
        self.assertTrue(updater.is_newer("0.2.0", "0.1.9"))
        self.assertTrue(updater.is_newer("1.0.0", "0.9.9"))
        self.assertFalse(updater.is_newer("0.1.1", "0.1.1"))
        self.assertFalse(updater.is_newer("0.1.0", "0.1.1"))
        self.assertEqual(publish_update.compute_bumped_version("0.1.1", "patch"), "0.1.2")
        self.assertEqual(publish_update.compute_bumped_version("0.1.1", "minor"), "0.2.0")
        self.assertEqual(publish_update.compute_bumped_version("0.1.1", "major"), "1.0.0")

        with self.assertRaises(updater.UpdateError):
            updater.resolve_update_url("http://insecure.example.com")
        self.assertEqual(
            updater.resolve_update_url("https://qa-studio-updates.crdsyntax.workers.dev/"),
            "https://qa-studio-updates.crdsyntax.workers.dev",
        )

    def test_download_verifies_sha256_and_rejects_tampering(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            deb_path = build_deb.build_deb(root / "dist", version="9.9.9")
            deb_bytes = deb_path.read_bytes()
            good_sha = hashlib.sha256(deb_bytes).hexdigest()

            manifest = {
                "version": "9.9.9",
                "notes": "Prueba automatizada",
                "pub_date": "2026-11-27T20:00:00Z",
                "platforms": {
                    "linux-deb": {
                        "filename": deb_path.name,
                        "url": "",
                        "sha256": good_sha,
                        "size": len(deb_bytes),
                    }
                },
            }
            artifacts: dict[str, bytes] = {deb_path.name: deb_bytes}
            with LocalReleaseServer(artifacts) as srv:
                manifest["platforms"]["linux-deb"]["url"] = f"{srv.base_url}/{deb_path.name}"
                manifest_bytes = json.dumps(manifest).encode("utf-8")
                artifacts["latest.json"] = manifest_bytes
                artifacts["latest.json.sig"] = sign_release(manifest_bytes)

                cache_dir = root / "cache"
                downloaded, status = updater.download_verified_package(
                    srv.base_url, current_version="0.1.1", cache_dir=cache_dir
                )
                self.assertTrue(downloaded.is_file())
                self.assertEqual(status["latest_version"], "9.9.9")
                self.assertTrue(status["update_available"])

                # Corromper hash esperado y verificar rechazo criptografico
                bad_manifest = json.loads(json.dumps(manifest))
                bad_manifest["platforms"]["linux-deb"]["sha256"] = "0" * 64
                bad_bytes = json.dumps(bad_manifest).encode("utf-8")
                artifacts["latest.json"] = bad_bytes
                artifacts["latest.json.sig"] = sign_release(bad_bytes)
                bad_cache = root / "bad_cache"
                with self.assertRaises(updater.UpdateError) as ctx:
                    updater.download_verified_package(
                        srv.base_url, current_version="0.1.1", cache_dir=bad_cache
                    )
                self.assertIn("SHA-256", str(ctx.exception))
                self.assertEqual(list(bad_cache.glob("*.deb")), [])

    def test_rejects_manifest_with_invalid_signature(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            deb_path = build_deb.build_deb(root / "dist", version="9.9.8")
            deb_bytes = deb_path.read_bytes()
            manifest = {
                "version": "9.9.8",
                "notes": "Firma invalida",
                "pub_date": "2026-11-27T20:00:00Z",
                "platforms": {
                    "linux-deb": {
                        "filename": deb_path.name,
                        "url": "",
                        "sha256": hashlib.sha256(deb_bytes).hexdigest(),
                        "size": len(deb_bytes),
                    }
                },
            }
            artifacts: dict[str, bytes] = {deb_path.name: deb_bytes}
            with LocalReleaseServer(artifacts) as srv:
                manifest["platforms"]["linux-deb"]["url"] = f"{srv.base_url}/{deb_path.name}"
                manifest_bytes = json.dumps(manifest).encode("utf-8")
                artifacts["latest.json"] = manifest_bytes
                signature = bytearray(sign_release(manifest_bytes))
                signature[0] ^= 0xFF
                artifacts["latest.json.sig"] = bytes(signature)
                with self.assertRaises(updater.UpdateError) as ctx:
                    updater.check_update(srv.base_url, current_version="0.1.1")
                self.assertIn("Firma", str(ctx.exception))

    def test_studio_api_update_endpoints(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            deb_path = build_deb.build_deb(root / "dist", version="9.9.9")
            deb_bytes = deb_path.read_bytes()
            sha = hashlib.sha256(deb_bytes).hexdigest()
            artifacts: dict[str, bytes] = {deb_path.name: deb_bytes}

            with LocalReleaseServer(artifacts) as release_srv:
                manifest = {
                    "version": "9.9.9",
                    "notes": "Release desde test API",
                    "pub_date": "2026-11-27T20:00:00Z",
                    "platforms": {
                        "linux-deb": {
                            "filename": deb_path.name,
                            "url": f"{release_srv.base_url}/{deb_path.name}",
                            "sha256": sha,
                            "size": len(deb_bytes),
                        }
                    },
                }
                manifest_bytes = json.dumps(manifest).encode("utf-8")
                artifacts["latest.json"] = manifest_bytes
                artifacts["latest.json.sig"] = sign_release(manifest_bytes)

                with mock.patch.dict(
                    os.environ,
                    {
                        "QA_STUDIO_UPDATE_URL": release_srv.base_url,
                        "XDG_CACHE_HOME": str(root / "xdg_cache"),
                    },
                    clear=False,
                ):
                    harness = StudioHarness().start()
                    try:
                        status_code, _headers, payload = harness.get("/api/update")
                        self.assertEqual(status_code, 200, payload)
                        self.assertTrue(payload["update"]["update_available"])
                        self.assertEqual(payload["update"]["latest_version"], "9.9.9")

                        dl_code, _headers, dl_payload = harness.post("/api/update/download", {})
                        self.assertEqual(dl_code, 200, dl_payload)
                        self.assertTrue(dl_payload["downloaded"])
                        self.assertEqual(dl_payload["sha256"], sha)
                        self.assertIn("DPkg::Lock::Timeout=120", dl_payload["cacheCommand"])
                    finally:
                        harness.stop()

    def test_install_command_uses_apt_lock_timeout_and_formats_lock_errors(self) -> None:
        deb = Path("/tmp/qa-studio_9.9.9_all.deb")
        with (
            mock.patch("os.geteuid", return_value=1000),
            mock.patch.dict(os.environ, {"WAYLAND_DISPLAY": "wayland-0"}, clear=False),
            mock.patch(
                "shutil.which",
                side_effect=lambda name: {
                    "apt-get": "/usr/bin/apt-get",
                    "dpkg": "/usr/bin/dpkg",
                    "pkexec": "/usr/bin/pkexec",
                    "env": "/usr/bin/env",
                }.get(name),
            ),
            mock.patch.object(Path, "is_file", return_value=True),
        ):
            cmd = updater._build_install_command(deb, allow_tty_sudo=False, lock_timeout_s=120)
            self.assertEqual(cmd[0], "/usr/bin/pkexec")
            self.assertIn("DEBIAN_FRONTEND=noninteractive", cmd)
            self.assertIn("/usr/bin/apt-get", cmd)
            self.assertIn("DPkg::Lock::Timeout=120", cmd)
            self.assertIn("APT::Sandbox::User=root", cmd)
            self.assertTrue(cmd[-1].endswith("qa-studio_9.9.9_all.deb"))

        with (
            mock.patch("os.geteuid", return_value=1000),
            mock.patch.dict(os.environ, {"DISPLAY": ":0"}, clear=False),
            mock.patch(
                "shutil.which",
                side_effect=lambda name: {
                    "apt-get": None,
                    "dpkg": "/usr/bin/dpkg",
                    "pkexec": "/usr/bin/pkexec",
                    "env": "/usr/bin/env",
                }.get(name),
            ),
            mock.patch.object(Path, "is_file", return_value=True),
        ):
            fallback_cmd = updater._build_install_command(deb, allow_tty_sudo=False)
            self.assertIn("/usr/bin/dpkg", fallback_cmd)
            self.assertIn("-i", fallback_cmd)

        formatted = updater._format_install_failure(
            2,
            "",
            "dpkg: error: dpkg frontend lock was locked by /usr/bin/python3.14 process with pid 91625\n"
            "Note: removing the lock file is always wrong.",
            lock_timeout_s=120,
        )
        self.assertIn("mantiene bloqueado dpkg tras esperar 120 s", formatted)
        self.assertIn("pid 91625", formatted)


if __name__ == "__main__":
    unittest.main()
