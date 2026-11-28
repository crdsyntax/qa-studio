"""Configuracion del servidor local y de sus rutas de trabajo."""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass, field
from pathlib import Path

STUDIO_ROOT = Path(__file__).resolve().parent
QA_ROOT = STUDIO_ROOT.parent
LOOPBACK_HOSTS = ("127.0.0.1", "::1", "localhost")


def xdg_data_dir() -> Path:
    base = os.environ.get("XDG_DATA_HOME", "").strip()
    root = Path(base).expanduser() if base else (Path.home() / ".local" / "share")
    return root / "qa-studio"


def default_projects_root(qa_root: Path = QA_ROOT) -> Path:
    """Selecciona el directorio de proyectos: entorno, arbol local escribible o XDG."""
    override = os.environ.get("QA_STUDIO_PROJECTS", "").strip()
    if override:
        return Path(override).expanduser()
    candidate = qa_root / "projects"
    if candidate.is_dir() and os.access(candidate, os.W_OK):
        return candidate
    if not candidate.exists() and os.access(qa_root, os.W_OK):
        return candidate
    return xdg_data_dir() / "projects"


@dataclass(frozen=True)
class StudioConfig:
    """Parametros de arranque; todas las rutas son absolutas tras resolved()."""

    projects_root: Path = field(default_factory=default_projects_root)
    extra_projects: tuple[Path, ...] = ()
    host: str = "127.0.0.1"
    port: int = 8765
    update_url: str = ""
    python: str = sys.executable
    max_body_bytes: int = 1_000_000
    max_csv_chars: int = 200_000
    max_log_lines: int = 4000
    adb_timeout_s: float = 5.0
    action_timeout_s: float = 300.0

    @property
    def web_root(self) -> Path:
        return STUDIO_ROOT / "web"

    @property
    def engine_cli(self) -> Path:
        return QA_ROOT / "engine" / "cli.py"

    @property
    def external_registry(self) -> Path:
        return self.projects_root.expanduser().resolve() / "external.json"

    def resolved(self) -> "StudioConfig":
        return StudioConfig(
            projects_root=self.projects_root.expanduser().resolve(),
            extra_projects=tuple(path.expanduser().resolve() for path in self.extra_projects),
            host=self.host,
            port=self.port,
            update_url=self.update_url.strip(),
            python=self.python,
            max_body_bytes=self.max_body_bytes,
            max_csv_chars=self.max_csv_chars,
            max_log_lines=self.max_log_lines,
            adb_timeout_s=self.adb_timeout_s,
            action_timeout_s=self.action_timeout_s,
        )


def is_loopback(host: str) -> bool:
    return host.strip().lower() in LOOPBACK_HOSTS


__all__ = [
    "LOOPBACK_HOSTS",
    "QA_ROOT",
    "STUDIO_ROOT",
    "StudioConfig",
    "default_projects_root",
    "is_loopback",
    "xdg_data_dir",
]
