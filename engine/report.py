"""Agregacion, metricas y publicacion de resultados."""

from __future__ import annotations

import csv
import json
import math
import statistics
from datetime import datetime, timezone
from pathlib import Path

from engine import project as project_module


def now_utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(float(value) for value in values)
    if len(ordered) == 1:
        return ordered[0]
    position = (len(ordered) - 1) * (pct / 100.0)
    lower = math.floor(position)
    upper = math.ceil(position)
    if lower == upper:
        return ordered[int(position)]
    weight = position - lower
    return ordered[lower] + (ordered[upper] - ordered[lower]) * weight


def summarize_durations(values: list[float]) -> dict:
    if not values:
        return {
            "count": 0,
            "mean_s": 0.0,
            "median_s": 0.0,
            "p95_s": 0.0,
            "min_s": 0.0,
            "max_s": 0.0,
            "sum_s": 0.0,
        }
    return {
        "count": len(values),
        "mean_s": round(statistics.fmean(values), 1),
        "median_s": round(statistics.median(values), 1),
        "p95_s": round(percentile(values, 95), 1),
        "min_s": round(min(values), 1),
        "max_s": round(max(values), 1),
        "sum_s": round(sum(values), 1),
    }


def write_csv(path: Path, records: list[dict]) -> None:
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(
            [
                "id",
                "modulo",
                "automatizacion",
                "estado",
                "duracion_s",
                "intentos",
                "evidencia",
                "motivo",
            ]
        )
        for record in records:
            evidence = record.get("evidence", "")
            if isinstance(evidence, (list, tuple)):
                evidence = "; ".join(str(item) for item in evidence)
            if not evidence:
                shots = [
                    item
                    for item in record.get("artifacts", [])
                    if "screenshot" in item.lower() and item.endswith(".png")
                ]
                if shots:
                    evidence = shots[-1]
                else:
                    pngs = [item for item in record.get("artifacts", []) if item.endswith(".png")]
                    evidence = pngs[-1] if pngs else ""
            reason = record.get("reason", "") or record.get("failure", {}).get("message", "")
            writer.writerow(
                [
                    record["id"],
                    record["module"],
                    record["automation"],
                    record["status"],
                    record.get("duration_s", ""),
                    record.get("attempt_count", ""),
                    evidence,
                    reason.replace("\n", " "),
                ]
            )


def _metrics_platform(metrics: dict) -> str:
    device = metrics.get("device") if isinstance(metrics.get("device"), dict) else {}
    return device.get("platform") or metrics.get("platform") or "android"


def _metrics_target(metrics: dict) -> str:
    device = metrics.get("device") if isinstance(metrics.get("device"), dict) else {}
    return device.get("target") or device.get("serial") or ""


def find_previous_metrics(project: project_module.Project, run_dir: Path) -> dict | None:
    candidates: list[Path] = []
    for path in project.output_root.glob(f"{project.run_glob}/metrics.json"):
        try:
            if path.resolve().parent == run_dir.resolve():
                continue
        except OSError:
            continue
        candidates.append(path)
    if not candidates:
        return None
    candidates.sort(key=lambda item: item.stat().st_mtime, reverse=True)
    same_platform: dict | None = None
    for candidate in candidates:
        try:
            with candidate.open("r", encoding="utf-8") as handle:
                data = json.load(handle)
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(data, dict):
            continue
        data["_path"] = str(candidate)
        if _metrics_platform(data) != project.platform:
            continue
        if _metrics_target(data) == (project.target_id or project.default_serial):
            return data
        if same_platform is None:
            same_platform = data
    return same_platform


def format_delta(current: float | int | None, previous: float | int | None) -> str:
    if current is None or previous in (None, 0):
        return "—"
    delta = float(current) - float(previous)
    sign = "+" if delta >= 0 else ""
    return f"{sign}{delta:.1f}"


def performance_section(
    project: project_module.Project, metrics: dict, previous: dict | None
) -> list[str]:
    durations = metrics["durations_s"]
    lines = ["## Rendimiento de la corrida", ""]
    lines.append(
        f"- Modo: `{metrics['mode']}` · Tier: `{metrics['tier']}` · Capturas: `{metrics['screenshots']}`"
    )
    lines.append(
        f"- Casos ejecutados: {metrics['cases_executed']} · en cuarentena: {len(metrics['quarantined'])}"
    )
    lines.append("")
    lines.append("| Metrica | Valor | Referencia previa | Delta |")
    lines.append("| --- | ---: | ---: | ---: |")
    reference = (previous or {}).get("durations_s", {})
    rows = [
        ("Duracion total de la corrida (s)", metrics["total_s"], (previous or {}).get("total_s")),
        ("Suma de duraciones por caso (s)", durations["sum_s"], reference.get("sum_s")),
        ("Setup de dispositivo (s)", metrics["setup_s"], (previous or {}).get("setup_s")),
        ("Overhead del runner (s)", metrics["overhead_s"], (previous or {}).get("overhead_s")),
        ("Media por caso (s)", durations["mean_s"], reference.get("mean_s")),
        ("Mediana por caso (s)", durations["median_s"], reference.get("median_s")),
        ("p95 por caso (s)", durations["p95_s"], reference.get("p95_s")),
    ]
    for label, current, prior in rows:
        current_text = f"{current:.1f}" if isinstance(current, (int, float)) else "—"
        prior_text = f"{prior:.1f}" if isinstance(prior, (int, float)) else "—"
        lines.append(f"| {label} | {current_text} | {prior_text} | {format_delta(current, prior)} |")
    lines.append("")
    if previous is None:
        lines.append(
            f"Sin `metrics.json` previo en `{project.output_root.name}/{project.run_glob}/`: "
            "esta corrida queda como linea base para las comparaciones siguientes."
        )
    else:
        reference_tier = previous.get("tier", "desconocido")
        reference_mode = previous.get("mode", "desconocido")
        reference_cases = previous.get("cases_executed", 0)
        lines.append(
            f"Referencia: `{previous.get('_path', 'metrics.json previo')}` "
            f"(tier `{reference_tier}`, modo `{reference_mode}`, {reference_cases} casos). "
            "Una referencia con otro tier o modo no es comparable en total, solo en duracion por caso."
        )
    lines.append("")
    slowest = sorted(
        [item for item in metrics["per_case"] if isinstance(item.get("duration_s"), (int, float))],
        key=lambda item: item["duration_s"],
        reverse=True,
    )[:5]
    if slowest:
        lines.append("Casos mas lentos:")
        lines.append("")
        lines.append("| Caso | Modulo | Duracion (s) |")
        lines.append("| --- | --- | ---: |")
        for item in slowest:
            lines.append(f"| {item['id']} | {item['module']} | {item['duration_s']:.1f} |")
        lines.append("")
    if metrics.get("per_module"):
        lines.append("Por modulo:")
        lines.append("")
        lines.append("| Modulo | Casos | Suma (s) | Media (s) |")
        lines.append("| --- | ---: | ---: | ---: |")
        for module, data in sorted(metrics["per_module"].items()):
            lines.append(
                f"| {module} | {data['count']} | {data['sum_s']:.1f} | {data['mean_s']:.1f} |"
            )
        lines.append("")
    return lines


def quarantine_section(metrics: dict) -> list[str]:
    lines = ["## Cuarentena", ""]
    entries = metrics["quarantined"]
    if not entries:
        lines.append("Sin casos excluidos por cuarentena en esta corrida.")
        lines.append("")
        return lines
    lines.append(
        "Casos inestables excluidos de la seleccion. No se omiten en silencio: se listan aqui y "
        "en `results.json` con estado `quarantined`. Use `--include-quarantine` para forzar su ejecucion."
    )
    lines.append("")
    lines.append("| Caso | Motivo | Desde | Evidencia |")
    lines.append("| --- | --- | --- | --- |")
    for entry in entries:
        lines.append(
            f"| {entry['id']} | {entry.get('reason', '')} | {entry.get('since', '')} | "
            f"{entry.get('evidence', '')} |"
        )
    lines.append("")
    return lines


def build_report(
    project: project_module.Project,
    result: dict,
    defects: list[dict] | None = None,
    previous: dict | None = None,
) -> str:
    summary = result["summary"]
    metrics = result["metrics"]
    lines: list[str] = []
    lines.append(f"# {project.report_title}")
    lines.append("")
    lines.append(f"- Corrida: `{result['run_id']}`")
    lines.append(f"- Fecha (UTC): {result['finished_at']}")
    device = result.get("device") or {}
    platform = result.get("platform") or device.get("platform") or "android"
    target = result.get("target") or device.get("target") or device.get("serial") or "—"
    if platform == "web":
        lines.append(
            f"- Destino: `{target}` (web) · {result.get('url') or device.get('url') or '—'} · "
            f"navegador {device.get('model') or '—'} · viewport {device.get('resolution') or 'por defecto'}"
        )
    else:
        lines.append(
            f"- Dispositivo: {device.get('model')} ({device.get('serial')}), "
            f"Android {device.get('android')}, {device.get('resolution')}, "
            f"{device.get('density_dpi')} dpi"
        )
    if platform != "web" and device.get("package"):
        lines.append(
            f"- Paquete: `{device['package']}` version {device.get('version_name')} "
            f"(versionCode {device.get('version_code')})"
        )
    devices = result.get("devices", [])
    if len(devices) > 1:
        lines.append("- Dispositivos de la corrida: " + ", ".join(item["serial"] for item in devices))
    lines.append(f"- Maestro: {result['maestro_version']}")
    lines.append(f"- Sesion: `{result['session']['status']}`")
    lines.append(
        f"- Tier: `{metrics['tier']}` · modo `{metrics['mode']}` · capturas `{metrics['screenshots']}`"
    )
    lines.append(
        f"- Casos: {summary['total']} · automatizados {summary['automated']} · "
        f"aprobados {summary['passed']} · inestables {summary.get('pass_flaky', 0)} · "
        f"fallidos {summary['failed']} · errores de infraestructura {summary.get('error_infra', 0)} · "
        f"en cuarentena {summary.get('quarantined', 0)} · no implementados {summary.get('not_implemented', 0)} · "
        f"manuales {summary['manual']}"
    )
    lines.append("")
    lines.extend(performance_section(project, metrics, previous))
    lines.extend(quarantine_section(metrics))
    lines.append("## Metodo")
    lines.append("")
    runner_flag = (
        "--platform web" if platform == "web" else f"--device {device.get('serial')}"
    )
    if metrics["mode"] == "batch":
        lines.append(
            f"Cada modulo se ejecuta en un unico proceso `maestro test {runner_flag}` sobre el "
            "directorio temporal `cases/<modulo>/`, con "
            "reporte JUnit por modulo que se parsea para derivar el resultado por caso. Los casos "
            "que el XML no permite atribuir se reportan como `error_infra`, no como fallo del "
            "producto."
        )
    else:
        lines.append(
            f"Cada caso se ejecuta en su propio proceso `maestro test {runner_flag}` sobre un flujo "
            "YAML independiente."
        )
    lines.append("")
    if project.report_method:
        lines.append(project.report_method)
        lines.append("")
    if metrics["screenshots"] != "always":
        lines.append(
            "Las capturas `takeScreenshot` se eliminaron del arbol temporal de ejecucion; la "
            "evidencia grafica queda en las capturas de paso que Maestro toma al fallar y en "
            "`raw/`."
        )
        lines.append("")
    if metrics.get("device_setup") and platform != "web":
        setup = metrics["device_setup"]
        lines.append(
            "Preparacion del dispositivo: animaciones a 0, `stay_on_while_plugged_in`, heads-up de "
            f"notificaciones desactivadas ({len(setup.get('applied', []))} ajustes) y restauracion de "
            f"los valores previos. Errores: {len(setup.get('errors', []))}."
        )
        lines.append("")
    lines.append("## Resultados por caso")
    lines.append("")
    lines.append("| Caso | Modulo | Automatizacion | Estado | Intentos | Duracion (s) |")
    lines.append("| --- | --- | --- | --- | ---: | ---: |")
    for case in result["cases"]:
        duration = case.get("duration_s")
        duration_text = f"{duration:.1f}" if isinstance(duration, (int, float)) else "—"
        lines.append(
            f"| {case['id']} | {case['module']} | {case['automation']} | {case['status']} | "
            f"{case.get('attempt_count', '—')} | {duration_text} |"
        )
    for case in result.get("quarantined_cases", []):
        lines.append(
            f"| {case['id']} | {case['module']} | {case['automation']} | quarantined | — | — |"
        )
    lines.append("")
    automated_for_stability = [
        case
        for case in result["cases"]
        if case["automation"] == "auto"
        and case["status"] in ("pass", "pass_flaky")
        and case.get("attempt_count", 0) >= 1
    ]
    first_attempt = [case for case in automated_for_stability if case["attempt_count"] == 1]
    one_retry = [case for case in automated_for_stability if case["attempt_count"] == 2]
    several_retries = [case for case in automated_for_stability if case["attempt_count"] >= 3]
    lines.append("## Estabilidad")
    lines.append("")
    lines.append(f"- Casos aprobados al primer intento: {len(first_attempt)}.")
    lines.append(
        f"- Casos que requirieron un reintento: {len(one_retry)} "
        f"({', '.join(case['id'] for case in one_retry) or 'ninguno'})."
    )
    lines.append(
        f"- Casos que requirieron dos o mas reintentos (pass_flaky): {len(several_retries)} "
        f"({', '.join(case['id'] for case in several_retries) or 'ninguno'})."
    )
    lines.append("")
    flaky = [case for case in result["cases"] if case["status"] == "pass_flaky"]
    lines.append("### Detalle de pass_flaky")
    lines.append("")
    if not flaky:
        lines.append("Sin casos inestables en el alcance seleccionado.")
    else:
        lines.append("| Caso | Intentos | Intentos fallidos | Causa observada |")
        lines.append("| --- | ---: | --- | --- |")
        for case in flaky:
            failed_attempts = [
                f"intento {item.get('attempt')}: {item.get('failure', {}).get('message', '')}"
                for item in case.get("attempts", [])
                if item.get("status") == "fail"
            ]
            lines.append(
                f"| {case['id']} | {case.get('attempt_count')} | "
                f"{'; '.join(failed_attempts)} | {case.get('flaky_reason', '')} |"
            )
    lines.append("")
    failures = [case for case in result["cases"] if case["status"] == "fail"]
    lines.append("## Fallos")
    lines.append("")
    if not failures:
        lines.append("Sin fallos en la corrida.")
    else:
        for case in failures:
            failure = case.get("failure", {})
            lines.append(f"### {case['id']} — {case['title']}")
            lines.append("")
            lines.append(f"- Paso: `{failure.get('step', 'no identificado')}`")
            lines.append(f"- Mensaje: {failure.get('message', 'sin mensaje')}")
            artifacts = [item for item in case.get("artifacts", []) if item.endswith((".png", ".json"))]
            if artifacts:
                lines.append("- Evidencia: " + ", ".join(f"`{item}`" for item in artifacts[:8]))
            lines.append("")
    lines.append("")
    infra_errors = [case for case in result["cases"] if case["status"] == "error_infra"]
    lines.append("## Errores de infraestructura")
    lines.append("")
    if not infra_errors:
        lines.append("Sin errores de infraestructura: todos los casos ejecutados tienen resultado atribuible.")
    else:
        lines.append(
            "Casos sin resultado atribuible en la salida de Maestro (proceso abortado, XML incompleto "
            "o caso ausente). No se contabilizan como fallo del producto."
        )
        lines.append("")
        lines.append("| Caso | Modulo | Detalle | Log |")
        lines.append("| --- | --- | --- | --- |")
        for case in infra_errors:
            detail = case.get("failure", {}).get("message", "sin detalle")
            log = case.get("log", "")
            lines.append(f"| {case['id']} | {case['module']} | {detail} | `{log}` |")
    lines.append("")
    defects_scope = [
        defect
        for defect in (defects or [])
        if defect.get("id") in {case["id"] for case in result["cases"]}
    ]
    lines.append("## Defectos de flujo detectados")
    lines.append("")
    if not defects_scope:
        lines.append("Sin defectos de flujo registrados en el alcance seleccionado.")
    else:
        for defect in defects_scope:
            lines.append(f"### {defect['id']} — {defect.get('title', '')}")
            lines.append("")
            lines.append(f"- Severidad: {defect.get('severity', 'no clasificada')}")
            lines.append("- Pasos de reproduccion:")
            for step in defect.get("repro", []):
                lines.append(f"  {step}")
            lines.append(f"- Resultado esperado: {defect.get('expected', '')}")
            lines.append(f"- Resultado observado: {defect.get('observed', '')}")
            if defect.get("files"):
                lines.append(
                    "- Archivos afectados: "
                    + ", ".join(f"`{item}`" for item in defect.get("files", []))
                )
            lines.append(f"- Propuesta de solucion: {defect.get('fix', '')}")
            lines.append("")
    lines.append("")
    not_implemented = [case for case in result["cases"] if case["status"] == "not_implemented"]
    lines.append("## Casos no implementados")
    lines.append("")
    if not not_implemented:
        lines.append("Sin casos no implementados en el alcance seleccionado.")
    else:
        lines.append("| Caso | Modulo | Elemento faltante | Evidencia |")
        lines.append("| --- | --- | --- | --- |")
        for case in not_implemented:
            evidence = ", ".join(f"`{item}`" for item in case.get("evidence", []))
            lines.append(
                f"| {case['id']} | {case['module']} | {case.get('reason', '')} | {evidence} |"
            )
    lines.append("")
    manual = [case for case in result["cases"] if case["automation"] == "manual"]
    lines.append("## Casos manuales")
    lines.append("")
    if not manual:
        lines.append("Sin casos manuales en el alcance seleccionado.")
    else:
        lines.append("| Caso | Modulo | Motivo |")
        lines.append("| --- | --- | --- |")
        for case in manual:
            lines.append(f"| {case['id']} | {case['module']} | {case.get('reason', '')} |")
    lines.append("")
    lines.append("## Limitaciones de la corrida")
    lines.append("")
    for limitation in project.report_limitations:
        lines.append(f"- {limitation}")
    exit_code = result.get("exit_code", "—")
    lines.append(f"- Codigo de salida del runner: {exit_code}.")
    lines.append("")
    return "\n".join(lines) + "\n"


def build_metrics(
    records: list[dict],
    *,
    tier: str,
    mode: str,
    screenshots: str,
    setup_s: float,
    total_s: float,
    device_setup: dict,
    quarantined: list[dict],
) -> dict:
    durations = [
        float(record["duration_s"])
        for record in records
        if record.get("automation") == "auto"
        and record.get("status") in ("pass", "pass_flaky", "fail", "error_infra")
        and isinstance(record.get("duration_s"), (int, float))
    ]
    summary = summarize_durations(durations)
    per_module: dict[str, dict] = {}
    for record in records:
        if record.get("automation") != "auto":
            continue
        bucket = per_module.setdefault(record["module"], [])
        if isinstance(record.get("duration_s"), (int, float)):
            bucket.append(float(record["duration_s"]))
    module_summary = {
        module: summarize_durations(durations) | {"count": len(durations)}
        for module, durations in per_module.items()
    }
    overhead = total_s - summary["sum_s"] - setup_s
    return {
        "tier": tier,
        "mode": mode,
        "screenshots": screenshots,
        "total_s": round(total_s, 1),
        "setup_s": round(setup_s, 1),
        "overhead_s": round(max(0.0, overhead), 1),
        "cases_executed": len(durations),
        "durations_s": summary,
        "per_module": module_summary,
        "per_case": [
            {
                "id": record["id"],
                "module": record["module"],
                "status": record["status"],
                "duration_s": record.get("duration_s"),
            }
            for record in records
            if record.get("automation") == "auto"
        ],
        "device_setup": {
            "applied": device_setup.get("applied", []),
            "errors": device_setup.get("errors", []),
            "restore_errors": device_setup.get("restore_errors", []),
            "skipped": device_setup.get("skipped", False),
            "duration_s": device_setup.get("duration_s", 0.0),
        },
        "quarantined": [
            {
                "id": entry["id"],
                "reason": entry.get("reason", ""),
                "since": entry.get("since", ""),
                "evidence": entry.get("evidence", ""),
            }
            for entry in quarantined
        ],
    }


def summarize_records(records: list[dict]) -> dict:
    automated = [case for case in records if case["automation"] == "auto"]
    passed = [case for case in automated if case["status"] == "pass"]
    flaky = [case for case in automated if case["status"] == "pass_flaky"]
    failed = [case for case in automated if case["status"] == "fail"]
    infra = [case for case in automated if case["status"] == "error_infra"]
    executed = len(passed) + len(flaky) + len(failed) + len(infra)
    return {
        "total": len(records),
        "automated": len(automated),
        "passed": len(passed),
        "pass_flaky": len(flaky),
        "failed": len(failed),
        "error_infra": len(infra),
        "manual": len([case for case in records if case["automation"] == "manual"]),
        "not_implemented": len([case for case in records if case["status"] == "not_implemented"]),
        "pass_rate_pct": round(100.0 * (len(passed) + len(flaky)) / executed, 1) if executed else 0.0,
    }
