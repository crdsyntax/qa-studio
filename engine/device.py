"""Interaccion con el dispositivo: adb, Maestro, preparacion y sesion."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import time
from pathlib import Path

from engine import RunnerError
from engine import project as project_module

ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")


def strip_ansi(text: str) -> str:
    return ANSI_RE.sub("", text)


def run_command(
    command: list[str],
    cwd: Path | None = None,
    timeout: float | None = None,
    env: dict[str, str] | None = None,
) -> tuple[int, str, float]:
    started = time.monotonic()
    try:
        completed = subprocess.run(
            command,
            cwd=str(cwd) if cwd else None,
            capture_output=True,
            text=True,
            timeout=timeout,
            env=env,
        )
        duration = time.monotonic() - started
        output = strip_ansi((completed.stdout or "") + (completed.stderr or ""))
        return completed.returncode, output, duration
    except subprocess.TimeoutExpired as exc:
        duration = time.monotonic() - started
        partial = ""
        if exc.stdout:
            partial += exc.stdout if isinstance(exc.stdout, str) else exc.stdout.decode("utf-8", "replace")
        if exc.stderr:
            partial += exc.stderr if isinstance(exc.stderr, str) else exc.stderr.decode("utf-8", "replace")
        return 124, strip_ansi(partial) + f"\nTIMEOUT: {timeout}s", duration
    except FileNotFoundError as exc:
        raise RunnerError(f"No se pudo ejecutar '{command[0]}': {exc}") from exc


def _expand(value: str) -> str:
    return os.path.expanduser(os.path.expandvars(value))


def _fallback_adb_paths() -> tuple[Path, ...]:
    home = Path.home()
    return (
        home / ".local" / "bin" / "adb",
        home / ".local" / "share" / "platform-tools" / "adb",
        home / "Android" / "Sdk" / "platform-tools" / "adb",
        Path("/usr/lib/android-sdk/platform-tools/adb"),
    )


def resolve_adb_binary(configured: str | None = None) -> str:
    """Resuelve adb: valor configurado, variable ADB_BIN, PATH o rutas conocidas."""
    if configured and configured != "adb":
        candidate = Path(_expand(configured))
        if candidate.is_file():
            return str(candidate)
        found = shutil.which(candidate.name)
        if found:
            return found
    env_binary = os.environ.get("ADB_BIN")
    if env_binary:
        return _expand(env_binary)
    if configured == "adb" or not configured:
        found = shutil.which("adb")
        if found:
            return found
    else:
        found = shutil.which("adb")
        if found:
            return found
    for fallback in _fallback_adb_paths():
        if fallback.is_file():
            return str(fallback)
    return "adb"


def is_executable_adb(binary: str) -> bool:
    if not binary:
        return False
    candidate = Path(binary)
    if candidate.is_file() and os.access(candidate, os.X_OK):
        return True
    return shutil.which(binary) is not None


def adb_binary(project: project_module.Project) -> str:
    """Resuelve adb: valor del proyecto, variable ADB_BIN, PATH o rutas conocidas."""
    return resolve_adb_binary(project.adb_binary)


def resolve_maestro(project: project_module.Project, explicit: str | None) -> str:
    for value in (explicit, project.maestro_binary):
        if value:
            candidate = Path(_expand(value))
            if candidate.is_file():
                return str(candidate)
            found = shutil.which(candidate.name)
            if found:
                return found
    env_maestro = os.environ.get("MAESTRO_BIN")
    if env_maestro:
        return _expand(env_maestro)
    found = shutil.which("maestro")
    if found:
        return found
    fallback = Path.home() / ".local" / "bin" / "maestro"
    if fallback.exists():
        return str(fallback)
    raise RunnerError(
        "No se encontro el binario maestro. Declare 'maestro.binary' en project.json "
        "o use --maestro <ruta>."
    )


def maestro_env(project: project_module.Project) -> dict[str, str] | None:
    """Inyecta JAVA_HOME cuando el proyecto lo declara."""
    if project.java_home is None or not project.java_home.is_dir():
        return None
    env = dict(os.environ)
    env["JAVA_HOME"] = str(project.java_home)
    env["PATH"] = str(project.java_home / "bin") + os.pathsep + env.get("PATH", "")
    return env


def maestro_target_flags(project: project_module.Project, serial: str) -> list[str]:
    """Opciones de destino de Maestro: dispositivo Android o navegador web."""
    if project.platform == "web":
        flags = ["--platform", "web"]
        if project.headless:
            flags.append("--headless")
        if project.viewport:
            flags.extend(["--screen-size", project.viewport])
        return flags
    return ["--device", serial]


def adb(project: project_module.Project, serial: str, *args: str) -> str:
    code, output, _ = run_command([adb_binary(project), "-s", serial, *args], timeout=30)
    if code != 0:
        raise RunnerError(f"adb {' '.join(args)} fallo: {output.strip()}")
    return output


def probe_device(project: project_module.Project, serial: str) -> dict:
    package = project.package
    devices = adb(project, serial, "get-state").strip()
    if devices != "device":
        raise RunnerError(f"El dispositivo {serial} no esta disponible por ADB (estado: {devices}).")

    model = adb(project, serial, "shell", "getprop", "ro.product.model").strip()
    android = adb(project, serial, "shell", "getprop", "ro.build.version.release").strip()
    size = adb(project, serial, "shell", "wm", "size").strip().replace("Physical size: ", "")
    density = adb(project, serial, "shell", "wm", "density").strip().replace("Physical density: ", "")

    packages = adb(project, serial, "shell", "pm", "list", "packages", package).strip()
    if f"package:{package}" not in packages:
        raise RunnerError(
            f"El paquete {package} no esta instalado en {serial}. Instale el build release antes de ejecutar."
        )

    version_line = adb(project, serial, "shell", "dumpsys", "package", package)
    version_name = "desconocida"
    version_code = "desconocido"
    for line in version_line.splitlines():
        stripped = line.strip()
        if stripped.startswith("versionName="):
            version_name = stripped.split("=", 1)[1]
        elif stripped.startswith("versionCode="):
            version_code = stripped.split("=", 1)[1].split(" ")[0]

    return {
        "serial": serial,
        "model": model,
        "android": android,
        "resolution": size,
        "density_dpi": density,
        "package": package,
        "version_name": version_name,
        "version_code": version_code,
        "platform": "android",
    }


def web_probe(project: project_module.Project) -> dict:
    """Describe el destino web sin tocar el navegador; Maestro lo lanza al ejecutar."""
    return {
        "serial": project.target_id or "web",
        "model": project.browser or "chromium",
        "android": None,
        "resolution": project.viewport,
        "density_dpi": None,
        "package": project.base_url,
        "version_name": None,
        "version_code": None,
        "platform": "web",
        "url": project.base_url,
        "headless": project.headless,
        "target": project.target_id,
    }


def probe_target(project: project_module.Project, serial: str | None = None) -> dict:
    """Preflight del destino enlazado: adb para Android, descriptor para web."""
    if project.platform == "web":
        return web_probe(project)
    return probe_device(project, serial or project.default_serial)


def maestro_version(project: project_module.Project, maestro: str) -> str:
    code, output, _ = run_command([maestro, "--version"], timeout=60, env=maestro_env(project))
    if code != 0:
        raise RunnerError(f"maestro --version fallo: {output.strip()}")
    return output.strip().splitlines()[0] if output.strip() else "desconocida"


def read_setting(project: project_module.Project, serial: str, namespace: str, key: str) -> str:
    code, output, _ = run_command(
        [adb_binary(project), "-s", serial, "shell", "settings", "get", namespace, key], timeout=20
    )
    if code != 0:
        raise RunnerError(f"settings get {namespace} {key} fallo: {output.strip()}")
    value = output.strip()
    return value if value else "null"


def write_setting(project: project_module.Project, serial: str, namespace: str, key: str, value: str) -> None:
    adb(project, serial, "shell", "settings", "put", namespace, key, value)


def restore_setting(
    project: project_module.Project, serial: str, namespace: str, key: str, previous: str
) -> None:
    if previous in ("", "null"):
        adb(project, serial, "shell", "settings", "delete", namespace, key)
        return
    write_setting(project, serial, namespace, key, previous)


def prepare_device(project: project_module.Project, serial: str) -> dict:
    """Aplica la preparacion no destructiva y registra los valores previos."""
    state: dict = {"applied": [], "errors": [], "previous": {}, "duration_s": 0.0, "skipped": False}
    started = time.monotonic()
    for namespace, key, value in project.device_setup:
        label = f"{namespace}:{key}"
        try:
            previous = read_setting(project, serial, namespace, key)
            write_setting(project, serial, namespace, key, value)
            state["previous"][label] = previous
            state["applied"].append(f"{label}={value}")
        except RunnerError as error:
            state["errors"].append(f"{label}: {error}")
    state["duration_s"] = round(time.monotonic() - started, 2)
    return state


def restore_device(project: project_module.Project, serial: str, state: dict) -> list[str]:
    errors: list[str] = []
    for label, previous in state.get("previous", {}).items():
        namespace, key = label.split(":", 1)
        try:
            restore_setting(project, serial, namespace, key, previous)
        except RunnerError as error:
            errors.append(f"{label}: {error}")
    return errors


def run_session_check(
    project: project_module.Project,
    maestro: str,
    serial: str,
    raw_dir: Path,
    timeout: float,
    flow_path: Path | None = None,
) -> tuple[bool, str]:
    """Ejecuta el flujo de verificacion de sesion declarado por el proyecto."""
    if project.session_flow is None:
        return True, ""
    out_dir = raw_dir / "session"
    target_flow = flow_path or project.session_flow
    command = [
        maestro,
        "test",
        *maestro_target_flags(project, serial),
        "--test-output-dir",
        str(out_dir),
        "--debug-output",
        str(out_dir / "debug"),
        "--flatten-debug-output",
        str(target_flow),
    ]
    code, output, _ = run_command(
        command, cwd=project.suite_root, timeout=timeout, env=maestro_env(project)
    )
    (raw_dir / "session.log").write_text(output, encoding="utf-8")
    return code == 0, output
