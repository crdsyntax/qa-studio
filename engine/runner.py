"""Orquestacion de la corrida completa sobre uno o varios dispositivos."""

from __future__ import annotations

import argparse
import json
import multiprocessing
import re
import shutil
import sys
import time
from datetime import datetime
from pathlib import Path

from engine import RunnerError, SessionError
from engine import batch
from engine import device
from engine import deviceinfo
from engine import plan as plan_module
from engine import project as project_module
from engine import report
from engine import workspace as workspace_module

SCREENSHOT_MODES = ("on-fail", "always", "never")


def device_slug(serial: str) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "_", serial).strip("_") or "device"


def session_descriptor(project: project_module.Project) -> dict:
    if project.session_flow is None:
        return {"status": "skipped", "flow": ""}
    try:
        flow = str(project.session_flow.relative_to(project.suite_root))
    except ValueError:
        flow = str(project.session_flow)
    return {"status": "authenticated", "flow": flow}


def session_flow_for_workspace(
    project: project_module.Project, workspace: dict | None
) -> Path | None:
    """Ubica el flujo de sesion dentro del arbol temporal si fue copiado."""
    if workspace is None or project.session_flow is None:
        return None
    try:
        relative = project.session_flow.relative_to(project.flows_dir)
    except ValueError:
        return None
    candidate = Path(workspace["flows_root"]) / relative
    return candidate if candidate.is_file() else None


def run_suite(
    project: project_module.Project,
    maestro: str,
    args: argparse.Namespace,
    cases: list[dict],
    base_dir: Path,
    serial: str,
) -> dict:
    """Ejecuta la seleccion en un destino y devuelve el bloque de resultados."""
    base_dir.mkdir(parents=True, exist_ok=True)
    raw_dir = base_dir / "raw"
    raw_dir.mkdir(parents=True, exist_ok=True)
    started = time.monotonic()
    device_info = device.probe_target(project, serial=serial)
    device_info["target"] = project.target_id
    if project.platform == "android":
        screen = deviceinfo.screen_env_for(project, serial)
    else:
        screen = {"env": {}, "source": "target", "warnings": []}
    cases = deviceinfo.merge_env(cases, screen["env"])

    setup: dict = {
        "applied": [],
        "errors": [],
        "previous": {},
        "duration_s": 0.0,
        "skipped": True,
    }
    if project.platform == "android" and not args.no_device_setup and project.device_setup:
        setup = device.prepare_device(project, serial)
        setup["skipped"] = False
    try:
        workspace = None
        workspace_stats: dict = {}
        if project.platform != "android" or args.batch or args.screenshots != "always":
            workspace = workspace_module.build_workspace(
                project,
                base_dir / ".workspace",
                cases,
                screenshots=args.screenshots,
                step_timeout_ms=args.step_timeout,
            )
            workspace_stats = {key: value for key, value in workspace.items() if key != "paths"}

        session = session_descriptor(project)
        session_path = session_flow_for_workspace(project, workspace)
        session_timeout = max(batch.case_timeout(args), 120)
        if project.platform != "web" or session_path is None:
            session_ok, session_output = device.run_session_check(
                project, maestro, serial, raw_dir, session_timeout
            )
        else:
            session_ok, session_output = device.run_session_check(
                project, maestro, serial, raw_dir, session_timeout, flow_path=session_path
            )
        if not session_ok:
            detail = (
                " Se detecto la pantalla de inicio de sesion."
                if "Iniciar sesion" in session_output
                else ""
            )
            action = (
                "Abra la app en el dispositivo, inicie sesion y vuelva a ejecutar."
                if project.platform == "android"
                else "Inicie sesion en el navegador y vuelva a ejecutar."
            )
            raise SessionError(
                "La app no esta en sesion: el flujo de verificacion no encontro la pantalla "
                f"principal autenticada de {project.name}."
                + detail
                + " Accion: "
                + action
                + f" Log: {raw_dir / 'session.log'}"
            )
        records = batch.execute_cases(
            project,
            maestro,
            serial,
            args,
            cases,
            raw_dir,
            workspace,
            getattr(args, "run_id", f"{project.run_prefix}-run"),
        )
        shutil.rmtree(base_dir / ".workspace", ignore_errors=True)
    finally:
        setup["restore_errors"] = [] if setup.get("skipped") else device.restore_device(
            project, serial, setup
        )

    elapsed = time.monotonic() - started
    return {
        "device": device_info,
        "records": records,
        "session": session,
        "setup": setup,
        "workspace": workspace_stats,
        "device_screen": {
            "source": screen.get("source", "none"),
            "keys": sorted(screen.get("env", {})),
            "warnings": screen.get("warnings", []),
        },
        "timings": {
            "total_s": round(elapsed, 1),
            "setup_s": round(setup.get("duration_s", 0.0), 1),
        },
    }


def device_worker(payload: dict) -> None:
    serial = payload["serial"]
    base_dir = Path(payload["base_dir"])
    args = payload["args"]
    base_dir.mkdir(parents=True, exist_ok=True)
    try:
        result = run_suite(
            payload["project"],
            payload["maestro"],
            args,
            payload["cases"],
            base_dir,
            serial,
        )
        payload_out = {"ok": True, "serial": serial, "result": result}
    except RunnerError as error:
        payload_out = {"ok": False, "serial": serial, "error": str(error)}
    (base_dir / "partial.json").write_text(
        json.dumps(payload_out, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def split_for_devices(cases: list[dict], serials: list[str], batch_mode: bool) -> dict[str, list[dict]]:
    assignment: dict[str, list[dict]] = {serial: [] for serial in serials}
    if batch_mode:
        groups = list(batch.group_by_module(cases).items())
        for index, (_module, group) in enumerate(groups):
            assignment[serials[index % len(serials)]].extend(group)
    else:
        for index, case in enumerate(cases):
            assignment[serials[index % len(serials)]].append(case)
    for serial in serials:
        assignment[serial].sort(key=lambda case: cases.index(case))
    return {serial: group for serial, group in assignment.items() if group}


def assemble_result(
    run_id: str,
    args: argparse.Namespace,
    selection: dict,
    blocks: list[dict],
    started_at: str,
    maestro_bin_version: str,
    exit_code: int,
    records: list[dict] | None = None,
) -> dict:
    if records is None:
        records = complete_records(
            [record for block in blocks for record in block["records"]], selection
        )
    summary = report.summarize_records(records)
    summary["quarantined"] = len(selection["quarantined"])
    setup_s = sum(block["timings"]["setup_s"] for block in blocks)
    total_s = sum(block["timings"]["total_s"] for block in blocks)
    primary = blocks[0]["device"]
    metrics = report.build_metrics(
        records,
        tier=selection["tier"],
        mode="batch" if args.batch else "single",
        screenshots=args.screenshots,
        setup_s=setup_s,
        total_s=total_s,
        device_setup={
            "applied": [item for block in blocks for item in block["setup"].get("applied", [])],
            "errors": [item for block in blocks for item in block["setup"].get("errors", [])],
            "restore_errors": [
                item for block in blocks for item in block["setup"].get("restore_errors", [])
            ],
            "skipped": all(block["setup"].get("skipped") for block in blocks),
            "duration_s": setup_s,
        },
        quarantined=selection["quarantined"],
    )
    metrics["run_id"] = run_id
    metrics["app_version"] = primary.get("version_name")
    metrics["maestro_version"] = maestro_bin_version
    screen_blocks = [block.get("device_screen") or {} for block in blocks]
    screen_summary = {
        "source": screen_blocks[0].get("source", "none") if screen_blocks else "none",
        "keys": sorted({key for item in screen_blocks for key in item.get("keys", [])}),
        "warnings": [warning for item in screen_blocks for warning in item.get("warnings", [])],
    }
    metrics["device_screen"] = screen_summary
    device_list = [block["device"] for block in blocks]
    metrics["device"] = {
        "platform": primary.get("platform"),
        "target": primary.get("target") or primary.get("serial"),
        "serial": primary.get("serial"),
        "model": primary.get("model"),
        "android": primary.get("android"),
        "url": primary.get("url"),
        "version_name": primary.get("version_name"),
        "version_code": primary.get("version_code"),
        "devices": [item.get("serial") for item in device_list],
    }
    metrics["platform"] = primary.get("platform")
    return {
        "run_id": run_id,
        "label": args.label,
        "started_at": started_at,
        "finished_at": report.now_utc(),
        "platform": primary.get("platform"),
        "target": primary.get("target") or primary.get("serial"),
        "url": primary.get("url"),
        "device": primary,
        "devices": [block["device"] for block in blocks],
        "app_version": primary.get("version_name"),
        "maestro_version": maestro_bin_version,
        "device_screen": screen_summary,
        "session": blocks[0]["session"],
        "tier": selection["tier"],
        "mode": "batch" if args.batch else "single",
        "screenshots": args.screenshots,
        "modules": selection["modules"],
        "selection": selection["module_detail"],
        "duration_s": metrics["durations_s"]["sum_s"],
        "summary": summary,
        "metrics": metrics,
        "cases": records,
        "quarantined_cases": [
            {
                "id": entry["id"],
                "title": entry.get("title", ""),
                "module": entry.get("module", ""),
                "automation": entry.get("automation", "auto"),
                "status": "quarantined",
                "reason": entry.get("reason", ""),
                "since": entry.get("since", ""),
                "evidence": entry.get("evidence", ""),
            }
            for entry in selection["quarantined"]
        ],
        "passed_ids": [case["id"] for case in records if case["status"] == "pass"],
        "pass_flaky_ids": [case["id"] for case in records if case["status"] == "pass_flaky"],
        "failed_ids": [case["id"] for case in records if case["status"] == "fail"],
        "error_infra_ids": [case["id"] for case in records if case["status"] == "error_infra"],
        "manual_ids": [case["id"] for case in records if case["automation"] == "manual"],
        "not_implemented_ids": [
            case["id"] for case in records if case["status"] == "not_implemented"
        ],
        "quarantined_ids": [entry["id"] for entry in selection["quarantined"]],
        "exit_code": exit_code,
    }


def complete_records(records: list[dict], selection: dict) -> list[dict]:
    """Anade casos no automaticos y marca como error_infra los no ejecutados."""
    covered = {record["id"] for record in records}
    completed = list(records)
    for case in selection.get("reported", []):
        if case["automation"] != "auto" and case["id"] not in covered:
            completed.append(batch.static_record(case))
    for case in selection.get("cases", []):
        if case["id"] in covered:
            continue
        record = batch.base_record(case)
        record.update(
            {
                "status": "error_infra",
                "duration_s": 0.0,
                "attempt_count": 0,
                "attempts": [],
                "artifacts": [],
                "failure": {
                    "step": "ejecucion",
                    "message": "El caso no se ejecuto: el dispositivo o el modulo no completo la corrida",
                },
                "log": "",
            }
        )
        completed.append(record)
    order = {case["id"]: index for index, case in enumerate(selection.get("reported", []))}
    completed.sort(key=lambda record: order.get(record["id"], len(order)))
    return completed


def print_list(selection: dict) -> None:
    quarantined = {entry["id"]: entry for entry in selection["quarantined"]}
    rows = 0
    for case in selection["reported"]:
        marker = "quarantined" if case["id"] in quarantined else case["automation"]
        print(f"{case['id']:8s} {case['module']:12s} {marker:15s} {case['title']}")
        rows += 1
    print("")
    print(
        f"# tier={selection['tier']} listados={rows} ejecutables={len(selection['cases'])} "
        f"modulos={','.join(selection['modules']) or 'ninguno'} "
        f"cuarentena={len(selection['quarantined'])}"
    )


def print_dry_run(
    project: project_module.Project, selection: dict, args: argparse.Namespace
) -> None:
    print(f"target={project.target_id or project.platform}")
    print(f"platform={project.platform}")
    if project.platform == "web":
        print(f"url={project.base_url}")
        print(f"browser={project.browser}")
        print(f"headless={str(project.headless).lower()}")
        if project.viewport:
            print(f"viewport={project.viewport}")
    print(f"tier={selection['tier']}")
    print(f"mode={'batch' if args.batch else 'single'}")
    print(f"screenshots={args.screenshots}")
    print(f"modules={','.join(selection['modules'])}")
    print(f"cases={len(selection['cases'])}")
    print(f"case_timeout_s={args.case_timeout}")
    if args.step_timeout:
        print(f"step_timeout_ms={args.step_timeout}")
    detail = selection["module_detail"]
    if detail.get("source") == "changed-since":
        print(f"changed_since={args.changed_since}")
        print(f"changed_files={detail.get('changed_files', 0)}")
        print(f"fallback={detail.get('fallback', 'modules')}")
        for prefix, count in sorted(detail.get("changed", {}).items()):
            print(f"map {prefix}={count}")
    for case in selection["cases"]:
        print(f"case {case['id']} {case['module']} {case['flow']}")
    for entry in selection["quarantined"]:
        print(f"quarantined {entry['id']} {entry.get('reason', '')}")
    groups = batch.group_by_module(
        [case for case in selection["cases"] if case["automation"] == "auto"]
    )
    target_flag = "--platform web" if project.platform == "web" else "--device <serial>"
    if args.batch:
        for module, group in groups.items():
            print(
                f"command maestro test --format junit {target_flag} cases/{module}/ "
                f"({len(group)} casos)"
            )
    else:
        for case in selection["cases"]:
            if case["automation"] == "auto":
                print(f"command maestro test {target_flag} {case['flow']}")


def lint_waits(
    project: project_module.Project, cases: list[dict], threshold_ms: int | None = None
) -> int:
    threshold = threshold_ms if threshold_ms is not None else (
        project.step_timeout_ms or project_module.DEFAULT_STEP_TIMEOUT_MS
    )
    targets: list[tuple[str, Path]] = []
    for case in cases:
        flow = plan_module.resolve_flow(project, case["flow"])
        if flow.exists():
            targets.append((case["id"], flow))
    for flow in sorted(project.flows_dir.glob("*.yaml")):
        targets.append((f"flow:{flow.name}", flow))
    issues: list[tuple[str, int, str]] = []
    for label, flow in targets:
        lines = flow.read_text(encoding="utf-8").splitlines()
        index = 0
        while index < len(lines):
            match = workspace_module.WAIT_LINE_RE.match(lines[index])
            if not match:
                index += 1
                continue
            indent = len(match.group("indent"))
            timeout_value: int | None = None
            end = index + 1
            while end < len(lines):
                raw = lines[end]
                if not raw.strip():
                    end += 1
                    continue
                current = len(raw) - len(raw.lstrip())
                if current <= indent:
                    break
                timeout_match = workspace_module.TIMEOUT_LINE_RE.match(raw)
                if timeout_match:
                    timeout_value = int(timeout_match.group("value"))
                end += 1
            if timeout_value is None:
                issues.append((label, index + 1, "sin timeout"))
            elif timeout_value > threshold:
                issues.append((label, index + 1, f"timeout={timeout_value}ms"))
            index = end
    print(f"archivos_inspeccionados={len(targets)}")
    print(f"esperas_fuera_de_umbral={len(issues)}")
    print(f"umbral_ms={threshold}")
    for label, line, detail in issues:
        print(f"{label} line={line} {detail}")
    return 0


def resolve_run_dir(project: project_module.Project, out: str, run_id: str) -> Path:
    """Resuelve --out: absoluto tal cual, relativo contra outputRoot."""
    if not out:
        return project.output_root / run_id
    candidate = Path(out).expanduser()
    if not candidate.is_absolute():
        candidate = project.output_root / candidate
    return candidate.resolve()


def execute(project: project_module.Project, args: argparse.Namespace) -> int:
    plan = plan_module.load_plan(project)
    tiers = plan_module.load_tiers(project)
    quarantine = plan_module.load_quarantine(project)
    module_map = plan_module.load_module_map(project)
    selection = plan_module.select_cases(project, plan, args, tiers, quarantine, module_map)

    if args.list:
        print_list(selection)
        return 0

    if args.lint_waits:
        return lint_waits(project, selection["cases"])

    if args.dry_run:
        print_dry_run(project, selection, args)
        return 0

    project_module.require_platform(project)

    if not selection["cases"]:
        hint = ""
        if selection["quarantined"]:
            hint = (
                " Los casos seleccionados estan en cuarentena "
                f"({project.display(project.quarantine_path)}): use --include-quarantine para ejecutarlos."
            )
        raise RunnerError("La seleccion no contiene casos automatizados ejecutables." + hint)

    if project.platform == "web":
        serials = [project.target_id or project.browser or "web"]
    else:
        raw_serials = args.devices or args.serial
        if raw_serials:
            serials = [item.strip() for item in raw_serials.split(",") if item.strip()]
        else:
            serials = [deviceinfo.resolve_active_serial(project)]
        for serial in serials:
            device.adb(project, serial, "get-state")

    maestro = device.resolve_maestro(project, args.maestro)
    version = device.maestro_version(project, maestro)

    started_at = report.now_utc()
    stamp = datetime.now().strftime("%Y%m%d-%H%M")
    run_id = f"{project.run_prefix}-{stamp}" if not args.label else f"{project.run_prefix}-{stamp}-{args.label}"
    if len(project.targets) > 1 and project.target_id:
        run_id = f"{run_id}-{project.target_id}"
    args.run_id = run_id
    run_dir = resolve_run_dir(project, args.out, run_id)
    run_dir.mkdir(parents=True, exist_ok=True)

    blocks: list[dict] = []
    exit_code = 0
    if len(serials) == 1:
        blocks.append(run_suite(project, maestro, args, selection["cases"], run_dir, serials[0]))
    else:
        assignment = split_for_devices(selection["cases"], serials, args.batch)
        context = multiprocessing.get_context("fork")
        processes = []
        for serial, group in assignment.items():
            payload = {
                "project": project,
                "serial": serial,
                "base_dir": str(run_dir / f"device-{device_slug(serial)}"),
                "args": args,
                "cases": group,
                "maestro": maestro,
            }
            process = context.Process(target=device_worker, args=(payload,), name=f"device-{serial}")
            process.start()
            processes.append((serial, process))
            print(f"dispositivo {serial}: {len(group)} casos asignados")
        for serial, process in processes:
            process.join()
            if process.exitcode != 0:
                exit_code = 2
                print(
                    f"ERROR: el proceso del dispositivo {serial} termino con codigo {process.exitcode}",
                    file=sys.stderr,
                )
        for serial in assignment:
            partial = run_dir / f"device-{device_slug(serial)}" / "partial.json"
            if not partial.exists():
                continue
            data = json.loads(partial.read_text(encoding="utf-8"))
            if data.get("ok"):
                blocks.append(data["result"])
            else:
                print(f"ERROR en {serial}: {data.get('error', 'sin detalle')}", file=sys.stderr)
        if not blocks:
            raise RunnerError("Ningun dispositivo completo la corrida.")

    records = [record for block in blocks for record in block["records"]]
    records = complete_records(records, selection)
    summary = report.summarize_records(records)
    summary["quarantined"] = len(selection["quarantined"])
    if summary["failed"]:
        exit_code = max(exit_code, 1)
    if summary["error_infra"]:
        exit_code = max(exit_code, 1)

    result = assemble_result(
        run_id, args, selection, blocks, started_at, version, exit_code, records=records
    )
    previous = report.find_previous_metrics(project, run_dir)

    (run_dir / "results.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (run_dir / "metrics.json").write_text(
        json.dumps(result["metrics"], ensure_ascii=False, indent=2), encoding="utf-8"
    )
    report.write_csv(run_dir / "resumen.csv", records)
    (run_dir / "report.md").write_text(
        report.build_report(project, result, plan_module.load_defects(project), previous),
        encoding="utf-8",
    )

    print("")
    print(
        f"Resultados: {summary['passed'] + summary['pass_flaky']}/{summary['automated']} automatizados "
        f"aprobados ({summary['pass_flaky']} inestables), {summary['failed']} fallidos, "
        f"{summary['error_infra']} errores de infraestructura, "
        f"{summary['not_implemented']} no implementados, {summary['quarantined']} en cuarentena, "
        f"{summary['manual']} manuales. Reporte: {run_dir / 'report.md'}"
    )
    print(
        f"Metricas: total={result['metrics']['total_s']}s "
        f"media={result['metrics']['durations_s']['mean_s']}s "
        f"mediana={result['metrics']['durations_s']['median_s']}s "
        f"p95={result['metrics']['durations_s']['p95_s']}s"
    )
    return exit_code
