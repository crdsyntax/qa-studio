"""Punto de entrada del motor: --project <ruta> <verbo> [opciones]."""

from __future__ import annotations

import argparse
import dataclasses
import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from engine import RunnerError, SessionError
from engine import casecli
from engine import devicecli
from engine import plan as plan_module
from engine import project as project_module
from engine import registrycli
from engine import registry
from engine import runner
from engine import scaffold

VERBS = ("run", "list", "plan", "lint")
SCREENSHOT_MODES = ("on-fail", "always", "never")
SUBCOMMANDS = ("cases", "registry", "device")
VALUE_OPTIONS = {
    "--project",
    "--target",
    "--serial",
    "--devices",
    "--package",
    "--maestro",
    "--case",
    "--module",
    "--tier",
    "--changed-since",
    "--label",
    "--out",
    "--screenshots",
    "--case-timeout",
    "--module-timeout",
    "--step-timeout",
    "--attempts",
    "--ids",
    "--csv",
    "--title",
    "--jira-parent",
    "--priority",
    "--search",
    "--state",
    "--results",
    "--id",
    "--text",
    "--limit",
    "--port",
    "--record",
    "--session",
    "--value",
    "--from",
    "--to",
    "--duration",
    "--index",
}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="qa-engine",
        description="Motor generico de suites funcionales sobre Maestro (Android y web).",
    )
    parser.add_argument(
        "verb",
        nargs="?",
        default="run",
        choices=VERBS,
        help="run (por defecto), list, plan o lint",
    )
    parser.add_argument(
        "--project",
        required=True,
        help="Ruta al project.json o al directorio que lo contiene",
    )
    parser.add_argument(
        "--target",
        default="",
        help="Destino declarado en targets[] (por defecto el primero)",
    )
    parser.add_argument("--serial", default=None, help="Serial del dispositivo (por defecto el del proyecto)")
    parser.add_argument(
        "--devices", default="", help="Varios dispositivos separados por coma (experimental)"
    )
    parser.add_argument("--package", default=None, help="Paquete Android; sobrescribe project.json")
    parser.add_argument("--maestro", default=None, help="Ruta al binario maestro")
    parser.add_argument("--case", default="", help="IDs separados por coma")
    parser.add_argument("--module", default="", help="Modulos separados por coma")
    parser.add_argument(
        "--tier", choices=plan_module.TIERS, default="full", help="Nivel de ejecucion: smoke, module o full"
    )
    parser.add_argument(
        "--changed-since",
        default="",
        help="Ejecuta los modulos afectados por git diff --name-only <rev>...HEAD mas smoke",
    )
    parser.add_argument(
        "--include-quarantine",
        action="store_true",
        help="Incluye los casos declarados en cuarentena",
    )
    parser.add_argument("--label", default="", help="Etiqueta libre para el nombre de la corrida")
    parser.add_argument(
        "--out",
        default="",
        help="Directorio de salida; una ruta relativa se resuelve contra outputRoot",
    )
    parser.add_argument(
        "--batch",
        action="store_true",
        default=True,
        help="Un proceso Maestro por modulo (por defecto)",
    )
    parser.add_argument("--no-batch", dest="batch", action="store_false", help="Un proceso por caso")
    parser.add_argument(
        "--screenshots",
        choices=SCREENSHOT_MODES,
        default="on-fail",
        help="Capturas: on-fail (por defecto), always o never",
    )
    parser.add_argument(
        "--case-timeout",
        type=int,
        default=None,
        help="Timeout por caso en modo single y base del timeout por modulo en batch (s)",
    )
    parser.add_argument(
        "--module-timeout",
        type=int,
        default=0,
        help="Timeout explicito por modulo en batch (s); 0 = case-timeout x casos",
    )
    parser.add_argument(
        "--step-timeout",
        type=int,
        default=None,
        help="timeout (ms) aplicado a los extendedWaitUntil sin timeout en el arbol temporal",
    )
    parser.add_argument(
        "--attempts",
        type=int,
        default=3,
        help="Intentos maximos por caso automatizado (minimo 1)",
    )
    parser.add_argument(
        "--no-device-setup",
        action="store_true",
        help="No modifica animaciones, stay-on ni heads-up del dispositivo",
    )
    parser.add_argument(
        "--lint-waits", action="store_true", help="Reporta esperas sin timeout o por encima del umbral"
    )
    parser.add_argument("--list", action="store_true", help="Lista los casos seleccionados")
    parser.add_argument(
        "--dry-run", action="store_true", help="Muestra la seleccion sin ejecutar Maestro"
    )
    return parser


def parse_args(argv: list[str]) -> argparse.Namespace:
    return build_parser().parse_args(argv)


def split_subcommand(argv: list[str]) -> tuple[int | None, str | None]:
    """Localiza el primer `cases` o `registry` que no sea valor de una opcion."""
    for index, token in enumerate(argv):
        if token in SUBCOMMANDS:
            if index and argv[index - 1] in VALUE_OPTIONS:
                continue
            return index, token
    return None, None


def extract_project(argv: list[str]) -> tuple[str | None, list[str]]:
    """Extrae `--project` de cualquier posicion y devuelve el resto."""
    return extract_option(argv, "--project")


def extract_option(argv: list[str], name: str) -> tuple[str | None, list[str]]:
    """Extrae una opcion con valor de cualquier posicion y devuelve el resto."""
    value: str | None = None
    remaining: list[str] = []
    prefix = name + "="
    index = 0
    while index < len(argv):
        token = argv[index]
        if token == name and index + 1 < len(argv):
            value = argv[index + 1]
            index += 2
            continue
        if token.startswith(prefix):
            value = token.split("=", 1)[1]
            index += 1
            continue
        remaining.append(token)
        index += 1
    return value, remaining


def dispatch_subcommand(argv: list[str], index: int, name: str) -> int:
    project_arg, rest = extract_project(argv[:index] + argv[index + 1 :])
    target_arg, rest = extract_option(rest, "--target")
    if not project_arg:
        print("ERROR: falta --project", file=sys.stderr)
        return 2
    try:
        project = project_module.select_target(
            project_module.load_project(project_arg), target_arg or ""
        )
        if name == "cases":
            module = casecli
        elif name == "registry":
            module = registrycli
        else:
            module = devicecli
        return module.main(project, rest)
    except registry.RegistryError as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 1
    except RunnerError as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("Interrumpido por el operador.", file=sys.stderr)
        return 130


def normalize_args(
    project: project_module.Project, args: argparse.Namespace
) -> argparse.Namespace:
    """Completa los valores que dependen del contrato del proyecto."""
    if args.case_timeout is None:
        args.case_timeout = project.case_timeout_s
    if args.step_timeout is None and project.step_timeout_ms is not None:
        args.step_timeout = project.step_timeout_ms
    if args.verb == "list":
        args.list = True
    if args.verb == "lint":
        args.lint_waits = True
    if args.verb == "plan":
        args.dry_run = True
    return args


def main(argv: list[str] | None = None) -> int:
    arguments = list(sys.argv[1:] if argv is None else argv)
    if arguments and arguments[0] == "init":
        return scaffold.main(arguments[1:])
    index, subcommand = split_subcommand(arguments)
    if index is not None and subcommand is not None:
        return dispatch_subcommand(arguments, index, subcommand)
    args = parse_args(arguments)
    try:
        project = project_module.select_target(
            project_module.load_project(args.project), args.target
        )
        if args.package and args.package != project.package:
            project = dataclasses.replace(project, package=args.package)
        args = normalize_args(project, args)
        return runner.execute(project, args)
    except SessionError as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 2
    except RunnerError as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("Interrumpido por el operador.", file=sys.stderr)
        return 130


if __name__ == "__main__":
    sys.exit(main())
