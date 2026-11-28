"""Inicializacion declarativa de nuevos proyectos compatibles con el motor QA."""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

from engine import ProjectError
from engine import casemodel
from engine import project as project_module

PROJECT_ID_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9._-]{0,63}$")
MODULE_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,39}$")
PACKAGE_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z][A-Za-z0-9_]*)+$")
RUN_PREFIX_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,31}$")
PREFIX_EXTRACT_RE = re.compile(r"\(([A-Z][A-Z0-9]*)-")


def _derive_prefix(project_id: str, case_pattern: str) -> str:
    match = PREFIX_EXTRACT_RE.search(case_pattern)
    if match:
        return match.group(1)
    letters = "".join(ch for ch in project_id.upper() if ch.isalpha())
    prefix = (letters[:4] or "TC")
    return prefix


def _write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def scaffold_project(
    destination: Path | str,
    *,
    project_id: str,
    name: str,
    platform: str,
    modules: list[str],
    app_root: str = ".",
    output_root: str = "./reviews",
    case_id_pattern: str = "",
    run_prefix: str = "functional",
    package: str = "",
    serial: str = "",
    device_label: str = "",
    base_url: str = "",
    browser: str = "chromium",
    headless: bool = True,
    viewport: str = "1440x900",
    dry_run: bool = False,
) -> Path:
    project_id = project_id.strip()
    if not PROJECT_ID_RE.match(project_id):
        raise ProjectError(f"Identificador de proyecto no valido: {project_id!r}.")
    name = name.strip()
    if not name:
        raise ProjectError("El nombre del proyecto es obligatorio.")
    platform = platform.strip().lower()
    if platform not in project_module.RUNNABLE_PLATFORMS:
        raise ProjectError(
            f"Plataforma no soportada: {platform!r}. Valores: {', '.join(project_module.RUNNABLE_PLATFORMS)}."
        )
    cleaned_modules: list[str] = []
    for raw_mod in modules:
        mod = raw_mod.strip().lower()
        if not mod:
            continue
        if not MODULE_RE.match(mod):
            raise ProjectError(f"Identificador de modulo no valido: {raw_mod!r}.")
        if mod not in cleaned_modules:
            cleaned_modules.append(mod)
    if not cleaned_modules:
        raise ProjectError("Debe declarar al menos un modulo.")

    run_prefix = run_prefix.strip().lower() or "functional"
    if not RUN_PREFIX_RE.match(run_prefix):
        raise ProjectError(f"Prefijo de corrida no valido: {run_prefix!r}.")

    prefix = _derive_prefix(project_id, case_id_pattern)
    pattern = case_id_pattern.strip() or rf"({prefix}-\d+)"
    try:
        compiled = re.compile(pattern)
    except re.error as exc:
        raise ProjectError(f"Expresion regular invalida en caseIdPattern: {exc}") from exc
    if compiled.groups < 1:
        raise ProjectError("caseIdPattern debe contener al menos un grupo de captura.")

    initial_case_id = f"{prefix}-01"
    if not compiled.fullmatch(initial_case_id):
        sample_match = re.match(r"^\(?([A-Z][A-Z0-9]*)", pattern)
        alt_prefix = sample_prefix = sample_match.group(1) if sample_match else "TC"
        initial_case_id = f"{alt_prefix}-01"
        if not compiled.fullmatch(initial_case_id):
            raise ProjectError(
                f"El patron {pattern!r} no coincide con identificadores estandar como {sample_prefix}-01."
            )

    target_entry: dict[str, Any]
    if platform == "android":
        package = package.strip()
        if not PACKAGE_RE.match(package):
            raise ProjectError(f"Paquete Android no valido: {package!r}.")
        serial = serial.strip() or "ANDROID-DEVICE-01"
        target_entry = {
            "id": "android",
            "label": device_label.strip() or "Dispositivo Android",
            "platform": "android",
            "package": package,
            "devices": [
                {
                    "serial": serial,
                    "label": device_label.strip() or serial,
                    "role": "primary",
                }
            ],
        }
    else:
        base_url = base_url.strip()
        if not (base_url.startswith("http://") or base_url.startswith("https://")):
            raise ProjectError("baseUrl debe comenzar con http:// o https://.")
        browser = browser.strip().lower() or "chromium"
        if browser not in project_module.WEB_BROWSERS:
            raise ProjectError(
                f"Navegador no soportado: {browser!r}. Valores: {', '.join(project_module.WEB_BROWSERS)}."
            )
        viewport = viewport.strip()
        if viewport and not project_module.VIEWPORT_RE.match(viewport):
            raise ProjectError(f"Viewport no valido: {viewport!r} (ejemplo: 1440x900).")
        target_entry = {
            "id": "web",
            "label": "Aplicacion web",
            "platform": "web",
            "baseUrl": base_url,
            "browser": browser,
            "headless": bool(headless),
        }
        if viewport:
            target_entry["viewport"] = viewport

    root = Path(destination).expanduser().resolve()
    config_path = root / "project.json"
    if config_path.exists():
        raise ProjectError(f"Ya existe un archivo project.json en {root}.")

    app_root_value = app_root.strip() or "."
    output_root_value = output_root.strip() or "./reviews"

    project_payload: dict[str, Any] = {
        "id": project_id,
        "name": name,
        "appRoot": app_root_value,
        "outputRoot": output_root_value,
        "session": {"mode": "none"},
        "modules": cleaned_modules,
        "caseIdPattern": pattern,
        "paths": {
            "plan": "functional/data/plan.json",
            "tiers": "functional/data/tiers.json",
            "quarantine": "functional/data/quarantine.json",
            "moduleMap": "functional/data/module_map.json",
            "cases": "functional/cases",
            "flows": "functional/flows",
            "sanitize": "sanitize.json",
        },
        "targets": [target_entry],
        "caseModel": {"models": "functional/models"},
        "report": {
            "runPrefix": run_prefix,
            "title": f"Pruebas funcionales — {name}",
        },
    }

    first_module = cleaned_modules[0]
    initial_title = f"Caso inicial del modulo {first_module}"
    model_rel = f"functional/models/{first_module}/{initial_case_id}.yaml"
    plan_payload = {
        "cases": [
            {
                "id": initial_case_id,
                "title": initial_title,
                "module": first_module,
                "automation": "not_implemented",
                "source": "model",
                "model": model_rel,
            }
        ]
    }
    tiers_payload = {
        "tiers": {
            "smoke": {"cases": []},
            "module": {"description": "Ejecucion filtrada por modulo"},
            "full": {"description": "Suite funcional completa"},
        }
    }
    quarantine_payload = {"cases": []}
    module_map_payload = {"mappings": []}
    sanitize_payload = {"replacements": []}
    skeleton = casemodel.skeleton_text(
        initial_case_id,
        initial_title,
        first_module,
        priority="media",
        status="not_implemented",
    )

    if dry_run:
        return config_path

    root.mkdir(parents=True, exist_ok=True)
    for mod in cleaned_modules:
        (root / "functional" / "cases" / mod).mkdir(parents=True, exist_ok=True)
        (root / "functional" / "models" / mod).mkdir(parents=True, exist_ok=True)
    (root / "functional" / "flows").mkdir(parents=True, exist_ok=True)

    app_candidate = Path(app_root_value).expanduser()
    if not app_candidate.is_absolute():
        app_candidate = (root / app_candidate).resolve()
    if app_root_value == ".":
        app_candidate.mkdir(parents=True, exist_ok=True)

    _write_json(config_path, project_payload)
    _write_json(root / "sanitize.json", sanitize_payload)
    _write_json(root / "functional" / "data" / "plan.json", plan_payload)
    _write_json(root / "functional" / "data" / "tiers.json", tiers_payload)
    _write_json(root / "functional" / "data" / "quarantine.json", quarantine_payload)
    _write_json(root / "functional" / "data" / "module_map.json", module_map_payload)
    (root / "functional" / "models" / first_module / f"{initial_case_id}.yaml").write_text(
        skeleton, encoding="utf-8"
    )

    # Verifica que el contrato generado sea integro para el motor
    if app_candidate.is_dir():
        project_module.load_project(config_path)
    return config_path


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="qa-engine init",
        description="Inicializa un proyecto compatible con el motor QA.",
    )
    parser.add_argument("directory", help="Directorio destino donde crear project.json")
    parser.add_argument("--id", required=True, dest="project_id", help="Identificador del proyecto")
    parser.add_argument("--name", required=True, help="Nombre descriptivo del proyecto")
    parser.add_argument(
        "--platform",
        required=True,
        choices=project_module.RUNNABLE_PLATFORMS,
        help="Plataforma inicial del proyecto (android o web)",
    )
    parser.add_argument(
        "--modules",
        required=True,
        help="Modulos separados por coma (ejemplo: auth,contenido,checkout)",
    )
    parser.add_argument("--app-root", default=".", help="Ruta relativa o absoluta al codigo de la aplicacion")
    parser.add_argument("--output-root", default="./reviews", help="Ruta para resultados y reportes")
    parser.add_argument("--case-pattern", default="", help="Patron regex con grupo para IDs de caso")
    parser.add_argument("--run-prefix", default="functional", help="Prefijo de directorios de corrida")
    parser.add_argument("--package", default="", help="Paquete Android (requerido en android)")
    parser.add_argument("--serial", default="", help="Serial ADB inicial (opcional en android)")
    parser.add_argument("--device-label", default="", help="Etiqueta del dispositivo Android")
    parser.add_argument("--base-url", default="", help="URL base (requerida en web)")
    parser.add_argument("--browser", default="chromium", help="Navegador web (por defecto chromium)")
    parser.add_argument("--headed", action="store_true", help="Desactiva modo headless en web")
    parser.add_argument("--viewport", default="1440x900", help="Resolucion de ventana web (ejemplo: 1440x900)")
    parser.add_argument("--dry-run", action="store_true", help="Valida parametros sin escribir archivos")
    return parser


def main(argv: list[str]) -> int:
    args = build_parser().parse_args(argv)
    modules = [item.strip() for item in args.modules.split(",") if item.strip()]
    try:
        config_path = scaffold_project(
            args.directory,
            project_id=args.project_id,
            name=args.name,
            platform=args.platform,
            modules=modules,
            app_root=args.app_root,
            output_root=args.output_root,
            case_id_pattern=args.case_pattern,
            run_prefix=args.run_prefix,
            package=args.package,
            serial=args.serial,
            device_label=args.device_label,
            base_url=args.base_url,
            browser=args.browser,
            headless=not args.headed,
            viewport=args.viewport,
            dry_run=args.dry_run,
        )
    except ProjectError as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 2
    state = "dry-run" if args.dry_run else "initialized"
    print(f"{state} {config_path} id={args.project_id}")
    return 0


__all__ = ["PROJECT_ID_RE", "build_parser", "main", "scaffold_project"]
