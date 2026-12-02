#!/usr/bin/env python3
"""Construccion de release (.deb + latest.json) y publicacion hacia Cloudflare Worker + R2."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

PACKAGING_DIR = Path(__file__).resolve().parent
REPO_ROOT = PACKAGING_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import build_deb  # noqa: E402
from studio.updater import DEFAULT_UPDATE_URL, parse_semver, resolve_update_url  # noqa: E402

INIT_FILE = REPO_ROOT / "studio" / "__init__.py"
WORKER_PKG_FILE = REPO_ROOT / "updates-worker" / "package.json"
VERSION_LINE_RE = re.compile(r'^(__version__\s*=\s*")([^"]+)(")', re.MULTILINE)
DEFAULT_SIGNING_KEY = Path.home() / ".config" / "qa-studio" / "update_signing.key"


def read_current_version() -> str:
    text = INIT_FILE.read_text(encoding="utf-8")
    match = VERSION_LINE_RE.search(text)
    if not match:
        raise RuntimeError(f"No se encontro __version__ en {INIT_FILE}")
    return match.group(2)


def compute_bumped_version(current: str, bump: str) -> str:
    major, minor, patch = parse_semver(current)
    if bump == "major":
        return f"{major + 1}.0.0"
    if bump == "minor":
        return f"{major}.{minor + 1}.0"
    if bump == "patch":
        return f"{major}.{minor}.{patch + 1}"
    raise ValueError(f"Tipo de incremento desconocido: {bump!r}")


def write_version(new_version: str) -> None:
    parse_semver(new_version)
    init_text = INIT_FILE.read_text(encoding="utf-8")
    updated_init, count = VERSION_LINE_RE.subn(rf"\g<1>{new_version}\g<3>", init_text, count=1)
    if count != 1:
        raise RuntimeError(f"No se pudo actualizar __version__ en {INIT_FILE}")
    INIT_FILE.write_text(updated_init, encoding="utf-8")

    if WORKER_PKG_FILE.is_file():
        pkg = json.loads(WORKER_PKG_FILE.read_text(encoding="utf-8"))
        pkg["version"] = new_version
        WORKER_PKG_FILE.write_text(json.dumps(pkg, indent=2) + "\n", encoding="utf-8")


def resolve_admin_token(explicit: str = "") -> str:
    if explicit.strip():
        return explicit.strip()
    env_token = os.environ.get("ADMIN_TOKEN", "").strip()
    if env_token:
        return env_token
    token_file = Path.home() / ".config" / "qa-studio" / "admin_token"
    if token_file.is_file():
        return token_file.read_text(encoding="utf-8").strip()
    return ""


def build_manifest(deb_path: Path, version: str, base_url: str, notes: str = "") -> dict:
    payload = deb_path.read_bytes()
    sha256 = hashlib.sha256(payload).hexdigest()
    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return {
        "version": version,
        "notes": notes.strip() or f"Release QA Studio v{version}",
        "pub_date": now_iso,
        "platforms": {
            "linux-deb": {
                "filename": deb_path.name,
                "url": f"{base_url}/{deb_path.name}",
                "sha256": sha256,
                "size": len(payload),
            }
        },
    }


def upload_artifact(base_url: str, token: str, remote_name: str, data: bytes) -> dict:
    url = f"{base_url}/admin/{remote_name}"
    req = urllib.request.Request(
        url,
        data=data,
        method="PUT",
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/octet-stream",
            "Content-Length": str(len(data)),
            "User-Agent": "QAStudio-Publisher/1.0",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            body = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")
        raise RuntimeError(f"Error HTTP {exc.code} al subir {remote_name}: {detail}") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise RuntimeError(f"Error de red al subir {remote_name}: {exc}") from exc
    if not body.get("ok"):
        raise RuntimeError(f"Respuesta inesperada al subir {remote_name}: {body}")
    return body


def resolve_signing_key(explicit: str = "") -> Path:
    candidate = explicit.strip() or os.environ.get("QA_UPDATE_SIGNING_KEY", "").strip()
    return Path(candidate).expanduser().resolve() if candidate else DEFAULT_SIGNING_KEY


def sign_manifest(manifest_bytes: bytes, key_path: Path) -> bytes:
    openssl = shutil.which("openssl")
    if not openssl:
        raise RuntimeError("openssl no esta disponible para firmar latest.json")
    if not key_path.is_file():
        raise RuntimeError(f"clave de firma no encontrada: {key_path}")
    with tempfile.TemporaryDirectory(prefix="qa-studio-sign-") as tmp:
        tmp_dir = Path(tmp)
        manifest_path = tmp_dir / "latest.json"
        signature_path = tmp_dir / "latest.json.sig"
        manifest_path.write_bytes(manifest_bytes)
        completed = subprocess.run(
            [
                openssl,
                "pkeyutl",
                "-sign",
                "-inkey",
                str(key_path),
                "-rawin",
                "-in",
                str(manifest_path),
                "-out",
                str(signature_path),
            ],
            capture_output=True,
            timeout=15,
        )
        if completed.returncode != 0:
            detail = completed.stderr.decode(errors="replace").strip()
            raise RuntimeError(f"openssl no pudo firmar latest.json: {detail}")
        return signature_path.read_bytes()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="publish_update",
        description="Empaqueta QA Studio (.deb + latest.json) y publica la actualizacion en Cloudflare R2.",
    )
    group = parser.add_mutually_exclusive_group()
    group.add_argument(
        "--bump",
        choices=("patch", "minor", "major"),
        help="Incrementa __version__ antes de empaquetar",
    )
    group.add_argument("--set-version", default="", help="Fija una version explicita X.Y.Z")
    parser.add_argument("--notes", default="", help="Notas de la version para latest.json")
    parser.add_argument(
        "--url",
        default="",
        help=f"URL del Worker en Cloudflare (por defecto {DEFAULT_UPDATE_URL})",
    )
    parser.add_argument(
        "--token",
        default="",
        help="ADMIN_TOKEN (por defecto variable ADMIN_TOKEN o ~/.config/qa-studio/admin_token)",
    )
    parser.add_argument("--out-dir", default=str(REPO_ROOT / "dist"), help="Directorio de artefactos")
    parser.add_argument(
        "--signing-key",
        default="",
        help=f"Clave privada Ed25519 para latest.json (por defecto {DEFAULT_SIGNING_KEY})",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Genera el .deb y latest.json localmente sin subir a Cloudflare",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        current = read_current_version()
        version = current
        if args.set_version:
            version = args.set_version.strip().lstrip("v")
            write_version(version)
        elif args.bump:
            version = compute_bumped_version(current, args.bump)
            write_version(version)

        base_url = resolve_update_url(args.url)
        out_dir = Path(args.out_dir).expanduser().resolve()
        deb_path = build_deb.build_deb(out_dir, version=version)
        manifest = build_manifest(deb_path, version=version, base_url=base_url, notes=args.notes)
        manifest_path = out_dir / "latest.json"
        manifest_bytes = (json.dumps(manifest, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
        manifest_path.write_bytes(manifest_bytes)

        signing_key = resolve_signing_key(args.signing_key)
        signature_bytes = sign_manifest(manifest_bytes, signing_key)
        (out_dir / "latest.json.sig").write_bytes(signature_bytes)

        deb_info = manifest["platforms"]["linux-deb"]
        print(
            f"prepared version={version} deb={deb_path.name} "
            f"size={deb_info['size']} sha256={deb_info['sha256']}"
        )

        if args.dry_run:
            print(f"dry-run manifest={manifest_path}")
            return 0

        token = resolve_admin_token(args.token)
        if not token:
            print(
                "ERROR: falta ADMIN_TOKEN (--token, variable ADMIN_TOKEN o ~/.config/qa-studio/admin_token).",
                file=sys.stderr,
            )
            return 2

        deb_bytes = deb_path.read_bytes()
        uploaded_deb = upload_artifact(base_url, token, deb_path.name, deb_bytes)
        if uploaded_deb.get("sha256") != deb_info["sha256"]:
            raise RuntimeError(
                f"SHA-256 remoto ({uploaded_deb.get('sha256')}) no coincide con local ({deb_info['sha256']})"
            )
        print(f"uploaded {deb_path.name} -> {base_url}/{deb_path.name}")

        uploaded_signature = upload_artifact(base_url, token, "latest.json.sig", signature_bytes)
        print(
            f"uploaded latest.json.sig ({uploaded_signature.get('size')} bytes) -> {base_url}/latest.json.sig"
        )

        uploaded_manifest = upload_artifact(base_url, token, "latest.json", manifest_bytes)
        print(f"uploaded latest.json ({uploaded_manifest.get('size')} bytes) -> {base_url}/latest.json")
        return 0
    except Exception as error:  # noqa: BLE001
        print(f"ERROR: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
