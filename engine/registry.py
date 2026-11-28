"""Registro consultable de casos por proyecto (SQLite, generado y no versionado).

`collect` reconstruye el inventario desde `plan.json`, los modelos declarativos y
los YAML de `functional/cases`; `sync` lo persiste de forma idempotente y
`search` consulta por identificador, modulo, estado o texto libre. El ultimo
resultado y la duracion provienen de `results.json` de las corridas.
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

from engine import RunnerError
from engine import casemodel
from engine import compiler

SCHEMA_VERSION = "3"
COLUMNS = (
    "id",
    "module",
    "title",
    "state",
    "source",
    "model_path",
    "yaml_path",
    "jira_key",
    "jira_parent",
    "priority",
    "automation",
    "in_plan",
    "model_hash",
    "reason",
    "last_status",
    "last_duration_s",
    "last_run_id",
    "last_run_at",
    "sort_index",
    "content",
)


class RegistryError(RunnerError):
    """El registro no se puede construir o consultar."""


@dataclass
class CaseEntry:
    id: str
    module: str = ""
    title: str = ""
    state: str = "not_implemented"
    source: str = "yaml"
    model_path: str = ""
    yaml_path: str = ""
    jira_key: str = ""
    jira_parent: str = ""
    priority: str = ""
    automation: str = "not_implemented"
    in_plan: int = 0
    model_hash: str = ""
    reason: str = ""
    last_status: str = ""
    last_duration_s: float = 0.0
    last_run_id: str = ""
    last_run_at: str = ""
    sort_index: int = 0
    content: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {column: getattr(self, column) for column in COLUMNS}


@dataclass
class Inventory:
    entries: list[CaseEntry] = field(default_factory=list)
    issues: list[casemodel.Issue] = field(default_factory=list)

    @property
    def errors(self) -> list[casemodel.Issue]:
        return [issue for issue in self.issues if issue.severity == "error"]


def db_path(project) -> Path:
    return project.root / "registry.db"


def _error(project, rule: str, message: str, path: Path | None = None, case_id: str = "") -> casemodel.Issue:
    return casemodel.Issue(
        severity="error",
        path=path or project.plan_path,
        line=0,
        rule=rule,
        message=message,
        case_id=case_id,
    )


def _read_plan(project) -> dict:
    try:
        data = json.loads(project.plan_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise RegistryError(f"No se pudo leer el plan {project.plan_path}: {error}") from error
    if not isinstance(data, dict) or not isinstance(data.get("cases"), list):
        raise RegistryError(f"El plan {project.plan_path} no declara una lista 'cases'")
    return data


def _read_yaml_index(project, issues: list[casemodel.Issue]) -> dict[str, dict]:
    index: dict[str, dict] = {}
    if not project.cases_dir.is_dir():
        return index
    for path in sorted(project.cases_dir.rglob("*.yaml")):
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as error:
            issues.append(
                _error(project, "yaml-read", f"no se pudo leer {path}: {error}", path)
            )
            continue
        case_id = path.stem
        generated = compiler.is_generated(text)
        entry = {
            "path": path,
            "generated": generated,
            "hash": compiler.generated_model_hash(text) if generated else "",
        }
        if case_id in index:
            issues.append(
                _error(
                    project,
                    "id-collision",
                    f"el id {case_id} aparece en dos YAML: {index[case_id]['path']} y {path}",
                    path,
                    case_id,
                )
            )
            continue
        index[case_id] = entry
    return index


def _read_models(
    project, issues: list[casemodel.Issue]
) -> dict[str, casemodel.CaseModel]:
    models, load_issues = casemodel.load_models(project)
    issues.extend(load_issues)
    index: dict[str, casemodel.CaseModel] = {}
    for model in models:
        if not model.id:
            issues.append(
                casemodel.Issue("error", model.path, 1, "schema-required", "modelo sin id")
            )
            continue
        if model.id in index:
            issues.append(
                _error(
                    project,
                    "model-id-collision",
                    f"el id {model.id} aparece en dos modelos: {index[model.id].path} y {model.path}",
                    model.path,
                    model.id,
                )
            )
            continue
        index[model.id] = model
        issues.extend(casemodel.validate_model(model, project))
    return index


def _relative(project, path: Path) -> str:
    try:
        return path.resolve().relative_to(project.root).as_posix()
    except ValueError:
        return str(path)


def _results_files(project, results: Iterable[Path] | None) -> list[Path]:
    if results is not None:
        return [path for path in results if path.is_file()]
    root = project.output_root
    if not root.is_dir():
        return []
    return sorted(root.rglob("results.json"))


def read_last_results(project, results: Iterable[Path] | None = None) -> dict[str, dict]:
    """Devuelve el ultimo resultado por caso, de la corrida mas reciente."""
    latest: dict[str, dict] = {}
    stamps: dict[str, str] = {}
    for path in _results_files(project, results):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        finished = str(data.get("finished_at") or "")
        run_id = str(data.get("run_id") or path.parent.name)
        for case in data.get("cases") or []:
            case_id = str(case.get("id") or "")
            if not case_id:
                continue
            if case_id in stamps and stamps[case_id] > finished:
                continue
            stamps[case_id] = finished
            latest[case_id] = {
                "status": str(case.get("status") or ""),
                "duration_s": float(case.get("duration_s") or 0.0),
                "run_id": run_id,
                "run_at": finished,
            }
    return latest


def collect(
    project, results: Iterable[Path] | None = None
) -> Inventory:
    """Construye el inventario sin escribir nada."""
    inventory = Inventory()
    issues = inventory.issues
    plan = _read_plan(project)
    yaml_index = _read_yaml_index(project, issues)
    models = _read_models(project, issues)
    latest = read_last_results(project, results)

    plan_index: dict[str, dict] = {}
    plan_order: dict[str, int] = {}
    for position, case in enumerate(plan["cases"]):
        case_id = str(case.get("id") or "")
        if not case_id:
            continue
        if case_id in plan_index:
            issues.append(
                _error(project, "plan-id-duplicate", f"el caso {case_id} esta duplicado en el plan", case_id=case_id)
            )
            continue
        plan_index[case_id] = case
        plan_order[case_id] = position

    for case_id, model in models.items():
        if case_id in plan_index and str(plan_index[case_id].get("source") or "") != "model":
            issues.append(
                _error(
                    project,
                    "id-collision",
                    f"el id {case_id} existe en el plan como caso YAML y como modelo",
                    model.path,
                    case_id,
                )
            )
        yaml_entry = yaml_index.get(case_id)
        if yaml_entry is not None and not yaml_entry["generated"]:
            issues.append(
                _error(
                    project,
                    "id-collision",
                    f"el id {case_id} tiene un YAML propio y un modelo declarativo",
                    model.path,
                    case_id,
                )
            )
        if model.state == "implemented" and (
            yaml_entry is None or not yaml_entry["generated"]
        ):
            issues.append(
                casemodel.Issue(
                    "warning",
                    model.path,
                    model.line_of("steps"),
                    "compile-missing",
                    f"el modelo {case_id} no tiene YAML generado; ejecute 'cases compile'",
                    case_id,
                )
            )

    for case_id, entry in yaml_index.items():
        if not entry["generated"]:
            continue
        if case_id not in models:
            issues.append(
                _error(
                    project,
                    "orphan-generated",
                    f"el YAML generado {entry['path']} no tiene modelo de origen",
                    entry["path"],
                    case_id,
                )
            )
        elif entry["hash"] != compiler.model_digest(models[case_id]):
            issues.append(
                _error(
                    project,
                    "compile-drift",
                    f"el YAML generado {entry['path']} no corresponde al hash del modelo",
                    entry["path"],
                    case_id,
                )
            )

    for case_id, case in plan_index.items():
        if str(case.get("source") or "") != "model":
            continue
        if case_id not in models:
            issues.append(
                _error(project, "model-missing", f"el plan declara el modelo de {case_id}, que no existe", case_id=case_id)
            )

    for case_id in plan_index:
        if case_id not in yaml_index and case_id not in models:
            if str(plan_index[case_id].get("automation")) == "auto":
                flow = str(plan_index[case_id].get("flow") or "")
                if flow and not (project.suite_root / flow).is_file():
                    issues.append(
                        _error(
                            project,
                            "flow-missing",
                            f"el caso {case_id} declara el flujo {flow}, que no existe",
                            case_id=case_id,
                        )
                    )

    ordered = sorted(
        set(plan_index) | set(models) | set(yaml_index),
        key=lambda case_id: (plan_order.get(case_id, len(plan_order)), case_id),
    )
    for position, case_id in enumerate(ordered):
        case = plan_index.get(case_id, {})
        model = models.get(case_id)
        yaml_entry = yaml_index.get(case_id)
        automation = str(case.get("automation") or "")
        if case:
            state = {
                "auto": "implemented",
                "manual": "manual",
                "not_implemented": "not_implemented",
            }.get(automation, "not_implemented")
        elif model is not None:
            state = model.state
        else:
            state = "not_implemented"
        if model is not None and model.status in ("manual", "deprecated"):
            state = model.status
            if automation == "auto":
                issues.append(
                    casemodel.Issue(
                        "warning",
                        model.path,
                        model.line_of("status"),
                        "state-conflict",
                        f"el modelo declara estado {model.status} y el plan lo ejecuta como auto",
                        case_id,
                    )
                )
        source = "model" if model is not None else "yaml"
        result = latest.get(case_id, {})
        fallback_module = model.module if model else ""
        if not fallback_module and yaml_entry is not None:
            try:
                fallback_module = yaml_entry["path"].parent.relative_to(project.cases_dir).parts[0]
            except (ValueError, IndexError):
                fallback_module = yaml_entry["path"].parent.name
        content = ""
        if model is not None and model.path.is_file():
            try:
                content = model.path.read_text(encoding="utf-8")
            except OSError:
                content = ""
        elif yaml_entry is not None and yaml_entry["path"].is_file():
            try:
                content = yaml_entry["path"].read_text(encoding="utf-8")
            except OSError:
                content = ""
        inventory.entries.append(
            CaseEntry(
                id=case_id,
                module=str(case.get("module") or fallback_module),
                title=str(case.get("title") or (model.title if model else "") or case_id),
                state=state,
                source=source,
                model_path=_relative(project, model.path) if model else "",
                yaml_path=_relative(project, yaml_entry["path"]) if yaml_entry else "",
                jira_key=(model.jira_key if model and model.jira_key else case_id),
                jira_parent=(model.jira_parent if model else ""),
                priority=(model.priority if model and model.priority else ""),
                automation=automation or "not_implemented",
                in_plan=1 if case_id in plan_index else 0,
                model_hash=compiler.model_digest(model) if model else "",
                reason=str(
                    case.get("reason")
                    or (
                        model.note
                        if model is not None and state in ("manual", "not_implemented", "deprecated")
                        else ""
                    )
                    or ""
                ),
                last_status=str(result.get("status") or ""),
                last_duration_s=float(result.get("duration_s") or 0.0),
                last_run_id=str(result.get("run_id") or ""),
                last_run_at=str(result.get("run_at") or ""),
                sort_index=position,
                content=content,
            )
        )
    return inventory


def _connect(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(path)


def write_inventory(path: Path, inventory: Inventory) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    placeholders = ", ".join("?" for _ in COLUMNS)
    columns = ", ".join(COLUMNS)
    connection = _connect(path)
    try:
        connection.execute("BEGIN")
        connection.execute(
            "CREATE TABLE IF NOT EXISTS cases ("
            "id TEXT PRIMARY KEY, module TEXT, title TEXT, state TEXT, source TEXT, "
            "model_path TEXT, yaml_path TEXT, jira_key TEXT, jira_parent TEXT, priority TEXT, "
            "automation TEXT, in_plan INTEGER, model_hash TEXT, reason TEXT, last_status TEXT, "
            "last_duration_s REAL, last_run_id TEXT, last_run_at TEXT, sort_index INTEGER, "
            "content TEXT)"
        )
        existing_columns = {
            str(row[1]) for row in connection.execute("PRAGMA table_info(cases)")
        }
        if "reason" not in existing_columns:
            connection.execute("ALTER TABLE cases ADD COLUMN reason TEXT")
        if "content" not in existing_columns:
            connection.execute("ALTER TABLE cases ADD COLUMN content TEXT")
        connection.execute(
            "CREATE TABLE IF NOT EXISTS issues ("
            "severity TEXT, rule TEXT, case_id TEXT, path TEXT, line INTEGER, message TEXT)"
        )
        connection.execute(
            "CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT)"
        )
        connection.execute("DELETE FROM cases")
        connection.execute("DELETE FROM issues")
        connection.execute("DELETE FROM meta")
        connection.executemany(
            f"INSERT INTO cases ({columns}) VALUES ({placeholders})",
            [tuple(entry.as_dict()[column] for column in COLUMNS) for entry in inventory.entries],
        )
        connection.executemany(
            "INSERT INTO issues (severity, rule, case_id, path, line, message) VALUES (?, ?, ?, ?, ?, ?)",
            [
                (
                    issue.severity,
                    issue.rule,
                    issue.case_id,
                    str(issue.path),
                    issue.line,
                    issue.message,
                )
                for issue in inventory.issues
            ],
        )
        connection.execute(
            "INSERT INTO meta (key, value) VALUES ('schema_version', ?)",
            (SCHEMA_VERSION,),
        )
        connection.commit()
    finally:
        connection.close()


def sync(project, results: Iterable[Path] | None = None) -> Inventory:
    inventory = collect(project, results=results)
    if inventory.errors:
        raise RegistryError(
            f"El inventario tiene {len(inventory.errors)} errores de deduplicacion o consistencia; "
            "ejecute 'cases validate' para el detalle"
        )
    write_inventory(db_path(project), inventory)
    return inventory


def open_db(project) -> sqlite3.Connection:
    path = db_path(project)
    if not path.is_file():
        sync(project)
    connection = sqlite3.connect(path)
    connection.row_factory = sqlite3.Row
    return connection


def search(
    project,
    case_id: str = "",
    module: str = "",
    state: str = "",
    text: str = "",
    limit: int = 0,
    offset: int = 0,
) -> list[dict]:
    connection = open_db(project)
    try:
        clauses: list[str] = []
        values: list[Any] = []
        if case_id:
            clauses.append("id = ?")
            values.append(case_id)
        if module:
            clauses.append("lower(module) = ?")
            values.append(module.lower())
        if state:
            clauses.append("lower(state) = ?")
            values.append(state.lower())
        if text:
            clause = (
                "(id LIKE ? OR title LIKE ? OR module LIKE ? OR jira_key LIKE ? OR jira_parent LIKE ? "
                "OR model_path LIKE ? OR yaml_path LIKE ?)"
            )
            clauses.append(clause)
            values.extend([f"%{text}%"] * 7)
        query = "SELECT * FROM cases"
        if clauses:
            query += " WHERE " + " AND ".join(clauses)
        query += " ORDER BY sort_index, id"
        if limit:
            query += " LIMIT ?"
            values.append(limit)
            if offset:
                query += " OFFSET ?"
                values.append(offset)
        elif offset:
            query += " LIMIT -1 OFFSET ?"
            values.append(offset)
        rows = [dict(row) for row in connection.execute(query, values)]
        return rows
    finally:
        connection.close()


def count_search(
    project,
    case_id: str = "",
    module: str = "",
    state: str = "",
    text: str = "",
) -> int:
    connection = open_db(project)
    try:
        clauses: list[str] = []
        values: list[Any] = []
        if case_id:
            clauses.append("id = ?")
            values.append(case_id)
        if module:
            clauses.append("lower(module) = ?")
            values.append(module.lower())
        if state:
            clauses.append("lower(state) = ?")
            values.append(state.lower())
        if text:
            clause = (
                "(id LIKE ? OR title LIKE ? OR module LIKE ? OR jira_key LIKE ? OR jira_parent LIKE ? "
                "OR model_path LIKE ? OR yaml_path LIKE ?)"
            )
            clauses.append(clause)
            values.extend([f"%{text}%"] * 7)
        query = "SELECT COUNT(*) FROM cases"
        if clauses:
            query += " WHERE " + " AND ".join(clauses)
        row = connection.execute(query, values).fetchone()
        return int(row[0]) if row else 0
    finally:
        connection.close()


def show(project, case_id: str) -> dict | None:
    connection = open_db(project)
    try:
        row = connection.execute("SELECT * FROM cases WHERE id = ?", (case_id,)).fetchone()
        return dict(row) if row is not None else None
    finally:
        connection.close()


def issues(project) -> list[dict]:
    connection = open_db(project)
    try:
        return [
            dict(row)
            for row in connection.execute(
                "SELECT * FROM issues ORDER BY severity, rule, case_id"
            )
        ]
    finally:
        connection.close()


def database_exists(project) -> bool:
    return db_path(project).is_file()


__all__ = [
    "CaseEntry",
    "Inventory",
    "RegistryError",
    "collect",
    "count_search",
    "database_exists",
    "db_path",
    "issues",
    "read_last_results",
    "search",
    "show",
    "sync",
    "write_inventory",
]
