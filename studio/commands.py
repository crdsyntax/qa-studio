"""Construccion de comandos del motor con lista blanca de verbos, flags y valores."""

from __future__ import annotations

import re
import sys
import tempfile
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from studio import engineproc
from studio.catalog import CASE_ID_RE, PROJECT_ID_RE, RUN_NAME_RE, ProjectRecord
from studio.config import QA_ROOT, StudioConfig

_QA_TEXT = str(QA_ROOT)
if _QA_TEXT not in sys.path:
    sys.path.insert(0, _QA_TEXT)

from engine import casemodel, yamllite  # noqa: E402
from engine.adb_wifi import AdbWifiError, validate_serial as _validate_adb_serial  # noqa: E402
from engine.casemodel import PRIORITIES  # noqa: E402
from engine.cli import SCREENSHOT_MODES  # noqa: E402
from engine.plan import TIERS  # noqa: E402
from engine.project import RUNNABLE_PLATFORMS, WEB_BROWSERS  # noqa: E402

MODES = ("batch", "single")
JIRA_REF_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,39}$")
CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
ISSUE_RE = re.compile(
    r"^(?P<path>.+?)(?::(?P<line>\d+))?: (?P<severity>error|warning) (?P<rule>[\w.-]+): (?P<message>.*)$"
)
COMPILE_RE = re.compile(
    r"^(?P<id>\S+)\s+(?P<status>ok|missing|stale|invalid|skipped)\s+"
    r"(?P<path>\S+)(?:\s+reason=(?P<reason>.*))?$"
)
CREATED_RE = re.compile(r"^(?P<state>created|dry-run)\s+(?P<path>.+?)\s+id=(?P<id>\S+)$")
SUMMARY_RE = re.compile(
    r"^errores=(?P<errors>\d+)\s+advertencias=(?P<warnings>\d+)"
    r"(?:\s+omitidos=(?P<skipped>\d+))?$"
)
SKIPPED_RE = re.compile(r"^omitido\s+(?P<id>\S+)\s+(?P<state>[a-z_]+):\s*(?P<reason>.*)$")
LIMITS_RE = re.compile(r"^columnas ignoradas: (?P<columns>.+)$")


class ValidationError(ValueError):
    """El cuerpo de la peticion no cumple el contrato del verbo."""

    def __init__(self, message: str, field_name: str = "") -> None:
        super().__init__(message)
        self.field = field_name


@dataclass(frozen=True)
class RunPlan:
    argv: list[str]
    display: list[str]
    out_rel: str
    seed_argv: list[str]


def _body(body: Any) -> dict:
    if body is None:
        return {}
    if not isinstance(body, dict):
        raise ValidationError("el cuerpo debe ser un objeto JSON")
    return body


def _reject_unknown(body: dict, allowed: set[str]) -> None:
    unknown = sorted(set(body) - allowed)
    if unknown:
        raise ValidationError(
            "campo no permitido: " + ", ".join(unknown), unknown[0]
        )


def _flag(body: dict, key: str, default: bool = False) -> bool:
    value = body.get(key, default)
    if not isinstance(value, bool):
        raise ValidationError(f"'{key}' debe ser booleano", key)
    return value


def _text(
    body: dict,
    key: str,
    default: str = "",
    required: bool = False,
    max_length: int = 240,
) -> str:
    value = body.get(key, default)
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise ValidationError(f"'{key}' debe ser texto", key)
    text = value.strip()
    if required and not text:
        raise ValidationError(f"'{key}' es obligatorio", key)
    if len(text) > max_length:
        raise ValidationError(f"'{key}' supera {max_length} caracteres", key)
    if CONTROL_RE.search(text):
        raise ValidationError(f"'{key}' contiene caracteres de control", key)
    return text


def _string_list(body: dict, key: str, max_items: int) -> list[str]:
    value = body.get(key, [])
    if value is None:
        return []
    if not isinstance(value, list):
        raise ValidationError(f"'{key}' debe ser una lista de textos", key)
    if len(value) > max_items:
        raise ValidationError(f"'{key}' admite como maximo {max_items} elementos", key)
    items: list[str] = []
    for index, entry in enumerate(value):
        if not isinstance(entry, str) or not entry.strip():
            raise ValidationError(f"'{key}[{index}]' debe ser un texto no vacio", key)
        items.append(entry.strip())
    return items


def _case_id(record: ProjectRecord, value: str, field_name: str = "id") -> str:
    candidate = value.strip()
    if record.matches_case_id(candidate):
        return candidate
    upper = candidate.upper()
    if upper != candidate and record.matches_case_id(upper):
        return upper
    raise ValidationError(
        f"el id {value!r} no cumple el patron {record.case_pattern.pattern!r}",
        field_name,
    )


def _module(record: ProjectRecord, value: str, field_name: str = "module") -> str:
    candidate = value.strip()
    if not candidate:
        raise ValidationError(f"'{field_name}' es obligatorio", field_name)
    if candidate not in record.modules:
        raise ValidationError(
            f"el modulo {candidate!r} no esta declarado en project.json", field_name
        )
    return candidate


def _priority(body: dict, key: str = "priority") -> str:
    value = _text(body, key, "media", max_length=20)
    if value not in PRIORITIES:
        raise ValidationError(
            f"'{key}' debe ser uno de: {', '.join(PRIORITIES)}", key
        )
    return value


def _jira_parent(body: dict, key: str = "jira_parent") -> str:
    value = _text(body, key, max_length=40)
    if value and not JIRA_REF_RE.match(value):
        raise ValidationError(f"'{key}' no es una referencia Jira valida", key)
    return value


def _out_name(record: ProjectRecord, job_id: str) -> str:
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    name = f"{record.run_prefix}-{stamp}-studio-{job_id}"
    if len(name) > 79 or not RUN_NAME_RE.match(name):
        raise ValidationError("no se pudo construir el nombre del directorio de corrida")
    return name


def _target(record: ProjectRecord, body: dict) -> str:
    value = _text(body, "target", "", max_length=40).lower()
    if not value:
        return ""
    available = [target["id"] for target in record.targets]
    if value not in available:
        raise ValidationError(
            f"el destino {value!r} no esta declarado; valores: {', '.join(available) or 'ninguno'}",
            "target",
        )
    return value


def _selection(record: ProjectRecord, body: dict) -> tuple[str, list[str], list[str], str, bool]:
    tier = _text(body, "tier", "full", max_length=12)
    if tier not in TIERS:
        raise ValidationError(f"'tier' debe ser uno de: {', '.join(TIERS)}", "tier")
    modules = [
        _module(record, value, "modules")
        for value in _string_list(body, "modules", max_items=max(1, len(record.modules)))
    ]
    cases = [
        _case_id(record, value, "cases")
        for value in _string_list(body, "cases", max_items=200)
    ]
    if tier == "module" and not modules:
        raise ValidationError("el tier 'module' exige al menos un modulo", "modules")
    screenshots = _text(body, "screenshots", "on-fail", max_length=10)
    if screenshots not in SCREENSHOT_MODES:
        raise ValidationError(
            f"'screenshots' debe ser uno de: {', '.join(SCREENSHOT_MODES)}", "screenshots"
        )
    include_quarantine = _flag(body, "include_quarantine", False)
    mode = _text(body, "mode", "batch", max_length=10)
    if mode not in MODES:
        raise ValidationError(f"'mode' debe ser uno de: {', '.join(MODES)}", "mode")
    return tier, modules, cases, screenshots, include_quarantine


def _selection_flags(
    tier: str,
    modules: list[str],
    cases: list[str],
    screenshots: str,
    include_quarantine: bool,
    mode: str,
    target: str = "",
) -> list[str]:
    flags = ["--tier", tier]
    if target:
        flags.extend(["--target", target])
    if modules:
        flags.extend(["--module", ",".join(modules)])
    if cases:
        flags.extend(["--case", ",".join(cases)])
    flags.extend(["--screenshots", screenshots])
    if mode == "single":
        flags.append("--no-batch")
    if include_quarantine:
        flags.append("--include-quarantine")
    return flags


def build_run(
    record: ProjectRecord,
    body: Any,
    job_id: str,
    *,
    active_serial: str = "",
) -> RunPlan:
    payload = _body(body)
    _reject_unknown(
        payload,
        {
            "tier",
            "modules",
            "cases",
            "dry_run",
            "screenshots",
            "mode",
            "include_quarantine",
            "target",
        },
    )
    tier, modules, cases, screenshots, include_quarantine = _selection(record, payload)
    mode = _text(payload, "mode", "batch", max_length=10)
    target = _target(record, payload)
    serial = ""
    if active_serial:
        try:
            serial = _validate_adb_serial(active_serial, "serial")
        except AdbWifiError as exc:
            raise ValidationError(str(exc), "serial") from exc
    dry_run = _flag(payload, "dry_run", False)
    if record.output_root is None:
        raise ValidationError("el proyecto no declara outputRoot valido")
    seed = [
        "plan",
        *_selection_flags(tier, modules, cases, screenshots, include_quarantine, mode, target),
    ]
    out_rel = _out_name(record, job_id)
    argv = [
        "run",
        *_selection_flags(tier, modules, cases, screenshots, include_quarantine, mode, target),
    ]
    if serial:
        argv.extend(["--serial", serial])
    if dry_run:
        argv.append("--dry-run")
    argv.extend(["--out", out_rel])
    return RunPlan(argv=argv, display=engineproc.display_argv(argv), out_rel=out_rel, seed_argv=seed)


def action_project_validate(config: StudioConfig, record: ProjectRecord) -> engineproc.EngineResult:
    return engineproc.run_engine(config, record.config_path, record.directory, ["list"])


def parse_register_path(body: Any) -> str:
    payload = _body(body)
    _reject_unknown(payload, {"path"})
    return _text(payload, "path", required=True, max_length=512)


def action_project_init(
    config: StudioConfig, body: Any
) -> tuple[Path, str, engineproc.EngineResult]:
    payload = _body(body)
    _reject_unknown(
        payload,
        {
            "id",
            "name",
            "platform",
            "modules",
            "app_root",
            "output_root",
            "case_id_pattern",
            "run_prefix",
            "package",
            "serial",
            "device_label",
            "base_url",
            "browser",
            "headless",
            "viewport",
            "external_dir",
        },
    )
    project_id = _text(payload, "id", required=True, max_length=64)
    if not PROJECT_ID_RE.match(project_id):
        raise ValidationError("identificador de proyecto no valido", "id")
    name = _text(payload, "name", required=True, max_length=120)
    platform = _text(payload, "platform", required=True, max_length=16).lower()
    if platform not in RUNNABLE_PLATFORMS:
        raise ValidationError(
            f"'platform' debe ser uno de: {', '.join(RUNNABLE_PLATFORMS)}", "platform"
        )
    raw_modules = payload.get("modules")
    if isinstance(raw_modules, str):
        modules = [item.strip().lower() for item in raw_modules.split(",") if item.strip()]
    else:
        modules = [item.lower() for item in _string_list(payload, "modules", max_items=40)]
    if not modules:
        raise ValidationError("debe declarar al menos un modulo", "modules")
    for mod in modules:
        if not re.match(r"^[a-z0-9][a-z0-9_-]{0,39}$", mod):
            raise ValidationError(f"modulo no valido: {mod!r}", "modules")

    external_dir = _text(payload, "external_dir", "", max_length=512)
    if external_dir:
        dest = Path(external_dir).expanduser().resolve()
        origin = "external"
        default_output = "./reviews"
    else:
        dest = (config.projects_root / project_id).resolve()
        origin = "catalog"
        default_output = f"../../reviews/{project_id}"

    app_root = _text(payload, "app_root", ".", max_length=512) or "."
    output_root = _text(payload, "output_root", default_output, max_length=512) or default_output
    case_pattern = _text(payload, "case_id_pattern", "", max_length=120)
    run_prefix = _text(payload, "run_prefix", "functional", max_length=32) or "functional"

    argv = [
        "init",
        str(dest),
        "--id",
        project_id,
        "--name",
        name,
        "--platform",
        platform,
        "--modules",
        ",".join(modules),
        "--app-root",
        app_root,
        "--output-root",
        output_root,
        "--run-prefix",
        run_prefix,
    ]
    display = ["init", project_id, "--platform", platform]

    if case_pattern:
        argv.extend(["--case-pattern", case_pattern])

    if platform == "android":
        package = _text(payload, "package", required=True, max_length=120)
        serial = _text(payload, "serial", "", max_length=80)
        device_label = _text(payload, "device_label", "", max_length=80)
        argv.extend(["--package", package])
        if serial:
            argv.extend(["--serial", serial])
        if device_label:
            argv.extend(["--device-label", device_label])
    else:
        base_url = _text(payload, "base_url", required=True, max_length=240)
        browser = (_text(payload, "browser", "chromium", max_length=24) or "chromium").lower()
        if browser not in WEB_BROWSERS:
            raise ValidationError(
                f"'browser' debe ser uno de: {', '.join(WEB_BROWSERS)}", "browser"
            )
        headless = _flag(payload, "headless", True)
        viewport = _text(payload, "viewport", "1440x900", max_length=20)
        argv.extend(["--base-url", base_url, "--browser", browser])
        if not headless:
            argv.append("--headed")
        if viewport:
            argv.extend(["--viewport", viewport])

    workdir = config.projects_root if config.projects_root.is_dir() else QA_ROOT
    result = engineproc.run_engine_global(config, workdir, argv, display_args=display)
    return dest, origin, result


def action_validate(config: StudioConfig, record: ProjectRecord, body: Any) -> engineproc.EngineResult:
    payload = _body(body)
    _reject_unknown(payload, {"strict"})
    argv = ["cases", "validate"]
    if _flag(payload, "strict", False):
        argv.append("--strict")
    return engineproc.run_engine(config, record.config_path, record.directory, argv)


def action_compile(config: StudioConfig, record: ProjectRecord, body: Any) -> engineproc.EngineResult:
    payload = _body(body)
    _reject_unknown(payload, {"check", "case_ids", "dry_run"})
    argv = ["cases", "compile"]
    if _flag(payload, "check", False):
        argv.append("--check")
    if _flag(payload, "dry_run", False):
        argv.append("--dry-run")
    case_ids = [_case_id(record, value, "case_ids") for value in _string_list(payload, "case_ids", 200)]
    if case_ids:
        argv.extend(["--case", ",".join(case_ids)])
    return engineproc.run_engine(config, record.config_path, record.directory, argv)


def action_new(config: StudioConfig, record: ProjectRecord, body: Any) -> engineproc.EngineResult:
    payload = _body(body)
    _reject_unknown(
        payload,
        {
            "id",
            "module",
            "title",
            "jira_parent",
            "priority",
            "dry_run",
            "no_plan",
            "steps",
            "steps_yaml",
            "preconditions",
            "env",
            "model_yaml",
            "compile",
        },
    )
    case_id = _case_id(record, _text(payload, "id", required=True, max_length=40))
    module = _module(record, _text(payload, "module", required=True, max_length=40))
    title = _text(payload, "title", required=True, max_length=200)
    parent = _jira_parent(payload)
    priority = _priority(payload)
    dry_run = _flag(payload, "dry_run", False)
    no_plan = _flag(payload, "no_plan", False)
    should_compile = _flag(payload, "compile", False)

    model_yaml = payload.get("model_yaml", "")
    steps_raw = payload.get("steps")
    steps_yaml = payload.get("steps_yaml", "")
    preconditions_raw = payload.get("preconditions")
    env_raw = payload.get("env")

    custom_model_text = ""
    parsed_steps = []
    if model_yaml:
        if not isinstance(model_yaml, str):
            raise ValidationError("'model_yaml' debe ser una cadena de texto", "model_yaml")
        try:
            doc = yamllite.loads(model_yaml)
            if not isinstance(doc.data, dict):
                raise ValidationError("'model_yaml' debe ser un mapa YAML", "model_yaml")
        except yamllite.YamlError as exc:
            raise ValidationError(f"Error de sintaxis en 'model_yaml': {exc.message}", "model_yaml") from exc
        custom_model_text = model_yaml
        if not custom_model_text.endswith("\n"):
            custom_model_text += "\n"
    elif steps_raw is not None or steps_yaml or preconditions_raw is not None or env_raw is not None:
        if steps_yaml:
            if not isinstance(steps_yaml, str):
                raise ValidationError("'steps_yaml' debe ser una cadena de texto", "steps_yaml")
            try:
                steps_doc = yamllite.loads(steps_yaml)
                if isinstance(steps_doc.data, list):
                    parsed_steps = steps_doc.data
                elif steps_doc.data is None:
                    parsed_steps = []
                else:
                    raise ValidationError("'steps_yaml' debe ser una lista de pasos en formato YAML", "steps_yaml")
            except yamllite.YamlError as exc:
                raise ValidationError(f"Error de sintaxis en 'steps_yaml': {exc.message}", "steps_yaml") from exc
        elif isinstance(steps_raw, list):
            parsed_steps = steps_raw
        elif isinstance(steps_raw, str) and steps_raw.strip():
            try:
                steps_doc = yamllite.loads(steps_raw)
                if isinstance(steps_doc.data, list):
                    parsed_steps = steps_doc.data
                else:
                    raise ValidationError("'steps' debe ser una lista de pasos en formato YAML", "steps")
            except yamllite.YamlError as exc:
                raise ValidationError(f"Error de sintaxis en 'steps': {exc.message}", "steps") from exc

        preconditions = []
        if isinstance(preconditions_raw, list):
            preconditions = [str(p).strip() for p in preconditions_raw if str(p).strip()]
        elif isinstance(preconditions_raw, str):
            preconditions = [
                line.strip().lstrip("- ")
                for line in preconditions_raw.replace(",", "\n").splitlines()
                if line.strip()
            ]

        env_dict = {}
        if isinstance(env_raw, dict):
            env_dict = {str(k): str(v) for k, v in env_raw.items()}

        jira = {"key": case_id}
        if parent:
            jira["parent"] = parent
        model_dict = {
            "id": case_id,
            "title": title,
            "module": module,
            "jira": jira,
            "priority": priority,
            "preconditions": preconditions,
            "env": env_dict,
            "steps": parsed_steps,
            "teardown": [],
        }
        if not parsed_steps:
            model_dict["status"] = "not_implemented"
        header = (
            "# Modelo de caso declarativo. Edite los pasos y ejecute 'cases compile'.\n"
            "# Vocabulario y reglas: qa/engine/README.md\n"
        )
        custom_model_text = header + yamllite.dumps(model_dict)

    argv = ["cases", "new", case_id, "--module", module, "--title", title, "--priority", priority]
    if parent:
        argv.extend(["--jira-parent", parent])
    if no_plan:
        argv.append("--no-plan")
    if dry_run:
        argv.append("--dry-run")

    result = engineproc.run_engine(config, record.config_path, record.directory, argv)
    if result.exit_code != 0 or dry_run:
        return result

    if custom_model_text:
        model_file = record.directory / "functional" / "models" / module / f"{case_id}.yaml"
        model_file.parent.mkdir(parents=True, exist_ok=True)
        model_file.write_text(custom_model_text, encoding="utf-8")

        if should_compile or parsed_steps:
            compile_argv = ["cases", "compile", "--case", case_id]
            compile_result = engineproc.run_engine(
                config, record.config_path, record.directory, compile_argv
            )
            if compile_result.exit_code != 0:
                return compile_result

    return result


def _csv_text(config: StudioConfig, payload: dict) -> str:
    value = payload.get("csv", "")
    if not isinstance(value, str):
        raise ValidationError("'csv' debe ser texto", "csv")
    if "\x00" in value:
        raise ValidationError("'csv' contiene bytes nulos", "csv")
    if len(value) > config.max_csv_chars:
        raise ValidationError(
            f"'csv' supera {config.max_csv_chars} caracteres", "csv"
        )
    text = value.replace("\r\n", "\n").replace("\r", "\n")
    lines = [line for line in text.split("\n") if line.strip()]
    if not lines:
        raise ValidationError("'csv' esta vacio", "csv")
    header = [name.strip().lstrip("\ufeff") for name in lines[0].split(",")]
    missing = {"id", "title", "module"} - set(header)
    if missing:
        raise ValidationError(
            "el CSV no declara las columnas: " + ", ".join(sorted(missing)), "csv"
        )
    if len(lines) < 2:
        raise ValidationError("el CSV no contiene filas de datos", "csv")
    return "\n".join(lines) + "\n"


def action_import(config: StudioConfig, record: ProjectRecord, body: Any) -> engineproc.EngineResult:
    payload = _body(body)
    _reject_unknown(
        payload,
        {"ids", "module", "csv", "jira_parent", "priority", "dry_run", "no_plan"},
    )
    raw_ids = payload.get("ids", [])
    if raw_ids is None:
        raw_ids = []
    if not isinstance(raw_ids, list):
        raise ValidationError("'ids' debe ser una lista de textos", "ids")
    ids = [_case_id(record, value, "ids") for value in _string_list(payload, "ids", 200)]
    raw_csv = payload.get("csv", "")
    if raw_csv is not None and not isinstance(raw_csv, str):
        raise ValidationError("'csv' debe ser texto", "csv")
    csv_text = _csv_text(config, payload) if isinstance(raw_csv, str) and raw_csv.strip() else ""
    if not ids and not csv_text:
        raise ValidationError("indique 'ids' o 'csv'", "ids")
    if ids and csv_text:
        raise ValidationError("use 'ids' o 'csv', no ambos", "csv")
    module = _text(payload, "module", max_length=40)
    if ids and not module:
        raise ValidationError("'module' es obligatorio al importar IDs", "module")
    if module:
        module = _module(record, module)
    parent = _jira_parent(payload)
    priority = _priority(payload)
    common = ["--priority", priority]
    if parent:
        common.extend(["--jira-parent", parent])
    if _flag(payload, "no_plan", False):
        common.append("--no-plan")
    if _flag(payload, "dry_run", False):
        common.append("--dry-run")
    with tempfile.TemporaryDirectory(prefix="qa-studio-") as temporary:
        if csv_text:
            path = Path(temporary) / "alta.csv"
            path.write_text(csv_text, encoding="utf-8")
            argv = ["cases", "import", "--csv", str(path), *common]
            if module:
                argv.extend(["--module", module])
        else:
            argv = ["cases", "import", "--ids", ",".join(ids), "--module", module, *common]
        return engineproc.run_engine(config, record.config_path, record.directory, argv)


def action_registry_sync(config: StudioConfig, record: ProjectRecord) -> engineproc.EngineResult:
    return engineproc.run_engine(config, record.config_path, record.directory, ["registry", "sync"])


def action_case_show(config: StudioConfig, record: ProjectRecord, case_id: str) -> engineproc.EngineResult:
    validated = _case_id(record, case_id)
    return engineproc.run_engine(
        config, record.config_path, record.directory, ["cases", "show", validated]
    )


def parse_issues(text: str) -> dict[str, Any]:
    issues: list[dict] = []
    skipped: list[dict] = []
    counts = {"errors": 0, "warnings": 0, "skipped": 0}
    for line in text.splitlines():
        stripped = line.strip()
        summary = SUMMARY_RE.match(stripped)
        if summary:
            counts = {
                "errors": int(summary.group("errors")),
                "warnings": int(summary.group("warnings")),
                "skipped": int(summary.group("skipped") or 0),
            }
            continue
        omitted = SKIPPED_RE.match(stripped)
        if omitted:
            skipped.append(
                {
                    "id": omitted.group("id"),
                    "state": omitted.group("state"),
                    "reason": omitted.group("reason").strip(),
                }
            )
            continue
        match = ISSUE_RE.match(stripped)
        if not match:
            continue
        issues.append(
            {
                "path": match.group("path"),
                "line": int(match.group("line")) if match.group("line") else 0,
                "severity": match.group("severity"),
                "rule": match.group("rule"),
                "message": match.group("message"),
            }
        )
    if not counts["skipped"]:
        counts["skipped"] = len(skipped)
    return {"issues": issues, "skipped_cases": skipped, **counts}


def parse_compile(text: str) -> list[dict]:
    rows: list[dict] = []
    for line in text.splitlines():
        match = COMPILE_RE.match(line.strip())
        if match:
            rows.append(
                {
                    "id": match.group("id"),
                    "status": match.group("status"),
                    "path": match.group("path"),
                    "reason": (match.group("reason") or "").strip(),
                }
            )
    return rows


PLAN_CASE_RE = re.compile(r"^case (?P<id>\S+) (?P<module>\S+) (?P<flow>\S+)$")
PLAN_QUARANTINE_RE = re.compile(r"^quarantined (?P<id>\S+)(?:\s+(?P<reason>.*))?$")


def parse_selection(text: str) -> dict[str, Any]:
    cases: list[dict] = []
    quarantined: list[dict] = []
    for line in text.splitlines():
        stripped = line.strip()
        match = PLAN_CASE_RE.match(stripped)
        if match:
            cases.append(
                {
                    "id": match.group("id"),
                    "module": match.group("module"),
                    "status": "planned",
                    "duration_s": None,
                }
            )
            continue
        match = PLAN_QUARANTINE_RE.match(stripped)
        if match:
            quarantined.append(
                {
                    "id": match.group("id"),
                    "module": "",
                    "status": "quarantined",
                    "duration_s": None,
                    "reason": (match.group("reason") or "").strip(),
                }
            )
    return {"cases": cases, "quarantined": quarantined}


def parse_creation(stdout: str, stderr: str) -> dict[str, Any]:
    items: list[dict] = []
    errors: list[dict] = []
    notes: list[str] = []
    for line in stdout.splitlines():
        stripped = line.strip()
        match = CREATED_RE.match(stripped)
        if match:
            items.append(
                {
                    "id": match.group("id"),
                    "state": match.group("state"),
                    "path": match.group("path"),
                }
            )
            continue
        if stripped.startswith("plan ") or LIMITS_RE.match(stripped):
            notes.append(stripped)
    for line in stderr.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        message = stripped[7:] if stripped.startswith("ERROR: ") else stripped
        identifier = message.split(":", 1)[0].strip() if ":" in message else ""
        errors.append(
            {
                "id": identifier if CASE_ID_RE.match(identifier) else "",
                "message": message,
            }
        )
    return {"items": items, "errors": errors, "notes": notes}


__all__ = [
    "MODES",
    "PRIORITIES",
    "RunPlan",
    "SCREENSHOT_MODES",
    "TIERS",
    "ValidationError",
    "action_compile",
    "action_import",
    "action_new",
    "action_project_init",
    "action_project_validate",
    "action_registry_sync",
    "action_validate",
    "action_case_show",
    "build_run",
    "parse_compile",
    "parse_creation",
    "parse_issues",
    "parse_register_path",
    "parse_selection",
]
