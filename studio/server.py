"""Servidor HTTP local del QA Studio: solo loopback, sin dependencias externas."""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import shutil
import subprocess
import sys
import traceback
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable
from urllib.parse import parse_qs, unquote, urlsplit

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from engine import adb_wifi as engine_adb_wifi  # noqa: E402
from engine import device as engine_device  # noqa: E402
from engine import deviceinfo as engine_deviceinfo  # noqa: E402
from studio import __version__, catalog, cloud, commands, devices, engineproc, jobs, updater
from studio.config import StudioConfig, is_loopback

VIEWS = ("projects", "cases", "intake", "device", "run", "results", "settings")
STATIC_FILES = {
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/styles.css": ("styles.css", "text/css; charset=utf-8"),
}
CASE_STATES = ("implemented", "manual", "not_implemented", "deprecated")
CASE_SOURCES = ("yaml", "model")
QUERY_TEXT_RE = re.compile(r"^[^\x00-\x1f]{0,80}$")
SAFE_PART_RE = re.compile(r"^[^\x00/\\]{1,200}$")
LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


def is_loopback_host(host_header: str) -> bool:
    host = (host_header or "").strip().lower()
    if not host:
        return False
    if host.startswith("["):
        end = host.find("]")
        return end > 1 and host[1:end] in LOOPBACK_HOSTS
    host = host.rsplit(":", 1)[0] if ":" in host else host
    return host in LOOPBACK_HOSTS
SECURITY_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'self'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'; "
        "img-src 'self' data:; script-src 'self'; style-src 'self'; connect-src 'self'"
    ),
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Permissions-Policy": "geolocation=(), microphone=(), camera=()",
}


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str, field: str = "") -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.field = field


def _adb_binary(record: catalog.ProjectRecord) -> str:
    raw = record.raw.get("adb")
    configured = raw.get("binary") if isinstance(raw, dict) else None
    resolved = engine_device.resolve_adb_binary(
        configured.strip() if isinstance(configured, str) and configured.strip() else None
    )
    return resolved if engine_device.is_executable_adb(resolved) else ""


def _maestro_binary(record: catalog.ProjectRecord) -> str:
    candidates: list[str] = []
    maestro = record.raw.get("maestro")
    if isinstance(maestro, dict):
        configured = maestro.get("binary")
        if isinstance(configured, str) and configured.strip():
            candidates.append(os.path.expandvars(os.path.expanduser(configured.strip())))
    from_env = os.environ.get("MAESTRO_BIN")
    if from_env:
        candidates.append(os.path.expandvars(os.path.expanduser(from_env)))
    for candidate in candidates:
        if Path(candidate).is_file():
            return candidate
        found = shutil.which(Path(candidate).name) or shutil.which(candidate)
        if found:
            return found
    found = shutil.which("maestro")
    if found:
        return found
    fallback = Path.home() / ".local" / "bin" / "maestro"
    return str(fallback) if fallback.is_file() else ""


def target_entry(record: catalog.ProjectRecord, target_id: str = "") -> dict[str, Any]:
    targets = record.targets
    if not targets:
        raise ApiError(422, "project", "el proyecto no declara destinos", "project")
    if not target_id:
        return targets[0]
    for target in targets:
        if target["id"] == target_id:
            return target
    available = ", ".join(target["id"] for target in targets)
    raise ApiError(400, "target", f"destino no declarado: {target_id!r}. Valores: {available}", "target")


def probe_web(record: catalog.ProjectRecord, target: dict[str, Any]) -> dict[str, Any]:
    binary = _maestro_binary(record)
    available = bool(binary)
    return {
        "target": target["id"],
        "platform": "web",
        "available": available,
        "reason": "" if available else "maestro no esta disponible en este equipo",
        "url": target.get("baseUrl", ""),
        "browser": target.get("browser", "chromium"),
        "headless": bool(target.get("headless", True)),
        "viewport": target.get("viewport", ""),
        "adb": False,
        "devices": [],
        "output": "",
    }


def probe_target(
    config: StudioConfig, record: catalog.ProjectRecord, target_id: str = ""
) -> dict[str, Any]:
    target = target_entry(record, target_id)
    if target["platform"] == "web":
        return probe_web(record, target)
    if target["platform"] != "android":
        return {
            "target": target["id"],
            "platform": target["platform"],
            "available": False,
            "reason": f"la plataforma {target['platform']} esta declarada pero aun no implementada",
            "devices": [],
            "output": "",
        }
    probe = probe_device(config, record, target.get("devices") or record.devices)
    probe["target"] = target["id"]
    probe["platform"] = "android"
    return probe


def probe_device(
    config: StudioConfig,
    record: catalog.ProjectRecord,
    declared: list[dict[str, str]] | None = None,
) -> dict[str, Any]:
    declared = record.devices if declared is None else declared
    binary = _adb_binary(record)
    devices_out = [
        {
            "serial": device["serial"],
            "label": device["label"],
            "role": device["role"],
            "transport": engine_deviceinfo.serial_transport(device["serial"]),
            "connected": False,
            "state": "sin adb" if not binary else "no detectado",
        }
        for device in declared
    ]
    result: dict[str, Any] = {
        "adb": bool(binary),
        "available": False,
        "reason": "",
        "output": "",
        "devices": devices_out,
    }
    if not binary:
        result["reason"] = "adb no esta disponible en este equipo"
        return result
    try:
        completed = subprocess.run(
            [binary, "devices", "-l"],
            capture_output=True,
            text=True,
            timeout=config.adb_timeout_s,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        result["reason"] = f"adb devices no respondio: {exc}"
        return result
    output = (completed.stdout or "") + (completed.stderr or "")
    result["output"] = output
    if completed.returncode != 0:
        result["reason"] = "adb devices fallo"
        return result
    attached = engine_deviceinfo.parse_devices_l(output)
    seen: set[str] = set()
    for item in devices_out:
        serial = item["serial"]
        seen.add(serial)
        entry = attached.get(serial)
        state = entry["state"] if entry else ""
        item["state"] = state or "desconectado"
        item["connected"] = state == "device"
        if entry and entry.get("transport"):
            item["transport"] = entry["transport"]
    for serial, entry in attached.items():
        if serial in seen:
            continue
        state = entry.get("state") or "desconectado"
        devices_out.append(
            {
                "serial": serial,
                "label": entry.get("model") or serial,
                "role": "dynamic",
                "transport": entry.get("transport") or engine_deviceinfo.serial_transport(serial),
                "connected": state == "device",
                "state": state,
            }
        )
    result["available"] = any(item["connected"] for item in devices_out)
    result["reason"] = "" if result["available"] else "no hay ningun dispositivo Android conectado por USB ni Wi-Fi"
    return result


class StudioHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "QAStudio/" + __version__

    @property
    def config(self) -> StudioConfig:
        return self.server.studio_config  # type: ignore[attr-defined]

    @property
    def manager(self) -> jobs.JobManager:
        return self.server.job_manager  # type: ignore[attr-defined]

    def log_message(self, fmt: str, *args: Any) -> None:
        if getattr(self.server, "quiet", False):
            return
        sys.stderr.write("studio " + (fmt % args) + "\n")

    def do_GET(self) -> None:
        self._dispatch("GET")

    def do_POST(self) -> None:
        self._dispatch("POST")

    def do_HEAD(self) -> None:
        self._dispatch("GET", head_only=True)

    def _dispatch(self, method: str, head_only: bool = False) -> None:
        self._responded = False
        try:
            parsed = urlsplit(self.path)
            parts = self._parts(parsed.path)
            if parts and parts[0] == "api":
                if head_only:
                    raise ApiError(405, "method", "metodo no permitido")
                self._api(method, parts, parsed.query)
                return
            if method != "GET":
                raise ApiError(405, "method", "metodo no permitido")
            self._page(parsed.path, head_only)
        except ApiError as error:
            self._error(error.status, error.code, error.message, error.field)
        except commands.ValidationError as error:
            self._error(400, "validation", str(error), error.field)
        except engine_adb_wifi.AdbWifiError as error:
            status = 422 if str(error).startswith(("No se pudo", "Fallo al", "El dispositivo", "El binario")) else 400
            self._error(status, "adb", str(error), error.field)
        except catalog.CatalogError as error:
            self._error(404, "not_found", str(error))
        except (BrokenPipeError, ConnectionResetError):
            return
        except Exception as error:  # noqa: BLE001
            traceback.print_exc(file=sys.stderr)
            self._error(500, "internal", f"Error interno del Studio: {type(error).__name__}")

    def _parts(self, path: str) -> list[str]:
        parts: list[str] = []
        for raw in path.split("/"):
            if not raw:
                continue
            part = unquote(raw)
            if not SAFE_PART_RE.match(part) or part in (".", ".."):
                raise ApiError(400, "path", "ruta no valida")
            parts.append(part)
        return parts

    def _api(self, method: str, parts: list[str], query: str) -> None:
        if not is_loopback_host(self.headers.get("Host", "")):
            raise ApiError(403, "host", "Host no permitido")
        if method == "POST":
            content_type = self.headers.get("Content-Type", "").split(";")[0].strip().lower()
            if content_type != "application/json":
                raise ApiError(415, "body", "el cuerpo debe ser application/json")
        if method == "GET":
            self._api_get(parts, query)
        elif method == "POST":
            self._api_post(parts, query)
        else:
            raise ApiError(405, "method", "metodo no permitido")

    def _api_get(self, parts: list[str], query: str) -> None:
        if parts == ["api", "cloud", "status"]:
            self._query(query, set())
            self._cloud_status()
            return
        if parts == ["api", "health"]:
            self._json(
                {
                    "ok": True,
                    "version": __version__,
                    "engine": {"cli": self.config.engine_cli.is_file()},
                    "projectsRoot": self.config.projects_root.is_dir(),
                }
            )
            return
        if parts == ["api", "update"]:
            try:
                status = updater.check_update(
                    self.config.update_url, current_version=__version__
                )
            except updater.UpdateError as error:
                raise ApiError(502, "update", str(error)) from error
            self._json({"update": status})
            return
        if parts == ["api", "projects"]:
            records = catalog.load_projects(self.config.projects_root, self.config.extra_projects)
            self._json({"projects": [catalog.project_summary(record) for record in records]})
            return
        if len(parts) >= 3 and parts[0] == "api" and parts[1] == "projects":
            record = self._project(parts[2])
            if parts[3:] == []:
                self._json({"project": catalog.project_summary(record)})
                return
            if parts[3:] == ["cases"]:
                self._cases(record, query)
                return
            if len(parts) == 5 and parts[3] == "cases":
                self._case(record, parts[4])
                return
            if parts[3:] == ["device"]:
                params = self._query(query, {"target"})
                self._json(
                    {
                        "device": probe_target(
                            self.config, record, params.get("target", "")
                        )
                    }
                )
                return
            if parts[3:] == ["device", "adb"]:
                params = self._query(query, {"target"})
                try:
                    payload = devices.adb_overview(
                        self.config, record, target_id=params.get("target", "")
                    )
                except devices.DeviceInfoError as error:
                    raise ApiError(422, "project", str(error), "project") from error
                self._json(payload)
                return
            if parts[3:] == ["device", "info"]:
                self._device_info(record, query)
                return
            if parts[3:] == ["device", "screenshots"]:
                params = self._query(query, {"target"})
                try:
                    items = devices.list_screenshots(record, target_id=params.get("target", ""))
                except devices.DeviceInfoError as error:
                    raise ApiError(422, "project", str(error), "project") from error
                self._json({"project": record.key, "screenshots": items})
                return
            if len(parts) == 6 and parts[3] == "device" and parts[4] == "screenshots":
                params = self._query(query, {"target"})
                try:
                    raw, content_type = devices.read_screenshot(
                        record, parts[5], target_id=params.get("target", "")
                    )
                except FileNotFoundError as error:
                    raise ApiError(404, "not_found", "captura no encontrada") from error
                except devices.DeviceInfoError as error:
                    raise ApiError(400, "screenshot", str(error)) from error
                self._send(200, raw, content_type, cache="no-store")
                return
            if parts[3:] == ["runs"]:
                self._runs(record, query)
                return
            if len(parts) == 5 and parts[3] == "runs":
                self._json({"run": catalog.run_detail(record, parts[4])})
                return
            if len(parts) == 6 and parts[3] == "runs" and parts[5] == "file":
                self._evidence(record, parts[4], query)
                return
            if parts[3:] == ["jobs"]:
                self._json({"jobs": self.manager.list(record.key)})
                return
        if len(parts) >= 3 and parts[0] == "api" and parts[1] == "jobs":
            if len(parts) == 3:
                self._job(parts[2], query)
                return
            if len(parts) == 4 and parts[3] == "log":
                self._job_log(parts[2], query)
                return
        raise ApiError(404, "not_found", "ruta no encontrada")

    def _api_post(self, parts: list[str], query: str) -> None:
        if parts == ["api", "cloud", "config"]:
            self._cloud_configure()
            return
        if parts == ["api", "cloud", "test"]:
            self._cloud_test()
            return
        if parts == ["api", "cloud", "push"]:
            self._cloud_sync(query, cloud.push)
            return
        if parts == ["api", "cloud", "pull"]:
            self._cloud_sync(query, cloud.pull)
            return
        if parts == ["api", "update", "download"]:
            self._download_update()
            return
        if parts == ["api", "update", "apply"]:
            self._apply_update()
            return
        if parts == ["api", "projects"]:
            self._create_project()
            return
        if parts == ["api", "projects", "register"]:
            self._register_project()
            return
        if len(parts) >= 3 and parts[0] == "api" and parts[1] == "projects":
            record = self._project(parts[2])
            rest = parts[3:]
            if rest == ["unregister"]:
                self._unregister_project(record)
                return
            if rest == ["validate"]:
                result = commands.action_project_validate(self.config, record)
                self._json(self._engine(result, extra={"valid": result.exit_code == 0}))
                return
            if rest == ["cases", "validate"]:
                result = commands.action_validate(self.config, record, self._body())
                parsed = commands.parse_issues(result.output)
                self._json(self._engine(result, extra=parsed))
                return
            if rest == ["cases", "compile"]:
                result = commands.action_compile(self.config, record, self._body())
                parsed = commands.parse_compile(result.output)
                skipped = sum(1 for row in parsed if row["status"] == "skipped")
                synced = ""
                if result.exit_code == 0:
                    synced = catalog.ensure_registry(self.config, record)[1]
                self._json(
                    self._engine(
                        result,
                        extra={"cases": parsed, "skipped": skipped, "registry": synced},
                    )
                )
                return
            if rest == ["cases", "new"]:
                result = commands.action_new(self.config, record, self._body())
                parsed = commands.parse_creation(result.stdout, result.stderr)
                synced = ""
                if result.exit_code == 0:
                    synced = catalog.ensure_registry(self.config, record, force=True)[1]
                self._json(self._engine(result, extra={**parsed, "registry": synced}))
                return
            if rest == ["cases", "import"]:
                result = commands.action_import(self.config, record, self._body())
                parsed = commands.parse_creation(result.stdout, result.stderr)
                synced = ""
                if result.exit_code == 0:
                    synced = catalog.ensure_registry(self.config, record)[1]
                self._json(self._engine(result, extra={**parsed, "registry": synced}))
                return
            if rest == ["registry", "sync"]:
                result = commands.action_registry_sync(self.config, record)
                self._json(self._engine(result))
                return
            if rest == ["device", "snapshot"]:
                try:
                    payload = devices.save(self.config, record, self._body())
                except devices.DeviceInfoError as error:
                    message = str(error)
                    if "no hay un dispositivo" in message or "no aplica" in message:
                        raise ApiError(409, "device", message) from error
                    raise ApiError(422, "project", message, "project") from error
                self._json(payload)
                return
            if rest in (
                ["device", "pair"],
                ["device", "connect"],
                ["device", "disconnect"],
                ["device", "tcpip"],
                ["device", "select"],
                ["device", "default"],
            ):
                body = self._body()
                action = rest[1]
                action_map = {
                    "pair": devices.pair_wifi,
                    "connect": devices.connect_wifi,
                    "disconnect": devices.disconnect_wifi,
                    "tcpip": devices.enable_tcpip,
                    "select": devices.select_active_serial,
                    "default": devices.set_default_serial,
                }
                try:
                    payload = action_map[action](self.config, record, body)
                except devices.DeviceInfoError as error:
                    message = str(error)
                    status_code = 409 if "no se encuentra conectado" in message else 422
                    raise ApiError(status_code, "device", message, "target") from error
                target_id = str((payload.get("adb") or {}).get("target") or "").strip()
                key = (record.key, target_id or target_entry(record)["id"])
                active_map = self.server.active_serials  # type: ignore[attr-defined]
                if action in ("connect", "select", "default") and payload.get("serial"):
                    active_map[key] = str(payload["serial"])
                elif action == "pair" and (payload.get("connection") or {}).get("serial"):
                    active_map[key] = str(payload["connection"]["serial"])
                elif action == "tcpip" and payload.get("connected") and payload.get("endpoint"):
                    active_map[key] = str(payload["endpoint"])
                elif action == "disconnect" and active_map.get(key) == payload.get("endpoint"):
                    active_map.pop(key, None)
                self._json(payload)
                return
            if rest == ["device", "screenshot"]:
                body = self._body()
                if isinstance(body, dict) and not body.get("serial"):
                    target_id = str(body.get("target") or "").strip().lower()
                    key = (record.key, target_id or target_entry(record)["id"])
                    active = self.server.active_serials.get(key)  # type: ignore[attr-defined]
                    if active:
                        body = {**body, "serial": active}
                try:
                    payload = devices.capture_screenshot(self.config, record, body)
                except devices.DeviceInfoError as error:
                    message = str(error)
                    status_code = (
                        409
                        if ("no hay un dispositivo" in message or "no se encuentra conectado" in message)
                        else 422
                    )
                    raise ApiError(status_code, "device", message) from error
                self._json(payload)
                return
            if rest == ["runs"]:
                self._create_run(record)
                return
        raise ApiError(404, "not_found", "ruta no encontrada")

    def _project(self, project_id: str) -> catalog.ProjectRecord:
        if not catalog.PROJECT_ID_RE.match(project_id):
            raise ApiError(400, "project_id", "identificador de proyecto no valido", "project")
        records = catalog.load_projects(self.config.projects_root, self.config.extra_projects)
        record = catalog.find_project(records, project_id)
        if record is None:
            raise ApiError(404, "project", f"no existe el proyecto {project_id!r}", "project")
        return record

    def _create_project(self) -> None:
        body = self._body()
        raw_id = body.get("id")
        if isinstance(raw_id, str) and raw_id.strip():
            existing = catalog.load_projects(self.config.projects_root, self.config.extra_projects)
            if catalog.find_project(existing, raw_id.strip()) is not None:
                raise ApiError(
                    409,
                    "duplicate",
                    f"ya existe un proyecto con el id {raw_id.strip()!r}",
                    "id",
                )
        dest, origin, result = commands.action_project_init(self.config, body)
        if result.exit_code != 0:
            detail = result.stderr.strip() or result.output.strip() or f"codigo {result.exit_code}"
            if detail.startswith("ERROR: "):
                detail = detail[7:]
            raise ApiError(422, "project_init", detail)
        if origin == "external":
            try:
                catalog.register_external_project(
                    self.config.projects_root, dest, extra_paths=self.config.extra_projects
                )
            except catalog.CatalogError as error:
                raise ApiError(409, "register", str(error), "external_dir") from error
        records = catalog.load_projects(self.config.projects_root, self.config.extra_projects)
        created_id = str(body.get("id", "")).strip()
        record = catalog.find_project(records, created_id)
        if record is None:
            raise ApiError(500, "project_init", "el proyecto inicializado no pudo cargarse")
        catalog.ensure_registry(self.config, record)
        self._json({"project": catalog.project_summary(record), "valid": True}, status=201)

    def _register_project(self) -> None:
        raw_path = commands.parse_register_path(self._body())
        try:
            record = catalog.register_external_project(
                self.config.projects_root, raw_path, extra_paths=self.config.extra_projects
            )
        except catalog.CatalogError as error:
            message = str(error)
            if "Ya existe" in message:
                raise ApiError(409, "duplicate", message, "path") from error
            raise ApiError(400, "register", message, "path") from error
        catalog.ensure_registry(self.config, record)
        validation = commands.action_project_validate(self.config, record)
        refreshed = self._project(record.key)
        self._json(
            {
                "project": catalog.project_summary(refreshed),
                "valid": validation.exit_code == 0,
                "exit_code": validation.exit_code,
            },
            status=201,
        )

    def _unregister_project(self, record: catalog.ProjectRecord) -> None:
        if record.origin != "external":
            raise ApiError(
                400,
                "origin",
                "solo se pueden desvincular proyectos registrados externamente",
                "project",
            )
        removed = catalog.unregister_external_project(self.config.projects_root, record.key)
        if not removed:
            raise ApiError(404, "project", f"el proyecto {record.key!r} no figura en el registro externo")
        self._json({"unregistered": True, "id": record.key})

    def _download_update(self) -> None:
        body = self._body()
        commands._reject_unknown(body, {"force"})
        force = commands._flag(body, "force", False)
        try:
            deb_path, status = updater.download_verified_package(
                self.config.update_url,
                current_version=__version__,
                force=force,
            )
        except updater.UpdateError as error:
            raise ApiError(422, "update", str(error)) from error
        self._json(
            {
                "downloaded": True,
                "version": status["latest_version"],
                "filename": deb_path.name,
                "sha256": status["artifact"]["sha256"],
                "size": status["artifact"]["size"],
                "cacheCommand": (
                    "sudo apt-get install -y -o DPkg::Lock::Timeout=120 "
                    f"-o APT::Sandbox::User=root ~/.cache/qa-studio/updates/{deb_path.name}"
                ),
            }
        )

    def _apply_update(self) -> None:
        body = self._body()
        commands._reject_unknown(body, set())
        try:
            result = updater.apply_update(
                self.config.update_url, current_version=__version__
            )
        except updater.UpdateError as error:
            message = str(error)
            is_conflict = (
                "cancelada" in message
                or "ya se encuentra" in message
                or "bloqueado" in message
            )
            code_status = 409 if is_conflict else 422
            raise ApiError(code_status, "update", message) from error
        self._json({"update": result})

    def _cloud_status(self) -> None:
        config = cloud.load_config()
        remote_entries: dict[str, dict[str, Any]] = {}
        remote_error = ""
        if config["mode"] == "cloud":
            try:
                remote_entries = {
                    entry["name"]: entry for entry in cloud.remote_databases(config)
                }
            except cloud.CloudError as error:
                remote_error = str(error)
        records = catalog.load_projects(self.config.projects_root, self.config.extra_projects)
        projects: list[dict[str, Any]] = []
        for record in records:
            try:
                state = cloud.status(
                    record.key,
                    config,
                    catalog.db_path(record),
                    remote_entries=remote_entries,
                    remote_error=remote_error,
                )["project"]
            except cloud.CloudError as error:
                state = {
                    "id": record.key,
                    "remote_name": "",
                    "remote_error": str(error),
                    "conflict": False,
                }
            state["name"] = record.name
            state["platform"] = record.platform
            projects.append(state)
        self._json({"cloud": cloud.public_config(config), "projects": projects})

    def _cloud_configure(self) -> None:
        body = self._body()
        commands._reject_unknown(body, {"mode", "base_url", "token", "ca_pem", "auto_sync"})
        config = cloud.load_config()
        if "mode" in body:
            mode = body.get("mode")
            if not isinstance(mode, str) or mode.strip().lower() not in cloud.MODES:
                raise ApiError(400, "mode", "mode debe ser 'local' o 'cloud'", "mode")
            config["mode"] = mode.strip().lower()
        if "base_url" in body:
            raw_url = body.get("base_url")
            if not isinstance(raw_url, str):
                raise ApiError(400, "base_url", "base_url debe ser texto", "base_url")
            try:
                config["base_url"] = cloud.normalize_base_url(raw_url)
            except cloud.CloudError as error:
                raise ApiError(error.status, error.code, str(error), "base_url") from error
        if "token" in body:
            token = body.get("token")
            if token is None:
                token = ""
            if not isinstance(token, str):
                raise ApiError(400, "token", "token debe ser texto", "token")
            if token.strip():
                config["token"] = token.strip()
        if "ca_pem" in body:
            ca_pem = body.get("ca_pem")
            if not isinstance(ca_pem, str):
                raise ApiError(400, "ca_pem", "ca_pem debe ser texto", "ca_pem")
            config["ca_pem"] = ca_pem.strip()
        if "auto_sync" in body:
            config["auto_sync"] = commands._flag(body, "auto_sync", False)
        try:
            cloud.save_config(config)
        except cloud.CloudError as error:
            raise ApiError(error.status, error.code, str(error)) from error
        self._json({"cloud": cloud.public_config(config)})

    def _cloud_test(self) -> None:
        body = self._body()
        commands._reject_unknown(body, set())
        try:
            result = cloud.test_connection()
        except cloud.CloudError as error:
            raise ApiError(error.status, error.code, str(error)) from error
        self._json({"connection": result})

    def _cloud_sync(self, query: str, action: Callable[..., dict[str, Any]]) -> None:
        params = self._query(query, {"project"})
        project_id = params.get("project", "").strip()
        if not project_id:
            raise ApiError(400, "project", "falta el parametro project", "project")
        record = self._project(project_id)
        try:
            result = action(record.key, db_path=catalog.db_path(record))
        except cloud.CloudError as error:
            raise ApiError(error.status, error.code, str(error)) from error
        self._json(result)

    def _query(self, query: str, allowed: set[str]) -> dict[str, str]:
        values = parse_qs(query, keep_blank_values=True)
        unknown = sorted(set(values) - allowed)
        if unknown:
            raise ApiError(400, "query", "parametro no permitido: " + ", ".join(unknown), unknown[0])
        return {key: entries[-1] if entries else "" for key, entries in values.items()}

    def _device_info(self, record: catalog.ProjectRecord, query: str) -> None:
        params = self._query(query, {"refresh", "target", "serial"})
        refresh = params.get("refresh", "")
        if refresh not in ("", "0", "1"):
            raise ApiError(400, "refresh", "refresh solo admite 0 o 1", "refresh")
        target_id = params.get("target", "")
        resolved_target = target_entry(record, target_id)["id"]
        active_map = self.server.active_serials  # type: ignore[attr-defined]
        serial = params.get("serial", "").strip() or active_map.get((record.key, resolved_target)) or None
        try:
            payload = devices.info(
                self.config,
                record,
                refresh=refresh == "1",
                serial=serial,
                target_id=target_id,
            )
        except devices.DeviceInfoError as error:
            raise ApiError(422, "project", str(error), "project") from error
        self._json(payload)

    def _cases(self, record: catalog.ProjectRecord, query: str) -> None:
        params = self._query(query, {"module", "state", "source", "q", "limit", "page", "page_size"})
        module = params.get("module", "")
        if module and module not in record.modules:
            raise ApiError(400, "module", f"el modulo {module!r} no esta declarado", "module")
        state = params.get("state", "")
        if state and state not in CASE_STATES:
            raise ApiError(400, "state", "estado no valido", "state")
        source = params.get("source", "")
        if source and source not in CASE_SOURCES:
            raise ApiError(400, "source", "origen no valido", "source")
        text = params.get("q", "")
        if text and not QUERY_TEXT_RE.match(text):
            raise ApiError(400, "q", "texto de busqueda no valido", "q")
        limit = 0
        if params.get("limit"):
            try:
                limit = int(params["limit"])
            except ValueError as exc:
                raise ApiError(400, "limit", "limit debe ser un entero", "limit") from exc
            if limit < 1 or limit > 1000:
                raise ApiError(400, "limit", "limit debe estar entre 1 y 1000", "limit")
        page = 0
        if params.get("page"):
            try:
                page = int(params["page"])
            except ValueError as exc:
                raise ApiError(400, "page", "page debe ser un entero", "page") from exc
            if page < 1:
                raise ApiError(400, "page", "page debe ser mayor o igual a 1", "page")
        page_size = 0
        if params.get("page_size"):
            try:
                page_size = int(params["page_size"])
            except ValueError as exc:
                raise ApiError(400, "page_size", "page_size debe ser un entero", "page_size") from exc
            if page_size < 1 or page_size > 200:
                raise ApiError(400, "page_size", "page_size debe estar entre 1 y 200", "page_size")

        synced, output = catalog.ensure_registry(self.config, record)
        if not synced:
            raise ApiError(
                502,
                "registry",
                "no se pudo sincronizar el registro: " + output.strip(),
            )
        total = catalog.count_cases(record, module=module, state=state, source=source, text=text)
        if page > 0:
            effective_page_size = page_size or 25
            offset = (page - 1) * effective_page_size
            rows = catalog.list_cases(
                record,
                module=module,
                state=state,
                source=source,
                text=text,
                limit=effective_page_size,
                offset=offset,
            )
            total_pages = max(1, math.ceil(total / effective_page_size)) if total > 0 else 1
            self._json(
                {
                    "project": record.key,
                    "total": total,
                    "page": page,
                    "page_size": effective_page_size,
                    "total_pages": total_pages,
                    "cases": rows,
                    "modules": list(record.modules),
                    "states": list(CASE_STATES),
                }
            )
            return

        rows = catalog.list_cases(record, module=module, state=state, source=source, text=text, limit=limit)
        effective_page_size = limit if limit > 0 else (len(rows) or 1)
        total_pages = max(1, math.ceil(total / effective_page_size)) if total > 0 else 1
        self._json(
            {
                "project": record.key,
                "total": total,
                "page": 1,
                "page_size": effective_page_size,
                "total_pages": total_pages,
                "cases": rows,
                "modules": list(record.modules),
                "states": list(CASE_STATES),
            }
        )

    def _case(self, record: catalog.ProjectRecord, case_id: str) -> None:
        if not catalog.CASE_ID_RE.match(case_id):
            raise ApiError(400, "case_id", "identificador de caso no valido", "case")
        catalog.ensure_registry(self.config, record)
        row = catalog.get_case(record, case_id)
        if row is None:
            raise ApiError(404, "case", f"no existe el caso {case_id!r}", "case")
        result = commands.action_case_show(self.config, record, case_id)
        self._json(
            {
                "case": row,
                "show": self._engine(result),
            }
        )

    def _runs(self, record: catalog.ProjectRecord, query: str) -> None:
        params = self._query(query, {"limit"})
        limit = 50
        if params.get("limit"):
            try:
                limit = int(params["limit"])
            except ValueError as exc:
                raise ApiError(400, "limit", "limit debe ser un entero", "limit") from exc
            if limit < 1 or limit > 200:
                raise ApiError(400, "limit", "limit debe estar entre 1 y 200", "limit")
        self._json(
            {
                "project": record.key,
                "runPrefix": record.run_prefix,
                "runs": catalog.list_runs(record, limit=limit),
            }
        )

    def _evidence(self, record: catalog.ProjectRecord, run_name: str, query: str) -> None:
        params = self._query(query, {"path"})
        relative = params.get("path", "")
        if not relative:
            raise ApiError(400, "path", "falta el parametro path", "path")
        path, content_type = catalog.resolve_evidence(record, run_name, relative)
        payload = path.read_bytes()
        self._send(200, payload, content_type, cache="no-store")

    def _job(self, job_id: str, query: str) -> None:
        params = self._query(query, {"since"})
        since = self._since(params)
        snapshot = self.manager.snapshot(job_id, since=since)
        if snapshot is None:
            raise ApiError(404, "job", f"no existe el trabajo {job_id!r}", "job")
        self._json(snapshot)

    def _job_log(self, job_id: str, query: str) -> None:
        params = self._query(query, {"since"})
        since = self._since(params)
        snapshot = self.manager.snapshot(job_id, since=since)
        if snapshot is None:
            raise ApiError(404, "job", f"no existe el trabajo {job_id!r}", "job")
        self._json(
            {
                "id": snapshot["id"],
                "state": snapshot["state"],
                "lines": snapshot["lines"],
                "next_seq": snapshot["next_seq"],
                "first_seq": snapshot["first_seq"],
            }
        )

    def _since(self, params: dict[str, str]) -> int:
        raw = params.get("since", "")
        if not raw:
            return 0
        try:
            value = int(raw)
        except ValueError as exc:
            raise ApiError(400, "since", "since debe ser un entero", "since") from exc
        if value < 0 or value > 10_000_000:
            raise ApiError(400, "since", "since fuera de rango", "since")
        return value

    def _create_run(self, record: catalog.ProjectRecord) -> None:
        body = self._body()
        raw_target = body.get("target", "")
        if raw_target is not None and not isinstance(raw_target, str):
            raise ApiError(400, "target", "target debe ser texto", "target")
        target = target_entry(record, (raw_target or "").strip().lower())
        active_map = self.server.active_serials  # type: ignore[attr-defined]
        selected_serial = (
            active_map.get((record.key, target["id"]), "")
            if target["platform"] == "android"
            else ""
        )
        if body.get("dry_run") is not True:
            probe = probe_target(self.config, record, target["id"])
            if selected_serial:
                matching = [
                    d for d in probe.get("devices", []) if d.get("serial") == selected_serial
                ]
                if not matching or not matching[0].get("connected"):
                    active_map.pop((record.key, target["id"]), None)
                    selected_serial = ""
            if not probe["available"]:
                message = probe.get("reason") or (
                    "no hay un dispositivo conectado: conecte por USB o Depuracion Wi-Fi, o use dry-run"
                )
                if target["platform"] == "android" and not probe.get("reason"):
                    message = "no hay un dispositivo conectado: conecte por USB o Depuracion Wi-Fi, o use dry-run"
                raise ApiError(409, "device", message)
        job_id = uuid.uuid4().hex[:8]
        plan = commands.build_run(record, body, job_id, active_serial=selected_serial)
        if record.output_root is None:
            raise ApiError(400, "output", "el proyecto no declara outputRoot valido")
        seed = engineproc.run_engine(
            self.config,
            record.config_path,
            record.directory,
            plan.seed_argv,
            timeout=min(self.config.action_timeout_s, 120.0),
        )
        if seed.exit_code != 0:
            raise ApiError(
                422,
                "selection",
                "la seleccion no es valida: " + (seed.output.strip() or f"codigo {seed.exit_code}"),
            )
        selection = commands.parse_selection(seed.output)
        snapshot = self.manager.submit(
            job_id=job_id,
            project_id=record.key,
            config_path=record.config_path,
            workdir=record.directory,
            argv=plan.argv,
            display=plan.display,
            out_rel=plan.out_rel,
            output_root=record.output_root,
            seed_cases=selection["cases"] + selection["quarantined"],
            target=target["id"],
            platform=target["platform"],
        )
        self._json({"job": snapshot, "selection": selection}, status=202)

    def _engine(self, result: engineproc.EngineResult, extra: dict[str, Any] | None = None) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "exit_code": result.exit_code,
            "command": list(result.command),
            "stdout": result.stdout,
            "stderr": result.stderr,
            "output": result.output,
        }
        if extra:
            payload.update(extra)
        return payload

    def _body(self) -> Any:
        length_header = self.headers.get("Content-Length")
        if not length_header:
            return {}
        try:
            length = int(length_header)
        except ValueError as exc:
            raise ApiError(400, "body", "Content-Length no valido") from exc
        if length < 0:
            raise ApiError(400, "body", "Content-Length no valido")
        if length > self.config.max_body_bytes:
            raise ApiError(413, "body", "el cuerpo supera el limite permitido")
        raw = self.rfile.read(length)
        if not raw:
            return {}
        content_type = self.headers.get("Content-Type", "").split(";")[0].strip().lower()
        if content_type and content_type != "application/json":
            raise ApiError(415, "body", "el cuerpo debe ser application/json")
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ApiError(400, "body", f"JSON invalido: {exc}") from exc
        if not isinstance(payload, dict):
            raise ApiError(400, "body", "el cuerpo debe ser un objeto JSON")
        return payload

    def _page(self, path: str, head_only: bool) -> None:
        if path == "/favicon.ico":
            self._send(204, b"", "text/plain; charset=utf-8", head_only=head_only)
            return
        if path in STATIC_FILES:
            name, content_type = STATIC_FILES[path]
            target = self.config.web_root / name
            if not target.is_file():
                raise ApiError(500, "static", f"falta el recurso {name}")
            self._send(200, target.read_bytes(), content_type, cache="no-cache", head_only=head_only)
            return
        view = "projects"
        if path not in ("/", "/projects", "/cases", "/intake", "/device", "/run", "/results", "/settings"):
            raise ApiError(404, "not_found", "pantalla no encontrada")
        if path != "/" and path != "/projects":
            view = path.lstrip("/")
        index = self.config.web_root / "index.html"
        if not index.is_file():
            raise ApiError(500, "static", "falta index.html en web/")
        html = index.read_text(encoding="utf-8").replace("__INITIAL_VIEW__", view)
        self._send(
            200,
            html.encode("utf-8"),
            "text/html; charset=utf-8",
            cache="no-store",
            head_only=head_only,
        )

    def _json(self, payload: Any, status: int = 200) -> None:
        body = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
        self._send(status, body, "application/json; charset=utf-8", cache="no-store")

    def _error(self, status: int, code: str, message: str, field: str = "") -> None:
        if getattr(self, "_responded", False):
            return
        payload = {"error": {"code": code, "message": message}}
        if field:
            payload["error"]["field"] = field
        try:
            self._json(payload, status=status)
        except (BrokenPipeError, ConnectionResetError):
            return

    def _send(
        self,
        status: int,
        payload: bytes,
        content_type: str,
        cache: str = "no-store",
        head_only: bool = False,
    ) -> None:
        self._responded = True
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", cache)
        self.send_header("Connection", "close")
        for key, value in SECURITY_HEADERS.items():
            self.send_header(key, value)
        self.end_headers()
        self.close_connection = True
        if not head_only and payload:
            self.wfile.write(payload)


def create_server(
    config: StudioConfig,
    host: str | None = None,
    port: int | None = None,
) -> ThreadingHTTPServer:
    resolved = config.resolved()
    target_host = host or resolved.host
    if not is_loopback(target_host):
        raise ValueError("el Studio solo acepta direcciones de loopback")
    manager = jobs.JobManager(resolved)
    server = ThreadingHTTPServer(
        (target_host, resolved.port if port is None else port),
        StudioHandler,
    )
    server.daemon_threads = True
    server.studio_config = resolved  # type: ignore[attr-defined]
    server.job_manager = manager  # type: ignore[attr-defined]
    server.active_serials = {}  # type: ignore[attr-defined]
    return server


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="qa-studio",
        description="QA Studio local sobre el motor de suites (solo 127.0.0.1).",
    )
    parser.add_argument("--port", type=int, default=8765, help="Puerto local (0 = efimero)")
    parser.add_argument("--host", default="127.0.0.1", help="Direccion de escucha; solo loopback")
    parser.add_argument(
        "--projects-root",
        default=str(StudioConfig().projects_root),
        help="Directorio que contiene el contenido central de proyectos",
    )
    parser.add_argument(
        "--extra-project",
        action="append",
        default=[],
        dest="extra_projects",
        help="Ruta adicional a un directorio o project.json externo (repetible)",
    )
    parser.add_argument("--quiet", action="store_true", help="No registra cada peticion HTTP")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if not is_loopback(args.host):
        print("ERROR: el Studio solo acepta direcciones de loopback (127.0.0.1).", file=sys.stderr)
        return 2
    config = StudioConfig(
        projects_root=Path(args.projects_root),
        extra_projects=tuple(Path(item) for item in args.extra_projects),
        host=args.host,
        port=args.port,
    )
    if not config.engine_cli.is_file():
        print(f"ERROR: no se encontro el CLI del motor: {config.engine_cli}", file=sys.stderr)
        return 2
    try:
        server = create_server(config)
    except ValueError as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 2
    except OSError as error:
        print(
            f"ERROR: no se pudo escuchar en {args.host}:{args.port}: {error}",
            file=sys.stderr,
        )
        return 2
    server.quiet = args.quiet  # type: ignore[attr-defined]
    address = server.server_address
    print(f"QA Studio {__version__} en http://{address[0]}:{address[1]} (Ctrl+C para detener)")
    try:
        server.serve_forever(poll_interval=0.2)
    except KeyboardInterrupt:
        print("")
    finally:
        server.shutdown()
        server.job_manager.close()  # type: ignore[attr-defined]
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
