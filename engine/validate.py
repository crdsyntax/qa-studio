"""Validador legible de modelos, plan y artefactos generados.

Reutiliza las reglas de `casemodel` y la consistencia de `registry` para emitir
lineas `archivo:linea: severidad regla: mensaje`. No ejecuta dispositivo.
"""

from __future__ import annotations

from engine import casemodel
from engine import registry

SEVERITY_ORDER = {"error": 0, "warning": 1}
SKIP_STATES = ("manual", "not_implemented", "deprecated")
SKIP_DEFAULTS = {
    "manual": "caso manual",
    "not_implemented": "caso no implementado",
    "deprecated": "caso obsoleto (deprecated)",
}


def collect_status(project, results=None) -> tuple[list[casemodel.Issue], list[dict]]:
    """Agrupa incidencias y los casos que no se compilan, con su motivo."""
    inventory = registry.collect(project, results=results)
    unique: dict[tuple, casemodel.Issue] = {}
    for issue in inventory.issues:
        key = (issue.severity, issue.rule, str(issue.path), issue.line, issue.message)
        unique[key] = issue
    ordered = list(unique.values())
    ordered.sort(
        key=lambda issue: (
            SEVERITY_ORDER.get(issue.severity, 9),
            str(issue.path),
            issue.line,
            issue.rule,
            issue.message,
        )
    )
    skipped = [
        {
            "id": entry.id,
            "state": entry.state,
            "reason": entry.reason or SKIP_DEFAULTS.get(entry.state, "caso no compilable"),
        }
        for entry in inventory.entries
        if entry.state in SKIP_STATES
    ]
    return ordered, skipped


def collect_issues(project, results=None) -> list[casemodel.Issue]:
    """Agrupa sintaxis, esquema, deduplicacion y divergencia del compilador."""
    issues, _skipped = collect_status(project, results=results)
    return issues


def summarize(issues: list[casemodel.Issue]) -> tuple[int, int]:
    errors = sum(1 for issue in issues if issue.severity == "error")
    warnings = sum(1 for issue in issues if issue.severity == "warning")
    return errors, warnings


def render(issues: list[casemodel.Issue]) -> str:
    return "\n".join(issue.format() for issue in issues)


def exit_code(issues: list[casemodel.Issue], strict: bool) -> int:
    errors, warnings = summarize(issues)
    if errors:
        return 1
    if strict and warnings:
        return 1
    return 0


__all__ = ["collect_issues", "collect_status", "exit_code", "render", "summarize"]
