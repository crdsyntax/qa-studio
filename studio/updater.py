"""Cliente de verificacion, descarga criptograficamente validada e instalacion de actualizaciones."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import shutil
import subprocess
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from studio import __version__

DEFAULT_UPDATE_URL = "https://qa-studio-updates.crdsyntax.workers.dev"
UPDATE_SIGNING_PUBKEY = """-----BEGIN PUBLIC KEY-----
MCowBQYDK2VwAyEA47UUtshIlYUKqyo+C7do9dkcAkTkKSZLXcTIG+jjtvE=
-----END PUBLIC KEY-----
"""
MAX_SIGNATURE_BYTES = 4096
SEMVER_RE = re.compile(r"^v?(?P<major>0|[1-9]\d*)\.(?P<minor>0|[1-9]\d*)\.(?P<patch>0|[1-9]\d*)$")
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
SAFE_DEB_RE = re.compile(r"^qa-studio_[0-9]+\.[0-9]+\.[0-9]+_(?:all|amd64|arm64)\.deb$")
MAX_MANIFEST_BYTES = 256 * 1024
MAX_PACKAGE_BYTES = 95 * 1024 * 1024


class UpdateError(RuntimeError):
    """Error operativo o de validacion durante la consulta o aplicacion de actualizaciones."""


def resolve_update_url(configured: str = "") -> str:
    candidate = (
        configured.strip()
        or os.environ.get("QA_STUDIO_UPDATE_URL", "").strip()
        or DEFAULT_UPDATE_URL
    ).rstrip("/")
    parsed = urllib.parse.urlsplit(candidate)
    host = (parsed.hostname or "").lower()
    if parsed.scheme == "https" and host:
        return candidate
    if parsed.scheme == "http" and host in ("127.0.0.1", "localhost", "::1"):
        return candidate
    raise UpdateError(f"URL de actualizacion no permitida (exige HTTPS): {candidate!r}")


def xdg_cache_updates_dir() -> Path:
    base = os.environ.get("XDG_CACHE_HOME", "").strip()
    root = Path(base).expanduser() if base else (Path.home() / ".cache")
    return root / "qa-studio" / "updates"


def parse_semver(version: str) -> tuple[int, int, int]:
    match = SEMVER_RE.match(version.strip())
    if not match:
        raise UpdateError(f"Version semantica no valida: {version!r}")
    return (
        int(match.group("major")),
        int(match.group("minor")),
        int(match.group("patch")),
    )


def is_newer(remote_version: str, current_version: str) -> bool:
    return parse_semver(remote_version) > parse_semver(current_version)


def _has_system_installer() -> bool:
    return bool(shutil.which("apt-get") or shutil.which("dpkg"))


def can_gui_elevate() -> bool:
    has_display = bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))
    return bool(has_display and shutil.which("pkexec") and _has_system_installer())


def _fetch_bytes(url: str, max_bytes: int, timeout_s: float) -> bytes:
    req = urllib.request.Request(
        url,
        headers={
            "Accept": "application/json, application/octet-stream;q=0.9",
            "Cache-Control": "no-cache",
            "User-Agent": f"QAStudio-Updater/{__version__}",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as response:
            data = response.read(max_bytes + 1)
    except urllib.error.HTTPError as exc:
        raise UpdateError(f"El servidor de actualizaciones respondio HTTP {exc.code} en {url}") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise UpdateError(f"No se pudo conectar al servidor de actualizaciones: {exc}") from exc
    if len(data) > max_bytes:
        raise UpdateError(f"La respuesta de {url} supera el limite permitido ({max_bytes} bytes)")
    return data


def _verify_manifest_signature(
    manifest_bytes: bytes,
    base_url: str,
    timeout_s: float,
) -> None:
    signature = _fetch_bytes(
        f"{base_url}/latest.json.sig",
        MAX_SIGNATURE_BYTES,
        timeout_s=timeout_s,
    )
    openssl = shutil.which("openssl")
    if not openssl:
        raise UpdateError(
            "No se puede verificar la firma de la actualizacion: openssl no esta disponible"
        )
    with tempfile.TemporaryDirectory(prefix="qa-studio-update-") as tmp:
        tmp_dir = Path(tmp)
        pubkey_path = tmp_dir / "update.pub"
        manifest_path = tmp_dir / "latest.json"
        signature_path = tmp_dir / "latest.json.sig"
        pubkey_path.write_text(UPDATE_SIGNING_PUBKEY, encoding="utf-8")
        manifest_path.write_bytes(manifest_bytes)
        signature_path.write_bytes(signature)
        try:
            completed = subprocess.run(
                [
                    openssl,
                    "pkeyutl",
                    "-verify",
                    "-pubin",
                    "-inkey",
                    str(pubkey_path),
                    "-rawin",
                    "-in",
                    str(manifest_path),
                    "-sigfile",
                    str(signature_path),
                ],
                capture_output=True,
                timeout=10,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise UpdateError(f"No se pudo verificar la firma del manifiesto: {exc}") from exc
    if completed.returncode != 0:
        raise UpdateError("Firma del manifiesto invalida: actualizacion rechazada")


def _validate_manifest(raw: dict[str, Any], base_url: str) -> dict[str, Any]:
    version = str(raw.get("version") or "").strip().lstrip("v")
    parse_semver(version)
    platforms = raw.get("platforms")
    if not isinstance(platforms, dict):
        raise UpdateError("latest.json no contiene el bloque 'platforms'")
    entry = platforms.get("linux-deb") or platforms.get("linux-x86_64")
    if not isinstance(entry, dict):
        raise UpdateError("latest.json no publica un paquete compatible ('linux-deb')")
    raw_url = str(entry.get("url") or "").strip()
    if not raw_url:
        raise UpdateError("El manifiesto no declara URL de descarga")
    parsed_url = urllib.parse.urlsplit(raw_url)
    host = (parsed_url.hostname or "").lower()
    if not (
        (parsed_url.scheme == "https" and host)
        or (parsed_url.scheme == "http" and host in ("127.0.0.1", "localhost", "::1"))
    ):
        raise UpdateError(f"URL de paquete insegura en manifiesto: {raw_url!r}")
    sha256 = str(entry.get("sha256") or "").strip().lower()
    if not SHA256_RE.match(sha256):
        raise UpdateError("El manifiesto no incluye un hash SHA-256 valido de 64 caracteres")
    filename = str(entry.get("filename") or Path(parsed_url.path).name).strip()
    if not SAFE_DEB_RE.match(filename):
        raise UpdateError(f"Nombre de paquete no permitido en manifiesto: {filename!r}")
    size_raw = entry.get("size", 0)
    size = int(size_raw) if isinstance(size_raw, (int, float)) and size_raw > 0 else 0
    return {
        "version": version,
        "notes": str(raw.get("notes") or "").strip(),
        "pub_date": str(raw.get("pub_date") or "").strip(),
        "endpoint": f"{base_url}/latest.json",
        "artifact": {
            "filename": filename,
            "url": raw_url,
            "sha256": sha256,
            "size": size,
        },
    }


def check_update(
    update_url: str = "",
    current_version: str = __version__,
    timeout_s: float = 8.0,
) -> dict[str, Any]:
    base = resolve_update_url(update_url)
    manifest_bytes = _fetch_bytes(f"{base}/latest.json", MAX_MANIFEST_BYTES, timeout_s=timeout_s)
    _verify_manifest_signature(manifest_bytes, base, timeout_s)
    try:
        parsed = json.loads(manifest_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise UpdateError(f"Manifiesto latest.json invalido: {exc}") from exc
    if not isinstance(parsed, dict):
        raise UpdateError("latest.json debe ser un objeto JSON")
    manifest = _validate_manifest(parsed, base)
    available = is_newer(manifest["version"], current_version)
    return {
        "checked": True,
        "current_version": current_version,
        "latest_version": manifest["version"],
        "update_available": available,
        "notes": manifest["notes"],
        "pub_date": manifest["pub_date"],
        "artifact": manifest["artifact"],
        "can_pkexec": can_gui_elevate(),
    }


def _verify_deb_archive(deb_path: Path) -> None:
    dpkg_deb = shutil.which("dpkg-deb")
    if not dpkg_deb:
        return
    completed = subprocess.run(
        [dpkg_deb, "--field", str(deb_path), "Package", "Version"],
        capture_output=True,
        text=True,
        timeout=15,
    )
    if completed.returncode != 0:
        raise UpdateError("El archivo descargado no es un paquete Debian (.deb) integro")
    if "Package: qa-studio" not in completed.stdout:
        raise UpdateError("El paquete descargado no corresponde al identificador 'qa-studio'")


def download_verified_package(
    update_url: str = "",
    current_version: str = __version__,
    cache_dir: Path | None = None,
    force: bool = False,
    timeout_s: float = 60.0,
) -> tuple[Path, dict[str, Any]]:
    status = check_update(update_url=update_url, current_version=current_version)
    if not status["update_available"] and not force:
        raise UpdateError(f"QA Studio ya se encuentra actualizado ({current_version}).")
    artifact = status["artifact"]
    dest_dir = (cache_dir or xdg_cache_updates_dir()).expanduser().resolve()
    dest_dir.mkdir(parents=True, exist_ok=True)
    final_path = dest_dir / artifact["filename"]

    if final_path.is_file():
        existing_sha = hashlib.sha256(final_path.read_bytes()).hexdigest()
        if hmac.compare_digest(existing_sha, artifact["sha256"]):
            _verify_deb_archive(final_path)
            return final_path, status

    part_path = dest_dir / (artifact["filename"] + ".part")
    payload = _fetch_bytes(artifact["url"], MAX_PACKAGE_BYTES, timeout_s=timeout_s)
    if artifact["size"] and len(payload) != artifact["size"]:
        raise UpdateError(
            f"Tamano descargado ({len(payload)} B) no coincide con el manifiesto ({artifact['size']} B)"
        )
    computed_sha = hashlib.sha256(payload).hexdigest()
    if not hmac.compare_digest(computed_sha, artifact["sha256"]):
        raise UpdateError(
            "Verificacion criptografica SHA-256 fallida: el paquete descargado fue rechazado"
        )
    part_path.write_bytes(payload)
    try:
        _verify_deb_archive(part_path)
    except Exception:
        part_path.unlink(missing_ok=True)
        raise
    part_path.replace(final_path)
    return final_path, status


LOCK_ERROR_MARKERS = (
    "lock-frontend",
    "dpkg frontend lock",
    "unable to acquire the dpkg frontend lock",
    "could not get lock",
    "status database area is locked",
    "is locked by another process",
)


def _build_install_command(
    deb_path: Path,
    *,
    allow_tty_sudo: bool,
    lock_timeout_s: int = 120,
) -> list[str]:
    deb_str = str(deb_path.resolve())
    apt_get_bin = shutil.which("apt-get")
    dpkg_bin = shutil.which("dpkg")
    env_bin = shutil.which("env") or "/usr/bin/env"

    if apt_get_bin and Path(apt_get_bin).is_file():
        installer = [
            apt_get_bin,
            "install",
            "-y",
            "-o",
            f"DPkg::Lock::Timeout={max(1, int(lock_timeout_s))}",
            "-o",
            "APT::Sandbox::User=root",
            "--allow-downgrades",
            deb_str,
        ]
    elif dpkg_bin and Path(dpkg_bin).is_file():
        installer = [dpkg_bin, "-i", deb_str]
    else:
        raise UpdateError("No se encontro 'apt-get' ni 'dpkg' en este sistema.")

    env_prefix = [env_bin, "DEBIAN_FRONTEND=noninteractive"] if Path(env_bin).is_file() else []

    if os.geteuid() == 0:
        return [*env_prefix, *installer]
    if can_gui_elevate():
        pkexec_bin = shutil.which("pkexec") or "/usr/bin/pkexec"
        return [pkexec_bin, *env_prefix, *installer]
    if allow_tty_sudo and shutil.which("sudo"):
        sudo_bin = shutil.which("sudo") or "sudo"
        return [sudo_bin, *env_prefix, *installer]
    raise UpdateError(
        "Elevacion grafica (pkexec) no disponible; descargue el paquete e instale con "
        "'sudo apt-get install -y -o DPkg::Lock::Timeout=120 <ruta.deb>'."
    )


def _format_install_failure(
    returncode: int,
    stdout: str,
    stderr: str,
    lock_timeout_s: int,
) -> str:
    detail = ((stderr or "") + "\n" + (stdout or "")).strip()
    lowered = detail.lower()
    if any(marker in lowered for marker in LOCK_ERROR_MARKERS):
        first_line = next(
            (
                line.strip()
                for line in detail.splitlines()
                if any(marker in line.lower() for marker in LOCK_ERROR_MARKERS)
            ),
            detail.splitlines()[0].strip() if detail else "",
        )
        suffix = f" Detalle del sistema: {first_line}" if first_line else ""
        return (
            "El gestor de paquetes del sistema (Actualizador de software, aptd o apt) "
            f"mantiene bloqueado dpkg tras esperar {lock_timeout_s} s. "
            "Espere a que finalice la actualizacion del sistema en curso o cierre el "
            f"Actualizador de software y vuelva a intentarlo.{suffix}"
        )
    return f"El instalador de paquetes devolvio codigo {returncode}: {detail}"


def apply_update(
    update_url: str = "",
    current_version: str = __version__,
    cache_dir: Path | None = None,
    allow_tty_sudo: bool = False,
    timeout_s: float = 240.0,
    lock_timeout_s: int = 120,
) -> dict[str, Any]:
    deb_path, status = download_verified_package(
        update_url=update_url,
        current_version=current_version,
        cache_dir=cache_dir,
    )
    cmd = _build_install_command(
        deb_path,
        allow_tty_sudo=allow_tty_sudo,
        lock_timeout_s=lock_timeout_s,
    )

    try:
        completed = subprocess.run(
            cmd,
            capture_output=not allow_tty_sudo,
            text=True,
            timeout=timeout_s,
        )
    except subprocess.TimeoutExpired as exc:
        raise UpdateError(
            "Tiempo de espera agotado durante la instalacion del paquete (verifique si otra "
            "operacion del sistema retiene el bloqueo de dpkg)."
        ) from exc
    except OSError as exc:
        raise UpdateError(f"No se pudo invocar el instalador del sistema: {exc}") from exc

    if completed.returncode in (126, 127):
        raise UpdateError("Autorizacion de administrador cancelada o denegada.")
    if completed.returncode != 0:
        raise UpdateError(
            _format_install_failure(
                completed.returncode,
                completed.stdout or "",
                completed.stderr or "",
                lock_timeout_s=lock_timeout_s,
            )
        )

    return {
        "installed": True,
        "previous_version": current_version,
        "installed_version": status["latest_version"],
        "filename": deb_path.name,
        "sha256": status["artifact"]["sha256"],
        "restart_required": True,
    }


__all__ = [
    "DEFAULT_UPDATE_URL",
    "UpdateError",
    "apply_update",
    "can_gui_elevate",
    "check_update",
    "download_verified_package",
    "is_newer",
    "parse_semver",
    "resolve_update_url",
    "xdg_cache_updates_dir",
]
