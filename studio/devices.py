"""Consulta de informacion del dispositivo y gestion de conexiones ADB Wi-Fi para el Studio."""

from __future__ import annotations

import json
import re
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote

from engine import adb_wifi
from engine import device as engine_device
from engine import deviceinfo as engine_deviceinfo
from engine import project as engine_project
from studio import catalog, commands
from studio.config import StudioConfig

EMPTY_INFO = {section: None for section in engine_deviceinfo.SECTIONS}


class DeviceInfoError(RuntimeError):
    """El proyecto o el dispositivo no permiten construir la respuesta."""


def _engine_project(record: catalog.ProjectRecord, target_id: str = "") -> engine_project.Project:
    try:
        project = engine_project.load_project(record.config_path)
        return engine_project.select_target(project, target_id)
    except Exception as error:
        raise DeviceInfoError(str(error)) from error


def _target(record: catalog.ProjectRecord, target_id: str = "") -> dict[str, Any]:
    targets = record.targets
    if not targets:
        raise DeviceInfoError("el proyecto no declara destinos")
    if not target_id:
        return targets[0]
    for target in targets:
        if target["id"] == target_id:
            return target
    raise DeviceInfoError(f"el destino {target_id!r} no esta declarado")


def _maestro_available(project: engine_project.Project) -> bool:
    try:
        engine_device.resolve_maestro(project, None)
        return True
    except Exception:
        return False


def _web_info(record: catalog.ProjectRecord, project: engine_project.Project) -> dict[str, Any]:
    width = height = None
    viewport = project.viewport or ""
    if "x" in viewport:
        left, _, right = viewport.partition("x")
        if left.isdigit() and right.isdigit():
            width, height = int(left), int(right)
    available = _maestro_available(project)
    info = {section: None for section in engine_deviceinfo.SECTIONS}
    info["connection"] = {
        "serial": project.target_id,
        "state": "web",
        "transport": "browser",
        "model": project.browser,
        "product": "",
        "transport_id": "",
    }
    info["identity"] = {"model": project.browser, "android_release": None, "sdk": None}
    info["display"] = {
        "width": width,
        "height": height,
        "density": None,
        "orientation": "landscape" if width and height and width >= height else "portrait",
    }
    info["app"] = {"installed": True, "versionName": None, "versionCode": None}
    info["environment"] = {"headless": project.headless, "url": project.base_url}
    info["tools"] = {
        "maestro_present": available,
        "maestro_version": None,
        "adb_version": None,
        "java_home": str(project.java_home) if project.java_home else None,
    }
    return {
        "project": record.key,
        "target": project.target_id,
        "platform": "web",
        "available": available,
        "source": "target",
        "snapshot": "",
        "cache_ttl_s": 0,
        "collected_at": None,
        "age_s": 0,
        "url": project.base_url,
        "browser": project.browser,
        "headless": project.headless,
        "viewport": project.viewport,
        "info": info,
        "warnings": []
        if available
        else [{"command": "maestro", "error": "maestro no esta disponible en este equipo"}],
    }


def _connected(payload: dict[str, Any]) -> bool:
    return engine_deviceinfo.has_device(payload)


def _view(
    record: catalog.ProjectRecord,
    project: engine_project.Project,
    payload: dict[str, Any],
    source: str,
    extra_warnings: list[dict[str, str]] | None = None,
    available: bool | None = None,
) -> dict[str, Any]:
    warnings = list(payload.get("warnings") or [])
    if extra_warnings:
        warnings.extend(extra_warnings)
    age = engine_deviceinfo.age_seconds(payload) if source != "none" else None
    info = payload.get("info") if isinstance(payload.get("info"), dict) else {}
    complete = dict(EMPTY_INFO)
    complete.update(info)
    return {
        "project": record.key,
        "target": project.target_id,
        "platform": project.platform,
        "available": _connected(payload) if available is None else available,
        "source": source,
        "snapshot": engine_deviceinfo.snapshot_path(project).name,
        "cache_ttl_s": project.device_info_ttl_s,
        "collected_at": payload.get("collected_at") if source != "none" else None,
        "age_s": None if age is None else round(age, 1),
        "info": complete,
        "warnings": warnings,
    }


def info(
    config: StudioConfig,
    record: catalog.ProjectRecord,
    refresh: bool = False,
    serial: str | None = None,
    target_id: str = "",
) -> dict[str, Any]:
    project = _engine_project(record, target_id)
    if project.platform == "web":
        return _web_info(record, project)
    explicit_serial = adb_wifi.validate_serial(serial) if serial and serial.strip() else None
    cached = engine_deviceinfo.load_snapshot(project)
    cached_serial = (
        ((cached.get("info") or {}).get("connection") or {}).get("serial")
        if isinstance(cached, dict)
        else None
    )
    cache_matches = explicit_serial is None or cached_serial == explicit_serial
    if not refresh and cached and cache_matches and engine_deviceinfo.is_fresh(cached, project.device_info_ttl_s):
        online = engine_deviceinfo.device_online(project, explicit_serial)
        return _view(record, project, cached, "cache", available=online)
    live = engine_deviceinfo.collect(project, explicit_serial)
    if _connected(live):
        return _view(record, project, live, "live")
    if cached and cache_matches:
        notice = {
            "command": "adb devices -l",
            "error": "dispositivo desconectado; se muestra el ultimo snapshot guardado",
        }
        return _view(record, project, cached, "cache", [notice], available=False)
    return _view(record, project, live, "none")


def save(
    config: StudioConfig,
    record: catalog.ProjectRecord,
    body: Any = None,
    serial: str | None = None,
) -> dict[str, Any]:
    payload_in = commands._body(body)
    commands._reject_unknown(payload_in, {"target", "serial"})
    target_id = commands._text(payload_in, "target", "", max_length=40).lower()
    body_serial = commands._text(payload_in, "serial", "", max_length=128)
    effective_serial = serial or body_serial or None
    if effective_serial:
        effective_serial = adb_wifi.validate_serial(effective_serial)
    project = _engine_project(record, target_id)
    if project.platform == "web":
        raise DeviceInfoError("el snapshot no aplica a un destino web")
    live = engine_deviceinfo.collect(project, effective_serial)
    if not _connected(live):
        raise DeviceInfoError("no hay un dispositivo conectado para guardar el snapshot")
    path = engine_deviceinfo.save_snapshot(project, live)
    try:
        relative = str(path.relative_to(project.root))
    except ValueError:
        relative = path.name
    payload = _view(record, project, live, "live")
    payload["saved"] = True
    payload["path"] = relative
    return payload


def _android_project_and_adb(
    record: catalog.ProjectRecord, target_id: str = ""
) -> tuple[engine_project.Project, str, list[dict[str, str]]]:
    project = _engine_project(record, target_id)
    if project.platform != "android":
        raise DeviceInfoError("la gestion ADB solo aplica a destinos Android")
    binary = engine_device.adb_binary(project)
    declared = [
        {"serial": d.serial, "label": d.label, "role": d.role}
        for d in project.devices
    ]
    return project, binary, declared


def adb_overview(
    config: StudioConfig,
    record: catalog.ProjectRecord,
    target_id: str = "",
) -> dict[str, Any]:
    project = _engine_project(record, target_id)
    if project.platform != "android":
        return {
            "project": record.key,
            "target": project.target_id,
            "platform": project.platform,
            "adb_available": False,
            "adb_version": None,
            "mdns_available": False,
            "default_serial": "",
            "devices": [],
            "mdns": [],
        }
    binary = engine_device.adb_binary(project)
    declared = [
        {"serial": d.serial, "label": d.label, "role": d.role}
        for d in project.devices
    ]
    discovered = adb_wifi.discover_adb(binary, declared=declared, timeout=config.adb_timeout_s)
    default_serial = project.default_serial
    if ":" in default_serial:
        def_host = default_serial.split(":", 1)[0]
        for dev in discovered.get("devices", []):
            dev_serial = dev.get("serial", "")
            if dev.get("connected") and ":" in dev_serial and dev_serial.split(":", 1)[0] == def_host:
                default_serial = dev_serial
                break

    return {
        "project": record.key,
        "target": project.target_id,
        "platform": "android",
        "default_serial": default_serial,
        **discovered,
    }


def pair_wifi(
    config: StudioConfig,
    record: catalog.ProjectRecord,
    body: Any,
) -> dict[str, Any]:
    payload = commands._body(body)
    commands._reject_unknown(payload, {"endpoint", "code", "connect_endpoint", "target"})
    target_id = commands._text(payload, "target", "", max_length=40).lower()
    endpoint = commands._text(payload, "endpoint", required=True, max_length=128)
    code = commands._text(payload, "code", required=True, max_length=24)
    connect_ep = commands._text(payload, "connect_endpoint", "", max_length=128)

    _project, binary, _declared = _android_project_and_adb(record, target_id)
    paired = adb_wifi.pair_wifi(binary, endpoint, code, timeout=20.0)

    # Intento automatico de conexion: si no se declaro connect_endpoint explicito,
    # busca en los servicios mDNS activos un endpoint connect que coincida con el host vinculado.
    if not connect_ep:
        pair_host = endpoint.split(":", 1)[0].strip("[]")
        try:
            overview = adb_overview(config, record, target_id)
            for svc in overview.get("mdns", []):
                if svc.get("kind") == "connect":
                    svc_ep = svc.get("endpoint", "")
                    if pair_host in svc_ep:
                        connect_ep = svc_ep
                        break
        except Exception:
            connect_ep = ""

    connected_info = None
    if connect_ep:
        try:
            connected_info = adb_wifi.connect_wifi(binary, connect_ep, timeout=15.0)
        except adb_wifi.AdbWifiError as exc:
            connected_info = {"connected": False, "error": str(exc), "endpoint": connect_ep}

    return {
        **paired,
        "connection": connected_info,
        "adb": adb_overview(config, record, target_id),
    }


def connect_wifi(
    config: StudioConfig,
    record: catalog.ProjectRecord,
    body: Any,
) -> dict[str, Any]:
    payload = commands._body(body)
    commands._reject_unknown(payload, {"endpoint", "target"})
    target_id = commands._text(payload, "target", "", max_length=40).lower()
    endpoint = commands._text(payload, "endpoint", required=True, max_length=128)

    _project, binary, _declared = _android_project_and_adb(record, target_id)
    res = adb_wifi.connect_wifi(binary, endpoint, timeout=15.0)
    return {
        **res,
        "adb": adb_overview(config, record, target_id),
    }


def disconnect_wifi(
    config: StudioConfig,
    record: catalog.ProjectRecord,
    body: Any,
) -> dict[str, Any]:
    payload = commands._body(body)
    commands._reject_unknown(payload, {"endpoint", "target"})
    target_id = commands._text(payload, "target", "", max_length=40).lower()
    endpoint = commands._text(payload, "endpoint", required=True, max_length=128)

    _project, binary, _declared = _android_project_and_adb(record, target_id)
    res = adb_wifi.disconnect_wifi(binary, endpoint, timeout=10.0)
    return {
        **res,
        "adb": adb_overview(config, record, target_id),
    }


def enable_tcpip(
    config: StudioConfig,
    record: catalog.ProjectRecord,
    body: Any,
) -> dict[str, Any]:
    payload = commands._body(body)
    commands._reject_unknown(payload, {"serial", "port", "target"})
    target_id = commands._text(payload, "target", "", max_length=40).lower()
    project, binary, _declared = _android_project_and_adb(record, target_id)
    raw_serial = commands._text(payload, "serial", "", max_length=128)
    raw_port = payload.get("port", adb_wifi.DEFAULT_TCPIP_PORT)
    if isinstance(raw_port, bool) or not isinstance(raw_port, int):
        raise commands.ValidationError("'port' debe ser un entero entre 1024 y 65535", "port")
    usb_serial = raw_serial or project.default_serial
    res = adb_wifi.enable_tcpip_from_usb(binary, usb_serial, port=raw_port, timeout=15.0)
    return {
        **res,
        "adb": adb_overview(config, record, target_id),
    }


def set_default_serial(
    config: StudioConfig,
    record: catalog.ProjectRecord,
    body: Any,
) -> dict[str, Any]:
    payload = commands._body(body)
    commands._reject_unknown(payload, {"serial", "label", "target"})
    target_id = commands._text(payload, "target", "", max_length=40).lower()
    serial = adb_wifi.validate_serial(
        commands._text(payload, "serial", required=True, max_length=128),
        field="serial",
    )
    label = commands._text(payload, "label", "", max_length=80) or serial
    project = _engine_project(record, target_id)
    if project.platform != "android":
        raise DeviceInfoError("solo los destinos Android admiten serial predeterminado")

    raw_cfg = json.loads(record.config_path.read_text(encoding="utf-8"))
    new_entry = {"serial": serial, "label": label, "role": "primary"}

    def _upsert(items: Any) -> list[dict[str, str]]:
        def _is_same_endpoint_or_host(old_item: dict) -> bool:
            old_serial = str(old_item.get("serial") or "")
            if old_serial == serial:
                return True
            if ":" in serial and ":" in old_serial:
                new_host = serial.split(":", 1)[0]
                old_host = old_serial.split(":", 1)[0]
                if new_host and new_host == old_host:
                    return True
            return False

        existing = [
            item
            for item in (items if isinstance(items, list) else [])
            if isinstance(item, dict) and not _is_same_endpoint_or_host(item)
        ]
        for item in existing:
            if item.get("role") == "primary":
                item["role"] = "secondary"
        return [new_entry, *existing]

    updated_target = False
    if isinstance(raw_cfg.get("targets"), list):
        for entry in raw_cfg["targets"]:
            if not isinstance(entry, dict):
                continue
            tid = str(entry.get("id") or entry.get("platform") or "").strip().lower()
            if tid == project.target_id and str(entry.get("platform") or "").lower() == "android":
                entry["devices"] = _upsert(entry.get("devices"))
                updated_target = True
                break
    if not updated_target:
        raw_cfg["devices"] = _upsert(raw_cfg.get("devices"))

    tmp_path = record.config_path.with_name(record.config_path.name + ".tmp")
    tmp_path.write_text(json.dumps(raw_cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp_path.replace(record.config_path)

    refreshed_records = catalog.load_projects(config.projects_root, config.extra_projects)
    refreshed = catalog.find_project(refreshed_records, record.key) or record
    return {
        "updated": True,
        "serial": serial,
        "label": label,
        "project": catalog.project_summary(refreshed),
        "adb": adb_overview(config, refreshed, target_id),
    }


def select_active_serial(
    config: StudioConfig,
    record: catalog.ProjectRecord,
    body: Any,
) -> dict[str, Any]:
    payload = commands._body(body)
    commands._reject_unknown(payload, {"serial", "target"})
    target_id = commands._text(payload, "target", "", max_length=40).lower()
    serial = adb_wifi.validate_serial(
        commands._text(payload, "serial", required=True, max_length=128),
        field="serial",
    )
    overview = adb_overview(config, record, target_id)
    if overview.get("platform") != "android":
        raise DeviceInfoError("la seleccion de serial ADB solo aplica a destinos Android")
    matching = [d for d in overview.get("devices", []) if d.get("serial") == serial]
    if not matching or not matching[0].get("connected"):
        raise DeviceInfoError(f"el dispositivo {serial} no se encuentra conectado por ADB")
    return {
        "selected": True,
        "serial": serial,
        "target": overview["target"],
        "adb": overview,
    }


PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
SCREENSHOT_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,120}\.png$")
SCREENSHOT_LABEL_SLUG_RE = re.compile(r"[^A-Za-z0-9._-]+")


def screenshots_dir(record: catalog.ProjectRecord, target_id: str = "") -> Path:
    project = _engine_project(record, target_id)
    return project.output_root / "screenshots"


def _screenshot_entry(record: catalog.ProjectRecord, path: Path, serial: str = "") -> dict[str, Any]:
    stat = path.stat()
    captured = datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return {
        "filename": path.name,
        "serial": serial,
        "captured_at": captured,
        "bytes": stat.st_size,
        "url": f"/api/projects/{quote(record.key, safe='')}/device/screenshots/{quote(path.name, safe='')}",
        "path": str(path),
    }


def capture_screenshot(
    config: StudioConfig,
    record: catalog.ProjectRecord,
    body: Any,
) -> dict[str, Any]:
    payload = commands._body(body)
    commands._reject_unknown(payload, {"serial", "target", "label"})
    target_id = commands._text(payload, "target", "", max_length=40).lower()
    requested_serial = commands._text(payload, "serial", "", max_length=128)
    label_raw = commands._text(payload, "label", "", max_length=64)

    project, binary, _declared = _android_project_and_adb(record, target_id)
    overview = adb_overview(config, record, target_id)
    connected = [d for d in overview.get("devices", []) if d.get("connected")]

    serial = ""
    if requested_serial:
        serial = adb_wifi.validate_serial(requested_serial, field="serial")
        if not any(d.get("serial") == serial for d in connected):
            raise DeviceInfoError(f"el dispositivo {serial} no se encuentra conectado por ADB")
    else:
        default_serial = overview.get("default_serial") or ""
        if default_serial and any(d.get("serial") == default_serial for d in connected):
            serial = default_serial
        elif connected:
            serial = str(connected[0].get("serial") or "")
        else:
            raise DeviceInfoError("no hay un dispositivo Android conectado para capturar pantalla")

    try:
        proc = subprocess.run(
            [str(binary), "-s", serial, "exec-out", "screencap", "-p"],
            capture_output=True,
            timeout=20.0,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise DeviceInfoError("tiempo de espera agotado al capturar pantalla por ADB") from exc
    except OSError as exc:
        raise DeviceInfoError(f"no se pudo ejecutar ADB para capturar pantalla: {exc}") from exc

    data = proc.stdout or b""
    if proc.returncode != 0 or not data.startswith(PNG_MAGIC):
        stderr = (proc.stderr or b"").decode("utf-8", errors="replace").strip()
        raise DeviceInfoError(
            "no se pudo capturar la pantalla del dispositivo"
            + (f": {stderr}" if stderr else " (respuesta PNG no valida)")
        )

    stamp = datetime.now(tz=timezone.utc).strftime("%Y%m%d-%H%M%S")
    slug = SCREENSHOT_LABEL_SLUG_RE.sub("-", label_raw).strip("-._")[:48]
    filename = f"{stamp}-{slug}.png" if slug else f"{stamp}.png"
    target_dir = project.output_root / "screenshots"
    target_dir.mkdir(parents=True, exist_ok=True)
    destination = target_dir / filename
    counter = 1
    while destination.exists():
        stem = filename[:-4]
        destination = target_dir / f"{stem}-{counter}.png"
        counter += 1
    tmp = destination.with_suffix(".png.tmp")
    tmp.write_bytes(data)
    tmp.replace(destination)

    return {
        "screenshot": _screenshot_entry(record, destination, serial=serial),
        "screenshots": list_screenshots(record, target_id=target_id),
    }


def list_screenshots(
    record: catalog.ProjectRecord,
    target_id: str = "",
    limit: int = 30,
) -> list[dict[str, Any]]:
    directory = screenshots_dir(record, target_id)
    if not directory.is_dir():
        return []
    files = [
        path
        for path in directory.iterdir()
        if path.is_file() and SCREENSHOT_NAME_RE.match(path.name)
    ]
    files.sort(key=lambda item: item.stat().st_mtime, reverse=True)
    return [_screenshot_entry(record, path) for path in files[:limit]]


def read_screenshot(
    record: catalog.ProjectRecord,
    filename: str,
    target_id: str = "",
) -> tuple[bytes, str]:
    if not SCREENSHOT_NAME_RE.match(filename):
        raise DeviceInfoError("nombre de captura no valido")
    directory = screenshots_dir(record, target_id).resolve()
    target = (directory / filename).resolve()
    try:
        target.relative_to(directory)
    except ValueError as exc:
        raise DeviceInfoError("ruta de captura fuera del directorio permitido") from exc
    if not target.is_file():
        raise FileNotFoundError(filename)
    return target.read_bytes(), "image/png"


__all__ = [
    "DeviceInfoError",
    "adb_overview",
    "capture_screenshot",
    "connect_wifi",
    "disconnect_wifi",
    "enable_tcpip",
    "info",
    "list_screenshots",
    "pair_wifi",
    "read_screenshot",
    "save",
    "screenshots_dir",
    "select_active_serial",
    "set_default_serial",
]
