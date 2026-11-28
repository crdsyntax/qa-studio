"""Motor generico de suites funcionales y de rendimiento sobre Maestro (Android y web)."""

from __future__ import annotations


class RunnerError(RuntimeError):
    """Error de preflight con mensaje dirigido al operador."""


class SessionError(RunnerError):
    """La aplicacion no tiene una sesion autenticada verificable."""


class ProjectError(RunnerError):
    """El archivo project.json o los recursos que declara no son validos."""


__version__ = "1.1.0"

__all__ = ["ProjectError", "RunnerError", "SessionError", "__version__"]
