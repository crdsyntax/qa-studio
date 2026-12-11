"""Navegacion controlada y grabacion de una app Android instalada.

Los comandos `device tap|input|back|swipe` ejecutan acciones puntuales por ADB y
opcionalmente las anotan en una sesion. `device record start|stop` crea esa
sesion y, al cerrarla, emite un modelo de caso con los selectores observados.
"""

from __future__ import annotations

import json
import re
import shlex
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from engine import RunnerError
from engine import appscan
from engine import casemodel
from engine import device
from engine import project as project_module
from engine import yamllite

POINT_RE = re.compile(r"^\s*(-?\d+)\s*,\s*(-?\d+)\s*$")
RECORD_SCHEMA = "qa-studio/record@1"
PRIORITIES = ("critico", "alta", "media", "baja")
TEXT_REASON = "grabado desde app instalada sin testID"


def _now() -> str:
    return datetime.now(tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _text(value: Any) -> str:
    return str(value or "").strip()


def parse_point(value: str, label: str) -> tuple[int, int]:
    match = POINT_RE.match(value or "")
    if not match:
        raise RunnerError(f"{label} debe tener el formato x,y")
    return int(match.group(1)), int(match.group(2))


def encode_input(value: str) -> str:
    """Codifica el texto para `adb shell input text` sin romper espacios."""
    if "\n" in value or "\r" in value:
        raise RunnerError("el texto de input no admite saltos de linea")
    return shlex.quote(value.replace(" ", "%s"))


def _summary(element: dict[str, Any] | None) -> dict[str, Any] | None:
    if element is None:
        return None
    return {
        "class": element.get("class"),
        "resource_id": element.get("resource_id"),
        "test_id": element.get("test_id"),
        "text": element.get("text"),
        "content_desc": element.get("content_desc"),
        "bounds": element.get("bounds"),
        "clickable": element.get("clickable"),
        "input": element.get("input"),
    }


def select_element(
    project: project_module.Project,
    serial: str,
    selector_id: str = "",
    text: str = "",
    index: int = -1,
) -> dict[str, Any]:
    """Resuelve un elemento por id/texto en la jerarquia actual."""
    if not selector_id and not text:
        raise RunnerError("indique --id o --text")
    parsed = appscan.parse_hierarchy(appscan.dump_hierarchy(project, serial))
    matches = []
    for element in parsed["elements"]:
        if element.get("bounds") is None:
            continue
        if selector_id and selector_id not in (
            element.get("resource_id"),
            element.get("test_id"),
        ):
            continue
        if text and text not in (element.get("text"), element.get("content_desc")):
            continue
        matches.append(element)
    target = f"id {selector_id!r}" if selector_id else f"texto {text!r}"
    if not matches:
        raise RunnerError(f"no se encontro ningun elemento con {target} en la pantalla actual")
    if len(matches) > 1 and index < 0:
        refs = "; ".join(
            f"E{position:02d} {item.get('class', '')} bounds={item.get('bounds')}"
            for position, item in enumerate(matches[:5])
        )
        raise RunnerError(
            f"{len(matches)} elementos coinciden con {target}: {refs}. "
            "Repita con --index <n> (0-based)."
        )
    if index >= len(matches):
        raise RunnerError(f"--index {index} fuera de rango; hay {len(matches)} coincidencias")
    return matches[index if index >= 0 else 0]


def _selector_for(
    selector_id: str, text: str, at: str, element: dict[str, Any] | None = None
) -> dict[str, str]:
    if at:
        return {"kind": "bounds", "value": at}
    if selector_id:
        resource_id = (element or {}).get("resource_id")
        return {"kind": "testId", "value": resource_id or selector_id}
    return {"kind": "text", "value": text}


def tap(
    project: project_module.Project,
    serial: str,
    selector_id: str = "",
    text: str = "",
    at: str = "",
    index: int = -1,
) -> dict[str, Any]:
    if at and (selector_id or text):
        raise RunnerError("--at no se combina con --id ni --text")
    if not at and not selector_id and not text:
        raise RunnerError("indique --id, --text o --at")
    element = None
    if at:
        x, y = parse_point(at, "--at")
    else:
        element = select_element(project, serial, selector_id, text, index)
        x = element["bounds"]["center_x"]
        y = element["bounds"]["center_y"]
    device.adb(project, serial, "shell", "input", "tap", str(x), str(y))
    return {
        "action": "tap",
        "x": x,
        "y": y,
        "selector": _selector_for(selector_id, text, at, element),
        "element": _summary(element),
        "modelable": not at,
    }


def input_text(
    project: project_module.Project,
    serial: str,
    value: str,
    selector_id: str = "",
    index: int = -1,
) -> dict[str, Any]:
    element = None
    if selector_id:
        element = select_element(project, serial, selector_id, index=index)
        device.adb(
            project,
            serial,
            "shell",
            "input",
            "tap",
            str(element["bounds"]["center_x"]),
            str(element["bounds"]["center_y"]),
        )
    device.adb(project, serial, "shell", "input", "text", encode_input(value))
    return {
        "action": "input",
        "value": value,
        "selector": (
            {
                "kind": "testId",
                "value": (element or {}).get("resource_id") or selector_id,
            }
            if selector_id
            else None
        ),
        "element": _summary(element),
        "modelable": bool(selector_id),
    }


def press_back(project: project_module.Project, serial: str) -> dict[str, Any]:
    device.adb(project, serial, "shell", "input", "keyevent", "4")
    return {"action": "back", "modelable": True}


def swipe(
    project: project_module.Project,
    serial: str,
    start: str,
    end: str,
    duration: int = 300,
) -> dict[str, Any]:
    x1, y1 = parse_point(start, "--from")
    x2, y2 = parse_point(end, "--to")
    if duration < 0:
        raise RunnerError("--duration no puede ser negativo")
    command = ["swipe", str(x1), str(y1), str(x2), str(y2)]
    if duration:
        command.append(str(duration))
    device.adb(project, serial, "shell", "input", *command)
    return {
        "action": "swipe",
        "start": f"{x1},{y1}",
        "end": f"{x2},{y2}",
        "duration": duration,
        "modelable": True,
    }


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    temporary.replace(path)


def _session_path(project: project_module.Project, value: str) -> Path:
    candidate = Path(value).expanduser()
    if not candidate.is_absolute():
        candidate = project.root / candidate
    return candidate.resolve()


def load_session(
    project: project_module.Project,
    value: str,
    allow_stopped: bool = False,
) -> tuple[Path, dict[str, Any]]:
    path = _session_path(project, value)
    if not path.is_file():
        raise RunnerError(f"no existe la sesion de grabacion: {path}")
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise RunnerError(f"sesion de grabacion invalida ({path}): {error}") from error
    if not isinstance(payload, dict) or payload.get("schema") != RECORD_SCHEMA:
        raise RunnerError(f"la sesion {path} no usa el esquema {RECORD_SCHEMA}")
    if payload.get("stopped_at") and not allow_stopped:
        raise RunnerError("la sesion ya esta cerrada; inicie otra con device record start")
    return path, payload


def append_action(
    project: project_module.Project, value: str, action: dict[str, Any]
) -> dict[str, Any]:
    path, payload = load_session(project, value)
    action = dict(action)
    action["recorded_at"] = _now()
    payload.setdefault("actions", []).append(action)
    _write_json(path, payload)
    return action


def _output_dir(
    project: project_module.Project, out: str, label: str
) -> Path:
    if out:
        candidate = Path(out).expanduser()
        if not candidate.is_absolute():
            candidate = project.output_root / candidate
        target = candidate.resolve()
    else:
        base = project.output_root / "record"
        stamp = datetime.now(tz=timezone.utc).strftime("%Y%m%d-%H%M%S")
        slug = re.sub(r"[^a-z0-9]+", "-", (label or "sesion").lower()).strip("-") or "sesion"
        target = base / f"{stamp}-{slug[:40]}"
        suffix = 2
        while target.exists():
            target = base / f"{stamp}-{slug[:40]}-{suffix}"
            suffix += 1
    target.mkdir(parents=True, exist_ok=True)
    return target


def _serial(project: project_module.Project, requested: str = "") -> str:
    serial = _text(requested) or _text(project.default_serial)
    if not serial:
        raise RunnerError("falta el serial; use --serial <serial>")
    return serial


def _check_case_id(project: project_module.Project, case_id: str) -> None:
    if not re.fullmatch(project.case_id_pattern, case_id):
        raise RunnerError(
            f"el id {case_id!r} no cumple el patron {project.case_id_pattern!r}"
        )


def _check_module(project: project_module.Project, module: str) -> None:
    if module not in project.modules:
        raise RunnerError(f"el modulo {module!r} no esta declarado en project.json")


def record_start(project: project_module.Project, args: Any) -> int:
    serial = _serial(project, str(getattr(args, "serial", "") or ""))
    package = _text(getattr(args, "package", "")) or _text(project.package)
    if not package:
        print("ERROR: falta el paquete; use --package <paquete>.", file=sys.stderr)
        return 2
    state = device.adb(project, serial, "get-state").strip()
    if state != "device":
        raise RunnerError(
            f"El dispositivo {serial} no esta disponible por ADB (estado: {state})."
        )
    if not appscan.is_installed(project, serial, package):
        raise RunnerError(f"El paquete {package} no esta instalado en {serial}.")
    case_id = _text(getattr(args, "id", ""))
    module = _text(getattr(args, "module", ""))
    try:
        if case_id:
            _check_case_id(project, case_id)
        if module:
            _check_module(project, module)
    except RunnerError as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 2
    target = _output_dir(
        project, str(getattr(args, "out", "") or ""), str(getattr(args, "label", "") or "")
    )
    payload = {
        "schema": RECORD_SCHEMA,
        "started_at": _now(),
        "project": {"id": project.id, "name": project.name},
        "serial": serial,
        "package": package,
        "case_id": case_id,
        "module": module,
        "title": _text(getattr(args, "title", "")),
        "priority": _text(getattr(args, "priority", "")) or "media",
        "actions": [],
    }
    path = target / "record.json"
    _write_json(path, payload)
    if getattr(args, "as_json", False):
        print(json.dumps({"session": str(path), **payload}, ensure_ascii=False, indent=2))
    else:
        print(f"session={path}")
    return 0


def build_model(
    session: dict[str, Any],
    case_id: str,
    module: str,
    title: str,
    priority: str,
) -> tuple[dict[str, Any], int]:
    env: dict[str, str] = {}
    steps: list[Any] = [{"open": {}}]
    skipped = 0
    value_number = 0
    for action in session.get("actions", []):
        kind = action.get("kind")
        selector = action.get("selector") or {}
        if kind == "tap":
            if selector.get("kind") == "testId":
                steps.append({"tap": {"testId": selector["value"]}})
            elif selector.get("kind") == "text":
                steps.append(
                    {
                        "tap": {
                            "text": selector["value"],
                            "allowText": True,
                            "reason": TEXT_REASON,
                        }
                    }
                )
            else:
                skipped += 1
        elif kind == "type":
            if selector.get("kind") not in ("testId", "text"):
                skipped += 1
                continue
            value_number += 1
            key = f"VALUE_{value_number}"
            env[key] = str(action.get("value", ""))
            body: dict[str, Any]
            if selector["kind"] == "testId":
                body = {"testId": selector["value"]}
            else:
                body = {
                    "text": selector["value"],
                    "allowText": True,
                    "reason": TEXT_REASON,
                }
            body["value"] = "{{" + key + "}}"
            steps.append({"type": body})
        elif kind == "back":
            steps.append("back")
        elif kind == "swipe":
            steps.append(
                {
                    "swipe": {
                        "start": action["start"],
                        "end": action["end"],
                        "duration": int(action.get("duration", 300)),
                    }
                }
            )
        else:
            skipped += 1
    model: dict[str, Any] = {
        "id": case_id,
        "title": title,
        "module": module,
        "priority": priority,
    }
    if env:
        model["env"] = env
    model["steps"] = steps
    model["teardown"] = []
    if skipped:
        model["note"] = (
            f"{skipped} acciones por coordenadas o sin selector no se modelaron; "
            "completar manualmente."
        )
    return model, skipped


def _render_record(session: dict[str, Any], model_path: Path | None, skipped: int) -> str:
    lines = [
        f"# Grabacion — {session.get('case_id') or 'sin id'}",
        "",
        f"- dispositivo: {session.get('serial')}",
        f"- paquete: {session.get('package')}",
        f"- inicio: {session.get('started_at')}",
        f"- cierre: {session.get('stopped_at')}",
        f"- acciones: {len(session.get('actions', []))}",
        f"- omitidas: {skipped}",
    ]
    if model_path is not None:
        lines.append(f"- modelo: {model_path}")
    lines.extend(["", "## Acciones", "", "| # | tipo | selector | valor |", "| --- | --- | --- | --- |"])
    for position, action in enumerate(session.get("actions", []), start=1):
        selector = action.get("selector") or {}
        selector_text = (
            f"{selector.get('kind')}={selector.get('value')}" if selector else "-"
        ).replace("|", "\\|")
        value = action.get("value")
        if value is None and action.get("kind") == "swipe":
            value = f"{action.get('start')} -> {action.get('end')}"
        value_text = str(value or "-").replace("|", "\\|")
        lines.append(
            f"| {position} | {action.get('kind')} | `{selector_text}` | {value_text} |"
        )
    return "\n".join(lines) + "\n"


def record_stop(project: project_module.Project, args: Any) -> int:
    session_path, session = load_session(
        project, str(getattr(args, "session", "") or ""), allow_stopped=True
    )
    case_id = _text(getattr(args, "id", "")) or _text(session.get("case_id"))
    module = _text(getattr(args, "module", "")) or _text(session.get("module"))
    title = _text(getattr(args, "title", "")) or _text(session.get("title"))
    priority = (
        _text(getattr(args, "priority", ""))
        or _text(session.get("priority"))
        or "media"
    )
    if not case_id:
        print("ERROR: falta el id; use --id <ID>.", file=sys.stderr)
        return 2
    if not module:
        print("ERROR: falta el modulo; use --module <modulo>.", file=sys.stderr)
        return 2
    if priority not in PRIORITIES:
        print(f"ERROR: prioridad invalida {priority!r}.", file=sys.stderr)
        return 2
    try:
        _check_case_id(project, case_id)
        _check_module(project, module)
    except RunnerError as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 2
    if not title:
        title = f"Caso grabado {case_id}"
    model, skipped = build_model(session, case_id, module, title, priority)
    if len(model["steps"]) <= 1:
        print(
            "ERROR: no hay acciones modelables; use --id/--text en device tap o --id en device input.",
            file=sys.stderr,
        )
        return 2

    model_path = project.case_model_dir / module / f"{case_id}.yaml"
    force = bool(getattr(args, "force", False))
    if model_path.exists() and not force:
        print(
            f"ERROR: ya existe el modelo {model_path}; use --force para reemplazarlo.",
            file=sys.stderr,
        )
        return 1
    model_path.parent.mkdir(parents=True, exist_ok=True)
    yaml_text = (
        "# Grabado por device record; revisar asserts, datos y precondiciones antes de compilar.\n"
        + yamllite.dumps(model)
    )
    model_path.write_text(yaml_text, encoding="utf-8")

    session["stopped_at"] = _now()
    session["case_id"] = case_id
    session["module"] = module
    session["title"] = title
    session["priority"] = priority
    session["model_path"] = str(model_path)
    session["skipped_actions"] = skipped
    _write_json(session_path, session)
    (session_path.parent / "model.yaml").write_text(yaml_text, encoding="utf-8")
    (session_path.parent / "record.md").write_text(
        _render_record(session, model_path, skipped), encoding="utf-8"
    )

    if getattr(args, "as_json", False):
        print(
            json.dumps(
                {
                    "session": str(session_path),
                    "model": str(model_path),
                    "steps": len(model["steps"]),
                    "skipped": skipped,
                },
                ensure_ascii=False,
                indent=2,
            )
        )
    else:
        print(
            f"model={model_path} steps={len(model['steps'])} skipped={skipped} "
            f"session={session_path}"
        )
    return 0


def _context(
    project: project_module.Project, args: Any
) -> tuple[str, Path | None, dict[str, Any] | None]:
    record = _text(getattr(args, "record", ""))
    path: Path | None = None
    session: dict[str, Any] | None = None
    if record:
        path, session = load_session(project, record)
    requested = _text(getattr(args, "serial", ""))
    session_serial = _text(session.get("serial")) if session else ""
    if requested and session_serial and requested != session_serial:
        raise RunnerError(
            f"el serial {requested} no coincide con la sesion ({session_serial})"
        )
    serial = requested or session_serial or _text(project.default_serial)
    if not serial:
        raise RunnerError("falta el serial; use --serial <serial>")
    return serial, path, session


def _record_action(
    project: project_module.Project, path: Path | None, action: dict[str, Any]
) -> dict[str, Any]:
    if path is None:
        return action
    return append_action(project, str(path), action)


def _print(result: dict[str, Any], as_json: bool) -> None:
    if as_json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return
    action = result.get("action")
    if action == "tap":
        print(f"tap x={result['x']} y={result['y']} selector={result.get('selector')}")
    elif action == "input":
        print(f"input selector={result.get('selector')} value={result.get('value')!r}")
    elif action == "swipe":
        print(f"swipe {result['start']} -> {result['end']} duration={result['duration']}")
    else:
        print(str(action))


def _tap_main(project: project_module.Project, args: Any) -> int:
    if getattr(args, "at", "") and (getattr(args, "id", "") or getattr(args, "text", "")):
        print("ERROR: --at no se combina con --id ni --text.", file=sys.stderr)
        return 2
    serial, path, _session = _context(project, args)
    result = tap(
        project,
        serial,
        str(getattr(args, "id", "") or ""),
        str(getattr(args, "text", "") or ""),
        str(getattr(args, "at", "") or ""),
        int(getattr(args, "index", -1)),
    )
    if path is not None:
        _record_action(
            project,
            path,
            {
                "kind": "tap",
                "selector": result["selector"],
                "x": result["x"],
                "y": result["y"],
                "element": result["element"],
            },
        )
    _print(result, bool(getattr(args, "as_json", False)))
    return 0


def _input_main(project: project_module.Project, args: Any) -> int:
    record = _text(getattr(args, "record", ""))
    if record and not _text(getattr(args, "id", "")):
        print("ERROR: para grabar un type se requiere --id.", file=sys.stderr)
        return 2
    serial, path, _session = _context(project, args)
    result = input_text(
        project,
        serial,
        str(getattr(args, "value", "") or ""),
        str(getattr(args, "id", "") or ""),
        int(getattr(args, "index", -1)),
    )
    if path is not None:
        _record_action(
            project,
            path,
            {
                "kind": "type",
                "selector": result["selector"],
                "value": result["value"],
                "element": result["element"],
            },
        )
    _print(result, bool(getattr(args, "as_json", False)))
    return 0


def _back_main(project: project_module.Project, args: Any) -> int:
    serial, path, _session = _context(project, args)
    result = press_back(project, serial)
    if path is not None:
        _record_action(project, path, {"kind": "back"})
    _print(result, bool(getattr(args, "as_json", False)))
    return 0


def _swipe_main(project: project_module.Project, args: Any) -> int:
    serial, path, _session = _context(project, args)
    result = swipe(
        project,
        serial,
        str(getattr(args, "start", "") or ""),
        str(getattr(args, "end", "") or ""),
        int(getattr(args, "duration", 300)),
    )
    if path is not None:
        _record_action(
            project,
            path,
            {
                "kind": "swipe",
                "start": result["start"],
                "end": result["end"],
                "duration": result["duration"],
            },
        )
    _print(result, bool(getattr(args, "as_json", False)))
    return 0


def _record_main(project: project_module.Project, args: Any) -> int:
    action = str(getattr(args, "record_action", "") or "")
    if action == "start":
        return record_start(project, args)
    if action == "stop":
        return record_stop(project, args)
    print("ERROR: accion de record desconocida.", file=sys.stderr)
    return 2


def main(project: project_module.Project, args: Any) -> int:
    if project.platform != "android":
        print("ERROR: la navegacion solo aplica a destinos Android.", file=sys.stderr)
        return 2
    action = str(getattr(args, "action", "") or "")
    try:
        if action == "tap":
            return _tap_main(project, args)
        if action == "input":
            return _input_main(project, args)
        if action == "back":
            return _back_main(project, args)
        if action == "swipe":
            return _swipe_main(project, args)
        if action == "record":
            return _record_main(project, args)
    except RunnerError as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 1
    except OSError as error:
        print(f"ERROR: no se pudo escribir la sesion: {error}", file=sys.stderr)
        return 2
    print(f"ERROR: accion de navegacion desconocida {action!r}.", file=sys.stderr)
    return 2


__all__ = [
    "append_action",
    "build_model",
    "encode_input",
    "input_text",
    "load_session",
    "main",
    "parse_point",
    "press_back",
    "record_start",
    "record_stop",
    "select_element",
    "swipe",
    "tap",
]
