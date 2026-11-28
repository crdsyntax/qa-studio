"""Carga y validacion del contrato project.json.

Todas las rutas declaradas se resuelven contra el directorio del `project.json`.
El modulo no conoce ningun proyecto concreto: todo valor propio de un proyecto
(id, nombre, paquete, patron de identificadores, textos de reporte) proviene del
contrato.
"""

from __future__ import annotations

import dataclasses
import json
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from engine import ProjectError

DEFAULT_CASE_ID_PATTERN = r"([A-Z][A-Z0-9]*-\d+)"
DEFAULT_RUN_PREFIX = "functional"
DEFAULT_CASE_TIMEOUT_S = 180
DEFAULT_STEP_TIMEOUT_MS = 20000
DEFAULT_DEVICE_INFO_SNAPSHOT = "device-info.json"
DEFAULT_DEVICE_INFO_TTL_S = 300
PLATFORMS = ("android", "ios", "web")
RUNNABLE_PLATFORMS = ("android", "web")
WEB_BROWSERS = ("chromium",)
DEFAULT_BROWSER = "chromium"
TARGET_ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,39}$")
VIEWPORT_RE = re.compile(r"^\d{2,4}x\d{2,4}$")
SESSION_MODES = ("preauthenticated", "none")
ANDROID_DEVICE_SETUP: tuple[tuple[str, str, str], ...] = (
    ("global", "window_animation_scale", "0"),
    ("global", "transition_animation_scale", "0"),
    ("global", "animator_duration_scale", "0"),
    ("global", "stay_on_while_plugged_in", "3"),
    ("global", "heads_up_notifications_enabled", "0"),
)
REQUIRED_PATHS = ("plan", "tiers", "quarantine", "moduleMap", "cases", "flows")
DEFAULT_LIMITATIONS = (
    "La sesion de la aplicacion debe existir antes de la corrida; la suite no la restablece.",
    "Las integraciones con el sistema operativo se validan manualmente.",
)


@dataclass(frozen=True)
class Device:
    serial: str
    label: str = ""
    role: str = "primary"


@dataclass(frozen=True)
class Target:
    """Destino ejecutable declarado en `targets` (telefono o navegador)."""

    id: str
    platform: str
    label: str = ""
    package: str = ""
    devices: tuple[Device, ...] = ()
    adb_binary: str = "adb"
    device_setup: tuple[tuple[str, str, str], ...] = ()
    session_mode: str = "none"
    session_flow: Path | None = None
    device_info_snapshot: Path | None = None
    device_info_ttl_s: int = DEFAULT_DEVICE_INFO_TTL_S
    base_url: str = ""
    browser: str = DEFAULT_BROWSER
    headless: bool = True
    viewport: str = ""


@dataclass(frozen=True)
class Project:
    root: Path
    config_path: Path
    id: str
    name: str
    platform: str
    package: str
    app_root: Path
    output_root: Path
    devices: tuple[Device, ...]
    suite_root: Path
    cases_dir: Path
    flows_dir: Path
    plan_path: Path
    tiers_path: Path
    quarantine_path: Path
    module_map_path: Path
    defects_path: Path | None
    sanitize_path: Path | None
    session_mode: str
    session_flow: Path | None
    modules: tuple[str, ...]
    case_id_pattern: str
    maestro_binary: str | None
    java_home: Path | None
    adb_binary: str
    device_setup: tuple[tuple[str, str, str], ...]
    run_prefix: str
    report_title: str
    report_method: str | None
    report_limitations: tuple[str, ...]
    case_timeout_s: int
    step_timeout_ms: int | None
    case_model_dir: Path
    case_model_flows: dict[str, str]
    case_model_preconditions: dict[str, dict]
    device_info_snapshot: Path
    device_info_ttl_s: int
    targets: tuple[Target, ...] = ()
    target_id: str = ""
    target_label: str = ""
    base_url: str = ""
    browser: str = DEFAULT_BROWSER
    headless: bool = True
    viewport: str = ""

    @property
    def default_serial(self) -> str:
        if self.devices:
            return self.devices[0].serial
        return self.target_id or self.browser

    @property
    def default_package(self) -> str:
        return self.package

    @property
    def run_glob(self) -> str:
        return f"{self.run_prefix}-*"

    def display(self, path: Path) -> str:
        try:
            return str(path.resolve().relative_to(self.root))
        except (ValueError, OSError):
            return str(path)


def _error(message: str) -> ProjectError:
    return ProjectError(message)


def _read_json(path: Path, label: str) -> Any:
    if not path.exists():
        raise _error(f"No existe el archivo de {label}: {path}")
    if not path.is_file():
        raise _error(f"La ruta de {label} no es un archivo: {path}")
    try:
        with path.open("r", encoding="utf-8") as handle:
            return json.load(handle)
    except UnicodeDecodeError as exc:
        raise _error(f"El archivo de {label} no esta en UTF-8 ({path}): {exc}") from exc
    except json.JSONDecodeError as exc:
        raise _error(f"JSON invalido en {path} (linea {exc.lineno}, columna {exc.colno}): {exc.msg}") from exc


def _mapping(value: Any, label: str) -> dict:
    if not isinstance(value, dict):
        raise _error(f"La clave '{label}' debe ser un objeto JSON.")
    return value


def _list(value: Any, label: str) -> list:
    if not isinstance(value, list):
        raise _error(f"La clave '{label}' debe ser una lista JSON.")
    return value


def _text(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise _error(f"La clave '{label}' debe ser un texto no vacio.")
    return value.strip()


def _integer(value: Any, label: str, minimum: int = 1) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise _error(f"La clave '{label}' debe ser un entero.")
    if value < minimum:
        raise _error(f"La clave '{label}' debe ser mayor o igual a {minimum}.")
    return value


def _require(mapping: dict, key: str, where: str) -> Any:
    if key not in mapping or mapping[key] is None:
        raise _error(f"Falta la clave obligatoria '{key}' en {where}.")
    return mapping[key]


def _resolve(root: Path, value: Any, label: str) -> Path:
    text = _text(value, label)
    candidate = Path(os.path.expanduser(text))
    if not candidate.is_absolute():
        candidate = root / candidate
    return candidate.resolve()


def _optional_resolve(root: Path, value: Any, label: str) -> Path | None:
    if value is None:
        return None
    return _resolve(root, value, label)


def _load_devices(raw: Any) -> tuple[Device, ...]:
    entries = _list(raw, "devices")
    if not entries:
        raise _error("La clave 'devices' debe declarar al menos un dispositivo.")
    devices: list[Device] = []
    seen: set[str] = set()
    for index, entry in enumerate(entries):
        where = f"devices[{index}]"
        item = _mapping(entry, where)
        serial = _text(_require(item, "serial", where), f"{where}.serial")
        if serial in seen:
            raise _error(f"El serial '{serial}' esta repetido en 'devices'.")
        seen.add(serial)
        label = item.get("label") or serial
        role = item.get("role") or "primary"
        if not isinstance(label, str) or not isinstance(role, str):
            raise _error(f"'label' y 'role' de {where} deben ser texto.")
        devices.append(Device(serial=serial, label=label, role=role))
    return tuple(devices)


def _load_modules(raw: Any) -> tuple[str, ...]:
    entries = _list(raw, "modules")
    if not entries:
        raise _error("La clave 'modules' debe declarar al menos un modulo.")
    modules: list[str] = []
    for index, entry in enumerate(entries):
        module = _text(entry, f"modules[{index}]")
        if module in modules:
            raise _error(f"El modulo '{module}' esta repetido en 'modules'.")
        modules.append(module)
    return tuple(modules)


def _load_paths(root: Path, raw: Any) -> dict[str, Path | None]:
    paths = _mapping(raw, "paths")
    resolved: dict[str, Path | None] = {}
    for key in REQUIRED_PATHS:
        value = _require(paths, key, "paths")
        resolved[key] = _resolve(root, value, f"paths.{key}")
    for key in ("defects", "sanitize"):
        resolved[key] = _optional_resolve(root, paths.get(key), f"paths.{key}")
    for key in REQUIRED_PATHS:
        target = resolved[key]
        if not target.exists():
            raise _error(f"No existe la ruta declarada en 'paths.{key}': {target}")
    for key in ("cases", "flows"):
        if not resolved[key].is_dir():
            raise _error(f"La ruta 'paths.{key}' no es un directorio: {resolved[key]}")
    for key in ("plan", "tiers", "quarantine", "moduleMap"):
        if not resolved[key].is_file():
            raise _error(f"La ruta 'paths.{key}' no es un archivo: {resolved[key]}")
    for key in ("defects", "sanitize"):
        target = resolved[key]
        if target is not None and not target.is_file():
            raise _error(f"La ruta 'paths.{key}' no es un archivo: {target}")
    return resolved


def _load_case_id_pattern(raw: Any) -> str:
    if raw is None:
        return DEFAULT_CASE_ID_PATTERN
    pattern = _text(raw, "caseIdPattern")
    try:
        compiled = re.compile(pattern)
    except re.error as exc:
        raise _error(f"'caseIdPattern' no es una expresion regular valida: {exc}") from exc
    if compiled.groups < 1:
        raise _error("'caseIdPattern' debe declarar al menos un grupo de captura.")
    return pattern


def _load_device_setup(raw: Any, platform: str) -> tuple[tuple[str, str, str], ...]:
    if raw is None:
        return ANDROID_DEVICE_SETUP if platform == "android" else ()
    entries = _list(raw, "deviceSetup")
    setup: list[tuple[str, str, str]] = []
    for index, entry in enumerate(entries):
        where = f"deviceSetup[{index}]"
        values = _list(entry, where)
        if len(values) != 3 or not all(isinstance(item, str) and item for item in values):
            raise _error(f"{where} debe ser una lista de tres textos [namespace, clave, valor].")
        setup.append((values[0], values[1], values[2]))
    return tuple(setup)


def _load_session(root: Path, raw: Any, where: str = "session") -> tuple[str, Path | None]:
    if raw is None:
        values: dict = {}
    else:
        values = _mapping(raw, where)
    mode = _text(values.get("mode", "none"), f"{where}.mode")
    if mode not in SESSION_MODES:
        raise _error(
            f"Modo de sesion desconocido: '{mode}'. Valores: {', '.join(SESSION_MODES)}."
        )
    flow = _optional_resolve(root, values.get("flow"), f"{where}.flow")
    if mode == "preauthenticated":
        if flow is None:
            raise _error(f"El modo de sesion 'preauthenticated' exige la clave '{where}.flow'.")
        if not flow.is_file():
            raise _error(f"El flujo de sesion declarado no existe: {flow}")
    return mode, flow


def _load_adb(raw: Any, where: str = "adb") -> str:
    if raw is None:
        return "adb"
    values = _mapping(raw, where)
    value = values.get("binary")
    return _text(value, f"{where}.binary") if value is not None else "adb"


def _validate_base_url(value: Any, where: str) -> str:
    url = _text(value, where)
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        raise _error(f"'{where}' debe ser una URL http(s) valida: {url}")
    if parts.username or parts.password:
        raise _error(f"'{where}' no debe incluir credenciales en la URL.")
    return url


def _load_web(item: dict, where: str, defaults: dict) -> dict[str, Any]:
    base_url = _validate_base_url(
        item.get("baseUrl", defaults.get("base_url")), f"{where}.baseUrl"
    )
    browser = _text(item.get("browser", DEFAULT_BROWSER), f"{where}.browser").lower()
    if browser not in WEB_BROWSERS:
        raise _error(
            f"'{where}.browser' no soportado: '{browser}'. Valores: {', '.join(WEB_BROWSERS)}."
        )
    headless = item.get("headless", True)
    if not isinstance(headless, bool):
        raise _error(f"'{where}.headless' debe ser booleano.")
    viewport = item.get("viewport", "")
    if viewport:
        viewport = _text(viewport, f"{where}.viewport")
        if not VIEWPORT_RE.match(viewport):
            raise _error(f"'{where}.viewport' debe tener el formato <ancho>x<alto>, por ejemplo 1280x800.")
    return {
        "base_url": base_url,
        "browser": browser,
        "headless": headless,
        "viewport": viewport,
    }


def _load_targets(root: Path, data: dict, defaults: dict) -> tuple[Target, ...]:
    entries = _list(data.get("targets"), "targets")
    if not entries:
        raise _error("La clave 'targets' debe declarar al menos un destino.")
    targets: list[Target] = []
    seen: set[str] = set()
    for index, entry in enumerate(entries):
        where = f"targets[{index}]"
        item = _mapping(entry, where)
        platform = _text(_require(item, "platform", where), f"{where}.platform").lower()
        if platform not in PLATFORMS:
            raise _error(
                f"Plataforma no soportada en {where}: '{platform}'. Valores: {', '.join(PLATFORMS)}."
            )
        raw_id = item.get("id")
        identifier = (
            _text(raw_id, f"{where}.id").lower() if raw_id is not None else platform
        )
        if not TARGET_ID_RE.match(identifier):
            raise _error(
                f"'{where}.id' no es valido: '{identifier}'. Use minusculas, digitos, punto, guion o guion bajo."
            )
        if identifier in seen:
            raise _error(f"El destino '{identifier}' esta repetido en 'targets'.")
        seen.add(identifier)
        label = item.get("label") or identifier
        if not isinstance(label, str):
            raise _error(f"'{where}.label' debe ser texto.")
        package = item.get("package", defaults.get("package", ""))
        package = _text(package, f"{where}.package") if package else ""
        if platform == "android" and not package:
            raise _error(f"El destino android '{identifier}' exige 'package'.")
        if "devices" in item and item["devices"] is not None:
            devices = _load_devices(item["devices"])
        elif platform in ("android", "ios"):
            devices = defaults.get("devices") or ()
        else:
            devices = ()
        if platform in ("android", "ios") and not devices:
            raise _error(f"El destino '{identifier}' exige al menos un dispositivo en 'devices'.")
        adb_binary = (
            _load_adb(item["adb"], f"{where}.adb")
            if "adb" in item and item["adb"] is not None
            else defaults.get("adb_binary", "adb")
        )
        setup_raw = item.get("deviceSetup", defaults.get("device_setup_raw"))
        device_setup = _load_device_setup(setup_raw, platform)
        session_mode, session_flow = _load_session(
            root,
            item.get("session", defaults.get("session_raw")),
            f"{where}.session",
        )
        info_raw = item.get("deviceInfo", defaults.get("device_info_raw"))
        snapshot, ttl = _load_device_info(root, info_raw)
        if platform == "web":
            web = _load_web(item, where, defaults)
            targets.append(
                Target(
                    id=identifier,
                    platform=platform,
                    label=label,
                    package=package,
                    devices=devices,
                    adb_binary=adb_binary,
                    device_setup=device_setup,
                    session_mode=session_mode,
                    session_flow=session_flow,
                    device_info_snapshot=snapshot,
                    device_info_ttl_s=ttl,
                    **web,
                )
            )
            continue
        targets.append(
            Target(
                id=identifier,
                platform=platform,
                label=label,
                package=package,
                devices=devices,
                adb_binary=adb_binary,
                device_setup=device_setup,
                session_mode=session_mode,
                session_flow=session_flow,
                device_info_snapshot=snapshot,
                device_info_ttl_s=ttl,
            )
        )
    return tuple(targets)


def _legacy_target(root: Path, data: dict) -> Target:
    platform = _text(data["platform"], "platform").lower()
    if platform not in PLATFORMS:
        raise _error(
            f"Plataforma no soportada en {root}: '{platform}'. Valores: {', '.join(PLATFORMS)}."
        )
    package = _text(data["package"], "package") if data.get("package") else ""
    if platform != "web" and not package:
        raise _error("Falta la clave obligatoria 'package' en project.json.")
    devices = _load_devices(data["devices"]) if data.get("devices") is not None else ()
    if platform != "web" and not devices:
        raise _error("La clave 'devices' debe declarar al menos un dispositivo.")
    session_mode, session_flow = _load_session(root, data.get("session"))
    snapshot, ttl = _load_device_info(root, data.get("deviceInfo"))
    if platform == "web":
        web = _load_web(data, "project.json", {"base_url": data.get("baseUrl", "")})
    else:
        web = {}
    return Target(
        id=platform,
        platform=platform,
        label=_text(data.get("name"), "name"),
        package=package,
        devices=devices,
        adb_binary=_load_adb(data.get("adb")),
        device_setup=_load_device_setup(data.get("deviceSetup"), platform),
        session_mode=session_mode,
        session_flow=session_flow,
        device_info_snapshot=snapshot,
        device_info_ttl_s=ttl,
        **web,
    )


def select_target(project: Project, target_id: str = "") -> Project:
    """Devuelve el proyecto enlazado al destino indicado (por defecto el primero)."""
    if not project.targets:
        return project
    if target_id:
        target = next((item for item in project.targets if item.id == target_id), None)
        if target is None:
            available = ", ".join(item.id for item in project.targets)
            raise _error(
                f"El destino '{target_id}' no esta declarado en project.json. Valores: {available}."
            )
    else:
        target = project.targets[0]
    if target.id == project.target_id and target.platform == project.platform:
        return project
    return dataclasses.replace(
        project,
        platform=target.platform,
        package=target.package,
        devices=target.devices,
        adb_binary=target.adb_binary,
        device_setup=target.device_setup,
        session_mode=target.session_mode,
        session_flow=target.session_flow,
        device_info_snapshot=target.device_info_snapshot or project.device_info_snapshot,
        device_info_ttl_s=target.device_info_ttl_s,
        target_id=target.id,
        target_label=target.label,
        base_url=target.base_url,
        browser=target.browser,
        headless=target.headless,
        viewport=target.viewport,
    )


def _load_report(raw: Any, name: str) -> tuple[str, str, str | None, tuple[str, ...]]:
    report = _mapping(raw, "report") if raw is not None else {}
    run_prefix = _text(report.get("runPrefix", DEFAULT_RUN_PREFIX), "report.runPrefix")
    title = report.get("title") or f"Pruebas funcionales en dispositivo real — {name}"
    if not isinstance(title, str):
        raise _error("La clave 'report.title' debe ser texto.")
    method = report.get("method")
    if method is not None and not isinstance(method, str):
        raise _error("La clave 'report.method' debe ser texto.")
    limitations = report.get("limitations")
    if limitations is None:
        return run_prefix, title, method, DEFAULT_LIMITATIONS
    entries = _list(limitations, "report.limitations")
    parsed = tuple(_text(item, f"report.limitations[{index}]") for index, item in enumerate(entries))
    return run_prefix, title, method, parsed


def _load_timeouts(raw: Any) -> tuple[int, int | None]:
    if raw is None:
        return DEFAULT_CASE_TIMEOUT_S, None
    values = _mapping(raw, "timeouts")
    case_seconds = _integer(values.get("caseSeconds", DEFAULT_CASE_TIMEOUT_S), "timeouts.caseSeconds", 1)
    step_millis = values.get("stepMillis")
    if step_millis is not None:
        step_millis = _integer(step_millis, "timeouts.stepMillis", 1)
    return case_seconds, step_millis


def _load_case_model(
    root: Path, raw: Any
) -> tuple[Path, dict[str, str], dict[str, dict]]:
    """Carga la seccion opcional `caseModel` del contrato de proyecto."""
    if raw is None:
        values: dict = {}
    else:
        values = _mapping(raw, "caseModel")
    models = _resolve(root, values.get("models", "functional/models"), "caseModel.models")
    flows_raw = values.get("flows") or {}
    flows = _mapping(flows_raw, "caseModel.flows")
    parsed_flows: dict[str, str] = {}
    for key, value in flows.items():
        parsed_flows[_text(key, "caseModel.flows")] = _text(value, f"caseModel.flows.{key}")
    preconditions_raw = values.get("preconditions") or {}
    preconditions = _mapping(preconditions_raw, "caseModel.preconditions")
    parsed_preconditions: dict[str, dict] = {}
    for name, entry in preconditions.items():
        item = _mapping(entry, f"caseModel.preconditions.{name}")
        flow = _text(_require(item, "flow", f"caseModel.preconditions.{name}"), f"caseModel.preconditions.{name}.flow")
        env_raw = item.get("env") or {}
        env = _mapping(env_raw, f"caseModel.preconditions.{name}.env")
        parsed_preconditions[_text(name, "caseModel.preconditions")] = {
            "flow": flow,
            "env": {str(key): str(value) for key, value in env.items()},
        }
    return models, parsed_flows, parsed_preconditions


def _load_device_info(root: Path, raw: Any) -> tuple[Path, int]:
    if raw is None:
        values: dict = {}
    else:
        values = _mapping(raw, "deviceInfo")
    snapshot = _resolve(
        root,
        values.get("snapshot", DEFAULT_DEVICE_INFO_SNAPSHOT),
        "deviceInfo.snapshot",
    )
    ttl = _integer(
        values.get("cache_ttl_s", DEFAULT_DEVICE_INFO_TTL_S),
        "deviceInfo.cache_ttl_s",
        0,
    )
    return snapshot, ttl


def _validate_modules(project_modules: tuple[str, ...], cases_dir: Path) -> None:
    for module in project_modules:
        module_dir = cases_dir / module
        if not module_dir.is_dir():
            raise _error(
                f"El modulo '{module}' declarado en 'modules' no tiene directorio de casos: {module_dir}"
            )


def load_project(target: str | Path) -> Project:
    """Carga y valida project.json. Acepta la ruta del archivo o su directorio."""
    config_path = Path(target).expanduser()
    if config_path.is_dir():
        config_path = config_path / "project.json"
    config_path = config_path.resolve()
    data = _read_json(config_path, "configuracion de proyecto")
    if not isinstance(data, dict):
        raise _error(f"project.json debe contener un objeto JSON: {config_path}")
    root = config_path.parent

    for key in ("id", "name", "appRoot", "outputRoot", "modules", "paths"):
        _require(data, key, "project.json")

    identifier = _text(data["id"], "id")
    name = _text(data["name"], "name")
    app_root = _resolve(root, data["appRoot"], "appRoot")
    if not app_root.exists():
        raise _error(f"La ruta 'appRoot' no existe: {app_root}")
    if not app_root.is_dir():
        raise _error(f"La ruta 'appRoot' no es un directorio: {app_root}")
    output_root = _resolve(root, data["outputRoot"], "outputRoot")
    if output_root.exists() and not output_root.is_dir():
        raise _error(f"La ruta 'outputRoot' no es un directorio: {output_root}")

    modules = _load_modules(data["modules"])
    paths = _load_paths(root, data["paths"])
    _validate_modules(modules, paths["cases"])

    maestro = _mapping(data.get("maestro", {}), "maestro")
    maestro_binary = maestro.get("binary")
    if maestro_binary is not None:
        maestro_binary = _text(maestro_binary, "maestro.binary")
    java_home_raw = maestro.get("javaHome")
    java_home = Path(os.path.expanduser(java_home_raw)).resolve() if java_home_raw else None

    run_prefix, report_title, report_method, report_limitations = _load_report(data.get("report"), name)
    case_timeout_s, step_timeout_ms = _load_timeouts(data.get("timeouts"))
    case_id_pattern = _load_case_id_pattern(data.get("caseIdPattern"))
    case_model_dir, case_model_flows, case_model_preconditions = _load_case_model(
        root, data.get("caseModel")
    )

    defaults = {
        "platform": data.get("platform"),
        "package": data.get("package"),
        "devices": _load_devices(data["devices"]) if data.get("devices") is not None else (),
        "adb_binary": _load_adb(data.get("adb")),
        "device_setup_raw": data.get("deviceSetup"),
        "session_raw": data.get("session"),
        "device_info_raw": data.get("deviceInfo"),
        "base_url": data.get("baseUrl", ""),
    }
    if data.get("targets") is not None:
        targets = _load_targets(root, data, defaults)
    else:
        _require(data, "platform", "project.json")
        targets = (_legacy_target(root, data),)
    primary = targets[0]
    report_raw = data.get("report")
    if primary.platform == "web" and not (
        isinstance(report_raw, dict) and report_raw.get("title")
    ):
        report_title = f"Pruebas funcionales web — {name}"

    return Project(
        root=root,
        config_path=config_path,
        id=identifier,
        name=name,
        platform=primary.platform,
        package=primary.package,
        app_root=app_root,
        output_root=output_root,
        devices=primary.devices,
        suite_root=paths["cases"].parent,
        cases_dir=paths["cases"],
        flows_dir=paths["flows"],
        plan_path=paths["plan"],
        tiers_path=paths["tiers"],
        quarantine_path=paths["quarantine"],
        module_map_path=paths["moduleMap"],
        defects_path=paths["defects"],
        sanitize_path=paths["sanitize"],
        session_mode=primary.session_mode,
        session_flow=primary.session_flow,
        modules=modules,
        case_id_pattern=case_id_pattern,
        maestro_binary=maestro_binary,
        java_home=java_home,
        adb_binary=primary.adb_binary,
        device_setup=primary.device_setup,
        run_prefix=run_prefix,
        report_title=report_title,
        report_method=report_method,
        report_limitations=report_limitations,
        case_timeout_s=case_timeout_s,
        step_timeout_ms=step_timeout_ms,
        case_model_dir=case_model_dir,
        case_model_flows=case_model_flows,
        case_model_preconditions=case_model_preconditions,
        device_info_snapshot=primary.device_info_snapshot or (root / DEFAULT_DEVICE_INFO_SNAPSHOT),
        device_info_ttl_s=primary.device_info_ttl_s,
        targets=targets,
        target_id=primary.id,
        target_label=primary.label,
        base_url=primary.base_url,
        browser=primary.browser,
        headless=primary.headless,
        viewport=primary.viewport,
    )


def require_platform(project: Project) -> None:
    """Bloquea la ejecucion en plataformas aun no implementadas."""
    if project.platform not in RUNNABLE_PLATFORMS:
        raise ProjectError(
            f"La plataforma '{project.platform}' esta declarada pero aun no implementada. "
            "Use --list o --dry-run para inspeccionar la seleccion."
        )
