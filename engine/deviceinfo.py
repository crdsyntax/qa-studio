"""Informacion del dispositivo por adb: identidad, pantalla, bateria y entorno.

Cada comando usa un timeout corto y un fallo deja la seccion en ``None`` con una
entrada en ``warnings``. El modulo no inventa valores: un dato ausente es ``None``.
"""

from __future__ import annotations

import json
import os
import re
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from engine import device
from engine import project as project_module

DEFAULT_TIMEOUT_S = 5.0
SECTIONS = (
    "connection",
    "identity",
    "display",
    "battery",
    "storage",
    "app",
    "environment",
    "tools",
)
SCREEN_ENV_KEYS = (
    "DEVICE_SCREEN_WIDTH",
    "DEVICE_SCREEN_HEIGHT",
    "DEVICE_DENSITY_DPI",
    "DEVICE_DP_WIDTH",
    "DEVICE_DP_HEIGHT",
    "DEVICE_ORIENTATION",
)
DEVICE_STATES = ("device", "offline", "unauthorized")
ORIENTATION_MAP = {0: "portrait", 2: "portrait", 1: "landscape", 3: "landscape"}
BATTERY_STATUS = {
    1: "unknown",
    2: "charging",
    3: "discharging",
    4: "not_charging",
    5: "full",
}
NAVIGATION_MODES = {"0": "3-button", "1": "2-button", "2": "gesture"}


def now_utc() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _text(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    stripped = value.strip()
    return stripped or None


def _first_line(text: str) -> str:
    for line in text.splitlines():
        stripped = line.strip()
        if stripped:
            return stripped
    return ""


def _short(text: str, limit: int = 240) -> str:
    line = _first_line(text)
    return line[:limit]


def _int(value: Any) -> int | None:
    if value is None:
        return None
    match = re.search(r"[-+]?\d+", str(value))
    return int(match.group(0)) if match else None


def _float(value: Any) -> float | None:
    if value is None:
        return None
    match = re.search(r"[-+]?\d+(?:\.\d+)?", str(value))
    return float(match.group(0)) if match else None


def _bool(value: Any) -> bool | None:
    if value is None:
        return None
    lowered = str(value).strip().lower()
    if lowered in ("1", "true", "yes", "on", "awake"):
        return True
    if lowered in ("0", "false", "no", "off", "asleep", "null"):
        return False
    return None


def _round(value: float | None, digits: int = 1) -> float | None:
    return None if value is None else round(value, digits)


def serial_transport(serial: str) -> str:
    if ":" in serial or "._adb-tls-" in serial or serial.endswith("._tcp"):
        return "tcpip"
    return "usb"


def parse_devices_l(text: str) -> dict[str, dict[str, Any]]:
    devices: dict[str, dict[str, Any]] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("List of devices") or line.startswith("*"):
            continue
        fields = line.split()
        if len(fields) < 2:
            continue
        serial = fields[0]
        entry: dict[str, Any] = {
            "serial": serial,
            "state": fields[1],
            "transport": serial_transport(serial),
            "model": None,
            "product": None,
            "transport_id": None,
        }
        for field in fields[2:]:
            if ":" not in field:
                continue
            key, value = field.split(":", 1)
            if key in ("model", "product"):
                entry[key] = value
            elif key == "transport_id":
                entry[key] = value
            elif key == "usb":
                entry["transport"] = "usb"
            elif key == "tcpip":
                entry["transport"] = "tcpip"
        devices[serial] = entry
    return devices


def parse_getprop(text: str) -> dict[str, str]:
    properties: dict[str, str] = {}
    for line in text.splitlines():
        match = re.match(r"^\[(?P<key>[^\]]+)\]:\s*\[(?P<value>.*)\]$", line.strip())
        if match:
            properties[match.group("key")] = match.group("value")
    return properties


def parse_cpu_cores(text: str | None) -> int | None:
    if not text:
        return None
    count = len(re.findall(r"^\s*processor\s*:", text, re.MULTILINE))
    return count or None


def parse_wm_size(text: str) -> dict[str, int | None]:
    physical = re.search(r"Physical size:\s*(\d+)x(\d+)", text)
    override = re.search(r"Override size:\s*(\d+)x(\d+)", text)
    physical_width = int(physical.group(1)) if physical else None
    physical_height = int(physical.group(2)) if physical else None
    override_width = int(override.group(1)) if override else None
    override_height = int(override.group(2)) if override else None
    return {
        "physical_width": physical_width,
        "physical_height": physical_height,
        "override_width": override_width,
        "override_height": override_height,
        "width": override_width or physical_width,
        "height": override_height or physical_height,
    }


def parse_wm_density(text: str) -> dict[str, int | None]:
    physical = re.search(r"Physical density:\s*(\d+)", text)
    override = re.search(r"Override density:\s*(\d+)", text)
    physical_density = int(physical.group(1)) if physical else None
    override_density = int(override.group(1)) if override else None
    return {
        "physical_density": physical_density,
        "override_density": override_density,
        "density": override_density or physical_density,
    }


def parse_orientation(text: str | None) -> str | None:
    if not text:
        return None
    surface = re.search(r"SurfaceOrientation:\s*(\d)", text)
    if surface:
        return ORIENTATION_MAP.get(int(surface.group(1)))
    rotation = re.search(r"(?:mCurrentRotation|mRotation|rotation)\s*[=:]\s*ROTATION_(\d)", text)
    if rotation:
        return ORIENTATION_MAP.get(int(rotation.group(1)))
    rotation = re.search(r"(?:mCurrentRotation|mRotation)\s*[=:]\s*(\d)", text)
    if rotation:
        return ORIENTATION_MAP.get(int(rotation.group(1)))
    return None


def parse_battery(text: str) -> dict[str, Any]:
    values: dict[str, Any] = {}
    for line in text.splitlines():
        if ":" not in line:
            continue
        key, value = line.split(":", 1)
        values[key.strip()] = value.strip()
    powered = [values.get(key) for key in ("AC powered", "USB powered", "Wireless powered")]
    charging = any(item is not None and item.lower() == "true" for item in powered)
    return {
        "level": _int(values.get("level")),
        "status": BATTERY_STATUS.get(_int(values.get("status"))),
        "temperature": _round(_float(values.get("temperature")) / 10.0) if _float(values.get("temperature")) is not None else None,
        "voltage": _int(values.get("voltage")),
        "charging": charging,
    }


def parse_df(text: str) -> dict[str, float | None]:
    for line in reversed([item.strip() for item in text.splitlines() if item.strip()]):
        fields = line.split()
        if len(fields) < 4:
            continue
        numbers = [field for field in fields if re.fullmatch(r"\d+", field)]
        if len(numbers) >= 3:
            total_kb = int(numbers[0])
            available_kb = int(numbers[2])
            return {
                "data_total_mb": _round(total_kb / 1024.0),
                "data_free_mb": _round(available_kb / 1024.0),
            }
    return {"data_total_mb": None, "data_free_mb": None}


def parse_meminfo(text: str) -> dict[str, float | None]:
    values: dict[str, float | None] = {"mem_total_mb": None, "mem_available_mb": None}
    total = re.search(r"^MemTotal:\s*(\d+)\s*kB", text, re.MULTILINE)
    available = re.search(r"^MemAvailable:\s*(\d+)\s*kB", text, re.MULTILINE)
    if total:
        values["mem_total_mb"] = _round(int(total.group(1)) / 1024.0)
    if available:
        values["mem_available_mb"] = _round(int(available.group(1)) / 1024.0)
    return values


def parse_package(text: str, package: str) -> dict[str, Any]:
    installed = re.search(r"Package \[" + re.escape(package) + r"\]", text) is not None
    result: dict[str, Any] = {
        "installed": installed,
        "versionName": None,
        "versionCode": None,
        "minSdk": None,
        "targetSdk": None,
        "debuggable": None,
        "first_install": None,
        "last_update": None,
    }
    if not installed:
        return result
    version_name = re.search(r"^\s*versionName=(\S+)", text, re.MULTILINE)
    version_code = re.search(r"^\s*versionCode=(\d+)", text, re.MULTILINE)
    min_sdk = re.search(r"\bminSdk=(\d+)", text)
    target_sdk = re.search(r"\btargetSdk=(\d+)", text)
    first_install = re.search(r"^\s*firstInstallTime=(.+)$", text, re.MULTILINE)
    last_update = re.search(r"^\s*lastUpdateTime=(.+)$", text, re.MULTILINE)
    result["versionName"] = version_name.group(1) if version_name else None
    result["versionCode"] = version_code.group(1) if version_code else None
    result["minSdk"] = int(min_sdk.group(1)) if min_sdk else None
    result["targetSdk"] = int(target_sdk.group(1)) if target_sdk else None
    if re.search(r"\bDEBUGGABLE\b", text):
        result["debuggable"] = True
    elif re.search(r"\bflags=\[", text) or re.search(r"^\s*pkgFlags=\[", text, re.MULTILINE):
        result["debuggable"] = False
    result["first_install"] = first_install.group(1).strip() if first_install else None
    result["last_update"] = last_update.group(1).strip() if last_update else None
    return result


def parse_power(text: str) -> dict[str, Any]:
    wakefulness = re.search(r"mWakefulness=(\w+)", text)
    display = re.search(r"Display Power:\s*state=(\w+)", text)
    screen_on = None
    if wakefulness:
        screen_on = _bool(wakefulness.group(1) == "Awake")
    elif display:
        screen_on = _bool(display.group(1) == "ON")
    return {"screen_on": screen_on}


def parse_foreground(text: str | None) -> str | None:
    if not text:
        return None
    for pattern in (
        r"(?:mResumedActivity|topResumedActivity)[^\n]*?\s([A-Za-z0-9_.]+/[A-Za-z0-9_.$]+)",
        r"(?:mCurrentFocus|mFocusedApp)[^\n]*?\s([A-Za-z0-9_.]+/[A-Za-z0-9_.$]+)",
    ):
        match = re.search(pattern, text)
        if match:
            return match.group(1)
    return None


def parse_refresh_rate(text: str | None) -> float | None:
    if not text:
        return None
    for match in re.finditer(r"(?:mRefreshRate|refreshRate)\s*=\s*([\d.]+)", text):
        value = float(match.group(1))
        if value > 0:
            return round(value, 2)
    return None


def parse_adb_version(text: str) -> str | None:
    match = re.search(r"version\s+([\d.]+)", text)
    if match:
        return match.group(1)
    return _first_line(text) or None


def parse_navigation_mode(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = value.strip()
    if cleaned in ("", "null"):
        return None
    return NAVIGATION_MODES.get(cleaned, cleaned)


def parse_enabled(value: str | None) -> bool | None:
    if value is None:
        return None
    cleaned = value.strip().lower()
    if cleaned in ("", "null"):
        return None
    if cleaned in ("0", "false", "no", "off"):
        return False
    if cleaned in ("1", "true", "yes", "on"):
        return True
    number = _int(cleaned)
    return None if number is None else number != 0


def _locale(properties: dict[str, str]) -> str | None:
    for key in ("persist.sys.locale", "ro.product.locale"):
        if properties.get(key):
            return properties[key]
    language = properties.get("ro.product.locale.language")
    region = properties.get("ro.product.locale.region")
    if language and region:
        return f"{language}-{region}"
    return language or None


def _property(properties: dict[str, str], key: str) -> str | None:
    return _text(properties.get(key))


def _transport(serial: str) -> str:
    return serial_transport(serial)


def _blank_connection(serial: str) -> dict[str, Any]:
    return {
        "serial": serial,
        "state": None,
        "transport": _transport(serial),
        "model": None,
        "product": None,
        "transport_id": None,
    }


def _command_error(output: str, code: int) -> str:
    detail = _short(output)
    if detail:
        return f"codigo {code}: {detail}"
    return f"codigo {code}"


def _run(command: list[str], label: str, timeout: float, warnings: list[dict[str, str]]) -> str | None:
    try:
        code, output, _duration = device.run_command(command, timeout=timeout)
    except Exception as error:
        warnings.append({"command": label, "error": _short(f"{type(error).__name__}: {error}")})
        return None
    if code != 0:
        warnings.append({"command": label, "error": _command_error(output, code)})
        return None
    return output


def _default_serial(
    project: project_module.Project, devices: dict[str, dict[str, Any]]
) -> str | None:
    declared = [item.serial for item in project.devices]
    if declared:
        for serial in declared:
            if devices.get(serial, {}).get("state") == "device":
                return serial
        for serial in declared:
            prefix = f"adb-{serial}-"
            for attached_serial, entry in devices.items():
                if attached_serial.startswith(prefix) and entry.get("state") == "device":
                    return attached_serial
    for serial, entry in devices.items():
        if entry.get("state") == "device":
            return serial
    if declared:
        return declared[0]
    return next(iter(devices), None)


def resolve_active_serial(
    project: project_module.Project,
    explicit: str | None = None,
    timeout: float = DEFAULT_TIMEOUT_S,
) -> str:
    if explicit and explicit.strip():
        return explicit.strip()
    binary = device.adb_binary(project)
    try:
        code, output, _duration = device.run_command([binary, "devices", "-l"], timeout=timeout)
    except Exception:
        return project.default_serial
    if code != 0:
        return project.default_serial
    devices = parse_devices_l(output)
    return _default_serial(project, devices) or project.default_serial


def find_maestro(project: project_module.Project) -> str | None:
    for value in (project.maestro_binary, os.environ.get("MAESTRO_BIN")):
        if not value:
            continue
        candidate = Path(os.path.expanduser(os.path.expandvars(value)))
        if candidate.is_file():
            return str(candidate)
        found = shutil.which(candidate.name)
        if found:
            return found
    found = shutil.which("maestro")
    if found:
        return found
    fallback = Path.home() / ".local" / "bin" / "maestro"
    return str(fallback) if fallback.is_file() else None


def _tools(
    project: project_module.Project,
    adb_version: str | None,
    timeout: float,
    warnings: list[dict[str, str]],
) -> dict[str, Any]:
    maestro = find_maestro(project)
    version = None
    if maestro:
        output = _run([maestro, "--version"], "maestro --version", timeout, warnings)
        version = _first_line(output) if output else None
    java_home = None
    if project.java_home is not None and project.java_home.is_dir():
        java_home = str(project.java_home)
    return {
        "adb_version": adb_version,
        "maestro_present": bool(maestro),
        "maestro_version": version,
        "java_home": java_home,
    }


def collect(
    project: project_module.Project, serial: str | None = None, timeout: float = DEFAULT_TIMEOUT_S
) -> dict[str, Any]:
    warnings: list[dict[str, str]] = []
    binary = device.adb_binary(project)
    version_output = _run([binary, "version"], "adb version", timeout, warnings)
    adb_version = parse_adb_version(version_output) if version_output else None
    devices_output = _run([binary, "devices", "-l"], "adb devices -l", timeout, warnings)
    devices = parse_devices_l(devices_output) if devices_output else {}
    resolved = serial or _default_serial(project, devices)
    connection = None
    if resolved and devices:
        entry = devices.get(resolved)
        if entry is None:
            warnings.append(
                {"command": "adb devices -l", "error": f"el dispositivo {resolved} no aparece en la lista"}
            )
            connection = _blank_connection(resolved)
        else:
            connection = {
                "serial": entry["serial"],
                "state": entry["state"],
                "transport": entry["transport"],
                "model": entry.get("model"),
                "product": entry.get("product"),
                "transport_id": entry.get("transport_id"),
            }
    elif resolved and (devices_output is not None or version_output is not None):
        connection = _blank_connection(resolved)

    info: dict[str, Any] = {key: None for key in SECTIONS}
    info["connection"] = connection
    info["tools"] = _tools(project, adb_version, timeout, warnings)

    if connection is None or connection.get("state") != "device":
        if connection is not None:
            state = connection.get("state") or "desconocido"
            warnings.append(
                {
                    "command": "adb devices -l",
                    "error": f"el dispositivo {connection['serial']} no esta en estado 'device' (estado: {state})",
                }
            )
        return _payload(project, info, warnings)

    def device_binary(*args: str) -> list[str]:
        return [binary, "-s", resolved or "", *args]

    properties_output = _run(
        device_binary("shell", "getprop"), "adb shell getprop", timeout, warnings
    )
    if properties_output is not None:
        properties = parse_getprop(properties_output)
        cpu_output = _run(
            device_binary("shell", "cat", "/proc/cpuinfo"),
            "adb shell cat /proc/cpuinfo",
            timeout,
            warnings,
        )
        info["identity"] = {
            "manufacturer": _property(properties, "ro.product.manufacturer"),
            "model": _property(properties, "ro.product.model"),
            "brand": _property(properties, "ro.product.brand"),
            "device": _property(properties, "ro.product.device"),
            "android_release": _property(properties, "ro.build.version.release"),
            "sdk": _int(properties.get("ro.build.version.sdk")),
            "build_id": _property(properties, "ro.build.id"),
            "abi": _property(properties, "ro.product.cpu.abi"),
            "cpu_cores": parse_cpu_cores(cpu_output),
            "locale": _locale(properties),
            "timezone": _property(properties, "persist.sys.timezone"),
        }

    size_output = _run(device_binary("shell", "wm", "size"), "adb shell wm size", timeout, warnings)
    density_output = _run(
        device_binary("shell", "wm", "density"), "adb shell wm density", timeout, warnings
    )
    if size_output is not None and density_output is not None:
        size = parse_wm_size(size_output)
        density = parse_wm_density(density_output)
        orientation = None
        input_output = _run(
            device_binary("shell", "dumpsys", "input"), "adb shell dumpsys input", timeout, warnings
        )
        if input_output is not None:
            orientation = parse_orientation(input_output)
        if orientation is None:
            window_output = _run(
                device_binary("shell", "dumpsys", "window"),
                "adb shell dumpsys window",
                timeout,
                warnings,
            )
            if window_output is not None:
                orientation = parse_orientation(window_output)
        nav_output = _run(
            device_binary("shell", "settings", "get", "secure", "navigation_mode"),
            "adb shell settings get secure navigation_mode",
            timeout,
            warnings,
        )
        font_output = _run(
            device_binary("shell", "settings", "get", "system", "font_scale"),
            "adb shell settings get system font_scale",
            timeout,
            warnings,
        )
        display_output = _run(
            device_binary("shell", "dumpsys", "display"),
            "adb shell dumpsys display",
            timeout,
            warnings,
        )
        width = size.get("width")
        height = size.get("height")
        dpi = density.get("density")
        dp_width = _round(width * 160.0 / dpi) if width and dpi else None
        dp_height = _round(height * 160.0 / dpi) if height and dpi else None
        info["display"] = {
            "physical_width": size.get("physical_width"),
            "physical_height": size.get("physical_height"),
            "override_width": size.get("override_width"),
            "override_height": size.get("override_height"),
            "width": width,
            "height": height,
            "physical_density": density.get("physical_density"),
            "override_density": density.get("override_density"),
            "density": dpi,
            "orientation": orientation,
            "dp_width": dp_width,
            "dp_height": dp_height,
            "nav_mode": parse_navigation_mode(nav_output.strip() if nav_output else None),
            "font_scale": _float(font_output) if font_output else None,
            "display_refresh_rate": parse_refresh_rate(display_output),
        }

    battery_output = _run(
        device_binary("shell", "dumpsys", "battery"), "adb shell dumpsys battery", timeout, warnings
    )
    if battery_output is not None:
        info["battery"] = parse_battery(battery_output)

    df_output = _run(device_binary("shell", "df", "-k", "/data"), "adb shell df -k /data", timeout, warnings)
    mem_output = _run(
        device_binary("shell", "cat", "/proc/meminfo"), "adb shell cat /proc/meminfo", timeout, warnings
    )
    if df_output is not None and mem_output is not None:
        info["storage"] = {**parse_df(df_output), **parse_meminfo(mem_output)}

    package_output = _run(
        device_binary("shell", "dumpsys", "package", project.package),
        f"adb shell dumpsys package {project.package}",
        timeout,
        warnings,
    )
    if package_output is not None:
        info["app"] = parse_package(package_output, project.package)

    power_output = _run(
        device_binary("shell", "dumpsys", "power"), "adb shell dumpsys power", timeout, warnings
    )
    if power_output is not None:
        activity_output = _run(
            device_binary("shell", "dumpsys", "activity", "activities"),
            "adb shell dumpsys activity activities",
            timeout,
            warnings,
        )
        stay_awake = _setting(device_binary, "global", "stay_on_while_plugged_in", timeout, warnings)
        window_scale = _setting(
            device_binary, "global", "window_animation_scale", timeout, warnings
        )
        transition_scale = _setting(
            device_binary, "global", "transition_animation_scale", timeout, warnings
        )
        animator_scale = _setting(
            device_binary, "global", "animator_duration_scale", timeout, warnings
        )
        heads_up = _setting(
            device_binary, "global", "heads_up_notifications_enabled", timeout, warnings
        )
        info["environment"] = {
            "screen_on": parse_power(power_output).get("screen_on"),
            "stay_awake": parse_enabled(stay_awake),
            "window_animation_scale": _float(window_scale),
            "transition_animation_scale": _float(transition_scale),
            "animator_duration_scale": _float(animator_scale),
            "heads_up_enabled": _bool(heads_up),
            "foreground_activity": parse_foreground(activity_output),
        }

    return _payload(project, info, warnings)


def _setting(
    device_binary,
    namespace: str,
    key: str,
    timeout: float,
    warnings: list[dict[str, str]],
) -> str | None:
    output = _run(
        device_binary("shell", "settings", "get", namespace, key),
        f"adb shell settings get {namespace} {key}",
        timeout,
        warnings,
    )
    return output.strip() if output is not None else None


def _payload(
    project: project_module.Project, info: dict[str, Any], warnings: list[dict[str, str]]
) -> dict[str, Any]:
    return {
        "collected_at": now_utc(),
        "project": project.id,
        "info": info,
        "warnings": warnings,
    }


def snapshot_path(project: project_module.Project) -> Path:
    return project.device_info_snapshot


def load_snapshot(project: project_module.Project) -> dict[str, Any] | None:
    path = snapshot_path(project)
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    if not isinstance(data, dict) or not isinstance(data.get("info"), dict):
        return None
    return data


def save_snapshot(
    project: project_module.Project, payload: dict[str, Any] | None = None
) -> Path:
    data = payload if payload is not None else collect(project)
    path = snapshot_path(project)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)
    return path


def age_seconds(payload: dict[str, Any] | None, now: datetime | None = None) -> float | None:
    if not payload:
        return None
    raw = payload.get("collected_at")
    if not isinstance(raw, str) or not raw:
        return None
    try:
        collected = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    if collected.tzinfo is None:
        collected = collected.replace(tzinfo=timezone.utc)
    reference = now or datetime.now(timezone.utc)
    return max(0.0, (reference - collected).total_seconds())


def is_fresh(payload: dict[str, Any] | None, ttl_s: int) -> bool:
    age = age_seconds(payload)
    return age is not None and age <= ttl_s


def screen_env(info: dict[str, Any] | None) -> dict[str, str]:
    display = info.get("display") if isinstance(info, dict) else None
    if not isinstance(display, dict):
        return {}
    values = {
        "DEVICE_SCREEN_WIDTH": display.get("width"),
        "DEVICE_SCREEN_HEIGHT": display.get("height"),
        "DEVICE_DENSITY_DPI": display.get("density"),
        "DEVICE_DP_WIDTH": display.get("dp_width"),
        "DEVICE_DP_HEIGHT": display.get("dp_height"),
        "DEVICE_ORIENTATION": display.get("orientation"),
    }
    return {
        key: str(value)
        for key, value in values.items()
        if value is not None and str(value).strip() != ""
    }


def screen_env_for(
    project: project_module.Project, serial: str | None = None
) -> dict[str, Any]:
    cached = load_snapshot(project)
    if cached and is_fresh(cached, project.device_info_ttl_s):
        env = screen_env(cached.get("info"))
        if env:
            return {
                "env": env,
                "source": "cache",
                "collected_at": cached.get("collected_at"),
                "warnings": [],
            }
    if project.platform != "android":
        return {"env": {}, "source": "none", "collected_at": None, "warnings": []}
    live = collect(project, serial)
    env = screen_env(live.get("info"))
    if env:
        return {
            "env": env,
            "source": "live",
            "collected_at": live.get("collected_at"),
            "warnings": live.get("warnings", []),
        }
    warnings = list(live.get("warnings", []))
    warnings.append(
        {
            "command": "device info",
            "error": "sin datos de pantalla; no se inyectan variables DEVICE_*",
        }
    )
    return {"env": {}, "source": "none", "collected_at": None, "warnings": warnings}


def merge_env(cases: list[dict], env: dict[str, str]) -> list[dict]:
    if not env:
        return [dict(case) for case in cases]
    merged: list[dict] = []
    for case in cases:
        item = dict(case)
        values = dict(item.get("env") or {})
        for key, value in env.items():
            if key not in values:
                values[key] = value
        item["env"] = values
        merged.append(item)
    return merged


def has_device(payload: dict[str, Any] | None) -> bool:
    connection = (payload or {}).get("info", {}).get("connection")
    return isinstance(connection, dict) and connection.get("state") == "device"


def device_online(
    project: project_module.Project, serial: str | None = None, timeout: float = DEFAULT_TIMEOUT_S
) -> bool:
    binary = device.adb_binary(project)
    try:
        code, output, _duration = device.run_command(
            [binary, "devices", "-l"], timeout=timeout
        )
    except Exception:
        return False
    if code != 0:
        return False
    devices = parse_devices_l(output)
    target = serial or _default_serial(project, devices)
    return bool(target and devices.get(target, {}).get("state") == "device")


def describe(payload: dict[str, Any]) -> str:
    info = payload.get("info") or {}
    connection = info.get("connection") or {}
    identity = info.get("identity") or {}
    display = info.get("display") or {}
    battery = info.get("battery") or {}
    lines = [
        f"collected_at={payload.get('collected_at') or '-'}",
        f"project={payload.get('project') or '-'}",
        f"serial={connection.get('serial') or '-'}",
        f"state={connection.get('state') or '-'}",
        f"transport={connection.get('transport') or '-'}",
        f"model={connection.get('model') or identity.get('model') or '-'}",
        f"manufacturer={identity.get('manufacturer') or '-'}",
        f"android_release={identity.get('android_release') or '-'}",
        f"sdk={identity.get('sdk') if identity.get('sdk') is not None else '-'}",
        f"locale={identity.get('locale') or '-'}",
        f"screen={display.get('width') or '-'}x{display.get('height') or '-'}",
        f"density={display.get('density') or '-'}",
        f"dp={display.get('dp_width') or '-'}x{display.get('dp_height') or '-'}",
        f"orientation={display.get('orientation') or '-'}",
        f"battery_level={battery.get('level') if battery.get('level') is not None else '-'}",
        f"battery_status={battery.get('status') or '-'}",
        f"charging={battery.get('charging') if battery.get('charging') is not None else '-'}",
        f"app_installed={(info.get('app') or {}).get('installed')}",
        f"app_version={(info.get('app') or {}).get('versionName') or '-'}",
        f"warnings={len(payload.get('warnings') or [])}",
    ]
    return "\n".join(lines)


__all__ = [
    "DEFAULT_TIMEOUT_S",
    "SCREEN_ENV_KEYS",
    "SECTIONS",
    "age_seconds",
    "collect",
    "describe",
    "device_online",
    "find_maestro",
    "has_device",
    "is_fresh",
    "load_snapshot",
    "merge_env",
    "now_utc",
    "parse_adb_version",
    "parse_battery",
    "parse_cpu_cores",
    "parse_df",
    "parse_devices_l",
    "parse_enabled",
    "parse_foreground",
    "parse_getprop",
    "parse_meminfo",
    "parse_navigation_mode",
    "parse_orientation",
    "parse_package",
    "parse_power",
    "parse_refresh_rate",
    "parse_wm_density",
    "parse_wm_size",
    "resolve_active_serial",
    "save_snapshot",
    "screen_env",
    "screen_env_for",
    "serial_transport",
    "snapshot_path",
]
