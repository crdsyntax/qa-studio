#!/usr/bin/env python3
"""Constructor determinista del paquete Debian (.deb) para QA Studio."""

from __future__ import annotations

import argparse
import math
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

PACKAGING_DIR = Path(__file__).resolve().parent
REPO_ROOT = PACKAGING_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from studio import __version__  # noqa: E402

PACKAGE_NAME = "qa-studio"
LAUNCHER_SCRIPT = """#!/bin/sh
set -e
exec /usr/bin/python3 /usr/lib/qa-studio/studio/desktop.py "$@"
"""


def _copy_clean_tree(src: Path, dst: Path) -> None:
    dst.mkdir(parents=True, exist_ok=True)
    for item in sorted(src.iterdir()):
        if item.name in ("__pycache__", "tests", ".DS_Store") or item.suffix == ".pyc":
            continue
        target = dst / item.name
        if item.is_dir():
            _copy_clean_tree(item, target)
        elif item.is_file():
            shutil.copy2(item, target)
            target.chmod(0o644)


def _normalize_dir_permissions(root: Path) -> None:
    for dirpath, _dirnames, filenames in os.walk(root):
        Path(dirpath).chmod(0o755)
        for fname in filenames:
            fpath = Path(dirpath) / fname
            if fpath.parent.name == "bin" or fpath.parent.name == "DEBIAN":
                continue
            fpath.chmod(0o644)


def _installed_size_kib(stage_dir: Path) -> int:
    total_bytes = 0
    for dirpath, _dirnames, filenames in os.walk(stage_dir):
        if Path(dirpath).name == "DEBIAN":
            continue
        for fname in filenames:
            total_bytes += (Path(dirpath) / fname).stat().st_size
    return max(1, math.ceil(total_bytes / 1024))


def build_deb(output_dir: Path | None = None, version: str = __version__) -> Path:
    dpkg_deb = shutil.which("dpkg-deb")
    if not dpkg_deb:
        raise RuntimeError("No se encontro 'dpkg-deb' en el sistema.")

    out_root = (output_dir or (REPO_ROOT / "dist")).expanduser().resolve()
    out_root.mkdir(parents=True, exist_ok=True)
    deb_path = out_root / f"{PACKAGE_NAME}_{version}_all.deb"

    with tempfile.TemporaryDirectory(prefix="qa-studio-deb-") as temp:
        stage = Path(temp) / f"{PACKAGE_NAME}_{version}_all"
        lib_root = stage / "usr" / "lib" / PACKAGE_NAME
        bin_dir = stage / "usr" / "bin"
        apps_dir = stage / "usr" / "share" / "applications"
        icons_dir = stage / "usr" / "share" / "icons" / "hicolor" / "scalable" / "apps"
        doc_dir = stage / "usr" / "share" / "doc" / PACKAGE_NAME
        debian_dir = stage / "DEBIAN"

        for directory in (lib_root, bin_dir, apps_dir, icons_dir, doc_dir, debian_dir):
            directory.mkdir(parents=True, exist_ok=True)

        _copy_clean_tree(REPO_ROOT / "engine", lib_root / "engine")
        _copy_clean_tree(REPO_ROOT / "studio", lib_root / "studio")
        _copy_clean_tree(REPO_ROOT / "packaging", lib_root / "packaging")
        # Excluir el script de construccion dentro de /usr/lib/qa-studio/packaging
        bundled_builder = lib_root / "packaging" / "build_deb.py"
        if bundled_builder.exists():
            bundled_builder.unlink()

        shutil.copy2(PACKAGING_DIR / "qa-studio.desktop", apps_dir / "qa-studio.desktop")
        shutil.copy2(PACKAGING_DIR / "qa-studio.svg", icons_dir / "qa-studio.svg")
        if (REPO_ROOT / "README.md").is_file():
            shutil.copy2(REPO_ROOT / "README.md", doc_dir / "README.md")

        launcher = bin_dir / PACKAGE_NAME
        launcher.write_text(LAUNCHER_SCRIPT, encoding="utf-8")

        _normalize_dir_permissions(stage)
        launcher.chmod(0o755)

        installed_kib = _installed_size_kib(stage)
        control_text = (
            f"Package: {PACKAGE_NAME}\n"
            f"Version: {version}\n"
            "Section: devel\n"
            "Priority: optional\n"
            "Architecture: all\n"
            "Maintainer: QA Studio Engineering <qa-studio@localhost>\n"
            "Depends: python3 (>= 3.10), python3-gi, gir1.2-gtk-3.0, gir1.2-webkit2-4.1 | gir1.2-webkit2-4.0\n"
            "Recommends: adb, default-jre-headless\n"
            f"Installed-Size: {installed_kib}\n"
            "Description: Motor declarativo y aplicacion de escritorio para pruebas funcionales QA\n"
            " QA Studio integra un motor desacoplado multi-proyecto y multi-plataforma\n"
            " sobre Maestro (Android y navegadores web) con registro SQLite declarativo,\n"
            " compilador de modelos y ventana nativa basada en GTK 3 y WebKit2GTK.\n"
        )
        control_file = debian_dir / "control"
        control_file.write_text(control_text, encoding="utf-8")
        control_file.chmod(0o644)

        cmd = [dpkg_deb, "--build", "--root-owner-group", str(stage), str(deb_path)]
        completed = subprocess.run(cmd, capture_output=True, text=True)
        if completed.returncode != 0:
            raise RuntimeError(
                f"dpkg-deb fallo ({completed.returncode}): {completed.stderr or completed.stdout}"
            )

    return deb_path


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="build_deb",
        description="Construye el paquete instalable .deb de QA Studio.",
    )
    parser.add_argument(
        "--out-dir",
        default=str(REPO_ROOT / "dist"),
        help="Directorio de salida para el archivo .deb (por defecto dist/)",
    )
    parser.add_argument(
        "--version",
        default=__version__,
        help=f"Version del paquete (por defecto {__version__})",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        artifact = build_deb(Path(args.out_dir), version=args.version)
    except RuntimeError as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 1
    size_kb = round(artifact.stat().st_size / 1024, 1)
    print(f"built {artifact} size={size_kb}KB")
    return 0


if __name__ == "__main__":
    sys.exit(main())
