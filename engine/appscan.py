"""Escaneo de solo lectura de la pantalla de una app Android instalada.

El motor no compila ni instala la aplicacion: usa `adb` y `uiautomator dump`
para leer la jerarquia real de la pantalla visible, la captura y los selectores
que expone la app ya instalada. El resultado es un inventario para que un
agente o un analista redacte modelos de caso con selectores verificados.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from engine import RunnerError
from engine import device
from engine import deviceinfo
from engine import project as project_module

SCHEMA = "qa-studio/app-scan@1"
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
BOUNDS_RE = re.compile(r"^\[(-?\d+),(-?\d+)\]\[(-?\d+),(-?\d+)\]$")
REMOTE_DUMP_PATHS = ("/sdcard/qa-studio-window.xml", "/data/local/tmp/qa-studio-window.xml")
INPUT_CLASSES = ("EditText", "AutoCompleteTextView", "SearchView", "TextInputEditText")
DYNAMIC_TEXT_RE = re.compile(r"(?:\d{2,}|\d+[.,]\d+|\d{4}-\d{2}-\d{2})")


def parse_bounds(value: str | None) -> dict[str, int] | None:
    match = BOUNDS_RE.match((value or "").strip())
    if not match:
        return None
    x1, y1, x2, y2 = (int(item) for item in match.groups())
    if x2 < x1 or y2 < y1:
        return None
    return {
        "x1": x1,
        "y1": y1,
        "x2": x2,
        "y2": y2,
        "width": x2 - x1,
        "height": y2 - y1,
        "center_x": x1 + (x2 - x1) // 2,
        "center_y": y1 + (y2 - y1) // 2,
    }


def _bool(value: str | None) -> bool:
    return (value or "").strip().lower() == "true"


def _text(value: str | None) -> str:
    return (value or "").strip()


def _walk(node: ET.Element, out: list[dict[str, Any]]) -> None:
    if node.tag == "node":
        attrs = node.attrib
        resource_id = _text(attrs.get("resource-id"))
        class_name = _text(attrs.get("class"))
        short_id = resource_id.split("/", 1)[1] if "/" in resource_id else resource_id
        out.append(
            {
                "class": class_name,
                "role": class_name.rsplit(".", 1)[-1] if class_name else "",
                "package": _text(attrs.get("package")),
                "resource_id": resource_id,
                "test_id": short_id,
                "text": _text(attrs.get("text")),
                "content_desc": _text(attrs.get("content-desc")),
                "hint": _text(attrs.get("hint")),
                "bounds": parse_bounds(attrs.get("bounds")),
                "clickable": _bool(attrs.get("clickable")),
                "long_clickable": _bool(attrs.get("long-clickable")),
                "scrollable": _bool(attrs.get("scrollable")),
                "focusable": _bool(attrs.get("focusable")),
                "focused": _bool(attrs.get("focused")),
                "enabled": _bool(attrs.get("enabled")),
                "selected": _bool(attrs.get("selected")),
                "checked": _bool(attrs.get("checked")),
                "checkable": _bool(attrs.get("checkable")),
                "password": _bool(attrs.get("password")),
                "input": any(item in class_name for item in INPUT_CLASSES),
            }
        )
    for child in node:
        _walk(child, out)


def _decorate(item: dict[str, Any], index: int, id_counts: dict[str, int]) -> dict[str, Any]:
    selectors: list[dict[str, Any]] = []
    resource_id = item["resource_id"]
    short_id = item["test_id"]
    if resource_id:
        if short_id:
            unique = id_counts.get(short_id, 0) == 1
            selectors.append(
                {
                    "kind": "testId",
                    "value": short_id,
                    "confidence": "high" if unique else "medium",
                    "unique": unique,
                }
            )
        selectors.append(
            {"kind": "testId", "value": resource_id, "confidence": "high", "unique": True}
        )
    if item["content_desc"]:
        selectors.append(
            {
                "kind": "text",
                "value": item["content_desc"],
                "source": "content-desc",
                "confidence": "medium",
            }
        )
    if item["text"]:
        dynamic = bool(DYNAMIC_TEXT_RE.search(item["text"]))
        selectors.append(
            {
                "kind": "text",
                "value": item["text"],
                "source": "text",
                "confidence": "low" if dynamic or len(item["text"]) > 80 else "medium",
            }
        )

    recommended: dict[str, Any] | None = None
    for selector in selectors:
        if selector["kind"] == "testId" and selector.get("unique"):
            recommended = {"kind": "testId", "value": selector["value"]}
            break
    if recommended is None:
        for selector in selectors:
            if selector["kind"] == "testId":
                recommended = {"kind": "testId", "value": selector["value"]}
                break
    if recommended is None:
        for selector in selectors:
            if selector["kind"] == "text" and selector["confidence"] != "low":
                recommended = {"kind": "text", "value": selector["value"]}
                break
    if recommended is None and selectors:
        recommended = {"kind": "text", "value": selectors[-1]["value"]}
    if recommended is None and item["bounds"] is not None:
        recommended = {
            "kind": "bounds",
            "value": f"{item['bounds']['center_x']},{item['bounds']['center_y']}",
            "confidence": "low",
        }

    useful = bool(
        resource_id
        or item["text"]
        or item["content_desc"]
        or item["clickable"]
        or item["scrollable"]
        or item["input"]
        or item["long_clickable"]
    )
    item.update(
        {
            "index": index,
            "selectors": selectors,
            "recommended": recommended,
            "useful": useful,
            "interactive": bool(
                item["clickable"]
                or item["long_clickable"]
                or item["scrollable"]
                or item["input"]
            ),
        }
    )
    return item


def parse_hierarchy(xml_text: str) -> dict[str, Any]:
    """Convierte el XML de `uiautomator dump` en elementos con selectores."""
    if not xml_text or "<hierarchy" not in xml_text:
        raise RunnerError("la jerarquia de uiautomator esta vacia o no contiene <hierarchy>")
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError as error:
        raise RunnerError(f"XML de jerarquia invalido: {error}") from error
    raw: list[dict[str, Any]] = []
    _walk(root, raw)
    id_counts: dict[str, int] = {}
    for item in raw:
        short_id = item["test_id"]
        if short_id:
            id_counts[short_id] = id_counts.get(short_id, 0) + 1
    elements = [
        _decorate(item, index, id_counts) for index, item in enumerate(raw, start=1)
    ]
    return {"rotation": root.attrib.get("rotation"), "elements": elements}


def dump_hierarchy(project: project_module.Project, serial: str) -> str:
    """Ejecuta `uiautomator dump` y devuelve el XML; no navega la app."""
    binary = device.adb_binary(project)
    errors: list[str] = []
    for remote in REMOTE_DUMP_PATHS:
        code, output, _ = device.run_command(
            [binary, "-s", serial, "shell", "uiautomator", "dump", remote], timeout=30
        )
        if code != 0:
            errors.append(output.strip())
            continue
        read_code, xml_text, _ = device.run_command(
            [binary, "-s", serial, "exec-out", "cat", remote], timeout=30
        )
        device.run_command(
            [binary, "-s", serial, "shell", "rm", "-f", remote], timeout=10
        )
        if read_code == 0 and "<hierarchy" in xml_text:
            return xml_text
        errors.append(xml_text.strip() or f"no se pudo leer {remote}")
    detail = " | ".join(item for item in errors if item)
    raise RunnerError("uiautomator dump fallo" + (f": {detail}" if detail else ""))


def capture_screenshot(
    project: project_module.Project, serial: str
) -> tuple[bytes | None, str | None]:
    """Captura PNG por `exec-out screencap`; un fallo no aborta el escaneo."""
    binary = device.adb_binary(project)
    try:
        completed = subprocess.run(
            [binary, "-s", serial, "exec-out", "screencap", "-p"],
            capture_output=True,
            timeout=20,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        return None, f"no se pudo capturar pantalla: {error}"
    data = completed.stdout or b""
    if completed.returncode != 0 or not data.startswith(PNG_MAGIC):
        stderr = (completed.stderr or b"").decode("utf-8", "replace").strip()
        return None, "no se pudo capturar pantalla" + (f": {stderr}" if stderr else "")
    return data, None


def is_installed(project: project_module.Project, serial: str, package: str) -> bool:
    """Comprueba el paquete con coincidencia exacta, no por prefijo."""
    output = device.adb(project, serial, "shell", "pm", "list", "packages", package)
    installed = {
        line.strip().split("package:", 1)[1]
        for line in output.splitlines()
        if line.strip().startswith("package:")
    }
    return package in installed


def collect(
    project: project_module.Project,
    serial: str,
    package: str,
    launch: bool = False,
) -> tuple[dict[str, Any], str, bytes | None]:
    """Lee dispositivo, app instalada, jerarquia y captura de la pantalla actual."""
    if project.platform != "android":
        raise RunnerError("device scan solo aplica a destinos Android")
    state = device.adb(project, serial, "get-state").strip()
    if state != "device":
        raise RunnerError(
            f"El dispositivo {serial} no esta disponible por ADB (estado: {state})."
        )

    model = device.adb(project, serial, "shell", "getprop", "ro.product.model").strip()
    android = device.adb(
        project, serial, "shell", "getprop", "ro.build.version.release"
    ).strip()
    if not is_installed(project, serial, package):
        raise RunnerError(
            f"El paquete {package} no esta instalado en {serial}. "
            "Instale la app o use --package con el paquete visible en el dispositivo."
        )

    warnings: list[str] = []
    package_info = deviceinfo.parse_package(
        device.adb(project, serial, "shell", "dumpsys", "package", package), package
    )
    size = deviceinfo.parse_wm_size(device.adb(project, serial, "shell", "wm", "size"))
    density = deviceinfo.parse_wm_density(
        device.adb(project, serial, "shell", "wm", "density")
    )
    orientation = deviceinfo.parse_orientation(
        device.adb(project, serial, "shell", "dumpsys", "input")
    )

    if launch:
        code, output, _ = device.run_command(
            [
                device.adb_binary(project),
                "-s",
                serial,
                "shell",
                "monkey",
                "-p",
                package,
                "-c",
                "android.intent.category.LAUNCHER",
                "1",
            ],
            timeout=30,
        )
        if code != 0:
            warnings.append(f"no se pudo abrir {package}: {output.strip()}")
        time.sleep(1.2)

    foreground = deviceinfo.parse_foreground(
        device.adb(project, serial, "shell", "dumpsys", "activity", "activities")
    )
    hierarchy_text = dump_hierarchy(project, serial)
    parsed = parse_hierarchy(hierarchy_text)
    elements = parsed["elements"]

    screenshot, screenshot_error = capture_screenshot(project, serial)
    if screenshot_error:
        warnings.append(screenshot_error)

    width = size.get("width") or 0
    height = size.get("height") or 0
    if not width or not height:
        x2 = max((item["bounds"]["x2"] for item in elements if item["bounds"]), default=0)
        y2 = max((item["bounds"]["y2"] for item in elements if item["bounds"]), default=0)
        width, height = x2, y2
        if width and height:
            warnings.append("tamano de pantalla derivado de los bounds de la jerarquia")
    if orientation is None and width and height:
        orientation = "landscape" if width > height else "portrait"

    useful = [item for item in elements if item["useful"]]
    payload = {
        "schema": SCHEMA,
        "captured_at": datetime.now(tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "project": {"id": project.id, "name": project.name},
        "target": {"id": project.target_id, "platform": project.platform},
        "device": {
            "serial": serial,
            "transport": deviceinfo.serial_transport(serial),
            "model": model or None,
            "android_release": android or None,
        },
        "app": {
            "package": package,
            "installed": bool(package_info.get("installed")),
            "version_name": package_info.get("versionName"),
            "version_code": package_info.get("versionCode"),
            "foreground_activity": foreground,
        },
        "screen": {
            "width": width,
            "height": height,
            "density_dpi": density.get("density"),
            "orientation": orientation,
            "rotation": parsed.get("rotation"),
        },
        "stats": {
            "elements": len(elements),
            "useful": len(useful),
            "with_test_id": sum(1 for item in elements if item["resource_id"]),
            "with_text": sum(1 for item in elements if item["text"]),
            "with_content_desc": sum(1 for item in elements if item["content_desc"]),
            "recommended": sum(1 for item in elements if item["recommended"]),
        },
        "elements": elements,
        "warnings": warnings,
    }
    return payload, hierarchy_text, screenshot


def _slug(value: str) -> str:
    cleaned = re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")
    return cleaned[:40] or "screen"


def _output_dir(
    project: project_module.Project, out: str, label: str
) -> Path:
    if out:
        candidate = Path(out).expanduser()
        if not candidate.is_absolute():
            candidate = project.output_root / candidate
        target = candidate.resolve()
    else:
        base = project.output_root / "scan"
        stamp = datetime.now(tz=timezone.utc).strftime("%Y%m%d-%H%M%S")
        target = base / f"{stamp}-{_slug(label or 'screen')}"
        suffix = 2
        while target.exists():
            target = base / f"{stamp}-{_slug(label or 'screen')}-{suffix}"
            suffix += 1
    target.mkdir(parents=True, exist_ok=True)
    return target


def render_markdown(payload: dict[str, Any]) -> str:
    screen = payload["screen"]
    app = payload["app"]
    device_info = payload["device"]
    lines = [
        f"# Escaneo de app — {payload['project']['name']}",
        "",
        f"- capturado: {payload['captured_at']}",
        f"- dispositivo: {device_info['serial']} ({device_info['model']}, Android {device_info['android_release']})",
        f"- app: {app['package']} v{app['version_name']} ({app['version_code']})",
        f"- actividad: {app['foreground_activity']}",
        f"- pantalla: {screen['width']}x{screen['height']} @ {screen['density_dpi']} dpi ({screen['orientation']})",
        f"- elementos: {payload['stats']['elements']} ({payload['stats']['useful']} utiles, {payload['stats']['with_test_id']} con resource-id)",
        "",
        "## Selectores",
        "",
        "| ref | tipo | valor | texto | clase | bounds |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    useful = [item for item in payload["elements"] if item["useful"]]
    for position, item in enumerate(useful, start=1):
        recommended = item.get("recommended") or {}
        bounds = item.get("bounds") or {}
        label = item.get("text") or item.get("content_desc") or ""
        lines.append(
            "| E{index:02d} | {kind} | `{value}` | {label} | {role} | [{x1},{y1}][{x2},{y2}] |".format(
                index=position,
                kind=recommended.get("kind", "-"),
                value=recommended.get("value", "-"),
                label=label.replace("|", "\\|")[:60],
                role=item.get("role") or "-",
                x1=bounds.get("x1", "-"),
                y1=bounds.get("y1", "-"),
                x2=bounds.get("x2", "-"),
                y2=bounds.get("y2", "-"),
            )
        )

    test_ids = [
        item["recommended"]["value"]
        for item in useful
        if item.get("recommended", {}).get("kind") == "testId"
    ]
    if test_ids:
        lines.extend(["", "## Pasos candidatos (testId)", "", "```yaml"])
        for test_id in test_ids[:30]:
            lines.append(f"- tap: {{testId: {test_id}}}")
        lines.extend(["```"])

    lines.extend(
        [
            "",
            "## Navegacion adb",
            "",
            "```bash",
            f"adb -s {device_info['serial']} shell input tap <x> <y>",
            f"adb -s {device_info['serial']} shell input text '<texto>'",
            f"adb -s {device_info['serial']} shell input keyevent 4",
            f"adb -s {device_info['serial']} shell uiautomator dump /sdcard/qa-studio-window.xml",
            "```",
        ]
    )
    if payload["warnings"]:
        lines.extend(["", "## Avisos", ""])
        lines.extend(f"- {warning}" for warning in payload["warnings"])
    return "\n".join(lines) + "\n"


def write_scan(
    project: project_module.Project,
    payload: dict[str, Any],
    hierarchy_text: str,
    screenshot: bytes | None,
    out: str,
    label: str,
) -> Path:
    target = _output_dir(project, out, label)
    (target / "hierarchy.xml").write_text(hierarchy_text, encoding="utf-8")
    if screenshot is not None:
        (target / "screen.png").write_bytes(screenshot)
        payload["artifacts"] = {"hierarchy": "hierarchy.xml", "screenshot": "screen.png"}
    else:
        payload["artifacts"] = {"hierarchy": "hierarchy.xml", "screenshot": None}
    payload["artifacts"]["report"] = "scan.md"
    payload["scan_dir"] = str(target)
    (target / "scan.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    (target / "scan.md").write_text(render_markdown(payload), encoding="utf-8")
    return target


def main(project: project_module.Project, args: Any) -> int:
    if project.platform != "android":
        print("ERROR: device scan solo aplica a destinos Android.", file=sys.stderr)
        return 2
    package = str(getattr(args, "package", "") or project.package or "").strip()
    serial = str(getattr(args, "serial", "") or project.default_serial or "").strip()
    if not package:
        print("ERROR: falta el paquete; use --package <paquete>.", file=sys.stderr)
        return 2
    if not serial:
        print("ERROR: falta el serial; use --serial <serial>.", file=sys.stderr)
        return 2

    try:
        payload, hierarchy_text, screenshot = collect(
            project,
            serial,
            package,
            launch=bool(getattr(args, "launch", False)),
        )
        target = write_scan(
            project,
            payload,
            hierarchy_text,
            screenshot,
            str(getattr(args, "out", "") or ""),
            str(getattr(args, "label", "") or ""),
        )
    except RunnerError as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 1
    except OSError as error:
        print(f"ERROR: no se pudo escribir el escaneo: {error}", file=sys.stderr)
        return 2

    if getattr(args, "as_json", False):
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(f"scan={target}")
        print(
            "elements={elements} useful={useful} test_ids={test_ids} screenshot={screenshot}".format(
                elements=payload["stats"]["elements"],
                useful=payload["stats"]["useful"],
                test_ids=payload["stats"]["with_test_id"],
                screenshot="yes" if payload["artifacts"]["screenshot"] else "no",
            )
        )
        for warning in payload["warnings"]:
            print(f"AVISO: {warning}", file=sys.stderr)
    return 0


__all__ = [
    "capture_screenshot",
    "collect",
    "dump_hierarchy",
    "is_installed",
    "main",
    "parse_bounds",
    "parse_hierarchy",
    "render_markdown",
    "write_scan",
]
