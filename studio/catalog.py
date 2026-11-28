"""Lectura del contenido de proyectos, del registro SQLite y del historial de corridas."""

from __future__ import annotations

import json
import math
import os
import re
import sqlite3
import statistics
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

from studio import engineproc
from studio.config import StudioConfig

DEFAULT_CASE_ID_PATTERN = r"([A-Z][A-Z0-9]*-\d+)"
PROJECT_ID_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9._-]{0,63}$")
RUN_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,79}$")
CASE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,39}$")
RUN_DIR_SUFFIXES = (".md", ".json", ".xml", ".txt", ".csv", ".log", ".yaml", ".yml", ".png", ".jpg", ".jpeg")
TEXT_SUFFIXES = (".md", ".json", ".xml", ".txt", ".csv", ".log", ".yaml", ".yml")
EXECUTED_STATUSES = ("pass", "pass_flaky", "fail", "error_infra", "blocked")
MAX_EVIDENCE_BYTES = 5_000_000


class CatalogError(RuntimeError):
    """El contenido o el historial no se pueden leer."""


@dataclass(frozen=True)
class ProjectRecord:
    key: str
    directory: Path
    config_path: Path
    raw: dict[str, Any]
    error: str = ""
    origin: str = "catalog"

    @property
    def id(self) -> str:
        return self.key

    @property
    def name(self) -> str:
        return _string(self.raw.get("name"), self.key)

    @property
    def platform(self) -> str:
        explicit = _string(self.raw.get("platform"), "")
        if explicit:
            return explicit
        targets = self.targets
        return targets[0]["platform"] if targets else ""

    @property
    def package(self) -> str:
        explicit = _string(self.raw.get("package"), "")
        if explicit:
            return explicit
        for target in self.targets:
            if target.get("platform") == "android" and target.get("package"):
                return str(target["package"])
        return ""

    @property
    def targets(self) -> list[dict[str, Any]]:
        """Destinos declarados; un proyecto legacy se expone como un unico destino."""
        values = self.raw.get("targets")
        if isinstance(values, list) and values:
            items: list[dict[str, Any]] = []
            for entry in values:
                if not isinstance(entry, dict):
                    continue
                platform = _string(entry.get("platform"), "").lower()
                if not platform:
                    continue
                target_id = _string(entry.get("id"), platform).lower()
                devices_raw = entry.get("devices")
                if not isinstance(devices_raw, list):
                    devices_raw = self.raw.get("devices") if platform != "web" else []
                items.append(
                    {
                        "id": target_id,
                        "label": _string(entry.get("label"), target_id),
                        "platform": platform,
                        "package": _string(entry.get("package"), _string(self.raw.get("package"), "")),
                        "baseUrl": _string(entry.get("baseUrl"), _string(self.raw.get("baseUrl"), "")),
                        "browser": _string(entry.get("browser"), "chromium"),
                        "headless": bool(entry.get("headless", True)),
                        "viewport": _string(entry.get("viewport"), ""),
                        "devices": _device_list(devices_raw),
                    }
                )
            return items
        platform = _string(self.raw.get("platform"), "").lower()
        if not platform:
            return []
        return [
            {
                "id": platform,
                "label": self.name,
                "platform": platform,
                "package": _string(self.raw.get("package"), ""),
                "baseUrl": _string(self.raw.get("baseUrl"), ""),
                "browser": _string(self.raw.get("browser"), "chromium"),
                "headless": bool(self.raw.get("headless", True)),
                "viewport": _string(self.raw.get("viewport"), ""),
                "devices": self.devices,
            }
        ]

    @property
    def modules(self) -> tuple[str, ...]:
        values = self.raw.get("modules")
        if not isinstance(values, list):
            return ()
        return tuple(value for value in values if isinstance(value, str) and value)

    @property
    def devices(self) -> list[dict[str, str]]:
        direct = _device_list(self.raw.get("devices"))
        if direct or not isinstance(self.raw.get("targets"), list):
            return direct
        merged: list[dict[str, str]] = []
        seen: set[str] = set()
        for target in self.targets:
            for device in target.get("devices", []):
                if device["serial"] in seen:
                    continue
                seen.add(device["serial"])
                merged.append(device)
        return merged

    @property
    def run_prefix(self) -> str:
        report = self.raw.get("report")
        if isinstance(report, dict):
            return _string(report.get("runPrefix"), "functional")
        return "functional"

    @property
    def case_pattern(self) -> re.Pattern[str]:
        raw = self.raw.get("caseIdPattern")
        if isinstance(raw, str) and raw:
            try:
                compiled = re.compile(raw)
                if compiled.groups >= 1:
                    return compiled
            except re.error:
                pass
        return re.compile(DEFAULT_CASE_ID_PATTERN)

    @property
    def app_root_raw(self) -> str:
        return _string(self.raw.get("appRoot"), "")

    @property
    def app_root_exists(self) -> bool:
        target = self._resolve(self.raw.get("appRoot"))
        return target is not None and target.is_dir()

    @property
    def output_root(self) -> Path | None:
        return self._resolve(self.raw.get("outputRoot"))

    @property
    def plan_path(self) -> Path | None:
        return self._path("plan")

    @property
    def tiers_path(self) -> Path | None:
        return self._path("tiers")

    @property
    def quarantine_path(self) -> Path | None:
        return self._path("quarantine")

    @property
    def case_model_dir(self) -> Path | None:
        model = self.raw.get("caseModel")
        value = model.get("models") if isinstance(model, dict) else None
        if value is None:
            return (self.directory / "functional" / "models").resolve()
        return self._resolve(value)

    def _path(self, key: str) -> Path | None:
        paths = self.raw.get("paths")
        if not isinstance(paths, dict):
            return None
        return self._resolve(paths.get(key))

    def _resolve(self, value: Any) -> Path | None:
        if not isinstance(value, str) or not value.strip():
            return None
        candidate = Path(os.path.expanduser(value.strip()))
        if not candidate.is_absolute():
            candidate = self.directory / candidate
        return candidate.resolve()

    def matches_case_id(self, case_id: str) -> bool:
        if not CASE_ID_RE.match(case_id):
            return False
        return self.case_pattern.fullmatch(case_id) is not None


def _string(value: Any, default: str) -> str:
    return value.strip() if isinstance(value, str) and value.strip() else default


def _device_list(values: Any) -> list[dict[str, str]]:
    if not isinstance(values, list):
        return []
    devices: list[dict[str, str]] = []
    for entry in values:
        if not isinstance(entry, dict):
            continue
        serial = _string(entry.get("serial"), "")
        if not serial:
            continue
        devices.append(
            {
                "serial": serial,
                "label": _string(entry.get("label"), serial),
                "role": _string(entry.get("role"), "primary"),
            }
        )
    return devices


def _read_json(path: Path) -> Any:
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def external_registry_path(projects_root: Path) -> Path:
    return projects_root.expanduser().resolve() / "external.json"


def _resolve_project_config(candidate: Path | str) -> tuple[Path, Path] | None:
    target = Path(os.path.expanduser(str(candidate).strip())).resolve()
    if target.is_file() and target.name == "project.json":
        return target.parent, target
    if target.is_dir():
        config_path = target / "project.json"
        if config_path.is_file():
            return target, config_path
    return None


def _build_project_record(directory: Path, config_path: Path, origin: str = "catalog") -> ProjectRecord:
    error = ""
    raw: dict[str, Any] = {}
    try:
        data = _read_json(config_path)
        if not isinstance(data, dict):
            error = "project.json debe contener un objeto JSON"
        else:
            raw = data
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        error = f"No se pudo leer project.json: {exc}"
    declared = raw.get("id")
    if isinstance(declared, str) and PROJECT_ID_RE.match(declared):
        key = declared
    else:
        key = directory.name
        if not error:
            error = "project.json no declara un 'id' valido"
    return ProjectRecord(
        key=key,
        directory=directory.resolve(),
        config_path=config_path.resolve(),
        raw=raw,
        error=error,
        origin=origin,
    )


def read_external_entries(projects_root: Path) -> list[dict[str, str]]:
    registry_path = external_registry_path(projects_root)
    if not registry_path.is_file():
        return []
    try:
        data = _read_json(registry_path)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return []
    items = data.get("projects") if isinstance(data, dict) else None
    if not isinstance(items, list):
        return []
    entries: list[dict[str, str]] = []
    for item in items:
        if isinstance(item, str) and item.strip():
            entries.append({"path": item.strip()})
        elif isinstance(item, dict) and isinstance(item.get("path"), str) and item["path"].strip():
            entry = {"path": item["path"].strip()}
            if isinstance(item.get("added_at"), str) and item["added_at"].strip():
                entry["added_at"] = item["added_at"].strip()
            entries.append(entry)
    return entries


def _write_external_entries(projects_root: Path, entries: list[dict[str, str]]) -> None:
    registry_path = external_registry_path(projects_root)
    registry_path.parent.mkdir(parents=True, exist_ok=True)
    payload = {"projects": entries}
    registry_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def load_projects(
    projects_root: Path,
    extra_paths: Iterable[Path | str] = (),
) -> list[ProjectRecord]:
    """Descubre los proyectos del contenido central, registro externo y rutas CLI."""
    root = projects_root.expanduser().resolve()
    records: list[ProjectRecord] = []
    seen_configs: set[Path] = set()
    seen_keys: set[str] = set()

    if root.is_dir():
        for directory in sorted(root.iterdir()):
            if not directory.is_dir():
                continue
            config_path = directory / "project.json"
            if not config_path.is_file():
                continue
            record = _build_project_record(directory, config_path, origin="catalog")
            seen_configs.add(record.config_path)
            seen_keys.add(record.key)
            records.append(record)

    external_candidates: list[tuple[str | Path, str]] = [
        (entry["path"], "external") for entry in read_external_entries(root)
    ]
    external_candidates.extend((item, "cli") for item in extra_paths)

    for raw_candidate, origin in external_candidates:
        resolved_pair = _resolve_project_config(raw_candidate)
        if resolved_pair is None:
            continue
        directory, config_path = resolved_pair
        if config_path in seen_configs:
            continue
        record = _build_project_record(directory, config_path, origin=origin)
        if record.key in seen_keys:
            continue
        seen_configs.add(record.config_path)
        seen_keys.add(record.key)
        records.append(record)

    return records


def register_external_project(
    projects_root: Path,
    target_path: str | Path,
    extra_paths: Iterable[Path | str] = (),
) -> ProjectRecord:
    """Registra una ruta externa con project.json en projects/external.json."""
    resolved_pair = _resolve_project_config(target_path)
    if resolved_pair is None:
        raise CatalogError("La ruta indicada no contiene un archivo project.json valido")
    directory, config_path = resolved_pair
    record = _build_project_record(directory, config_path, origin="external")
    if record.error:
        raise CatalogError(record.error)
    existing = load_projects(projects_root, extra_paths=extra_paths)
    for item in existing:
        if item.config_path == record.config_path:
            return item
        if item.key == record.key:
            raise CatalogError(f"Ya existe un proyecto registrado con el id {record.key!r}")
    entries = read_external_entries(projects_root)
    normalized = str(directory)
    if not any(Path(entry["path"]).expanduser().resolve() == directory for entry in entries):
        entries.append({"path": normalized})
        _write_external_entries(projects_root, entries)
    return record


def unregister_external_project(projects_root: Path, project_id: str) -> bool:
    """Desvincula un proyecto externo sin eliminar sus archivos en disco."""
    entries = read_external_entries(projects_root)
    if not entries:
        return False
    kept: list[dict[str, str]] = []
    removed = False
    for entry in entries:
        resolved_pair = _resolve_project_config(entry["path"])
        if resolved_pair is None:
            kept.append(entry)
            continue
        directory, config_path = resolved_pair
        record = _build_project_record(directory, config_path, origin="external")
        if record.key == project_id:
            removed = True
            continue
        kept.append(entry)
    if removed:
        _write_external_entries(projects_root, kept)
    return removed


def find_project(records: Iterable[ProjectRecord], project_id: str) -> ProjectRecord | None:
    for record in records:
        if record.key == project_id:
            return record
    return None


def _plan_cases(record: ProjectRecord) -> list[dict]:
    path = record.plan_path
    if path is None or not path.is_file():
        return []
    try:
        data = _read_json(path)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return []
    cases = data.get("cases") if isinstance(data, dict) else None
    if not isinstance(cases, list):
        return []
    return [case for case in cases if isinstance(case, dict) and case.get("id")]


def _tier_cases(record: ProjectRecord, tier: str) -> int:
    path = record.tiers_path
    if path is None or not path.is_file():
        return 0
    try:
        data = _read_json(path)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return 0
    tiers = data.get("tiers") if isinstance(data, dict) else None
    if not isinstance(tiers, dict):
        return 0
    entry = tiers.get(tier)
    if not isinstance(entry, dict):
        return 0
    values = entry.get("cases")
    if not isinstance(values, list):
        return 0
    return sum(1 for value in values if isinstance(value, dict) and value.get("id"))


def _quarantine_count(record: ProjectRecord) -> int:
    path = record.quarantine_path
    if path is None or not path.is_file():
        return 0
    try:
        data = _read_json(path)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return 0
    cases = data.get("cases") if isinstance(data, dict) else None
    if not isinstance(cases, list):
        return 0
    return sum(1 for case in cases if isinstance(case, dict) and case.get("id"))


def db_path(record: ProjectRecord) -> Path:
    return record.directory / "registry.db"


def _query(record: ProjectRecord, sql: str, values: Iterable[Any] = ()) -> list[dict]:
    path = db_path(record)
    if not path.is_file():
        return []
    try:
        connection = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    except sqlite3.Error as exc:
        raise CatalogError(f"No se pudo abrir el registro {path}: {exc}") from exc
    connection.row_factory = sqlite3.Row
    try:
        return [dict(row) for row in connection.execute(sql, tuple(values))]
    except sqlite3.Error:
        return []
    finally:
        connection.close()


def ensure_registry(config: StudioConfig, record: ProjectRecord, force: bool = False) -> tuple[bool, str]:
    """Sincroniza registry.db cuando falta o quedo anterior al plan o a los modelos."""
    path = db_path(record)
    stale = force or not path.is_file()
    if not stale:
        try:
            db_stamp = path.stat().st_mtime
            sources = [record.plan_path]
            models = record.case_model_dir
            if models is not None:
                sources.append(models)
            stale = any(
                source is not None and source.exists() and source.stat().st_mtime > db_stamp
                for source in sources
            )
        except OSError:
            stale = True
    if not stale:
        return True, ""
    result = engineproc.run_engine(config, record.config_path, record.directory, ["registry", "sync"])
    return result.exit_code == 0, result.output


def case_counts(record: ProjectRecord) -> dict[str, Any]:
    path = db_path(record)
    rows: list[dict] = []
    if path.is_file():
        rows = _query(record, "SELECT state, COUNT(*) AS total FROM cases GROUP BY state")
    plan = _plan_cases(record)
    if rows:
        by_state = {str(row.get("state") or "desconocido"): int(row.get("total") or 0) for row in rows}
        total = sum(by_state.values())
        source = "registry"
    else:
        by_state = {}
        total = len(plan)
        source = "plan"
    return {
        "total": total,
        "byState": by_state,
        "source": source,
        "smoke": _tier_cases(record, "smoke"),
        "quarantined": _quarantine_count(record),
    }


def list_cases(
    record: ProjectRecord,
    module: str = "",
    state: str = "",
    source: str = "",
    text: str = "",
    limit: int = 0,
    offset: int = 0,
) -> list[dict]:
    clauses: list[str] = []
    values: list[Any] = []
    if module:
        clauses.append("lower(module) = ?")
        values.append(module.lower())
    if state:
        clauses.append("lower(state) = ?")
        values.append(state.lower())
    if source:
        clauses.append("lower(source) = ?")
        values.append(source.lower())
    if text:
        needle = f"%{text}%"
        clauses.append(
            "(id LIKE ? OR title LIKE ? OR module LIKE ? OR jira_key LIKE ? OR jira_parent LIKE ? "
            "OR model_path LIKE ? OR yaml_path LIKE ?)"
        )
        values.extend([needle] * 7)
    sql = "SELECT * FROM cases"
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY sort_index, id"
    if limit:
        sql += " LIMIT ?"
        values.append(limit)
        if offset:
            sql += " OFFSET ?"
            values.append(offset)
    elif offset:
        sql += " LIMIT -1 OFFSET ?"
        values.append(offset)
    return _query(record, sql, values)


def count_cases(
    record: ProjectRecord,
    module: str = "",
    state: str = "",
    source: str = "",
    text: str = "",
) -> int:
    clauses: list[str] = []
    values: list[Any] = []
    if module:
        clauses.append("lower(module) = ?")
        values.append(module.lower())
    if state:
        clauses.append("lower(state) = ?")
        values.append(state.lower())
    if source:
        clauses.append("lower(source) = ?")
        values.append(source.lower())
    if text:
        needle = f"%{text}%"
        clauses.append(
            "(id LIKE ? OR title LIKE ? OR module LIKE ? OR jira_key LIKE ? OR jira_parent LIKE ? "
            "OR model_path LIKE ? OR yaml_path LIKE ?)"
        )
        values.extend([needle] * 7)
    sql = "SELECT COUNT(*) as count FROM cases"
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    rows = _query(record, sql, values)
    return int(rows[0]["count"]) if rows else 0


def get_case(record: ProjectRecord, case_id: str) -> dict | None:
    rows = _query(record, "SELECT * FROM cases WHERE id = ?", (case_id,))
    return rows[0] if rows else None


def registry_issues(record: ProjectRecord) -> list[dict]:
    return _query(record, "SELECT * FROM issues ORDER BY severity, rule, case_id")


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    position = (len(ordered) - 1) * (pct / 100.0)
    lower = math.floor(position)
    upper = math.ceil(position)
    if lower == upper:
        return ordered[int(position)]
    weight = position - lower
    return ordered[lower] + (ordered[upper] - ordered[lower]) * weight


def _durations(cases: list[dict]) -> dict[str, float]:
    values = [
        float(case["duration_s"])
        for case in cases
        if case.get("automation") == "auto"
        and case.get("status") in EXECUTED_STATUSES
        and isinstance(case.get("duration_s"), (int, float))
    ]
    if not values:
        return {"count": 0, "mean_s": 0.0, "median_s": 0.0, "p95_s": 0.0}
    return {
        "count": len(values),
        "mean_s": round(statistics.fmean(values), 1),
        "median_s": round(statistics.median(values), 1),
        "p95_s": round(_percentile(values, 95), 1),
    }


def _value(summary: dict, key: str, fallback: int) -> int:
    value = summary.get(key)
    return int(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else fallback


def summarize(data: dict) -> dict[str, Any]:
    """Normaliza el resumen de results.json, incluidas las corridas historicas."""
    cases = [case for case in (data.get("cases") or []) if isinstance(case, dict)]
    raw = data.get("summary") if isinstance(data.get("summary"), dict) else {}
    statuses: dict[str, int] = {}
    for case in cases:
        statuses[str(case.get("status") or "desconocido")] = statuses.get(str(case.get("status") or "desconocido"), 0) + 1
    automated = sum(1 for case in cases if case.get("automation") == "auto")
    summary = {
        "total": _value(raw, "total", len(cases)),
        "automated": _value(raw, "automated", automated),
        "pass": _value(raw, "passed", statuses.get("pass", 0)),
        "pass_flaky": _value(raw, "pass_flaky", statuses.get("pass_flaky", 0)),
        "fail": _value(raw, "failed", statuses.get("fail", 0)),
        "error_infra": _value(raw, "error_infra", statuses.get("error_infra", 0)),
        "blocked": _value(raw, "blocked", statuses.get("blocked", 0)),
        "manual": _value(raw, "manual", sum(1 for case in cases if case.get("automation") == "manual")),
        "not_implemented": _value(raw, "not_implemented", statuses.get("not_implemented", 0)),
        "quarantined": _value(raw, "quarantined", len(data.get("quarantined_cases") or [])),
    }
    executed = summary["pass"] + summary["pass_flaky"] + summary["fail"] + summary["error_infra"] + summary["blocked"]
    if isinstance(raw.get("pass_rate_pct"), (int, float)):
        summary["pass_rate_pct"] = round(float(raw["pass_rate_pct"]), 1)
    else:
        summary["pass_rate_pct"] = round(100.0 * (summary["pass"] + summary["pass_flaky"]) / executed, 1) if executed else 0.0
    return summary


def _evidence(case: dict) -> list[str]:
    items: list[str] = []
    for key in ("evidence", "artifacts"):
        value = case.get(key)
        if isinstance(value, str):
            items.append(value)
        elif isinstance(value, (list, tuple)):
            items.extend(str(item) for item in value if item)
    unique: list[str] = []
    for item in items:
        if item not in unique:
            unique.append(item)
    return unique


def run_row(run_dir: Path, data: dict) -> dict[str, Any]:
    metrics_path = run_dir / "metrics.json"
    metrics: dict[str, Any] = {}
    if metrics_path.is_file():
        try:
            loaded = _read_json(metrics_path)
            if isinstance(loaded, dict):
                metrics = loaded
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            metrics = {}
    durations_raw = metrics.get("durations_s") if isinstance(metrics.get("durations_s"), dict) else {}
    if durations_raw.get("count"):
        durations = {
            "count": int(durations_raw.get("count") or 0),
            "mean_s": float(durations_raw.get("mean_s") or 0.0),
            "median_s": float(durations_raw.get("median_s") or 0.0),
            "p95_s": float(durations_raw.get("p95_s") or 0.0),
        }
        duration_source = "metrics.json"
    else:
        durations = _durations([case for case in (data.get("cases") or []) if isinstance(case, dict)])
        duration_source = "results.json"
    device = data.get("device") if isinstance(data.get("device"), dict) else {}
    metrics_device = metrics.get("device") if isinstance(metrics.get("device"), dict) else {}
    platform = _string(
        data.get("platform"),
        _string(metrics_device.get("platform"), _string(device.get("platform"), "android")),
    )
    target = _string(
        data.get("target"),
        _string(metrics_device.get("target"), _string(device.get("target"), _string(device.get("serial"), ""))),
    )
    return {
        "name": run_dir.name,
        "run_id": _string(data.get("run_id"), run_dir.name),
        "label": _string(data.get("label"), ""),
        "finished_at": _string(data.get("finished_at"), ""),
        "started_at": _string(data.get("started_at"), ""),
        "tier": _string(data.get("tier"), _string(metrics.get("tier"), "")),
        "mode": _string(data.get("mode"), _string(metrics.get("mode"), "")),
        "platform": platform,
        "target": target,
        "summary": summarize(data),
        "durations": durations,
        "duration_source": duration_source,
        "total_s": float(
            metrics["total_s"]
            if isinstance(metrics.get("total_s"), (int, float))
            else data.get("duration_s") or 0.0
        ),
        "device": {
            "model": _string(device.get("model"), ""),
            "android": _string(device.get("android"), ""),
            "platform": platform,
            "target": target,
            "url": _string(data.get("url"), _string(device.get("url"), "")),
        },
        "exit_code": data.get("exit_code"),
    }


def _run_dirs(record: ProjectRecord) -> list[Path]:
    root = record.output_root
    if root is None or not root.is_dir():
        return []
    prefix = f"{record.run_prefix}-"
    return sorted(
        (
            path
            for path in root.iterdir()
            if path.is_dir() and path.name.startswith(prefix) and (path / "results.json").is_file()
        ),
        key=lambda path: path.name,
        reverse=True,
    )


def list_runs(record: ProjectRecord, limit: int = 50) -> list[dict]:
    rows: list[dict] = []
    for run_dir in _run_dirs(record):
        try:
            data = _read_json(run_dir / "results.json")
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            continue
        if not isinstance(data, dict):
            continue
        rows.append(run_row(run_dir, data))
    rows.sort(key=lambda row: (row["finished_at"], row["name"]), reverse=True)
    return rows[:limit] if limit else rows


def latest_run(record: ProjectRecord) -> dict | None:
    rows = list_runs(record, limit=1)
    return rows[0] if rows else None


def resolve_run_dir(record: ProjectRecord, name: str) -> Path:
    if not RUN_NAME_RE.match(name) or not name.startswith(f"{record.run_prefix}-"):
        raise CatalogError("nombre de corrida no valido")
    root = record.output_root
    if root is None:
        raise CatalogError("el proyecto no declara outputRoot")
    candidate = (root / name).resolve()
    if candidate.parent != root.resolve():
        raise CatalogError("nombre de corrida no valido")
    return candidate


def run_detail(record: ProjectRecord, name: str) -> dict[str, Any]:
    run_dir = resolve_run_dir(record, name)
    results_path = run_dir / "results.json"
    if not results_path.is_file():
        raise CatalogError(f"no existe results.json en {run_dir.name}")
    try:
        data = _read_json(results_path)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise CatalogError(f"results.json ilegible: {exc}") from exc
    if not isinstance(data, dict):
        raise CatalogError("results.json no contiene un objeto JSON")
    row = run_row(run_dir, data)
    cases: list[dict] = []
    for case in data.get("cases") or []:
        if not isinstance(case, dict):
            continue
        failure = case.get("failure") if isinstance(case.get("failure"), dict) else {}
        cases.append(
            {
                "id": _string(case.get("id"), ""),
                "title": _string(case.get("title"), ""),
                "module": _string(case.get("module"), ""),
                "automation": _string(case.get("automation"), ""),
                "status": _string(case.get("status"), "desconocido"),
                "duration_s": float(case.get("duration_s") or 0.0),
                "attempt_count": int(case.get("attempt_count") or 0),
                "reason": _string(case.get("reason"), ""),
                "failure": {
                    "step": _string(failure.get("step"), ""),
                    "message": _string(failure.get("message"), ""),
                },
                "evidence": _evidence(case),
                "log": _string(case.get("log"), ""),
            }
        )
    quarantined = [
        {
            "id": _string(case.get("id"), ""),
            "title": _string(case.get("title"), ""),
            "module": _string(case.get("module"), ""),
            "reason": _string(case.get("reason"), ""),
        }
        for case in (data.get("quarantined_cases") or [])
        if isinstance(case, dict)
    ]
    row["cases"] = cases
    row["quarantined_cases"] = quarantined
    row["session"] = data.get("session") if isinstance(data.get("session"), dict) else {}
    row["report_exists"] = (run_dir / "report.md").is_file()
    row["metrics_exists"] = (run_dir / "metrics.json").is_file()
    return row


def resolve_evidence(record: ProjectRecord, name: str, relative: str) -> tuple[Path, str]:
    run_dir = resolve_run_dir(record, name)
    if not relative or relative.startswith(("/", "\\")):
        raise CatalogError("ruta de evidencia no valida")
    candidate = (run_dir / relative).resolve()
    try:
        candidate.relative_to(run_dir.resolve())
    except ValueError as exc:
        raise CatalogError("ruta de evidencia fuera de la corrida") from exc
    if not candidate.is_file():
        raise CatalogError("la evidencia no existe")
    if candidate.suffix.lower() not in RUN_DIR_SUFFIXES:
        raise CatalogError("tipo de evidencia no permitido")
    if candidate.stat().st_size > MAX_EVIDENCE_BYTES:
        raise CatalogError("la evidencia supera el tamano maximo")
    return candidate, content_type(candidate.suffix.lower())


def content_type(suffix: str) -> str:
    if suffix in TEXT_SUFFIXES:
        if suffix == ".json":
            return "application/json; charset=utf-8"
        if suffix == ".md":
            return "text/markdown; charset=utf-8"
        if suffix == ".csv":
            return "text/csv; charset=utf-8"
        if suffix == ".xml":
            return "application/xml; charset=utf-8"
        return "text/plain; charset=utf-8"
    if suffix in (".png",):
        return "image/png"
    return "image/jpeg"


def project_summary(record: ProjectRecord) -> dict[str, Any]:
    counts = case_counts(record)
    last = latest_run(record)
    return {
        "id": record.key,
        "name": record.name,
        "origin": record.origin,
        "platform": record.platform,
        "platforms": sorted({target["platform"] for target in record.targets}),
        "targets": record.targets,
        "package": record.package,
        "directory": record.directory.name,
        "config": f"{record.directory.name}/project.json",
        "devices": record.devices,
        "modules": list(record.modules),
        "appRoot": {"display": record.app_root_raw, "exists": record.app_root_exists},
        "outputRoot": {
            "exists": bool(record.output_root and record.output_root.is_dir()),
        },
        "runPrefix": record.run_prefix,
        "caseIdPattern": record.case_pattern.pattern,
        "cases": counts,
        "lastRun": last,
        "error": record.error or None,
    }


__all__ = [
    "CASE_ID_RE",
    "CatalogError",
    "DEFAULT_CASE_ID_PATTERN",
    "PROJECT_ID_RE",
    "ProjectRecord",
    "RUN_NAME_RE",
    "case_counts",
    "content_type",
    "db_path",
    "ensure_registry",
    "external_registry_path",
    "find_project",
    "get_case",
    "latest_run",
    "list_cases",
    "list_runs",
    "load_projects",
    "project_summary",
    "read_external_entries",
    "register_external_project",
    "registry_issues",
    "resolve_evidence",
    "resolve_run_dir",
    "run_detail",
    "summarize",
    "unregister_external_project",
]
