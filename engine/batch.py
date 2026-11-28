"""Ejecucion por lote o por caso y atribucion del reporte JUnit."""

from __future__ import annotations

import argparse
import re
import shutil
import xml.etree.ElementTree as ET
from pathlib import Path

from engine import device
from engine import project as project_module
from engine.plan import resolve_flow


def parse_junit(paths: list[Path]) -> list[dict]:
    """Extrae los testcase de uno o varios reportes JUnit de Maestro."""
    results: list[dict] = []
    for path in paths:
        if not path.exists():
            continue
        try:
            tree = ET.parse(path)
        except ET.ParseError:
            continue
        for testcase in tree.iter("testcase"):
            name = testcase.get("name", "")
            identifier = testcase.get("id", "")
            classname = testcase.get("classname", "")
            file_attribute = testcase.get("file", "") or testcase.get("filepath", "")
            failure = testcase.find("failure")
            error = testcase.find("error")
            skipped = testcase.find("skipped")
            if failure is not None or error is not None:
                status = "fail"
            elif skipped is not None:
                status = "skip"
            else:
                status = "pass"
            node = failure if failure is not None else error
            message = ""
            if node is not None:
                message = (node.get("message") or node.text or "").strip()
            duration = 0.0
            try:
                duration = float(testcase.get("time", "0") or 0)
            except ValueError:
                duration = 0.0
            results.append(
                {
                    "name": name,
                    "id": identifier,
                    "classname": classname,
                    "file": file_attribute,
                    "status": status,
                    "duration_s": round(duration, 1),
                    "message": " ".join(message.split())[:400],
                    "source": str(path),
                }
            )
    return results


def junit_report_paths(base: Path) -> list[Path]:
    if base.is_file():
        return [base]
    if not base.exists():
        return []
    return sorted(base.rglob("*.xml"))


def attribute_junit(testcases: list[dict], expected_ids: list[str], pattern: str) -> tuple[dict, list[dict]]:
    """Asocia cada testcase con un caso del plan por el patron de identificadores."""
    compiled = re.compile(pattern)
    expected = {case_id.upper(): case_id for case_id in expected_ids}
    mapped: dict[str, dict] = {}
    unattributed: list[dict] = []
    for testcase in testcases:
        haystack = " ".join(
            [
                testcase.get("id", ""),
                testcase.get("name", ""),
                testcase.get("classname", ""),
                testcase.get("file", ""),
            ]
        )
        match = compiled.search(haystack)
        if match is None:
            unattributed.append(testcase)
            continue
        case_id = expected.get(match.group(1).upper())
        if case_id is None:
            unattributed.append(testcase)
            continue
        current = mapped.get(case_id)
        if current is None or (current.get("status") == "pass" and testcase["status"] != "pass"):
            mapped[case_id] = testcase
    return mapped, unattributed


def collect_artifacts(case_dir: Path, run_dir: Path) -> list[str]:
    if not case_dir.exists():
        return []
    artifacts: list[str] = []
    for path in sorted(case_dir.rglob("*")):
        if path.is_file():
            artifacts.append(str(path.relative_to(run_dir)))
    return artifacts


def normalize_token(value: str) -> str:
    return value.lower().replace("-", "_")


def collect_case_artifacts(base: Path, run_dir: Path, case_id: str) -> list[str]:
    """Artefactos cuyo camino relativo menciona el caso (carpeta por flujo de Maestro)."""
    if not base.exists():
        return []
    token = normalize_token(case_id)
    artifacts: list[str] = []
    for path in sorted(base.rglob("*")):
        if not path.is_file():
            continue
        relative = path.relative_to(base)
        if token in normalize_token(str(relative)):
            artifacts.append(str(path.relative_to(run_dir)))
    return artifacts


def flow_path_for(project: project_module.Project, case: dict, workspace: dict | None) -> Path:
    if workspace is not None:
        candidate = workspace.get("paths", {}).get(case["id"])
        if candidate:
            return Path(candidate)
    return resolve_flow(project, case["flow"])


def case_timeout(args: argparse.Namespace) -> float:
    return float(args.case_timeout)


def run_single_case(
    project: project_module.Project,
    maestro: str,
    serial: str,
    case: dict,
    args: argparse.Namespace,
    raw_dir: Path,
    workspace: dict | None,
    run_id: str,
    attempts: int | None = None,
    directory: Path | None = None,
) -> dict:
    """Ejecuta un caso con reintentos y devuelve su resultado."""
    case_id = case["id"]
    flow_path = flow_path_for(project, case, workspace)
    case_dir = (directory or (raw_dir / case_id))
    max_attempts = max(1, attempts if attempts is not None else args.attempts)
    attempts_log: list[dict] = []
    total_duration = 0.0
    success = False
    last_failure: dict = {}
    last_command: list[str] = []
    env = device.maestro_env(project)

    if not flow_path.exists():
        return {
            "status": "fail",
            "duration_s": 0.0,
            "attempt_count": 0,
            "attempts": [],
            "artifacts": [],
            "failure": {"step": "preparacion", "message": f"Flujo no encontrado: {flow_path}"},
        }

    for attempt in range(1, max_attempts + 1):
        command = [
            maestro,
            "test",
            *device.maestro_target_flags(project, serial),
            "--test-output-dir",
            str(case_dir),
            "--debug-output",
            str(case_dir / "debug"),
            "--flatten-debug-output",
            "--format",
            "junit",
            "--output",
            str(case_dir / "junit.xml"),
        ]
        for key, value in sorted((case.get("env") or {}).items()):
            command.extend(["-e", f"{key}={value}"])
        command.append(str(flow_path))

        code, output, duration = device.run_command(
            command, cwd=project.suite_root, timeout=case_timeout(args), env=env
        )
        total_duration += duration
        case_dir.mkdir(parents=True, exist_ok=True)
        (case_dir / "maestro.log").write_text(output, encoding="utf-8")
        last_command = command

        if code == 0:
            attempts_log.append(
                {"attempt": attempt, "run_id": run_id, "status": "pass", "duration_s": round(duration, 1)}
            )
            success = True
            break

        last_failure = classify_failure(output)
        attempts_log.append(
            {
                "attempt": attempt,
                "run_id": run_id,
                "status": "fail",
                "duration_s": round(duration, 1),
                "failure": last_failure,
            }
        )
        if attempt < max_attempts:
            failure_dir = raw_dir / "failures" / f"{case_id}-attempt-{attempt}"
            failure_dir.parent.mkdir(parents=True, exist_ok=True)
            if failure_dir.exists():
                shutil.rmtree(failure_dir)
            if case_dir.exists():
                shutil.move(str(case_dir), str(failure_dir))

    artifacts = collect_artifacts(case_dir, raw_dir.parent) if case_dir.exists() else []
    if success:
        status = "pass" if len(attempts_log) == 1 else "pass_flaky"
        outcome = {
            "status": status,
            "duration_s": round(total_duration, 1),
            "attempt_count": len(attempts_log),
            "attempts": attempts_log,
            "artifacts": artifacts,
            "command": " ".join(last_command),
        }
        if status == "pass_flaky":
            outcome["flaky_reason"] = last_failure.get("message", "")
            outcome["failed_attempts"] = [item for item in attempts_log if item.get("status") == "fail"]
        return outcome
    return {
        "status": "fail",
        "duration_s": round(total_duration, 1),
        "attempt_count": len(attempts_log),
        "attempts": attempts_log,
        "artifacts": artifacts,
        "failure": last_failure,
        "command": " ".join(last_command),
        "exit_code": 1,
    }


FAILURE_STEP_MARKERS = ("Tap on", "Assert", "Launch", "Run flow")


def classify_failure(output: str) -> dict:
    lines = [line.rstrip() for line in output.splitlines()]
    step = ""
    message = ""
    for index, line in enumerate(lines):
        if "FAILED" in line and any(marker in line for marker in FAILURE_STEP_MARKERS):
            step = line.strip()
            for next_line in lines[index + 1 : index + 8]:
                candidate = next_line.strip()
                if candidate and not candidate.startswith("="):
                    message = candidate
                    break
            break
    if not message:
        for line in lines:
            stripped = line.strip()
            if stripped.startswith("[Failed]"):
                match = re.search(r"\((.*)\)\s*$", stripped)
                if match:
                    message = match.group(1)
                    break
            if stripped.startswith("Element not found") or stripped.startswith("Assertion is false"):
                message = stripped
                break
    return {"step": step, "message": message}


def group_by_module(cases: list[dict]) -> dict[str, list[dict]]:
    groups: dict[str, list[dict]] = {}
    for case in cases:
        groups.setdefault(case["module"], []).append(case)
    return groups


def module_timeout(args: argparse.Namespace, count: int) -> float:
    if getattr(args, "module_timeout", 0):
        return float(args.module_timeout)
    return float(args.case_timeout) * max(1, count)


def run_batch_module(
    project: project_module.Project,
    maestro: str,
    serial: str,
    module: str,
    cases: list[dict],
    args: argparse.Namespace,
    raw_dir: Path,
    workspace: dict | None,
    run_id: str,
) -> dict:
    """Un proceso Maestro por modulo con reporte JUnit atribuido por caso."""
    module_dir = raw_dir / f"batch-{module}"
    if module_dir.exists():
        shutil.rmtree(module_dir)
    module_dir.mkdir(parents=True, exist_ok=True)
    junit_path = module_dir / "junit.xml"
    target = (
        Path(workspace["paths"][cases[0]["id"]]).parent
        if workspace
        else project.cases_dir / module
    )
    timeout = module_timeout(args, len(cases))
    command = [
        maestro,
        "test",
        *device.maestro_target_flags(project, serial),
        "--test-output-dir",
        str(module_dir),
        "--debug-output",
        str(module_dir / "debug"),
        "--format",
        "junit",
        "--output",
        str(junit_path),
        str(target),
    ]
    print(f"    maestro test batch ({len(cases)} casos, timeout {timeout:.0f}s)")
    code, output, duration = device.run_command(
        command, cwd=project.suite_root, timeout=timeout, env=device.maestro_env(project)
    )
    (module_dir / "maestro.log").write_text(output, encoding="utf-8")

    testcases = parse_junit(junit_report_paths(junit_path))
    mapped, unattributed = attribute_junit(
        testcases, [case["id"] for case in cases], project.case_id_pattern
    )

    outcomes: dict[str, dict] = {}
    for case in cases:
        case_id = case["id"]
        artifacts = collect_case_artifacts(module_dir, raw_dir.parent, case_id)
        testcase = mapped.get(case_id)
        if testcase is None:
            outcomes[case_id] = {
                "status": "error_infra",
                "duration_s": 0.0,
                "attempt_count": 1,
                "attempts": [
                    {
                        "attempt": 1,
                        "run_id": run_id,
                        "status": "error_infra",
                        "duration_s": round(duration, 1),
                        "failure": {
                            "step": "batch",
                            "message": "Sin resultado atribuible en el XML JUnit del modulo",
                        },
                    }
                ],
                "artifacts": artifacts,
                "failure": {
                    "step": "batch",
                    "message": (
                        "El XML JUnit del modulo no contiene un testcase atribuible al caso. "
                        f"exit_code={code}, testcases={len(testcases)}, no_atribuidos={len(unattributed)}"
                    ),
                },
                "log": str((module_dir / "maestro.log").relative_to(raw_dir.parent)),
                "exit_code": code,
            }
            continue
        failure = {}
        if testcase["status"] != "pass":
            failure = {
                "step": f"batch:{module}",
                "message": testcase.get("message", "") or "Fallo reportado por JUnit",
            }
        status = {"fail": "fail", "skip": "error_infra"}.get(testcase["status"], "pass")
        outcome = {
            "status": status,
            "duration_s": testcase.get("duration_s", 0.0),
            "attempt_count": 1,
            "attempts": [
                {
                    "attempt": 1,
                    "run_id": run_id,
                    "status": status,
                    "duration_s": testcase.get("duration_s", 0.0),
                }
            ],
            "artifacts": artifacts,
            "command": " ".join(command),
        }
        if failure:
            outcome["failure"] = failure
            outcome["attempts"][0]["failure"] = failure
        if status == "error_infra":
            outcome["failure"] = {
                "step": f"batch:{module}",
                "message": "Testcase omitido en el XML JUnit del modulo",
            }
            outcome["log"] = str((module_dir / "maestro.log").relative_to(raw_dir.parent))
        outcomes[case_id] = outcome
    if unattributed:
        print(f"    testcases no atribuidos: {len(unattributed)}")
    return outcomes


def merge_retry(outcome: dict, retry: dict) -> dict:
    attempts = outcome.get("attempts", []) + retry.get("attempts", [])
    for index, item in enumerate(attempts, start=1):
        item["attempt"] = index
    merged = dict(outcome)
    merged["attempts"] = attempts
    merged["duration_s"] = round(
        (outcome.get("duration_s") or 0.0) + (retry.get("duration_s") or 0.0), 1
    )
    merged["attempt_count"] = len(attempts)
    merged["artifacts"] = outcome.get("artifacts", []) + retry.get("artifacts", [])
    if retry["status"] == "pass":
        merged["status"] = "pass_flaky"
        merged["flaky_reason"] = outcome.get("failure", {}).get("message", "")
        merged["failed_attempts"] = [item for item in attempts if item.get("status") != "pass"]
        merged.pop("failure", None)
    else:
        merged["status"] = retry["status"]
        merged["failure"] = retry.get("failure", {})
    return merged


def execute_cases(
    project: project_module.Project,
    maestro: str,
    serial: str,
    args: argparse.Namespace,
    cases: list[dict],
    raw_dir: Path,
    workspace: dict | None,
    run_id: str,
) -> list[dict]:
    auto_cases = [case for case in cases if case["automation"] == "auto"]
    outcomes: dict[str, dict] = {}
    if args.batch:
        groups = group_by_module(auto_cases)
        total = len(groups)
        for index, (module, group) in enumerate(groups.items(), start=1):
            print(f"[{index}/{total}] batch {module} ({len(group)} casos)")
            outcomes.update(
                run_batch_module(project, maestro, serial, module, group, args, raw_dir, workspace, run_id)
            )
            for case in group:
                outcome = outcomes.get(case["id"], {})
                print(
                    f"    {case['id']} {outcome.get('status', 'sin resultado')} "
                    f"({outcome.get('duration_s', 0.0):.1f}s)"
                )
        if args.attempts > 1:
            retry_root = raw_dir / "retries"
            for case in auto_cases:
                outcome = outcomes.get(case["id"], {})
                if outcome.get("status") != "fail":
                    continue
                print(f"    reintento individual {case['id']} ({args.attempts - 1} intentos max.)")
                retry = run_single_case(
                    project,
                    maestro,
                    serial,
                    case,
                    args,
                    raw_dir,
                    workspace,
                    run_id,
                    attempts=args.attempts - 1,
                    directory=retry_root / case["id"],
                )
                outcomes[case["id"]] = merge_retry(outcome, retry)
    else:
        total = len(auto_cases)
        for index, case in enumerate(auto_cases, start=1):
            print(f"[{index}/{total}] {case['id']} — {case['title']}")
            outcome = run_single_case(
                project, maestro, serial, case, args, raw_dir, workspace, run_id
            )
            outcomes[case["id"]] = outcome
            print(f"    {outcome['status']} ({outcome.get('duration_s', 0.0):.1f}s)")

    records: list[dict] = []
    for case in cases:
        if case["automation"] != "auto":
            records.append(static_record(case))
            continue
        record = base_record(case)
        outcome = outcomes.get(case["id"])
        if outcome is None:
            record.update(
                {
                    "status": "error_infra",
                    "duration_s": 0.0,
                    "attempt_count": 0,
                    "attempts": [],
                    "artifacts": [],
                    "failure": {"step": "seleccion", "message": "Caso sin resultado (no ejecutado)"},
                }
            )
        else:
            record.update(outcome)
        records.append(record)
    return records


def static_record(case: dict) -> dict:
    status = "not_implemented" if case["automation"] == "not_implemented" else "manual"
    return {
        "id": case["id"],
        "title": case["title"],
        "module": case["module"],
        "automation": case["automation"],
        "note": case.get("note", ""),
        "status": status,
        "reason": case.get("reason", ""),
        "evidence": case.get("evidence", []),
        "attempt_count": 0,
        "attempts": [],
        "artifacts": case.get("evidence", []),
    }


def base_record(case: dict) -> dict:
    return {
        "id": case["id"],
        "title": case["title"],
        "module": case["module"],
        "automation": case["automation"],
        "note": case.get("note", ""),
    }


__all__ = [
    "attribute_junit",
    "base_record",
    "classify_failure",
    "collect_artifacts",
    "collect_case_artifacts",
    "execute_cases",
    "flow_path_for",
    "group_by_module",
    "junit_report_paths",
    "merge_retry",
    "module_timeout",
    "parse_junit",
    "run_batch_module",
    "run_single_case",
    "static_record",
]
