"""Compilador de modelo declarativo a YAML de Maestro.

La salida es determinista: mismo modelo, mismo texto. Solo se generan archivos
para los casos creados por el modelo; los YAML historicos no se reescriben.
La cabecera identifica el archivo como generado e incluye el SHA-256 del modelo
de origen, que `--check` usa para detectar divergencias en CI.
"""

from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from engine import RunnerError
from engine import casemodel
from engine import yamllite

GENERATED_MARK = "# GENERATED"
MODEL_MARK = "# model:"
HASH_MARK = "# model-sha256:"
DEFAULT_WAIT_TIMEOUT_MS = 20000


class CompileError(RunnerError):
    """El modelo no se puede compilar; conserva las incidencias."""

    def __init__(self, message: str, issues: list | None = None) -> None:
        super().__init__(message)
        self.issues = issues or []


@dataclass
class CompileResult:
    model: casemodel.CaseModel | None
    path: Path
    text: str
    status: str
    current: str | None = None
    issues: list = field(default_factory=list)
    case_id: str = ""
    reason: str = ""

    @property
    def identifier(self) -> str:
        if self.model is not None:
            return self.model.id
        return self.case_id

    @property
    def ok(self) -> bool:
        return self.status in ("ok", "missing", "stale")


def model_digest(model: casemodel.CaseModel) -> str:
    return hashlib.sha256(model.text.encode("utf-8")).hexdigest()


def model_relative(project, model: casemodel.CaseModel) -> str:
    try:
        return model.path.resolve().relative_to(project.root).as_posix()
    except ValueError:
        return str(model.path)


def compiled_relative(project, model: casemodel.CaseModel) -> str:
    target = project.cases_dir / model.module / f"{model.id}.yaml"
    try:
        return target.resolve().relative_to(project.suite_root).as_posix()
    except ValueError as exc:
        raise CompileError(
            f"El YAML generado queda fuera de la suite declarada: {target}"
        ) from exc


def compiled_path(project, model: casemodel.CaseModel) -> Path:
    return project.cases_dir / model.module / f"{model.id}.yaml"


def _relative_flow(project, base: Path, reference: str) -> str:
    resolved = casemodel.resolve_flow_reference(project, reference)
    if resolved is None:
        raise CompileError(f"No existe el subflujo {reference!r} para el caso en {base}")
    try:
        return Path(os.path.relpath(resolved, base)).as_posix()
    except ValueError as exc:
        raise CompileError(f"No se puede referenciar el subflujo {resolved} desde {base}") from exc


def _selector(body: dict) -> Any:
    test_id = str(body.get("testId") or "").strip()
    if test_id:
        return {"id": test_id}
    return str(body.get("text") or "").strip()


def _run_flow(project, base: Path, reference: str, env: dict | None) -> dict:
    reference_path = _relative_flow(project, base, reference)
    if env:
        return {"runFlow": {"file": reference_path, "env": {str(k): str(v) for k, v in env.items()}}}
    return {"runFlow": reference_path}


def _action_flow(project, base: Path, action: str) -> dict:
    configured = project.case_model_flows.get(action)
    reference = configured or casemodel.default_action_flow(action)
    return _run_flow(project, base, reference, None)


def _wait_timeout(project, body: dict) -> int:
    value = body.get("timeout")
    if isinstance(value, int) and value > 0:
        return value
    return project.step_timeout_ms or DEFAULT_WAIT_TIMEOUT_MS


def _compile_step(project, model, step: Any, base: Path, env: dict[str, str]) -> list[Any]:
    if isinstance(step, str) and step in ("open", "back", "setOffline", "setOnline"):
        step = {step: None}
    if not isinstance(step, dict) or len(step) != 1:
        raise CompileError(f"{model.id}: paso invalido en el modelo")
    action, body = next(iter(step.items()))
    if body is None or body is True:
        body = {}
    elif action in casemodel.SCALAR_ACTIONS and isinstance(body, (str, int, float)):
        body = {"name": str(body)} if action == "screenshot" else {"flow": str(body)}
    if not isinstance(body, dict):
        raise CompileError(f"{model.id}: {action} declara un cuerpo invalido")
    body = casemodel.substitute_env(body, env)
    if action == "open":
        if body.get("testId") or body.get("text"):
            return [{"tapOn": _selector(body)}]
        return ["launchApp"]
    if action == "tap":
        return [{"tapOn": _selector(body)}]
    if action == "type":
        return [{"tapOn": _selector(body)}, {"inputText": str(body.get("value", ""))}]
    if action == "assert":
        state = str(body.get("state") or "visible")
        target = _selector(body)
        if state == "visible":
            return [{"assertVisible": target}]
        if state == "notVisible":
            return [{"assertNotVisible": target}]
        enabled = state == "enabled"
        identifier = {"id": str(body.get("testId"))}
        identifier["enabled"] = enabled
        return [{"assertVisible": identifier}]
    if action == "waitFor":
        state = str(body.get("state") or "visible")
        block: dict[str, Any] = {state: _selector(body)}
        block["timeout"] = _wait_timeout(project, body)
        return [{"extendedWaitUntil": block}]
    if action == "scroll":
        direction = str(body.get("direction") or "DOWN").upper()
        return [
            {
                "scrollUntilVisible": {
                    "element": _selector(body),
                    "direction": direction,
                    "timeout": _wait_timeout(project, body),
                }
            }
        ]
    if action == "swipe":
        start = body.get("start")
        end = body.get("end")
        if start is not None or end is not None:
            swipe: dict[str, Any] = {}
            if start is not None:
                swipe["start"] = str(start)
            if end is not None:
                swipe["end"] = str(end)
            if body.get("duration") is not None:
                swipe["duration"] = int(body["duration"])
            return [{"swipe": swipe}]
        return [{"swipe": {"direction": str(body.get("direction")).upper()}}]
    if action == "back":
        return ["back"]
    if action == "screenshot":
        return [{"takeScreenshot": str(body.get("name", ""))}]
    if action == "runFlow":
        return [_run_flow(project, base, str(body.get("flow", "")), body.get("env"))]
    if action in ("setOffline", "setOnline"):
        return [_action_flow(project, base, action)]
    raise CompileError(f"{model.id}: accion no compilable {action!r}")


def model_url(project, model: casemodel.CaseModel) -> str:
    """URL de entrada del caso: ruta relativa a `baseUrl` o URL absoluta."""
    value = (model.url or "").strip()
    base = (project.base_url or "").rstrip("/")
    if not value:
        return base
    if value.startswith(("http://", "https://")):
        return value
    return f"{base}/{value.lstrip('/')}"


def compile_model(project, model: casemodel.CaseModel) -> str:
    """Compila un modelo ya validado al texto YAML de Maestro."""
    if not model.steps:
        raise CompileError(f"El caso {model.id} no declara pasos; no hay nada que compilar")
    issues = casemodel.validate_model(model, project)
    errors = [issue for issue in issues if issue.severity == "error"]
    if errors:
        raise CompileError(f"El modelo {model.id} tiene {len(errors)} errores", issues)
    env, env_issues = casemodel.resolve_env(model)
    if env_issues:
        raise CompileError(f"El modelo {model.id} tiene variables invalidas", env_issues)
    base = compiled_path(project, model).parent
    commands: list[Any] = []
    for name in model.preconditions:
        entry = project.case_model_preconditions.get(name)
        if entry is None:
            continue
        commands.append(_run_flow(project, base, entry["flow"], entry.get("env")))
    for step in model.steps:
        commands.extend(_compile_step(project, model, step, base, env))
    for name in model.teardown:
        commands.append(_run_flow(project, base, name, None))
    if project.platform == "web":
        header: dict[str, Any] = {
            "url": model_url(project, model),
            "name": f"{model.id} {model.title}".strip(),
            "tags": model.tags or [model.module],
        }
    else:
        header = {
            "appId": project.package,
            "name": f"{model.id} {model.title}".strip(),
            "tags": model.tags or [model.module],
        }
    if env:
        header["env"] = env
    prefix = (
        f"{GENERATED_MARK}: archivo generado por qa/engine/compiler.py; no editar a mano.\n"
        f"{MODEL_MARK} {model_relative(project, model)}\n"
        f"{HASH_MARK} {model_digest(model)}\n"
    )
    return prefix + yamllite.dumps(header) + "---\n" + yamllite.dumps(commands)


def is_generated(text: str) -> bool:
    head = text.splitlines()[:3]
    return any(GENERATED_MARK in line for line in head)


def generated_model_hash(text: str) -> str:
    for line in text.splitlines()[:4]:
        if line.startswith(HASH_MARK):
            return line[len(HASH_MARK) :].strip()
    return ""


def plan_model_entry(project, model: casemodel.CaseModel) -> dict:
    env, _ = casemodel.resolve_env(model)
    entry: dict[str, Any] = {
        "id": model.id,
        "title": model.title,
        "module": model.module,
        "automation": "auto",
        "flow": compiled_relative(project, model),
        "source": "model",
        "model": model_relative(project, model),
    }
    if env:
        entry["env"] = env
    if model.jira_parent:
        entry["jira"] = {"key": model.jira_key or model.id, "parent": model.jira_parent}
    if model.note:
        entry["note"] = model.note
    return entry


def _write_json(path: Path, data: dict) -> None:
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(
        json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    temporary.replace(path)


def load_plan_data(project) -> dict:
    return json.loads(project.plan_path.read_text(encoding="utf-8"))


def apply_to_plan(project, model: casemodel.CaseModel, register: bool, dry_run: bool) -> str:
    """Alinea el `plan.json` con el modelo. Devuelve updated|added|not_indexed|unchanged."""
    if model.state != "implemented":
        return "not_indexed"
    data = load_plan_data(project)
    cases = data.get("cases")
    if not isinstance(cases, list):
        raise CompileError(f"El plan {project.plan_path} no declara 'cases'")
    entry = plan_model_entry(project, model)
    index = next(
        (position for position, case in enumerate(cases) if case.get("id") == model.id),
        None,
    )
    if index is None:
        if not register:
            return "not_indexed"
        cases.append(entry)
        if not dry_run:
            _write_json(project.plan_path, data)
        return "added"
    current = cases[index]
    changed = any(current.get(key) != value for key, value in entry.items())
    if not changed:
        return "unchanged"
    merged = dict(current)
    merged.update(entry)
    for stale in ("reason", "evidence"):
        merged.pop(stale, None)
    cases[index] = merged
    if not dry_run:
        _write_json(project.plan_path, data)
    return "updated"


SKIP_MANUAL = "caso manual: sin modelo que compilar"
SKIP_NOT_IMPLEMENTED = "caso no implementado"
SKIP_DEPRECATED = "caso obsoleto: sin modelo que compilar"
SKIP_LEGACY_YAML = "caso YAML sin modelo declarativo"


def skip_reason(automation: str) -> str:
    return {
        "manual": SKIP_MANUAL,
        "not_implemented": SKIP_NOT_IMPLEMENTED,
        "deprecated": SKIP_DEPRECATED,
    }.get(automation, SKIP_LEGACY_YAML)


def _plan_order(project) -> tuple[dict[str, int], dict[str, dict]]:
    try:
        data = load_plan_data(project)
    except (OSError, json.JSONDecodeError):
        return {}, {}
    order: dict[str, int] = {}
    entries: dict[str, dict] = {}
    for position, case in enumerate(data.get("cases") or []):
        case_id = str(case.get("id") or "")
        if case_id and case_id not in order:
            order[case_id] = position
            entries[case_id] = case
    return order, entries


def _selected_skips(project, selected: set[str], found: set[str]) -> tuple[list[CompileResult], list]:
    """Casos seleccionados sin modelo: se informan como omitidos, no como error."""
    order, plan = _plan_order(project)
    yaml_ids = set()
    if project.cases_dir.is_dir():
        yaml_ids = {path.stem for path in project.cases_dir.rglob("*.yaml")}
    results: list[CompileResult] = []
    issues: list = []
    for case_id in sorted(selected - found, key=lambda value: (order.get(value, len(order)), value)):
        entry = plan.get(case_id)
        if entry is not None:
            automation = str(entry.get("automation") or "not_implemented")
            reason = skip_reason(automation)
        elif case_id in yaml_ids:
            automation = "yaml"
            reason = SKIP_LEGACY_YAML
        else:
            issues.append(
                casemodel.Issue(
                    severity="error",
                    path=project.plan_path,
                    line=0,
                    rule="case-unknown",
                    message=f"el caso {case_id} no existe en el plan ni como modelo declarativo",
                    case_id=case_id,
                )
            )
            continue
        results.append(
            CompileResult(
                model=None,
                path=project.plan_path,
                text="",
                status="skipped",
                case_id=case_id,
                reason=reason,
            )
        )
    return results, issues


def compile_models(
    project,
    selected: set[str] | None = None,
    register: bool = False,
    dry_run: bool = False,
    update_plan: bool = True,
) -> tuple[list[CompileResult], list]:
    """Compila todos los modelos o los seleccionados; no escribe si dry_run.

    Un caso seleccionado sin modelo declarativo se devuelve como `skipped` con
    el motivo del plan (manual, no implementado o YAML historico); solo un
    identificador inexistente es error.
    """
    models, issues = casemodel.load_models(project)
    results: list[CompileResult] = []
    found: set[str] = set()
    for model in models:
        if selected is not None and model.id.upper() not in selected:
            continue
        found.add(model.id.upper())
        if model.state != "implemented":
            state_reason = {
                "manual": SKIP_MANUAL,
                "deprecated": SKIP_DEPRECATED,
            }.get(model.state, SKIP_NOT_IMPLEMENTED)
            results.append(
                CompileResult(
                    model=model,
                    path=compiled_path(project, model),
                    text="",
                    status="skipped",
                    reason=state_reason,
                )
            )
            continue
        model_issues = casemodel.validate_model(model, project)
        errors = [issue for issue in model_issues if issue.severity == "error"]
        issues.extend(model_issues)
        if errors:
            results.append(
                CompileResult(
                    model=model,
                    path=compiled_path(project, model),
                    text="",
                    status="invalid",
                    issues=errors,
                )
            )
            continue
        text = compile_model(project, model)
        path = compiled_path(project, model)
        current = path.read_text(encoding="utf-8") if path.is_file() else None
        if current is None:
            status = "missing"
        elif current == text:
            status = "ok"
        else:
            status = "stale"
        results.append(
            CompileResult(
                model=model,
                path=path,
                text=text,
                status=status,
                current=current,
            )
        )
        if not dry_run and status != "ok":
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        if not dry_run and update_plan:
            apply_to_plan(project, model, register=register, dry_run=False)
    if selected is not None:
        skipped, skip_issues = _selected_skips(project, selected, found)
        results.extend(skipped)
        issues.extend(skip_issues)
        order, _ = _plan_order(project)
        results.sort(key=lambda result: (order.get(result.identifier, len(order)), result.identifier))
    return results, issues


def check_models(project, selected: set[str] | None = None) -> tuple[list[CompileResult], list]:
    """Regenera en memoria y compara; no escribe nada."""
    return compile_models(
        project, selected=selected, register=False, dry_run=True, update_plan=False
    )


__all__ = [
    "CompileError",
    "CompileResult",
    "GENERATED_MARK",
    "HASH_MARK",
    "MODEL_MARK",
    "apply_to_plan",
    "check_models",
    "compile_model",
    "compile_models",
    "compiled_path",
    "compiled_relative",
    "generated_model_hash",
    "is_generated",
    "model_digest",
    "model_relative",
    "plan_model_entry",
]
