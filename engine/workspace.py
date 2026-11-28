"""Arbol temporal de ejecucion: capturas, esperas y variables de entorno."""

from __future__ import annotations

import re
import shutil
from pathlib import Path

from engine import RunnerError
from engine import project as project_module
from engine.plan import resolve_flow

SCREENSHOT_LINE_RE = re.compile(r"^(?P<indent>\s*)-\s*takeScreenshot\s*:")
WAIT_LINE_RE = re.compile(r"^(?P<indent>\s*)-\s+extendedWaitUntil\s*:")
TIMEOUT_LINE_RE = re.compile(r"^\s*timeout\s*:\s*(?P<value>\d+)\s*$")


def strip_screenshots(text: str) -> tuple[str, int]:
    """Elimina las lineas `- takeScreenshot` y sus continuaciones."""
    lines = text.splitlines(keepends=True)
    output: list[str] = []
    removed = 0
    skip_indent: int | None = None
    for line in lines:
        if skip_indent is not None:
            stripped = line.strip()
            indent = len(line) - len(line.lstrip())
            if stripped and indent > skip_indent:
                removed += 1
                continue
            skip_indent = None
        match = SCREENSHOT_LINE_RE.match(line.rstrip("\r\n"))
        if match:
            skip_indent = len(match.group("indent"))
            removed += 1
            continue
        output.append(line)
    return "".join(output), removed


def apply_step_timeout(text: str, timeout_ms: int) -> tuple[str, int]:
    """Anade `timeout` a los extendedWaitUntil que no lo declaren."""
    lines = text.splitlines(keepends=True)
    output: list[str] = []
    added = 0
    index = 0
    while index < len(lines):
        match = WAIT_LINE_RE.match(lines[index].rstrip("\r\n"))
        if not match:
            output.append(lines[index])
            index += 1
            continue
        indent = len(match.group("indent"))
        end = index + 1
        has_timeout = False
        while end < len(lines):
            raw = lines[end]
            if not raw.strip():
                end += 1
                continue
            current = len(raw) - len(raw.lstrip())
            if current <= indent:
                break
            if TIMEOUT_LINE_RE.match(raw.rstrip("\r\n")):
                has_timeout = True
            end += 1
        if has_timeout or end == index + 1:
            output.append(lines[index])
            index += 1
            continue
        output.extend(lines[index:end])
        first_child = lines[index + 1]
        child_indent = len(first_child) - len(first_child.lstrip())
        if child_indent <= indent:
            child_indent = indent + 2
        if not output[-1].endswith("\n"):
            output[-1] = output[-1] + "\n"
        output.append(" " * child_indent + f"timeout: {timeout_ms}\n")
        added += 1
        index = end
    return "".join(output), added


def inject_env_header(text: str, env: dict) -> tuple[str, bool]:
    """Declara las variables del plan en la cabecera del flujo temporal."""
    if not env:
        return text, False
    lines = text.splitlines(keepends=True)
    separator = next((idx for idx, line in enumerate(lines) if line.strip() == "---"), None)
    if separator is None:
        return text, False
    header = "".join(lines[:separator])
    env_start = None
    for index, line in enumerate(lines[:separator]):
        if re.match(r"^\s*env\s*:", line):
            env_start = index
            break
    if env_start is None:
        block = ["env:\n"] + [f'  {key}: "{value}"\n' for key, value in sorted(env.items())]
        return "".join(lines[:separator] + block + lines[separator:]), True
    if re.search(r"^\s*env\s*:\s*\S", lines[env_start]):
        return text, False
    end = env_start + 1
    existing: set[str] = set()
    last_content = env_start
    while end < separator:
        raw = lines[end]
        if not raw.strip():
            end += 1
            continue
        indent = len(raw) - len(raw.lstrip())
        if indent == 0 or (indent > 0 and not raw.startswith((" ", "\t"))):
            break
        key_match = re.match(r"^\s+([A-Za-z_][A-Za-z0-9_]*)\s*:", raw)
        if key_match:
            existing.add(key_match.group(1))
            last_content = end
        end += 1
    missing = {key: value for key, value in env.items() if key not in existing}
    if not missing:
        return text, False
    block = [f'  {key}: "{value}"\n' for key, value in sorted(missing.items())]
    insert_at = last_content + 1
    if not lines[insert_at - 1].endswith("\n"):
        lines[insert_at - 1] = lines[insert_at - 1] + "\n"
    return "".join(lines[:insert_at] + block + lines[insert_at:]), True


def apply_target_header(text: str, project: project_module.Project) -> tuple[str, bool]:
    """Ajusta la cabecera del flujo al destino: `appId` en Android, `url` en web.

    En web se conserva la URL propia del caso (por ejemplo una ruta concreta); `baseUrl`
    solo se usa cuando la cabecera declara `appId` o no declara destino.
    """
    lines = text.splitlines(keepends=True)
    separator = next((idx for idx, line in enumerate(lines) if line.strip() == "---"), None)
    if separator is None:
        return text, False
    want_key = "url" if project.platform == "web" else "appId"
    want_value = project.base_url if project.platform == "web" else project.package
    if not want_value:
        return text, False
    header_re = re.compile(r"^(?P<indent>\s*)(?P<key>appId|url)\s*:\s*(?P<value>.*)$")
    if project.platform == "web":
        for index in range(separator):
            match = header_re.match(lines[index].rstrip("\r\n"))
            if match and match.group("key") == "url" and match.group("value").strip():
                return text, False
    matched = False
    changed = False
    for index in range(separator):
        match = header_re.match(lines[index].rstrip("\r\n"))
        if not match:
            continue
        ending = "\r\n" if lines[index].endswith("\r\n") else "\n"
        replacement = f"{match.group('indent')}{want_key}: {want_value}{ending}"
        if match.group("key") == want_key and match.group("value").strip() == want_value:
            matched = True
            continue
        if matched:
            lines[index] = ""
        else:
            lines[index] = replacement
            matched = True
        changed = True
    if matched:
        return "".join(lines), changed
    return f"{want_key}: {want_value}\n" + "".join(lines), True


def build_workspace(
    project: project_module.Project,
    destination: Path,
    cases: list[dict],
    *,
    screenshots: str,
    step_timeout_ms: int | None,
) -> dict:
    """Copia flows/ y los flujos de los casos a un arbol temporal y los ajusta."""
    if destination.exists():
        shutil.rmtree(destination)
    flows_target = destination / "flows"
    flows_target.mkdir(parents=True, exist_ok=True)
    stats = {
        "root": str(destination),
        "flows_root": str(flows_target),
        "screenshots_removed": 0,
        "timeouts_added": 0,
        "headers_adapted": 0,
        "env_injected": [],
        "paths": {},
    }
    for flow in sorted(project.flows_dir.rglob("*.yaml")):
        target = flows_target / flow.relative_to(project.flows_dir)
        target.parent.mkdir(parents=True, exist_ok=True)
        text = flow.read_text(encoding="utf-8")
        text, adapted = apply_target_header(text, project)
        if adapted:
            stats["headers_adapted"] += 1
        if step_timeout_ms:
            text, added = apply_step_timeout(text, step_timeout_ms)
            stats["timeouts_added"] += added
        if screenshots in ("on-fail", "never"):
            text, removed = strip_screenshots(text)
            stats["screenshots_removed"] += removed
        target.write_text(text, encoding="utf-8")
    for case in cases:
        source = resolve_flow(project, case["flow"])
        if not source.is_file():
            raise RunnerError(f"Flujo no encontrado para el caso {case['id']}: {source}")
        target = destination / "cases" / case["module"] / source.name
        target.parent.mkdir(parents=True, exist_ok=True)
        text = source.read_text(encoding="utf-8")
        text, adapted = apply_target_header(text, project)
        if adapted:
            stats["headers_adapted"] += 1
        text, injected = inject_env_header(text, case.get("env") or {})
        if injected:
            stats["env_injected"].append(case["id"])
        if step_timeout_ms:
            text, added = apply_step_timeout(text, step_timeout_ms)
            stats["timeouts_added"] += added
        if screenshots in ("on-fail", "never"):
            text, removed = strip_screenshots(text)
            stats["screenshots_removed"] += removed
        target.write_text(text, encoding="utf-8")
        stats["paths"][case["id"]] = str(target)
    return stats
