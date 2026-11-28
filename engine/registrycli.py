"""Verbos `registry` del CLI: sincronizacion idempotente y busqueda en SQLite."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from engine import registry


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="qa-engine registry",
        description="Registro consultable de casos por proyecto (SQLite generado).",
    )
    sub = parser.add_subparsers(dest="command", required=True)
    sync = sub.add_parser("sync", help="Reconstruye registry.db desde plan, modelos y YAML")
    sync.add_argument("--results", action="append", default=[], help="results.json explicito")
    sync.add_argument("--dry-run", action="store_true")
    search = sub.add_parser("search", help="Consulta por id, modulo, estado o texto")
    search.add_argument("--id", default="")
    search.add_argument("--module", default="")
    search.add_argument("--state", default="")
    search.add_argument("--text", default="")
    search.add_argument("--limit", type=int, default=0)
    search.add_argument("--json", action="store_true")
    return parser


def _results(paths: list[str]) -> list[Path] | None:
    if not paths:
        return None
    return [Path(path).expanduser() for path in paths]


def run_sync(project, args: argparse.Namespace) -> int:
    inventory = registry.collect(project, results=_results(args.results))
    if inventory.errors:
        for issue in inventory.errors:
            print(issue.format(), file=sys.stderr)
        print(f"ERROR: inventario con {len(inventory.errors)} errores; no se escribio el registro", file=sys.stderr)
        return 1
    indexed = sum(1 for entry in inventory.entries if entry.in_plan)
    models = sum(1 for entry in inventory.entries if entry.source == "model")
    if args.dry_run:
        print(
            f"dry_run=1 casos={len(inventory.entries)} indexados={indexed} modelos={models} "
            f"db={registry.db_path(project)}"
        )
        return 0
    registry.write_inventory(registry.db_path(project), inventory)
    print(
        f"casos={len(inventory.entries)} indexados={indexed} modelos={models} "
        f"advertencias={len(inventory.issues)} db={registry.db_path(project)}"
    )
    return 0


def run_search(project, args: argparse.Namespace) -> int:
    if not registry.database_exists(project):
        inventory = registry.sync(project)
        print(f"registry sincronizado casos={len(inventory.entries)}", file=sys.stderr)
    rows = registry.search(
        project,
        case_id=args.id,
        module=args.module,
        state=args.state,
        text=args.text,
        limit=args.limit,
    )
    if args.json:
        print(json.dumps(rows, ensure_ascii=False, indent=2))
        return 0
    print(f"{'ID':10s} {'MODULE':14s} {'STATE':16s} {'SOURCE':7s} {'LAST':9s} {'DUR':>7s}  TITLE")
    for row in rows:
        duration = float(row.get("last_duration_s") or 0.0)
        print(
            f"{row['id']:10s} {row.get('module') or '':14s} {row.get('state') or '':16s} "
            f"{row.get('source') or '':7s} {row.get('last_status') or '-':9s} {duration:7.1f}  "
            f"{row.get('title') or ''}"
        )
    print(f"# total={len(rows)}")
    return 0


HANDLERS = {"sync": run_sync, "search": run_search}


def main(project, argv: list[str]) -> int:
    args = build_parser().parse_args(argv)
    return HANDLERS[args.command](project, args)


__all__ = ["build_parser", "main"]
