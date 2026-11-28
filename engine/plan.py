"""Plan de casos, niveles, cuarentena y mapeo de modulos."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from engine import ProjectError, RunnerError
from engine import device
from engine import project as project_module

TIERS = ("smoke", "module", "full")
AUTOMATION_VALUES = ("auto", "manual", "not_implemented")
CASE_KEYS = ("id", "title", "module", "automation")


def _read_json(path: Path, label: str) -> dict:
    if not path.exists():
        raise ProjectError(f"No existe el archivo de {label}: {path}")
    try:
        with path.open("r", encoding="utf-8") as handle:
            data = json.load(handle)
    except json.JSONDecodeError as exc:
        raise ProjectError(
            f"JSON invalido en {path} (linea {exc.lineno}, columna {exc.colno}): {exc.msg}"
        ) from exc
    if not isinstance(data, dict):
        raise ProjectError(f"El archivo de {label} debe contener un objeto JSON: {path}")
    return data


def load_plan(project: project_module.Project) -> dict:
    plan = _read_json(project.plan_path, "plan")
    cases = plan.get("cases")
    if not isinstance(cases, list) or not cases:
        raise ProjectError(f"El plan {project.plan_path} no declara una lista 'cases' con elementos.")
    seen: set[str] = set()
    for index, case in enumerate(cases):
        where = f"cases[{index}]"
        if not isinstance(case, dict):
            raise ProjectError(f"El elemento {where} del plan no es un objeto JSON.")
        for key in CASE_KEYS:
            value = case.get(key)
            if not isinstance(value, str) or not value.strip():
                raise ProjectError(f"Falta la clave '{key}' en {where} del plan {project.plan_path}.")
        if case["automation"] not in AUTOMATION_VALUES:
            raise ProjectError(
                f"Automatizacion desconocida '{case['automation']}' en el caso {case['id']}. "
                f"Valores: {', '.join(AUTOMATION_VALUES)}."
            )
        if case["id"] in seen:
            raise ProjectError(f"El caso {case['id']} esta duplicado en el plan {project.plan_path}.")
        seen.add(case["id"])
        if case["module"] not in project.modules:
            raise ProjectError(
                f"El caso {case['id']} declara el modulo '{case['module']}', ausente de 'modules' "
                f"en {project.config_path}."
            )
        if case["automation"] == "auto":
            flow = case.get("flow")
            if not isinstance(flow, str) or not flow.strip():
                raise ProjectError(f"El caso automatizado {case['id']} no declara 'flow'.")
            if not resolve_flow(project, flow).is_file():
                raise ProjectError(
                    f"El flujo '{flow}' del caso {case['id']} no existe bajo {project.suite_root}."
                )
    return plan


def resolve_flow(project: project_module.Project, flow: str) -> Path:
    """Resuelve el flujo de un caso contra la raiz de la suite y la raiz del proyecto."""
    candidate = Path(flow)
    if candidate.is_absolute():
        return candidate
    for base in (project.suite_root, project.root, project.cases_dir):
        resolved = base / candidate
        if resolved.exists():
            return resolved
    return project.suite_root / candidate


def load_tiers(project: project_module.Project) -> dict:
    tiers = _read_json(project.tiers_path, "niveles")
    if "tiers" not in tiers or not isinstance(tiers["tiers"], dict):
        raise ProjectError(f"El archivo {project.tiers_path} no declara la clave 'tiers'.")
    return tiers


def load_quarantine(project: project_module.Project) -> list[dict]:
    entries = _read_json(project.quarantine_path, "cuarentena").get("cases", [])
    if not isinstance(entries, list):
        raise ProjectError(f"La clave 'cases' de {project.quarantine_path} debe ser una lista.")
    return [entry for entry in entries if isinstance(entry, dict) and entry.get("id")]


def load_module_map(project: project_module.Project) -> dict:
    module_map = _read_json(project.module_map_path, "mapeo de modulos")
    if not isinstance(module_map.get("mappings", []), list):
        raise ProjectError(f"La clave 'mappings' de {project.module_map_path} debe ser una lista.")
    return module_map


def load_defects(project: project_module.Project) -> list[dict]:
    if project.defects_path is None or not project.defects_path.exists():
        return []
    data = _read_json(project.defects_path, "defectos de flujo")
    defects = data.get("defects", [])
    return defects if isinstance(defects, list) else []


def apply_tier(cases: list[dict], tier: str, tiers: dict, tier_label: str = "tiers") -> list[dict]:
    if tier == "full":
        return list(cases)
    if tier == "module":
        return list(cases)
    if tier != "smoke":
        raise RunnerError(f"Tier desconocido: {tier}. Valores: {', '.join(TIERS)}.")
    entries = tiers.get("tiers", {}).get("smoke", {}).get("cases", [])
    wanted = [entry.get("id") for entry in entries if entry.get("id")]
    if not wanted:
        raise RunnerError(f"{tier_label} no declara casos para el tier smoke.")
    by_id = {case["id"]: case for case in cases}
    missing = [case_id for case_id in wanted if case_id not in by_id]
    if missing:
        raise RunnerError("El tier smoke referencia casos ausentes del plan: " + ", ".join(missing))
    return [by_id[case_id] for case_id in wanted]


def filter_quarantine(
    cases: list[dict], quarantine: list[dict], include: bool
) -> tuple[list[dict], list[dict]]:
    if include:
        return list(cases), []
    quarantined_ids = {entry["id"] for entry in quarantine}
    kept = [case for case in cases if case["id"] not in quarantined_ids]
    excluded = [entry for entry in quarantine if entry["id"] in {case["id"] for case in cases}]
    return kept, excluded


def modules_for_changes(changed_paths: list[str], module_map: dict) -> tuple[list[str], dict]:
    if not changed_paths:
        return [], {}
    matched: list[str] = []
    detail: dict[str, int] = {}
    for entry in module_map.get("mappings", []):
        prefix = str(entry.get("prefix", "")).rstrip("/")
        if not prefix:
            continue
        hits = [path for path in changed_paths if path == prefix or path.startswith(prefix + "/")]
        if not hits:
            continue
        detail[prefix] = len(hits)
        for module in entry.get("modules", []):
            if module not in matched:
                matched.append(module)
    return matched, detail


def changed_files(project: project_module.Project, rev: str) -> list[str]:
    code, output, _ = device.run_command(
        ["git", "-C", str(project.app_root), "diff", "--name-only", f"{rev}...HEAD"], timeout=60
    )
    if code != 0:
        raise RunnerError(f"git diff --name-only {rev}...HEAD fallo: {output.strip()}")
    return [line.strip() for line in output.splitlines() if line.strip()]


def resolve_modules(
    project: project_module.Project,
    args: argparse.Namespace,
    module_map: dict,
    plan: dict,
) -> tuple[set[str] | None, dict]:
    """Devuelve los modulos solicitados (None = todos) y el detalle de la decision."""
    detail: dict = {"source": "none", "changed": {}}
    modules: set[str] = set()
    if args.module:
        modules.update(item.strip().lower() for item in args.module.split(",") if item.strip())
        detail["source"] = "module"
    if args.changed_since:
        changed = changed_files(project, args.changed_since)
        mapped, mapped_detail = modules_for_changes(changed, module_map)
        detail["changed"] = mapped_detail
        detail["changed_files"] = len(changed)
        detail["source"] = "changed-since"
        if not mapped:
            detail["fallback"] = "full"
            return (modules or None), detail
        if "todos" in mapped:
            detail["fallback"] = "todos"
            return None, detail
        modules.update(mapped)
    if not modules:
        return None, detail
    known = {case["module"] for case in plan["cases"]}
    unknown = sorted(modules - known)
    if unknown:
        raise RunnerError("Modulos desconocidos: " + ", ".join(unknown))
    return modules, detail


def select_cases(
    project: project_module.Project,
    plan: dict,
    args: argparse.Namespace,
    tiers: dict,
    quarantine: list[dict],
    module_map: dict,
) -> dict:
    tier = args.tier
    tier_label = project.display(project.tiers_path)
    modules, module_detail = resolve_modules(project, args, module_map, plan)
    cases = [case for case in plan["cases"] if case["automation"] == "auto"]
    non_auto = [case for case in plan["cases"] if case["automation"] != "auto"]
    cases = apply_tier(cases, tier, tiers, tier_label)
    if tier == "smoke":
        non_auto = []
    if modules is not None:
        cases = [case for case in cases if case["module"].lower() in modules]
        non_auto = [case for case in non_auto if case["module"].lower() in modules]
    if (
        args.changed_since
        and tier == "full"
        and module_detail.get("fallback") is None
        and modules is not None
    ):
        smoke_cases = apply_tier(plan["cases"], "smoke", tiers, tier_label)
        present = {case["id"] for case in cases}
        cases = cases + [case for case in smoke_cases if case["id"] not in present]
    if args.case:
        wanted = {item.strip().upper() for item in args.case.split(",") if item.strip()}
        cases = [case for case in cases if case["id"].upper() in wanted]
        non_auto = [case for case in non_auto if case["id"].upper() in wanted]
    scoped = list(cases)
    cases, excluded = filter_quarantine(cases, quarantine, args.include_quarantine)
    plan_index = {case["id"]: case for case in plan["cases"]}
    excluded = [
        {
            **entry,
            "title": plan_index[entry["id"]]["title"],
            "module": plan_index[entry["id"]]["module"],
            "automation": plan_index[entry["id"]]["automation"],
            "status": "quarantined",
        }
        for entry in excluded
        if entry["id"] in plan_index
    ]
    order = {case["id"]: index for index, case in enumerate(plan["cases"])}
    cases.sort(key=lambda case: order.get(case["id"], 0))
    scoped.sort(key=lambda case: order.get(case["id"], 0))
    non_auto.sort(key=lambda case: order.get(case["id"], 0))
    return {
        "cases": cases,
        "scoped": scoped,
        "reported": scoped + non_auto,
        "modules": sorted(modules) if modules is not None else sorted({case["module"] for case in scoped}),
        "tier": tier,
        "module_detail": module_detail,
        "quarantined": excluded,
    }
