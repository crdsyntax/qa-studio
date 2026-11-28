"""Sincronizacion del registry.db local contra el hub HTTPS de bases SQLite (dbhub v1).

La base siempre vive en local; la nube es un espejo. El token nunca se expone a la
UI ni se escribe en mensajes de error o de registro.
"""

from __future__ import annotations

import hashlib
import http.client
import json
import os
import re
import shutil
import socket
import sqlite3
import ssl
import tempfile
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from studio import __version__

DEFAULT_BASE_URL = "https://201.32.132.155:8443"
CONFIG_DIR = Path.home() / ".config" / "qa-studio"
CONFIG_NAME = "cloud.json"
MODES = ("local", "cloud")
CONNECT_TIMEOUT = 10.0
READ_TIMEOUT = 300.0
MAX_JSON_BYTES = 4 * 1024 * 1024
MAX_SNAPSHOT_BYTES = 512 * 1024 * 1024
SLUG_RE = re.compile(r"[^a-z0-9]+")
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
SQLITE_MAGIC = b"SQLite format 3\x00"
USER_AGENT = f"QAStudio-Cloud/{__version__}"


class CloudError(RuntimeError):
    """Error operativo de configuracion, red o servidor con mensaje para la UI."""

    def __init__(
        self,
        message: str,
        status: int = 502,
        code: str = "cloud",
        current: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.current = current or {}


def config_path() -> Path:
    override = os.environ.get("QA_STUDIO_CLOUD_CONFIG", "").strip()
    return Path(override).expanduser() if override else CONFIG_DIR / CONFIG_NAME


def _default_config() -> dict[str, Any]:
    return {
        "mode": "local",
        "base_url": DEFAULT_BASE_URL,
        "token": "",
        "ca_pem": "",
        "auto_sync": False,
        "projects": {},
    }


def _project_entry(raw: Any) -> dict[str, Any]:
    data = raw if isinstance(raw, dict) else {}
    version = data.get("last_version")
    try:
        last_version = max(0, int(version))
    except (TypeError, ValueError):
        last_version = 0
    sha = str(data.get("last_sha256") or "").strip().lower()
    return {
        "last_version": last_version,
        "last_sha256": sha if SHA256_RE.match(sha) else "",
        "last_synced_at": str(data.get("last_synced_at") or ""),
    }


def _normalize(raw: Any) -> dict[str, Any]:
    data = raw if isinstance(raw, dict) else {}
    mode = str(data.get("mode") or "local").strip().lower()
    if mode not in MODES:
        mode = "local"
    base_url = str(data.get("base_url") or DEFAULT_BASE_URL).strip()
    projects_raw = data.get("projects")
    projects: dict[str, dict[str, Any]] = {}
    if isinstance(projects_raw, dict):
        for key, value in projects_raw.items():
            project_id = str(key).strip()
            if project_id:
                projects[project_id] = _project_entry(value)
    return {
        "mode": mode,
        "base_url": base_url or DEFAULT_BASE_URL,
        "token": str(data.get("token") or ""),
        "ca_pem": str(data.get("ca_pem") or ""),
        "auto_sync": bool(data.get("auto_sync", False)),
        "projects": projects,
    }


def load_config(path: Path | None = None) -> dict[str, Any]:
    """Lee cloud.json; si no existe lo crea en modo local sin tocar la red."""
    target = Path(path).expanduser() if path is not None else config_path()
    if not target.is_file():
        config = _default_config()
        save_config(config, target)
        return config
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise CloudError(
            f"No se pudo leer la configuracion de nube ({target}): corrija o elimine el archivo.",
            status=500,
            code="config",
        ) from exc
    if not isinstance(raw, dict):
        raise CloudError(
            f"La configuracion de nube ({target}) debe ser un objeto JSON.",
            status=500,
            code="config",
        )
    return _normalize(raw)


def save_config(config: dict[str, Any], path: Path | None = None) -> dict[str, Any]:
    """Guarda la configuracion con permisos 0600 de forma atomica."""
    target = Path(path).expanduser() if path is not None else config_path()
    clean = _normalize(config)
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(target.parent, 0o700)
    except OSError:
        pass
    temp = target.with_name(f".{target.name}.{os.getpid()}.tmp")
    try:
        temp.write_text(json.dumps(clean, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.chmod(temp, 0o600)
        os.replace(temp, target)
    except OSError as exc:
        temp.unlink(missing_ok=True)
        raise CloudError(
            f"No se pudo guardar la configuracion de nube en {target}: {exc}",
            status=500,
            code="config",
        ) from exc
    return clean


def public_config(config: dict[str, Any]) -> dict[str, Any]:
    """Vista segura de la configuracion: nunca incluye el token."""
    return {
        "mode": config["mode"],
        "base_url": config["base_url"],
        "ca_pem": config["ca_pem"],
        "auto_sync": bool(config["auto_sync"]),
        "has_token": bool(config["token"]),
    }


def normalize_base_url(raw: str) -> str:
    candidate = str(raw or DEFAULT_BASE_URL).strip().rstrip("/")
    parsed = urlsplit(candidate)
    try:
        host = (parsed.hostname or "").lower()
        parsed.port  # noqa: B018 - valida el puerto
    except ValueError as exc:
        raise CloudError(f"URL de servidor no valida: {candidate!r}", status=400, code="config") from exc
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise CloudError(
            "La URL del servidor no admite credenciales, parametros ni fragmentos.",
            status=400,
            code="config",
        )
    if parsed.scheme == "https" and host:
        return candidate
    if parsed.scheme == "http" and host in ("127.0.0.1", "localhost", "::1"):
        return candidate
    raise CloudError(
        f"URL de servidor no permitida (exige HTTPS): {candidate!r}",
        status=400,
        code="config",
    )


def remote_name(project_id: str) -> str:
    """Nombre remoto `qa-studio-<slug>.db` segun el alcance del token."""
    slug = SLUG_RE.sub("-", str(project_id or "").strip().lower()).strip("-")
    slug = slug[:51].strip("-")
    if not slug:
        raise CloudError(
            "El identificador del proyecto no permite construir un nombre de base remota.",
            status=400,
            code="project",
        )
    return f"qa-studio-{slug}.db"


def _ca_path(config: dict[str, Any]) -> str:
    configured = str(config.get("ca_pem") or "").strip()
    if not configured:
        configured = os.environ.get("QA_STUDIO_CLOUD_CA", "").strip()
    return configured


def _ssl_context(config: dict[str, Any]) -> ssl.SSLContext:
    ca_path = _ca_path(config)
    if not ca_path:
        return ssl.create_default_context()
    ca_file = Path(ca_path).expanduser()
    if not ca_file.is_file():
        raise CloudError(
            f"No se encontro el certificado de CA configurado: {ca_file}",
            status=422,
            code="config",
        )
    try:
        return ssl.create_default_context(cafile=str(ca_file))
    except (OSError, ssl.SSLError) as exc:
        raise CloudError(
            f"No se pudo cargar el certificado de CA {ca_file}: {exc}",
            status=422,
            code="config",
        ) from exc


def _require_token(config: dict[str, Any]) -> str:
    token = str(config.get("token") or "").strip()
    if not token:
        raise CloudError(
            "Falta el token de la aplicacion. Guardelo en Ajustes antes de sincronizar.",
            status=422,
            code="config",
        )
    return token


def _http_error(status: int, payload: Any) -> CloudError:
    detail: dict[str, Any] = {}
    if isinstance(payload, dict):
        raw = payload.get("error")
        if isinstance(raw, dict):
            detail = raw
        else:
            detail = payload
    code = str(detail.get("code") or "")
    message = str(detail.get("message") or "").strip()
    current = payload.get("current") if isinstance(payload, dict) else None
    if status == 401:
        text = "El servidor rechazo el token de la aplicacion (HTTP 401). Verifique el token en Ajustes."
        friendly = "unauthorized"
    elif status == 403:
        text = "El token no tiene alcance sobre esa base de datos (HTTP 403)."
        friendly = "forbidden"
    elif status == 404:
        text = "La base de datos no existe en el servidor (HTTP 404)." + (f" {message}" if message else "")
        friendly = "not_found"
    elif status == 409:
        text = "Conflicto de version (HTTP 409): la base cambio en el servidor." + (
            f" {message}" if message and message != "conflict" else ""
        )
        friendly = "conflict"
    elif status == 411:
        text = "El servidor exige el tamano del archivo (HTTP 411)."
        friendly = "length_required"
    elif status == 413:
        text = "El archivo supera el tamano maximo aceptado por el servidor (HTTP 413)."
        friendly = "too_large"
    elif status in (400, 422):
        text = f"El servidor rechazo la solicitud (HTTP {status}): {message or code or 'sin detalle'}."
        friendly = code or "rejected"
    else:
        text = f"El servidor respondio HTTP {status}: {message or code or 'sin detalle'}."
        friendly = code or "server"
    return CloudError(
        text,
        status=status,
        code=friendly,
        current=current if isinstance(current, dict) else None,
    )


def _request_raw(
    method: str,
    url: str,
    config: dict[str, Any],
    *,
    body: bytes | None = None,
    headers: dict[str, str] | None = None,
    max_bytes: int = MAX_JSON_BYTES,
) -> tuple[int, dict[str, str], bytes]:
    parsed = urlsplit(url)
    try:
        host = parsed.hostname or ""
        port = parsed.port
    except ValueError as exc:
        raise CloudError(f"URL de servidor no valida: {url!r}", status=400, code="config") from exc
    if not host:
        raise CloudError(f"URL de servidor no valida: {url!r}", status=400, code="config")
    target = parsed.path or "/"
    if parsed.query:
        target += "?" + parsed.query
    request_headers = {
        "Authorization": f"Bearer {_require_token(config)}",
        "User-Agent": USER_AGENT,
        "Accept": "application/json, application/octet-stream;q=0.9",
        "Cache-Control": "no-cache",
    }
    if headers:
        request_headers.update(headers)

    connection: http.client.HTTPConnection | None = None
    try:
        if parsed.scheme == "https":
            connection = http.client.HTTPSConnection(
                host,
                port,
                timeout=CONNECT_TIMEOUT,
                context=_ssl_context(config),
            )
        elif parsed.scheme == "http" and host in ("127.0.0.1", "localhost", "::1"):
            connection = http.client.HTTPConnection(host, port, timeout=CONNECT_TIMEOUT)
        else:
            raise CloudError(
                f"URL de servidor no permitida (exige HTTPS): {url!r}",
                status=400,
                code="config",
            )
        connection.connect()
        if connection.sock is not None:
            connection.sock.settimeout(READ_TIMEOUT)
        connection.request(method, target, body=body, headers=request_headers)
        response = connection.getresponse()
        status = response.status
        response_headers = {key.lower(): value for key, value in response.getheaders()}
        data = response.read(max_bytes + 1)
    except CloudError:
        raise
    except ssl.SSLCertVerificationError as exc:
        raise CloudError(
            "El certificado del servidor no se pudo verificar con la CA configurada. "
            "Revise la ruta del certificado PEM en Ajustes.",
            status=502,
            code="tls",
        ) from exc
    except ssl.SSLError as exc:
        raise CloudError(f"No se pudo establecer la conexion TLS con el servidor: {exc}", status=502, code="tls") from exc
    except (socket.timeout, TimeoutError) as exc:
        raise CloudError(
            "Tiempo de espera agotado al comunicarse con el servidor de base de datos.",
            status=502,
            code="timeout",
        ) from exc
    except (http.client.HTTPException, OSError) as exc:
        raise CloudError(
            f"No se pudo conectar con el servidor de base de datos: {exc}",
            status=502,
            code="network",
        ) from exc
    finally:
        if connection is not None:
            connection.close()

    if len(data) > max_bytes:
        raise CloudError(
            f"La respuesta del servidor supera el limite permitido ({max_bytes} bytes).",
            status=502,
            code="size",
        )
    if status >= 400:
        parsed_error: Any = None
        if data:
            try:
                parsed_error = json.loads(data.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                parsed_error = None
        raise _http_error(status, parsed_error)
    return status, response_headers, data


def _request_json(
    method: str,
    url: str,
    config: dict[str, Any],
    *,
    body: bytes | None = None,
    headers: dict[str, str] | None = None,
) -> Any:
    _status, _headers, data = _request_raw(
        method, url, config, body=body, headers=headers, max_bytes=MAX_JSON_BYTES
    )
    if not data:
        return {}
    try:
        return json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise CloudError(
            "El servidor devolvio una respuesta JSON invalida.",
            status=502,
            code="protocol",
        ) from exc


def _database_url(config: dict[str, Any], name: str) -> str:
    base = normalize_base_url(config["base_url"])
    return f"{base}/v1/databases/{name}"


def _entry_map(databases: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    entries: dict[str, dict[str, Any]] = {}
    for item in databases:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()
        if not name:
            continue
        try:
            version = max(0, int(item.get("version") or 0))
        except (TypeError, ValueError):
            version = 0
        entries[name] = {
            "name": name,
            "bytes": int(item.get("bytes") or 0),
            "sha256": str(item.get("sha256") or "").lower(),
            "version": version,
            "updated_at": str(item.get("updated_at") or ""),
            "updated_by": str(item.get("updated_by") or ""),
        }
    return entries


def remote_databases(config: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """Lista las bases visibles para el token (GET /v1/databases)."""
    cfg = config or load_config()
    base = normalize_base_url(cfg["base_url"])
    payload = _request_json("GET", f"{base}/v1/databases", cfg)
    if not isinstance(payload, dict):
        raise CloudError("Respuesta invalida de /v1/databases.", status=502, code="protocol")
    databases = payload.get("databases")
    if not isinstance(databases, list):
        raise CloudError("Respuesta invalida de /v1/databases: falta la lista 'databases'.", status=502, code="protocol")
    return list(_entry_map(databases).values())


def test_connection(config: dict[str, Any] | None = None) -> dict[str, Any]:
    """Verifica salud y alcance del token contra el servidor configurado."""
    cfg = config or load_config()
    base = normalize_base_url(cfg["base_url"])
    _require_token(cfg)
    health = _request_json("GET", f"{base}/v1/health", cfg)
    if not isinstance(health, dict) or health.get("status") != "ok":
        raise CloudError(
            "El servidor no confirmo un estado saludable en /v1/health.",
            status=502,
            code="protocol",
        )
    databases = remote_databases(cfg)
    return {
        "ok": True,
        "base_url": base,
        "service": str(health.get("service") or ""),
        "api_version": health.get("version"),
        "databases": databases,
    }


def _file_state(path: Path | None) -> dict[str, Any]:
    if path is None:
        return {"exists": False, "bytes": 0, "sha256": "", "modified_at": ""}
    file_path = Path(path)
    try:
        stat = file_path.stat()
    except OSError:
        return {"exists": False, "bytes": 0, "sha256": "", "modified_at": ""}
    try:
        digest = hashlib.sha256(file_path.read_bytes()).hexdigest()
    except OSError:
        digest = ""
    return {
        "exists": True,
        "bytes": stat.st_size,
        "sha256": digest,
        "modified_at": datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc)
        .strftime("%Y-%m-%dT%H:%M:%SZ"),
    }


def status(
    project: str = "",
    config: dict[str, Any] | None = None,
    db_path: Path | None = None,
    *,
    remote_entries: dict[str, dict[str, Any]] | None = None,
    remote_error: str = "",
) -> dict[str, Any]:
    """Estado de sincronizacion del proyecto sin devolver el token."""
    cfg = config or load_config()
    project_id = str(project or "").strip()
    if not project_id:
        raise CloudError("Falta el identificador del proyecto.", status=400, code="project")
    name = remote_name(project_id)
    entry = _project_entry(cfg["projects"].get(project_id))
    local = _file_state(db_path)
    if remote_entries is None and cfg["mode"] == "cloud":
        try:
            remote_entries = {item["name"]: item for item in remote_databases(cfg)}
        except CloudError as error:
            remote_error = remote_error or str(error)
            remote_entries = {}
    remote = remote_entries.get(name) if isinstance(remote_entries, dict) else None
    conflict = bool(
        entry["last_sha256"]
        and local["exists"]
        and local["sha256"]
        and local["sha256"] != entry["last_sha256"]
    )
    return {
        "config": public_config(cfg),
        "project": {
            "id": project_id,
            "remote_name": name,
            "local": local,
            "remote": remote,
            "remote_error": remote_error,
            "last_version": entry["last_version"],
            "last_sha256": entry["last_sha256"],
            "last_synced_at": entry["last_synced_at"],
            "conflict": conflict,
        },
    }


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _read_project_db(db_path: Path | None) -> tuple[Path, bytes, str]:
    if db_path is None:
        raise CloudError("El proyecto no tiene una ruta de registro local.", status=422, code="local")
    path = Path(db_path)
    if not path.is_file():
        raise CloudError(
            f"No existe el registro local {path.name}. Sincronice el registro del proyecto antes de subirlo.",
            status=422,
            code="local",
        )
    try:
        data = path.read_bytes()
    except OSError as exc:
        raise CloudError(f"No se pudo leer {path}: {exc}", status=422, code="local") from exc
    if not data.startswith(SQLITE_MAGIC):
        raise CloudError(
            f"El archivo {path.name} no es una base SQLite valida.",
            status=422,
            code="local",
        )
    return path, data, hashlib.sha256(data).hexdigest()


def push(
    project: str,
    config: dict[str, Any] | None = None,
    db_path: Path | None = None,
    *,
    force: bool = False,
    config_path: Path | None = None,
) -> dict[str, Any]:
    """Sube el registry.db local con X-Db-Base-Version = last_version."""
    cfg = config or load_config(config_path)
    project_id = str(project or "").strip()
    if not project_id:
        raise CloudError("Falta el identificador del proyecto.", status=400, code="project")
    if cfg["mode"] != "cloud":
        raise CloudError(
            "La sincronizacion esta desactivada. Active el modo Nube en Ajustes.",
            status=409,
            code="mode",
        )
    name = remote_name(project_id)
    path, data, digest = _read_project_db(db_path)
    entry = _project_entry(cfg["projects"].get(project_id))
    headers = {
        "Content-Type": "application/octet-stream",
        "X-Db-Base-Version": str(entry["last_version"]),
    }
    try:
        payload = _request_json(
            "PUT",
            _database_url(cfg, name),
            cfg,
            body=data,
            headers=headers,
        )
    except CloudError as error:
        if error.status != 409 or not force:
            if error.status == 409:
                current = error.current or {}
                raise CloudError(
                    "Conflicto al subir: la base remota cambio desde la ultima sincronizacion "
                    f"(version remota {current.get('version', 'desconocida')}, "
                    f"version de referencia {entry['last_version']}). "
                    "Descargue la version remota o repita la operacion con 'force'.",
                    status=409,
                    code="conflict",
                    current=current,
                ) from error
            raise
        current = error.current or {}
        headers["X-Db-Base-Version"] = str(int(current.get("version") or 0))
        payload = _request_json(
            "PUT",
            _database_url(cfg, name),
            cfg,
            body=data,
            headers=headers,
        )
    if not isinstance(payload, dict):
        raise CloudError("Respuesta invalida al subir la base.", status=502, code="protocol")
    try:
        version = max(0, int(payload.get("version") or 0))
    except (TypeError, ValueError):
        version = 0
    stored_sha = str(payload.get("sha256") or digest).lower()
    cfg["projects"][project_id] = {
        "last_version": version,
        "last_sha256": stored_sha,
        "last_synced_at": str(payload.get("updated_at") or _now_iso()),
    }
    save_config(cfg, config_path)
    return {
        "ok": True,
        "project": project_id,
        "remote_name": name,
        "version": version,
        "sha256": stored_sha,
        "bytes": len(data),
        "updated_at": cfg["projects"][project_id]["last_synced_at"],
        "local_path": str(path),
    }


def _verify_sqlite(data: bytes, target_dir: Path) -> str:
    if not data.startswith(SQLITE_MAGIC):
        raise CloudError(
            "El servidor devolvio un archivo que no es una base SQLite.",
            status=502,
            code="protocol",
        )
    handle, temp_name = tempfile.mkstemp(prefix=".qa-studio-pull-", suffix=".db", dir=str(target_dir))
    os.close(handle)
    temp = Path(temp_name)
    try:
        temp.write_bytes(data)
        connection = sqlite3.connect(f"file:{temp}?mode=ro&immutable=1", uri=True)
        try:
            row = connection.execute("PRAGMA quick_check;").fetchone()
        finally:
            connection.close()
    except (OSError, sqlite3.Error) as exc:
        raise CloudError(
            f"La base descargada no se pudo verificar: {exc}",
            status=502,
            code="integrity",
        ) from exc
    finally:
        temp.unlink(missing_ok=True)
    if not row or row[0] != "ok":
        detail = row[0] if row else "sin resultado"
        raise CloudError(
            f"La base descargada fallo la verificacion de integridad: {detail}",
            status=502,
            code="integrity",
        )
    return hashlib.sha256(data).hexdigest()


def _backup_path(path: Path) -> Path:
    stamp = int(time.time())
    candidate = path.with_name(f"{path.name}.pre-pull-{stamp}")
    counter = 1
    while candidate.exists():
        candidate = path.with_name(f"{path.name}.pre-pull-{stamp}-{counter}")
        counter += 1
    return candidate


def pull(
    project: str,
    config: dict[str, Any] | None = None,
    db_path: Path | None = None,
    *,
    config_path: Path | None = None,
) -> dict[str, Any]:
    """Reemplaza el registry.db local con el snapshot remoto y deja respaldo."""
    cfg = config or load_config(config_path)
    project_id = str(project or "").strip()
    if not project_id:
        raise CloudError("Falta el identificador del proyecto.", status=400, code="project")
    if cfg["mode"] != "cloud":
        raise CloudError(
            "La sincronizacion esta desactivada. Active el modo Nube en Ajustes.",
            status=409,
            code="mode",
        )
    if db_path is None:
        raise CloudError("El proyecto no tiene una ruta de registro local.", status=422, code="local")
    path = Path(db_path)
    name = remote_name(project_id)
    entry = _project_entry(cfg["projects"].get(project_id))
    local = _file_state(path)
    if entry["last_sha256"] and local["exists"] and local["sha256"] != entry["last_sha256"]:
        raise CloudError(
            "Conflicto al bajar: el registro local cambio desde la ultima sincronizacion. "
            "Suba los cambios locales o mueva el archivo antes de descargar la version remota.",
            status=409,
            code="conflict",
        )

    _status, headers, data = _request_raw(
        "GET",
        _database_url(cfg, name),
        cfg,
        headers={"Accept": "application/octet-stream"},
        max_bytes=MAX_SNAPSHOT_BYTES,
    )
    remote_sha = str(headers.get("x-db-sha256") or "").strip().lower()
    digest = hashlib.sha256(data).hexdigest()
    if remote_sha and SHA256_RE.match(remote_sha) and remote_sha != digest:
        raise CloudError(
            "La base descargada no coincide con el SHA-256 informado por el servidor.",
            status=502,
            code="integrity",
        )
    effective_sha = remote_sha if SHA256_RE.match(remote_sha) else digest
    try:
        version = max(0, int(headers.get("x-db-version") or 0))
    except (TypeError, ValueError):
        version = 0

    if local["exists"] and local["sha256"] == effective_sha:
        cfg["projects"][project_id] = {
            "last_version": version or entry["last_version"],
            "last_sha256": effective_sha,
            "last_synced_at": entry["last_synced_at"] or _now_iso(),
        }
        save_config(cfg, config_path)
        return {
            "ok": True,
            "changed": False,
            "project": project_id,
            "remote_name": name,
            "version": version,
            "sha256": effective_sha,
            "bytes": len(data),
            "backup": "",
            "local_path": str(path),
        }

    path.parent.mkdir(parents=True, exist_ok=True)
    _verify_sqlite(data, path.parent)
    backup = ""
    if path.is_file():
        backup_path = _backup_path(path)
        try:
            shutil.copy2(path, backup_path)
        except OSError as exc:
            raise CloudError(
                f"No se pudo crear el respaldo previo a la descarga: {exc}",
                status=500,
                code="backup",
            ) from exc
        backup = str(backup_path)

    temp = path.with_name(f".{path.name}.pull-{os.getpid()}-{uuid.uuid4().hex[:8]}")
    try:
        temp.write_bytes(data)
        if path.is_file():
            try:
                shutil.copymode(path, temp)
            except OSError:
                pass
        os.replace(temp, path)
    except OSError as exc:
        temp.unlink(missing_ok=True)
        raise CloudError(
            f"No se pudo reemplazar el registro local {path}: {exc}",
            status=500,
            code="local",
        ) from exc

    cfg["projects"][project_id] = {
        "last_version": version,
        "last_sha256": effective_sha,
        "last_synced_at": _now_iso(),
    }
    save_config(cfg, config_path)
    return {
        "ok": True,
        "changed": True,
        "project": project_id,
        "remote_name": name,
        "version": version,
        "sha256": effective_sha,
        "bytes": len(data),
        "backup": backup,
        "local_path": str(path),
    }


__all__ = [
    "CONFIG_DIR",
    "CONFIG_NAME",
    "CloudError",
    "DEFAULT_BASE_URL",
    "config_path",
    "load_config",
    "normalize_base_url",
    "public_config",
    "pull",
    "push",
    "remote_databases",
    "remote_name",
    "save_config",
    "status",
    "test_connection",
]
