"""Modelo de caso declarativo, independiente del formato de Maestro.

Un modelo es un YAML bajo el directorio `caseModel.models` del proyecto (por
convencion `functional/models/<modulo>/<ID>.yaml`). Describe metadatos, datos,
precondiciones, pasos y limpieza con un vocabulario cerrado de acciones. Este
modulo solo carga y valida; la traduccion a Maestro vive en `compiler.py`.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from engine import yamllite

ACTIONS = (
    "open",
    "tap",
    "type",
    "assert",
    "waitFor",
    "scroll",
    "swipe",
    "back",
    "screenshot",
    "runFlow",
    "setOffline",
    "setOnline",
)
STATES = ("visible", "notVisible", "enabled", "disabled")
PRIORITIES = ("critico", "alta", "media", "baja")
STATUSES = ("not_implemented", "manual", "deprecated")
DIRECTIONS = ("UP", "DOWN", "LEFT", "RIGHT")
SELECTOR_KEYS = ("testId", "text", "allowText", "reason")
ACTION_KEYS = {
    "open": SELECTOR_KEYS,
    "tap": SELECTOR_KEYS,
    "type": SELECTOR_KEYS + ("value",),
    "assert": SELECTOR_KEYS + ("state",),
    "waitFor": SELECTOR_KEYS + ("state", "timeout"),
    "scroll": SELECTOR_KEYS + ("direction", "timeout"),
    "swipe": ("direction", "start", "end", "duration"),
    "back": (),
    "screenshot": ("name",),
    "runFlow": ("flow", "env"),
    "setOffline": (),
    "setOnline": (),
}
SCALAR_ACTIONS = ("screenshot", "runFlow")
KNOWN_KEYS = (
    "id",
    "title",
    "module",
    "jira",
    "priority",
    "preconditions",
    "env",
    "url",
    "steps",
    "teardown",
    "status",
    "tags",
    "note",
)
VARIABLE_RE = re.compile(r"\{\{\s*([A-Za-z_][A-Za-z0-9_]*)\s*\}\}")
ENV_KEY_RE = re.compile(r"^[A-Z][A-Z0-9_]*$")
SWIPE_POINT_RE = re.compile(r"^\s*\d{1,4}%?\s*,\s*\d{1,4}%?\s*$")


@dataclass
class Issue:
    severity: str
    path: Path
    line: int
    rule: str
    message: str
    case_id: str = ""

    def format(self) -> str:
        location = str(self.path)
        if self.line:
            location = f"{location}:{self.line}"
        return f"{location}: {self.severity} {self.rule}: {self.message}"


@dataclass
class CaseModel:
    path: Path
    text: str
    raw: dict
    lines: dict
    id: str = ""
    title: str = ""
    module: str = ""
    priority: str = ""
    jira_key: str = ""
    jira_parent: str = ""
    preconditions: list[str] = field(default_factory=list)
    env: dict[str, str] = field(default_factory=dict)
    url: str = ""
    steps: list[Any] = field(default_factory=list)
    teardown: list[str] = field(default_factory=list)
    status: str = ""
    tags: list[str] = field(default_factory=list)
    note: str = ""

    @property
    def state(self) -> str:
        if self.status in ("manual", "deprecated"):
            return self.status
        if self.steps:
            return "implemented"
        return "not_implemented"

    def line_of(self, *path: object) -> int:
        return self.lines.get(tuple(path), 0)


def models_dir(project) -> Path:
    return project.case_model_dir


def model_path(project, case_id: str, module: str) -> Path:
    return models_dir(project) / module / f"{case_id}.yaml"


def _issue(model_path_value: Path, line: int, rule: str, message: str, case_id: str = "") -> Issue:
    return Issue(
        severity="error",
        path=model_path_value,
        line=line,
        rule=rule,
        message=message,
        case_id=case_id,
    )


def _warning(model_path_value: Path, line: int, rule: str, message: str, case_id: str = "") -> Issue:
    return Issue(
        severity="warning",
        path=model_path_value,
        line=line,
        rule=rule,
        message=message,
        case_id=case_id,
    )


def _text(value: Any) -> str:
    if value is None:
        return ""
    return str(value).strip()


def _as_list(value: Any) -> list:
    return value if isinstance(value, list) else []


def _as_dict(value: Any) -> dict:
    return value if isinstance(value, dict) else {}


def parse_model_text(path: Path, text: str) -> tuple[CaseModel | None, list[Issue]]:
    """Parsea un modelo sin conocer el proyecto; devuelve modelo e incidencias."""
    try:
        doc = yamllite.loads(text)
    except yamllite.YamlError as error:
        return None, [_issue(path, error.line, "yaml-syntax", error.message)]
    if not isinstance(doc.data, dict):
        return None, [_issue(path, 1, "schema-root", "el modelo debe ser un mapa YAML")]
    raw = doc.data
    model = CaseModel(path=path, text=text, raw=raw, lines=doc.lines)
    model.id = _text(raw.get("id"))
    model.title = _text(raw.get("title"))
    model.module = _text(raw.get("module"))
    model.priority = _text(raw.get("priority"))
    jira = _as_dict(raw.get("jira"))
    model.jira_key = _text(jira.get("key")) or model.id
    model.jira_parent = _text(jira.get("parent"))
    model.preconditions = [_text(item) for item in _as_list(raw.get("preconditions"))]
    model.url = _text(raw.get("url"))
    model.steps = _as_list(raw.get("steps"))
    model.teardown = [_text(item) for item in _as_list(raw.get("teardown"))]
    model.status = _text(raw.get("status"))
    model.tags = [_text(item) for item in _as_list(raw.get("tags"))]
    model.note = _text(raw.get("note"))
    env_raw = _as_dict(raw.get("env"))
    model.env = {str(key): "" if value is None else str(value) for key, value in env_raw.items()}
    return model, []


def load_model(path: Path) -> tuple[CaseModel | None, list[Issue]]:
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as error:
        return None, [_issue(path, 0, "file-read", f"no se pudo leer el modelo: {error}")]
    return parse_model_text(path, text)


def load_models(project) -> tuple[list[CaseModel], list[Issue]]:
    """Carga todos los modelos del proyecto en orden de ruta."""
    root = models_dir(project)
    models: list[CaseModel] = []
    issues: list[Issue] = []
    if not root.is_dir():
        return models, issues
    for path in sorted(root.rglob("*.yaml")):
        model, model_issues = load_model(path)
        issues.extend(model_issues)
        if model is not None:
            models.append(model)
    return models, issues


def resolve_flow_reference(project, reference: str) -> Path | None:
    """Resuelve un subflujo por nombre (`clear-state`) o por ruta."""
    reference = _text(reference)
    if not reference:
        return None
    candidate = Path(reference)
    candidates: list[Path] = []
    if candidate.is_absolute():
        candidates.append(candidate)
    else:
        candidates.extend(
            [
                project.root / candidate,
                project.suite_root / candidate,
                project.flows_dir / candidate,
            ]
        )
    if candidate.suffix != ".yaml":
        candidates.extend(
            [
                project.flows_dir / f"{reference}.yaml",
                project.suite_root / "flows" / f"{reference}.yaml",
            ]
        )
    for item in candidates:
        if item.is_file():
            return item
    return None


def _collect_variables(value: Any, found: list[str]) -> None:
    if isinstance(value, str):
        found.extend(match.group(1) for match in VARIABLE_RE.finditer(value))
        return
    if isinstance(value, dict):
        for item in value.values():
            _collect_variables(item, found)
        return
    if isinstance(value, list):
        for item in value:
            _collect_variables(item, found)


def _resolve_env(model: CaseModel, issues: list[Issue]) -> dict[str, str]:
    """Resuelve referencias entre variables de `env` y detecta ciclos."""
    resolved: dict[str, str] = {}
    visiting: set[str] = set()

    def resolve(name: str, line: int) -> str:
        if name in resolved:
            return resolved[name]
        if name not in model.env:
            issues.append(
                _issue(model.path, line, "variable-undefined", f"variable no definida: {name}", model.id)
            )
            return ""
        if name in visiting:
            issues.append(
                _issue(model.path, line, "variable-cycle", f"ciclo de variables en {name}", model.id)
            )
            return ""
        visiting.add(name)
        value = model.env[name]
        value = VARIABLE_RE.sub(lambda match: resolve(match.group(1), line), value)
        visiting.discard(name)
        resolved[name] = value
        return value

    for name in model.env:
        resolve(name, model.line_of("env", name))
    return resolved


def resolve_env(model: CaseModel) -> tuple[dict[str, str], list[Issue]]:
    """Version publica de la resolucion de `env` (usada por el compilador)."""
    issues: list[Issue] = []
    return _resolve_env(model, issues), issues


def _check_selector(
    model: CaseModel,
    action: str,
    body: dict,
    step_index: int,
    line: int,
    issues: list[Issue],
) -> None:
    test_id = _text(body.get("testId"))
    text = _text(body.get("text"))
    unknown = sorted(set(body) - set(ACTION_KEYS[action]))
    for key in unknown:
        issues.append(
            _issue(
                model.path,
                model.line_of("steps", step_index, action, key) or line,
                "step-unknown-key",
                f"{action}: clave desconocida '{key}'",
                model.id,
            )
        )
    if test_id and text:
        issues.append(
            _issue(model.path, line, "selector-ambiguous", f"{action}: use testId o text, no ambos", model.id)
        )
        return
    if not test_id and not text:
        issues.append(
            _issue(model.path, line, "selector-required", f"{action}: falta testId", model.id)
        )
        return
    if text:
        allow = body.get("allowText") is True
        reason = _text(body.get("reason"))
        if not allow:
            issues.append(
                _issue(
                    model.path,
                    line,
                    "selector-text-justification",
                    f"{action}: selector por texto sin 'allowText: true'",
                    model.id,
                )
            )
        elif not reason:
            issues.append(
                _issue(
                    model.path,
                    line,
                    "selector-text-justification",
                    f"{action}: selector por texto sin 'reason'",
                    model.id,
                )
            )
        if allow and reason:
            issues.append(
                _warning(
                    model.path,
                    line,
                    "selector-text",
                    f"{action}: selector por texto permitido ({text!r})",
                    model.id,
                )
            )


def validate_model(model: CaseModel, project) -> list[Issue]:
    """Valida un modelo contra el esquema y el contrato del proyecto."""
    issues: list[Issue] = []
    path = model.path
    if not model.id:
        issues.append(_issue(path, 1, "schema-required", "falta 'id'", model.id))
    elif re.fullmatch(project.case_id_pattern, model.id) is None:
        issues.append(
            _issue(
                path,
                model.line_of("id"),
                "case-id-pattern",
                f"el id {model.id!r} no cumple el patron {project.case_id_pattern!r}",
                model.id,
            )
        )
    if not model.title:
        issues.append(_issue(path, model.line_of("title") or 1, "schema-required", "falta 'title'", model.id))
    if not model.module:
        issues.append(_issue(path, model.line_of("module") or 1, "schema-required", "falta 'module'", model.id))
    elif model.module not in project.modules:
        issues.append(
            _issue(
                path,
                model.line_of("module"),
                "module-unknown",
                f"el modulo {model.module!r} no esta declarado en project.json",
                model.id,
            )
        )
    if not model.priority:
        issues.append(
            _issue(path, model.line_of("priority") or 1, "schema-required", "falta 'priority'", model.id)
        )
    elif model.priority not in PRIORITIES:
        issues.append(
            _issue(
                path,
                model.line_of("priority"),
                "priority-value",
                f"prioridad desconocida {model.priority!r}; valores: {', '.join(PRIORITIES)}",
                model.id,
            )
        )
    if model.status and model.status not in STATUSES:
        issues.append(
            _issue(
                path,
                model.line_of("status"),
                "status-value",
                f"estado desconocido {model.status!r}; valores: {', '.join(STATUSES)}",
                model.id,
            )
        )
    jira_raw = model.raw.get("jira")
    if jira_raw is not None and not isinstance(jira_raw, dict):
        issues.append(
            _issue(path, model.line_of("jira"), "jira-schema", "'jira' debe ser un mapa con key/parent", model.id)
        )
    elif model.jira_key and model.id and model.jira_key != model.id:
        issues.append(
            _warning(
                path,
                model.line_of("jira", "key") or model.line_of("jira"),
                "jira-key-mismatch",
                f"jira.key {model.jira_key!r} distinto del id {model.id!r}",
                model.id,
            )
        )
    if model.url:
        if not (
            model.url.startswith("/")
            or model.url.startswith("http://")
            or model.url.startswith("https://")
        ):
            issues.append(
                _issue(
                    path,
                    model.line_of("url"),
                    "url-format",
                    "'url' debe ser una ruta absoluta ('/ruta') o una URL http(s)",
                    model.id,
                )
            )
        if getattr(project, "platform", "") != "web":
            issues.append(
                _warning(
                    path,
                    model.line_of("url"),
                    "url-platform",
                    "'url' solo aplica a destinos web; se ignora en otras plataformas",
                    model.id,
                )
            )
    for key in model.env:
        if ENV_KEY_RE.match(key) is None:
            issues.append(
                _warning(
                    path,
                    model.line_of("env", key),
                    "env-key-format",
                    f"la variable {key!r} no usa MAYUSCULAS_CON_GUION_BAJO",
                    model.id,
                )
            )
    if not isinstance(model.raw.get("steps"), list):
        issues.append(
            _issue(path, model.line_of("steps") or 1, "steps-schema", "'steps' debe ser una lista", model.id)
        )
    for index, item in enumerate(model.steps):
        line = model.line_of("steps", index)
        if isinstance(item, str) and item in ("open", "back", "setOffline", "setOnline"):
            item = {item: None}
        if not isinstance(item, dict) or len(item) != 1:
            issues.append(
                _issue(
                    path,
                    line,
                    "step-schema",
                    "cada paso debe ser un mapa con una sola accion",
                    model.id,
                )
            )
            continue
        action, body = next(iter(item.items()))
        if action not in ACTIONS:
            issues.append(
                _issue(
                    path,
                    line,
                    "step-action",
                    f"accion desconocida {action!r}; valores: {', '.join(ACTIONS)}",
                    model.id,
                )
            )
            continue
        if body is None or body is True:
            body = {}
        elif action in SCALAR_ACTIONS and isinstance(body, (str, int, float)):
            body = {"name": str(body)} if action == "screenshot" else {"flow": str(body)}
        if not isinstance(body, dict):
            issues.append(
                _issue(path, line, "step-schema", f"{action}: el cuerpo debe ser un mapa", model.id)
            )
            continue
        if action == "open" and not body:
            pass
        elif action in ("open", "tap", "type", "assert", "waitFor", "scroll"):
            _check_selector(model, action, body, index, line, issues)
        if action == "type":
            if _text(body.get("value")) == "":
                issues.append(
                    _issue(path, line, "step-required", "type: falta 'value'", model.id)
                )
        if action in ("assert", "waitFor"):
            state = _text(body.get("state")) or "visible"
            if state not in STATES:
                issues.append(
                    _issue(
                        path,
                        line,
                        "state-value",
                        f"{action}: estado desconocido {state!r}; valores: {', '.join(STATES)}",
                        model.id,
                    )
                )
            elif action == "waitFor" and state not in ("visible", "notVisible"):
                issues.append(
                    _issue(
                        path,
                        line,
                        "wait-state",
                        f"waitFor: estado no admitido {state!r}; valores: visible, notVisible",
                        model.id,
                    )
                )
            elif state in ("enabled", "disabled") and not _text(body.get("testId")):
                issues.append(
                    _issue(
                        path,
                        line,
                        "state-selector",
                        f"{action}: enabled/disabled exigen testId",
                        model.id,
                    )
                )
        if action == "scroll":
            direction = _text(body.get("direction")) or "DOWN"
            if direction.upper() not in DIRECTIONS:
                issues.append(
                    _issue(
                        path,
                        line,
                        "direction-value",
                        f"scroll: direccion desconocida {direction!r}",
                        model.id,
                    )
                )
        if action == "swipe":
            direction = _text(body.get("direction")).upper()
            start = _text(body.get("start"))
            end = _text(body.get("end"))
            if start or end:
                if direction:
                    issues.append(
                        _issue(
                            path,
                            line,
                            "swipe-selector",
                            "swipe: use direction o start/end, no ambos",
                            model.id,
                        )
                    )
                elif not (start and end):
                    issues.append(
                        _issue(
                            path,
                            line,
                            "step-required",
                            "swipe: start y end deben declararse juntos",
                            model.id,
                        )
                    )
                else:
                    for label, value in (("start", start), ("end", end)):
                        if not SWIPE_POINT_RE.match(value):
                            issues.append(
                                _issue(
                                    path,
                                    line,
                                    "swipe-point",
                                    f"swipe: {label} debe ser 'x,y' o 'N%,N%'",
                                    model.id,
                                )
                            )
            duration = body.get("duration")
            if duration is not None and (
                isinstance(duration, bool)
                or not isinstance(duration, int)
                or duration <= 0
            ):
                issues.append(
                    _issue(
                        path,
                        line,
                        "swipe-duration",
                        "swipe: duration debe ser un entero positivo",
                        model.id,
                    )
                )
            elif duration is not None and not (start or end):
                issues.append(
                    _issue(
                        path,
                        line,
                        "swipe-duration",
                        "swipe: duration exige start y end",
                        model.id,
                    )
                )
            if not (start or end) and direction not in DIRECTIONS:
                issues.append(
                    _issue(
                        path,
                        line,
                        "direction-value",
                        f"swipe: direccion desconocida {direction!r}; valores: {', '.join(DIRECTIONS)}",
                        model.id,
                    )
                )
        if action == "screenshot" and not _text(body.get("name")):
            issues.append(_issue(path, line, "step-required", "screenshot: falta 'name'", model.id))
        if action == "runFlow":
            flow = _text(body.get("flow"))
            if not flow:
                issues.append(_issue(path, line, "step-required", "runFlow: falta 'flow'", model.id))
            elif resolve_flow_reference(project, flow) is None:
                issues.append(
                    _issue(
                        path,
                        line,
                        "flow-missing",
                        f"runFlow: no existe el subflujo {flow!r}",
                        model.id,
                    )
                )
        if action in ("setOffline", "setOnline"):
            if action not in project.case_model_flows and resolve_flow_reference(
                project, default_action_flow(action)
            ) is None:
                issues.append(
                    _issue(
                        path,
                        line,
                        "flow-missing",
                        f"{action}: el proyecto no declara caseModel.flows.{action} ni existe el flujo por defecto",
                        model.id,
                    )
                )
        if action in ("open", "waitFor", "scroll", "swipe", "type"):
            timeout = body.get("timeout")
            if timeout is not None and (not isinstance(timeout, int) or timeout <= 0):
                issues.append(
                    _issue(path, line, "timeout-value", f"{action}: timeout debe ser entero positivo", model.id)
                )
        if body.get("env") is not None and not isinstance(body.get("env"), dict):
            issues.append(
                _issue(path, line, "step-schema", f"{action}: 'env' debe ser un mapa", model.id)
            )
    for index, name in enumerate(model.teardown):
        line = model.line_of("teardown", index)
        if not name:
            issues.append(_issue(path, line, "teardown-schema", "elemento de teardown vacio", model.id))
        elif resolve_flow_reference(project, name) is None:
            issues.append(
                _issue(
                    path,
                    line,
                    "teardown-missing-flow",
                    f"no existe el subflujo de teardown {name!r}",
                    model.id,
                )
            )
    for index, name in enumerate(model.preconditions):
        line = model.line_of("preconditions", index)
        if not name:
            issues.append(_issue(path, line, "preconditions-schema", "precondicion vacia", model.id))
        elif project.case_model_preconditions and name not in project.case_model_preconditions:
            issues.append(
                _warning(
                    path,
                    line,
                    "precondition-unknown",
                    f"la precondicion {name!r} no esta declarada en caseModel.preconditions",
                    model.id,
                )
            )
    _resolve_env(model, issues)
    env_names = set(model.env)
    variables: list[str] = []
    _collect_variables(model.steps, variables)
    _collect_variables(model.raw.get("teardown"), variables)
    declared_line = model.line_of("steps")
    for name in variables:
        if name not in env_names:
            issues.append(
                _issue(
                    path,
                    declared_line,
                    "variable-undefined",
                    f"variable no definida en 'env': {name}",
                    model.id,
                )
            )
    for key in raw_unknown_keys(model):
        issues.append(
            _warning(
                path,
                model.line_of(key),
                "schema-unknown-key",
                f"clave desconocida '{key}'",
                model.id,
            )
        )
    return issues


def _default_action_flow(action: str) -> str:
    return "set-offline" if action == "setOffline" else "ensure-online"


def default_action_flow(action: str) -> str:
    """Subflujo convencional cuando el proyecto no lo declara en caseModel.flows."""
    return _default_action_flow(action)


def raw_unknown_keys(model: CaseModel) -> list[str]:
    return [key for key in model.raw if key not in KNOWN_KEYS]


def substitute_env(value: Any, env: dict[str, str]) -> Any:
    """Sustituye `{{VAR}}` en cadenas, de forma recursiva."""
    if isinstance(value, str):
        return VARIABLE_RE.sub(lambda match: env.get(match.group(1), match.group(0)), value)
    if isinstance(value, dict):
        return {key: substitute_env(item, env) for key, item in value.items()}
    if isinstance(value, list):
        return [substitute_env(item, env) for item in value]
    return value


def skeleton_text(
    case_id: str,
    title: str,
    module: str,
    parent: str = "",
    priority: str = "media",
    status: str = "not_implemented",
) -> str:
    """Genera el YAML de un modelo esqueleto, sin pasos inventados."""
    jira = {"key": case_id}
    if parent:
        jira["parent"] = parent
    data = {
        "id": case_id,
        "title": title,
        "module": module,
        "jira": jira,
        "priority": priority,
        "preconditions": [],
        "env": {},
        "steps": [],
        "teardown": [],
    }
    if status != "not_implemented":
        data["status"] = status
    header = (
        "# Modelo de caso declarativo. Edite los pasos y ejecute 'cases compile'.\n"
        "# Vocabulario y reglas: qa/engine/README.md\n"
    )
    return header + yamllite.dumps(data)


__all__ = [
    "ACTIONS",
    "ACTION_KEYS",
    "CaseModel",
    "DIRECTIONS",
    "Issue",
    "PRIORITIES",
    "STATES",
    "STATUSES",
    "default_action_flow",
    "load_model",
    "load_models",
    "model_path",
    "models_dir",
    "parse_model_text",
    "resolve_env",
    "resolve_flow_reference",
    "skeleton_text",
    "substitute_env",
    "validate_model",
]
