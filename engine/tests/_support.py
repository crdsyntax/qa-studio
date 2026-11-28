"""Utilidades de prueba: proyecto temporal autocontenido y maestro falso."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

QA_ROOT = Path(__file__).resolve().parents[2]
if str(QA_ROOT) not in sys.path:
    sys.path.insert(0, str(QA_ROOT))

FAKE_MAESTRO = '''#!/usr/bin/env python3
import os
import sys
from pathlib import Path

args = sys.argv[1:]
log = os.environ.get("FAKE_MAESTRO_LOG")
if log:
    with open(log, "a", encoding="utf-8") as handle:
        handle.write(" ".join(args) + "\\n")
if "--version" in args:
    print("2.0.0-fake")
    raise SystemExit(0)
target = Path(args[-1])
output = Path(args[args.index("--output") + 1])
files = sorted(target.glob("*.yaml")) if target.is_dir() else [target]
items = [
    '<testcase id="%s" name="%s caso" classname="flow" time="2.5"></testcase>'
    % (item.stem, item.stem)
    for item in files
]
output.parent.mkdir(parents=True, exist_ok=True)
output.write_text(
    "<?xml version='1.0' encoding='UTF-8'?><testsuite tests='%d'>%s</testsuite>"
    % (len(items), "".join(items)),
    encoding="utf-8",
)
print("fake maestro", len(items))
'''


def make_fake_maestro(path: Path) -> Path:
    path.write_text(FAKE_MAESTRO, encoding="utf-8")
    path.chmod(0o755)
    return path


def run_args(**overrides) -> argparse.Namespace:
    values = {
        "verb": "run",
        "serial": "",
        "devices": "",
        "package": None,
        "maestro": None,
        "case": "",
        "module": "",
        "tier": "full",
        "changed_since": "",
        "include_quarantine": False,
        "label": "",
        "out": "",
        "batch": True,
        "screenshots": "on-fail",
        "case_timeout": 180,
        "module_timeout": 0,
        "step_timeout": None,
        "attempts": 1,
        "no_device_setup": False,
        "lint_waits": False,
        "list": False,
        "dry_run": False,
    }
    values.update(overrides)
    return argparse.Namespace(**values)


def make_project(root: Path, case_id_pattern: str = r"(TMP-\d+)") -> Path:
    """Proyecto temporal minimo, sin dispositivo, con flujos y un caso YAML."""
    (root / "app").mkdir(parents=True, exist_ok=True)
    cases = root / "functional" / "cases" / "demo"
    cases.mkdir(parents=True, exist_ok=True)
    flows = root / "functional" / "flows"
    flows.mkdir(parents=True, exist_ok=True)
    (root / "functional" / "models" / "demo").mkdir(parents=True, exist_ok=True)
    data = root / "functional" / "data"
    data.mkdir(parents=True, exist_ok=True)
    (root / "out").mkdir(parents=True, exist_ok=True)

    (cases / "TMP-01.yaml").write_text(
        "appId: com.example.tmp\nname: TMP-01 historico\n---\n- launchApp\n",
        encoding="utf-8",
    )
    for name, body in (
        ("launch", "- launchApp\n"),
        ("clear-state", "- back\n"),
        ("set-offline", "- back\n"),
        ("ensure-online", "- back\n"),
        ("discard-draft", "- back\n"),
    ):
        (flows / f"{name}.yaml").write_text(
            f"appId: com.example.tmp\n---\n{body}", encoding="utf-8"
        )
    plan = {
        "cases": [
            {
                "id": "TMP-01",
                "title": "Caso historico",
                "module": "demo",
                "automation": "auto",
                "flow": "cases/demo/TMP-01.yaml",
            }
        ]
    }
    tiers = {"tiers": {"smoke": {"cases": [{"id": "TMP-01", "justification": "unico"}]}}}
    (data / "plan.json").write_text(json.dumps(plan), encoding="utf-8")
    (data / "tiers.json").write_text(json.dumps(tiers), encoding="utf-8")
    (data / "quarantine.json").write_text(json.dumps({"cases": []}), encoding="utf-8")
    (data / "module_map.json").write_text(json.dumps({"mappings": []}), encoding="utf-8")
    config = {
        "id": "tmp-project",
        "name": "Proyecto temporal",
        "platform": "android",
        "package": "com.example.tmp",
        "appRoot": "app",
        "outputRoot": "out",
        "devices": [{"serial": "TMP-0001", "label": "Emulador", "role": "primary"}],
        "modules": ["demo"],
        "session": {"mode": "none"},
        "caseIdPattern": case_id_pattern,
        "caseModel": {
            "models": "functional/models",
            "flows": {
                "setOffline": "functional/flows/set-offline.yaml",
                "setOnline": "functional/flows/ensure-online.yaml",
            },
            "preconditions": {
                "session": {"flow": "functional/flows/ensure-online.yaml"},
                "clean": {"flow": "functional/flows/clear-state.yaml"},
            },
        },
        "paths": {
            "plan": "functional/data/plan.json",
            "tiers": "functional/data/tiers.json",
            "quarantine": "functional/data/quarantine.json",
            "moduleMap": "functional/data/module_map.json",
            "cases": "functional/cases",
            "flows": "functional/flows",
        },
    }
    path = root / "project.json"
    path.write_text(json.dumps(config), encoding="utf-8")
    return path


MODEL_TMP_02 = """id: TMP-02
title: Caso declarativo de ejemplo
module: demo
jira: {key: TMP-02, parent: TMP-1}
priority: alta
env:
  VALUE: "42"
preconditions: [session]
steps:
  - open: {}
  - tap: {testId: demo-button}
  - type: {testId: demo-input, value: "{{VALUE}}"}
  - assert: {testId: demo-result, state: visible}
teardown: [clear-state]
"""


def write_model(root: Path, text: str, module: str = "demo", case_id: str = "TMP-02") -> Path:
    path = root / "functional" / "models" / module / f"{case_id}.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def write_results(root: Path, run_id: str, finished_at: str, cases: list[dict]) -> Path:
    path = root / "out" / run_id
    path.mkdir(parents=True, exist_ok=True)
    payload = {"run_id": run_id, "finished_at": finished_at, "cases": cases}
    (path / "results.json").write_text(json.dumps(payload), encoding="utf-8")
    return path
