"""Ejecucion del CLI del motor como subproceso, nunca en el proceso del servidor."""

from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass
from pathlib import Path

from studio.config import StudioConfig


@dataclass(frozen=True)
class EngineResult:
    """Salida literal del motor: el Studio no la reinterpreta ni la resume."""

    exit_code: int
    stdout: str
    stderr: str
    command: tuple[str, ...]

    @property
    def output(self) -> str:
        parts = [self.stdout.rstrip("\n"), self.stderr.rstrip("\n")]
        return "\n".join(part for part in parts if part)


def build_argv(config: StudioConfig, project_config: Path, verb_args: list[str]) -> list[str]:
    return [config.python, str(config.engine_cli), "--project", str(project_config), *verb_args]


def display_argv(verb_args: list[str]) -> list[str]:
    return ["cli.py", *verb_args]


def _execute(
    argv: list[str],
    workdir: Path,
    timeout_s: float,
    shown_command: tuple[str, ...],
) -> EngineResult:
    env = dict(os.environ)
    try:
        completed = subprocess.run(
            argv,
            cwd=str(workdir),
            capture_output=True,
            text=True,
            timeout=timeout_s,
            env=env,
        )
    except subprocess.TimeoutExpired as exc:
        stdout = exc.stdout if isinstance(exc.stdout, str) else (exc.stdout or b"").decode("utf-8", "replace")
        stderr = exc.stderr if isinstance(exc.stderr, str) else (exc.stderr or b"").decode("utf-8", "replace")
        return EngineResult(124, stdout, stderr + f"\nTIMEOUT: {timeout_s}s", shown_command)
    except OSError as exc:
        return EngineResult(127, "", f"No se pudo ejecutar el motor: {exc}", shown_command)
    return EngineResult(
        completed.returncode,
        completed.stdout or "",
        completed.stderr or "",
        shown_command,
    )


def run_engine(
    config: StudioConfig,
    project_config: Path,
    workdir: Path,
    verb_args: list[str],
    timeout: float | None = None,
) -> EngineResult:
    """Ejecuta un verbo del motor asociado a un proyecto especifico."""
    argv = build_argv(config, project_config, verb_args)
    return _execute(
        argv,
        workdir,
        timeout if timeout is not None else config.action_timeout_s,
        tuple(verb_args),
    )


def run_engine_global(
    config: StudioConfig,
    workdir: Path,
    verb_args: list[str],
    display_args: list[str] | None = None,
    timeout: float | None = None,
) -> EngineResult:
    """Ejecuta un verbo global del motor (como init) sin --project previo."""
    argv = [config.python, str(config.engine_cli), *verb_args]
    shown = tuple(display_args if display_args is not None else verb_args)
    return _execute(
        argv,
        workdir,
        timeout if timeout is not None else config.action_timeout_s,
        shown,
    )


__all__ = [
    "EngineResult",
    "build_argv",
    "display_argv",
    "run_engine",
    "run_engine_global",
]
