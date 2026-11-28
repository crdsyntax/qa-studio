"""Enmascaramiento de datos sensibles en los artefactos de una corrida."""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path

from engine import RunnerError
from engine import project as project_module

DEFAULT_EMAIL = r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"
DEFAULT_PHONE = r"(?<![\d.])(?:\+?52[\s-]?)?(?:\d{10}|\d{2}[\s-]\d{4}[\s-]\d{4})(?![\d.])"
DEFAULT_JWT = r"eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"
DEFAULT_BEARER = r"(?i)\bbearer\s+[A-Za-z0-9._~+/-]{16,}=*"
DEFAULT_SECRET_KEYS = (
    "access_token",
    "refresh_token",
    "id_token",
    "authorization",
    "client_secret",
    "password",
)
DEFAULT_SUFFIXES = (".json", ".xml", ".log", ".txt", ".csv", ".yaml", ".yml", ".html", ".md")
DEFAULT_PLACEHOLDERS = {
    "email": "***@***",
    "phone": "***",
    "secret": "***",
    "bearer": "Bearer ***",
}
BOUNDS_RE = re.compile(r"\[(-?\d+),(-?\d+)\]\[(-?\d+),(-?\d+)\]")


@dataclass(frozen=True)
class SanitizeConfig:
    patterns: dict[str, str]
    secret_keys: tuple[str, ...]
    known_names: tuple[str, ...]
    text_suffixes: tuple[str, ...]
    capture_prefixes: tuple[str, ...]
    placeholders: dict[str, str]


def load_config(project: project_module.Project) -> SanitizeConfig:
    data: dict = {}
    if project.sanitize_path is not None:
        try:
            data = json.loads(project.sanitize_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise RunnerError(
                f"JSON invalido en {project.sanitize_path}: {exc.msg} (linea {exc.lineno})"
            ) from exc
    if not isinstance(data, dict):
        raise RunnerError(f"El archivo de sanitizacion debe contener un objeto JSON: {project.sanitize_path}")
    patterns = {"email": DEFAULT_EMAIL, "phone": DEFAULT_PHONE, "jwt": DEFAULT_JWT, "bearer": DEFAULT_BEARER}
    patterns.update({key: str(value) for key, value in (data.get("patterns") or {}).items()})
    placeholders = dict(DEFAULT_PLACEHOLDERS)
    placeholders.update({key: str(value) for key, value in (data.get("placeholders") or {}).items()})
    return SanitizeConfig(
        patterns=patterns,
        secret_keys=tuple(data.get("secretKeys") or DEFAULT_SECRET_KEYS),
        known_names=tuple(data.get("knownNames") or ()),
        text_suffixes=tuple(data.get("textSuffixes") or DEFAULT_SUFFIXES),
        capture_prefixes=tuple(data.get("capturePrefixes") or ()),
        placeholders=placeholders,
    )


def secret_re(config: SanitizeConfig) -> re.Pattern:
    keys = "|".join(re.escape(key) for key in config.secret_keys)
    return re.compile(rf"(?i)\b({keys})\b\s*[=:]\s*\"?[^\s\"&,}}]+")


def redact_text(value: str, config: SanitizeConfig) -> str:
    value = re.sub(config.patterns["email"], config.placeholders["email"], value)
    value = re.sub(config.patterns["phone"], config.placeholders["phone"], value)
    value = re.sub(config.patterns["jwt"], config.placeholders["secret"], value)
    value = re.sub(config.patterns["bearer"], config.placeholders["bearer"], value)
    value = secret_re(config).sub(lambda match: f"{match.group(1)}={config.placeholders['secret']}", value)
    for name in config.known_names:
        value = re.sub(re.escape(name), config.placeholders["secret"], value, flags=re.IGNORECASE)
    return value


def has_sensitive(value: str, config: SanitizeConfig) -> bool:
    if re.search(config.patterns["email"], value):
        return True
    if re.search(config.patterns["phone"], value):
        return True
    lowered = value.lower()
    return any(name.lower() in lowered for name in config.known_names)


def sanitize_text_files(root: Path, config: SanitizeConfig, report: list[str]) -> None:
    suffixes = {suffix.lower() for suffix in config.text_suffixes}
    for path in sorted(root.rglob("*")):
        if not path.is_file() or path.suffix.lower() not in suffixes:
            continue
        original = path.read_text(encoding="utf-8", errors="replace")
        cleaned = redact_text(original, config)
        if cleaned != original:
            path.write_text(cleaned, encoding="utf-8")
            report.append(f"redactado: {path.relative_to(root)}")


def parse_bounds(value: str) -> tuple[int, int, int, int] | None:
    match = BOUNDS_RE.search(value)
    if match is None:
        return None
    return tuple(int(item) for item in match.groups())  # type: ignore[return-value]


def hierarchy_boxes(hierarchy: dict, config: SanitizeConfig) -> list[tuple[int, int, int, int]]:
    boxes: list[tuple[int, int, int, int]] = []

    def walk(node: dict) -> None:
        attributes = node.get("attributes", {})
        text = attributes.get("text", "") or ""
        description = attributes.get("accessibilityText", "") or ""
        if has_sensitive(text, config) or has_sensitive(description, config):
            box = parse_bounds(attributes.get("bounds", ""))
            if box is not None and box[2] > box[0] and box[3] > box[1]:
                boxes.append(box)
        for child in node.get("children", []):
            walk(child)

    walk(hierarchy)
    return boxes


def blur_boxes(image_path: Path, boxes: list[tuple[int, int, int, int]]) -> bool:
    from PIL import Image, ImageDraw

    if not boxes:
        return False
    with Image.open(image_path) as image:
        canvas = image.convert("RGB")
        draw = ImageDraw.Draw(canvas)
        for left, top, right, bottom in boxes:
            draw.rectangle(
                [max(0, left - 3), max(0, top - 3), right + 3, bottom + 3],
                fill=(70, 70, 70),
            )
        canvas.save(image_path)
    return True


def sanitize_screenshots(root: Path, config: SanitizeConfig, report: list[str]) -> None:
    for hierarchy_path in sorted(root.rglob("screen-hierarchy/*.json")):
        screenshot = hierarchy_path.parent.parent / "screenshots" / f"{hierarchy_path.stem}.png"
        if not screenshot.exists():
            continue
        try:
            hierarchy = json.loads(hierarchy_path.read_text(encoding="utf-8", errors="replace"))
        except json.JSONDecodeError:
            continue
        boxes = hierarchy_boxes(hierarchy, config)
        if blur_boxes(screenshot, boxes):
            report.append(f"difuminado: {screenshot.relative_to(root)}")


def flag_captures_for_review(root: Path, config: SanitizeConfig, report: list[str]) -> None:
    prefixes = tuple(config.capture_prefixes)
    for case_dir in sorted(
        path for path in root.iterdir() if path.is_dir() and path.name.startswith(prefixes or ("",))
    ):
        sensitive = False
        for hierarchy_path in case_dir.rglob("screen-hierarchy/*.json"):
            try:
                content = hierarchy_path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            if has_sensitive(content, config):
                sensitive = True
                break
        if not sensitive:
            continue
        for shot in sorted(case_dir.rglob("takeScreenshot/*.png")):
            report.append(
                f"revisar captura (el caso contiene datos personales): {shot.relative_to(root)}"
            )


def sanitize_run(project: project_module.Project, run_dir: Path) -> list[str]:
    config = load_config(project)
    report: list[str] = []
    sanitize_screenshots(run_dir, config, report)
    flag_captures_for_review(run_dir, config, report)
    sanitize_text_files(run_dir, config, report)
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Sanitiza artefactos de una corrida")
    parser.add_argument("--project", required=True, help="Ruta al project.json o a su directorio")
    parser.add_argument("run_dir", help="Directorio de la corrida")
    args = parser.parse_args(sys.argv[1:] if argv is None else argv)

    root = Path(args.run_dir).resolve()
    if not root.is_dir():
        parser.error(f"No existe el directorio: {root}")

    project = project_module.load_project(args.project)
    report = sanitize_run(project, root)

    lines = [
        "# Sanitizacion de artefactos",
        "",
        f"Patrones: {', '.join(sorted(load_config(project).patterns))} y nombres conocidos del proyecto.",
        "",
    ]
    if report:
        lines.extend(f"- {item}" for item in report)
    else:
        lines.append("- Sin cambios: no se detectaron datos sensibles.")
    (root / "SANITIZATION.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"sanitized={len(report)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
