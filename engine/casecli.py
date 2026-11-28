"""Verbos `cases` del CLI: alta, importacion, consulta, validacion y compilacion."""

from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from pathlib import Path

from engine import casemodel
from engine import compiler
from engine import registry
from engine import validate


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="qa-engine cases",
        description="Ciclo de vida de casos declarativos: alta, importacion, validacion y compilacion.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    listing = sub.add_parser("list", help="Lista casos por modulo, estado o texto")
    listing.add_argument("--module", default="")
    listing.add_argument("--state", default="")
    listing.add_argument("--search", default="")
    listing.add_argument("--results", default="", help="results.json alternativo para el ultimo resultado")

    show = sub.add_parser("show", help="Muestra un caso por identificador")
    show.add_argument("case_id")
    show.add_argument("--results", default="")

    new = sub.add_parser("new", help="Crea un modelo esqueleto y lo registra en el plan")
    new.add_argument("case_id")
    new.add_argument("--module", required=True)
    new.add_argument("--title", required=True)
    new.add_argument("--jira-parent", default="")
    new.add_argument("--priority", choices=casemodel.PRIORITIES, default="media")
    new.add_argument("--no-plan", action="store_true", help="No registra el id en plan.json")
    new.add_argument("--dry-run", action="store_true")

    bulk = sub.add_parser("import", help="Alta masiva de esqueletos por IDs o CSV")
    bulk.add_argument("--ids", default="", help="Identificadores separados por coma")
    bulk.add_argument("--module", default="")
    bulk.add_argument("--csv", default="", help="CSV con id,title,module,parent,status")
    bulk.add_argument("--jira-parent", default="")
    bulk.add_argument("--priority", choices=casemodel.PRIORITIES, default="media")
    bulk.add_argument("--no-plan", action="store_true")
    bulk.add_argument("--dry-run", action="store_true")

    check = sub.add_parser("validate", help="Valida modelos, plan y artefactos generados")
    check.add_argument("--strict", action="store_true", help="Las advertencias tambien fallan")
    check.add_argument("--results", default="")

    compile_parser = sub.add_parser("compile", help="Compila modelos a YAML de Maestro")
    compile_parser.add_argument("--check", action="store_true", help="Compara sin escribir")
    compile_parser.add_argument("--case", default="", help="IDs separados por coma")
    compile_parser.add_argument("--register", action="store_true", help="Anade al plan los casos no indexados")
    compile_parser.add_argument("--no-plan", action="store_true", help="No modifica plan.json")
    compile_parser.add_argument("--dry-run", action="store_true")
    return parser


def _fail(message: str) -> int:
    print(f"ERROR: {message}", file=sys.stderr)
    return 2


def _results_path(value: str, project) -> list[Path] | None:
    if not value:
        return None
    path = Path(value).expanduser()
    if not path.is_absolute():
        path = project.root / path
    return [path]


def _print_issue(issue: casemodel.Issue) -> None:
    print(issue.format())


def _known_ids(project) -> set[str]:
    ids: set[str] = set()
    try:
        plan = json.loads(project.plan_path.read_text(encoding="utf-8"))
        for case in plan.get("cases") or []:
            if case.get("id"):
                ids.add(str(case["id"]))
    except (OSError, json.JSONDecodeError):
        pass
    models, _ = casemodel.load_models(project)
    ids.update(model.id for model in models if model.id)
    if project.cases_dir.is_dir():
        ids.update(path.stem for path in project.cases_dir.rglob("*.yaml"))
    return ids


def _plan_entries(project) -> dict[str, dict]:
    try:
        plan = json.loads(project.plan_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return {
        str(case["id"]): case
        for case in plan.get("cases") or []
        if isinstance(case, dict) and case.get("id")
    }


def _model_ids(project) -> set[str]:
    models, _ = casemodel.load_models(project)
    return {model.id for model in models if model.id}


def _yaml_ids(project) -> set[str]:
    if not project.cases_dir.is_dir():
        return set()
    return {path.stem for path in project.cases_dir.rglob("*.yaml")}


def _can_convert(project, case_id: str, plan: dict[str, dict]) -> bool:
    """Un caso manual o no implementado sin modelo ni YAML puede convertirse."""
    entry = plan.get(case_id)
    if entry is None or entry.get("automation") not in ("manual", "not_implemented"):
        return False
    return case_id not in _model_ids(project) and case_id not in _yaml_ids(project)


def _write_plan(project, data: dict) -> None:
    temporary = project.plan_path.with_suffix(".json.tmp")
    temporary.write_text(
        json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    temporary.replace(project.plan_path)


def _plan_entry(
    project, case_id: str, title: str, module: str, parent: str, status: str
) -> dict:
    path = project.case_model_dir / module / f"{case_id}.yaml"
    try:
        model_rel = path.resolve().relative_to(project.root).as_posix()
    except ValueError:
        model_rel = str(path)
    automation = "manual" if status == "manual" else "not_implemented"
    entry = {
        "id": case_id,
        "title": title,
        "module": module,
        "automation": automation,
        "source": "model",
        "model": model_rel,
    }
    if parent:
        entry["jira"] = {"key": case_id, "parent": parent}
    return entry


def _validate_new(project, case_id: str, module: str, title: str) -> str:
    if re.fullmatch(project.case_id_pattern, case_id) is None:
        return f"el id {case_id!r} no cumple el patron {project.case_id_pattern!r}"
    if module not in project.modules:
        return f"el modulo {module!r} no esta declarado en project.json"
    if not title.strip():
        return "el titulo no puede estar vacio"
    return ""


def _create_cases(project, rows: list[dict], no_plan: bool, dry_run: bool) -> int:
    known = _known_ids(project)
    plan_entries = _plan_entries(project)
    seen: set[str] = set()
    errors: list[str] = []
    for row in rows:
        case_id = row["id"]
        problem = _validate_new(project, case_id, row["module"], row["title"])
        if problem:
            errors.append(f"{case_id}: {problem}")
            continue
        if case_id in seen:
            errors.append(f"{case_id}: repetido en la entrada")
            continue
        if case_id in known and not _can_convert(project, case_id, plan_entries):
            errors.append(f"{case_id}: ya existe en el proyecto")
            continue
        seen.add(case_id)
    if errors:
        for message in errors:
            print(f"ERROR: {message}", file=sys.stderr)
        return 2
    plan_data = None
    if not no_plan:
        plan_data = json.loads(project.plan_path.read_text(encoding="utf-8"))
    for row in rows:
        target = project.case_model_dir / row["module"] / f"{row['id']}.yaml"
        text = casemodel.skeleton_text(
            row["id"],
            row["title"],
            row["module"],
            parent=row.get("parent", ""),
            priority=row.get("priority", "media"),
            status=row.get("status", "not_implemented"),
        )
        print(f"{'dry-run' if dry_run else 'created'} {target} id={row['id']}")
        if dry_run:
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
        if plan_data is not None:
            entry = _plan_entry(
                project,
                row["id"],
                row["title"],
                row["module"],
                row.get("parent", ""),
                row.get("status", "not_implemented"),
            )
            index = next(
                (
                    position
                    for position, case in enumerate(plan_data["cases"])
                    if str(case.get("id")) == row["id"]
                ),
                None,
            )
            if index is None:
                plan_data["cases"].append(entry)
            else:
                plan_data["cases"][index] = entry
    if plan_data is not None and not dry_run:
        _write_plan(project, plan_data)
        print(f"plan updated={len(rows)} path={project.plan_path}")
    elif no_plan:
        print("plan skipped=--no-plan")
    return 0


def run_list(project, args: argparse.Namespace) -> int:
    inventory = registry.collect(project, results=_results_path(args.results, project))
    rows = inventory.entries
    if args.module:
        rows = [row for row in rows if row.module.lower() == args.module.lower()]
    if args.state:
        rows = [row for row in rows if row.state.lower() == args.state.lower()]
    if args.search:
        needle = args.search.lower()
        rows = [
            row
            for row in rows
            if needle in row.id.lower()
            or needle in row.title.lower()
            or needle in row.module.lower()
            or needle in row.jira_key.lower()
            or needle in row.jira_parent.lower()
        ]
    print(f"{'ID':10s} {'MODULE':14s} {'STATE':16s} {'SOURCE':7s} {'LAST':9s} {'DUR':>7s}  TITLE")
    for row in rows:
        print(
            f"{row.id:10s} {row.module:14s} {row.state:16s} {row.source:7s} "
            f"{row.last_status or '-':9s} {row.last_duration_s:7.1f}  {row.title}"
        )
    print(f"# total={len(rows)} errores={len(inventory.errors)}")
    for issue in inventory.errors:
        _print_issue(issue)
    return 1 if inventory.errors else 0


def run_show(project, args: argparse.Namespace) -> int:
    inventory = registry.collect(project, results=_results_path(args.results, project))
    entry = next((row for row in inventory.entries if row.id.upper() == args.case_id.upper()), None)
    if entry is None:
        return _fail(f"el caso {args.case_id} no existe en el proyecto")
    print(f"id={entry.id}")
    print(f"title={entry.title}")
    print(f"module={entry.module}")
    print(f"state={entry.state}")
    print(f"source={entry.source}")
    print(f"in_plan={entry.in_plan}")
    print(f"priority={entry.priority or '-'}")
    print(f"jira_key={entry.jira_key}")
    print(f"jira_parent={entry.jira_parent or '-'}")
    print(f"reason={entry.reason or '-'}")
    print(f"model={entry.model_path or '-'}")
    print(f"yaml={entry.yaml_path or '-'}")
    print(f"last_status={entry.last_status or '-'}")
    print(f"last_duration_s={entry.last_duration_s}")
    print(f"last_run={entry.last_run_id or '-'}")
    if entry.model_path:
        model, issues = casemodel.load_model(project.root / entry.model_path)
        if model is not None:
            for index, step in enumerate(model.steps):
                print(f"step[{index}]={_describe_step(step)}")
            for index, name in enumerate(model.teardown):
                print(f"teardown[{index}]={name}")
            for issue in issues:
                _print_issue(issue)
    return 0


def _describe_step(step) -> str:
    if not isinstance(step, dict) or len(step) != 1:
        return str(step)
    action, body = next(iter(step.items()))
    if isinstance(body, dict):
        details = " ".join(
            f"{key}={value}" for key, value in body.items() if key not in ("allowText", "reason")
        )
        return f"{action} {details}".strip()
    return f"{action} {body}".strip()


def run_new(project, args: argparse.Namespace) -> int:
    row = {
        "id": args.case_id.strip(),
        "title": args.title.strip(),
        "module": args.module.strip(),
        "parent": args.jira_parent.strip(),
        "priority": args.priority,
        "status": "not_implemented",
    }
    return _create_cases(project, [row], args.no_plan, args.dry_run)


def _read_csv(path: Path, default_parent: str, default_priority: str) -> tuple[list[dict], list[str]]:
    rows: list[dict] = []
    errors: list[str] = []
    if not path.is_file():
        return rows, [f"no existe el CSV: {path}"]
    with path.open("r", encoding="utf-8", newline="") as handle:
        reader = csv.reader(handle)
        try:
            header = next(reader)
        except StopIteration:
            return rows, ["el CSV esta vacio"]
        header = [name.lstrip("\ufeff").strip() for name in header]
        headers = set(header)
        missing = {"id", "title", "module"} - headers
        if missing:
            return rows, [f"el CSV no declara las columnas: {', '.join(sorted(missing))}"]
        unknown = headers - {"id", "title", "module", "parent", "status", "priority"}
        if unknown:
            errors.append(f"columnas ignoradas: {', '.join(sorted(unknown))}")
        position = {name: index for index, name in enumerate(header)}
        for number, raw in enumerate(reader, start=2):
            def value(name: str) -> str:
                index = position.get(name)
                if index is None or index >= len(raw):
                    return ""
                return (raw[index] or "").strip()

            case_id = value("id")
            if not case_id:
                errors.append(f"fila {number}: id vacio")
                continue
            status = value("status") or "not_implemented"
            if status not in ("not_implemented", "manual", "deprecated"):
                errors.append(f"fila {number}: estado no admitido {status!r}")
                continue
            priority = value("priority") or default_priority
            rows.append(
                {
                    "id": case_id,
                    "title": value("title") or case_id,
                    "module": value("module"),
                    "parent": value("parent") or default_parent,
                    "priority": priority,
                    "status": status,
                }
            )
    return rows, errors


def run_import(project, args: argparse.Namespace) -> int:
    rows: list[dict] = []
    problems: list[str] = []
    if args.ids:
        if not args.module:
            return _fail("--ids exige --module")
        for item in args.ids.split(","):
            case_id = item.strip()
            if not case_id:
                continue
            rows.append(
                {
                    "id": case_id,
                    "title": case_id,
                    "module": args.module.strip(),
                    "parent": args.jira_parent.strip(),
                    "priority": args.priority,
                    "status": "not_implemented",
                }
            )
    if args.csv:
        csv_rows, csv_errors = _read_csv(
            Path(args.csv).expanduser(), args.jira_parent.strip(), args.priority
        )
        rows.extend(csv_rows)
        problems.extend(csv_errors)
    if not args.ids and not args.csv:
        return _fail("indique --ids o --csv")
    if problems:
        for message in problems:
            print(f"ERROR: {message}", file=sys.stderr)
        return 2
    for row in rows:
        if not row["module"]:
            print(f"ERROR: {row['id']}: falta el modulo", file=sys.stderr)
            return 2
        if row["priority"] not in casemodel.PRIORITIES:
            print(f"ERROR: {row['id']}: prioridad desconocida {row['priority']!r}", file=sys.stderr)
            return 2
    return _create_cases(project, rows, args.no_plan, args.dry_run)


def run_validate(project, args: argparse.Namespace) -> int:
    issues, skipped = validate.collect_status(
        project, results=_results_path(args.results, project)
    )
    for issue in issues:
        _print_issue(issue)
    for row in skipped:
        print(f"omitido {row['id']} {row['state']}: {row['reason']}")
    errors, warnings = validate.summarize(issues)
    print(f"errores={errors} advertencias={warnings} omitidos={len(skipped)}")
    return validate.exit_code(issues, args.strict)


def _selected(args: argparse.Namespace) -> set[str] | None:
    values = {item.strip().upper() for item in args.case.split(",") if item.strip()}
    return values or None


def run_compile(project, args: argparse.Namespace) -> int:
    selected = _selected(args)
    if args.check:
        results, issues = compiler.check_models(project, selected=selected)
    else:
        results, issues = compiler.compile_models(
            project,
            selected=selected,
            register=args.register,
            dry_run=args.dry_run,
            update_plan=not args.no_plan,
        )
    for result in results:
        target = result.path
        try:
            target = target.relative_to(project.root)
        except ValueError:
            pass
        label = str(target) if result.status != "skipped" or result.model is not None else "-"
        line = f"{result.identifier:10s} {result.status:10s} {label}"
        if result.reason:
            line = f"{line}  reason={result.reason}"
        print(line)
    unknown = [issue for issue in issues if issue.rule == "case-unknown"]
    for issue in issues:
        if issue.severity == "error":
            _print_issue(issue)
    if unknown:
        ids = ", ".join(sorted({issue.case_id for issue in unknown if issue.case_id}))
        print(f"ERROR: no existe ningun modelo ni caso para {ids}", file=sys.stderr)
        return 2
    if selected is not None and not results:
        print(f"ERROR: no existe ningun modelo para {', '.join(sorted(selected))}", file=sys.stderr)
        return 2
    errors = [issue for issue in issues if issue.severity == "error"]
    if args.check:
        diverged = any(
            result.status in ("stale", "missing", "invalid")
            for result in results
            if result.model is not None and result.model.state == "implemented"
        )
        ok = sum(1 for result in results if result.status == "ok")
        skipped = sum(1 for result in results if result.status == "skipped")
        print(
            f"check=1 modelos={len(results)} ok={ok} skipped={skipped} "
            f"divergentes={sum(1 for result in results if result.status in ('stale', 'missing', 'invalid'))}"
        )
        if errors:
            return 2
        return 1 if diverged else 0
    written = sum(1 for result in results if result.status in ("missing", "stale"))
    ok = sum(1 for result in results if result.status == "ok")
    skipped = sum(1 for result in results if result.status == "skipped")
    invalid = sum(1 for result in results if result.status == "invalid")
    print(
        f"dry_run={1 if args.dry_run else 0} modelos={len(results)} escritos={0 if args.dry_run else written} "
        f"sin_cambios={ok} omitidos={skipped} invalidos={invalid}"
    )
    if errors:
        return 2
    return 0


HANDLERS = {
    "list": run_list,
    "show": run_show,
    "new": run_new,
    "import": run_import,
    "validate": run_validate,
    "compile": run_compile,
}


def main(project, argv: list[str]) -> int:
    args = build_parser().parse_args(argv)
    return HANDLERS[args.command](project, args)


__all__ = ["build_parser", "main"]
