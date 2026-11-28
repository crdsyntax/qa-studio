#!/usr/bin/env python3
"""Pruebas de la logica del motor funcional sobre un proyecto sintetico autocontenido."""

from __future__ import annotations

import argparse
import atexit
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

QA_ROOT = Path(__file__).resolve().parents[2]
if str(QA_ROOT) not in sys.path:
    sys.path.insert(0, str(QA_ROOT))

from engine import RunnerError
from engine import batch
from engine import device
from engine import plan as plan_module
from engine import project as project_module
from engine import report
from engine import runner
from engine import workspace as workspace_module

_SUITE_TEMP = tempfile.TemporaryDirectory(prefix="qa-engine-runner-test-")
atexit.register(_SUITE_TEMP.cleanup)


def _build_synthetic_suite(root: Path) -> project_module.Project:
    """Construye un proyecto multi-modulo autocontenido con smoke, cuarentena y mapeos."""
    (root / "app").mkdir(parents=True, exist_ok=True)
    flows = root / "functional" / "flows"
    flows.mkdir(parents=True, exist_ok=True)
    (flows / "launch.yaml").write_text("appId: com.example.suite\n---\n- launchApp\n", encoding="utf-8")
    (flows / "ensure-session.yaml").write_text("appId: com.example.suite\n---\n- launchApp\n", encoding="utf-8")

    modules = ("contenido", "pedidos", "solicitudes", "revisiones", "offline", "ux")
    for mod in modules:
        (root / "functional" / "cases" / mod).mkdir(parents=True, exist_ok=True)

    auto_specs = [
        ("SYN-50", "contenido", "cases/contenido/SYN-50.yaml", None, True),
        ("SYN-53", "offline", "cases/contenido/SYN-53.yaml", None, False),
        ("SYN-74", "pedidos", "cases/pedidos/SYN-74.yaml", {"ITEM_CODE": "001"}, True),
        ("SYN-788", "pedidos", "cases/pedidos/SYN-788.yaml", None, False),
        ("SYN-109", "solicitudes", "cases/solicitudes/SYN-109.yaml", None, False),
        ("SYN-200", "solicitudes", "cases/solicitudes/SYN-200.yaml", None, False),
        ("SYN-429", "ux", "cases/ux/SYN-429.yaml", None, False),
        ("SYN-355", "ux", "cases/ux/SYN-355.yaml", None, False),
        ("SYN-710", "ux", "cases/ux/SYN-710.yaml", None, False),
        ("SYN-594", "revisiones", "cases/revisiones/SYN-594.yaml", None, False),
        ("SYN-595", "revisiones", "cases/revisiones/SYN-595.yaml", None, False),
        (
            "SYN-816",
            "revisiones",
            "cases/revisiones/SYN-816.yaml",
            {"APPROVED_FOLIO": "REF-2026-0001"},
            False,
        ),
    ]

    cases_list: list[dict] = []
    for case_id, mod, rel_flow, env_map, with_screenshot in auto_specs:
        flow_path = root / "functional" / rel_flow
        flow_path.parent.mkdir(parents=True, exist_ok=True)
        extra = f"- takeScreenshot: {case_id.lower()}-evidencia\n" if with_screenshot else ""
        flow_path.write_text(
            f"appId: com.example.suite\nname: {case_id}\n---\n"
            "- runFlow: ../../flows/launch.yaml\n"
            f"{extra}"
            '- assertVisible: "Listo"\n',
            encoding="utf-8",
        )
        entry: dict = {
            "id": case_id,
            "title": f"Caso automatizado {case_id}",
            "module": mod,
            "automation": "auto",
            "flow": rel_flow,
        }
        if env_map:
            entry["env"] = env_map
        cases_list.append(entry)

    # Casos manuales en revisiones y contenido
    cases_list.extend(
        [
            {
                "id": "SYN-55",
                "title": "Caso manual de contenido",
                "module": "contenido",
                "automation": "manual",
                "reason": "Validacion manual de sistema externo.",
            },
            {
                "id": "SYN-814",
                "title": "Caso manual de revisiones",
                "module": "revisiones",
                "automation": "manual",
                "reason": "Requiere notificacion push externa.",
            },
        ]
    )

    data_dir = root / "functional" / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    (data_dir / "plan.json").write_text(
        json.dumps({"cases": cases_list}, indent=2) + "\n", encoding="utf-8"
    )

    smoke_ids = ("SYN-50", "SYN-74", "SYN-788", "SYN-109", "SYN-200", "SYN-429", "SYN-595")
    tiers = {
        "tiers": {
            "smoke": {
                "cases": [
                    {"id": cid, "justification": f"Flujo critico de humo para {cid}"}
                    for cid in smoke_ids
                ]
            },
            "module": {"description": "Ejecucion por modulo"},
            "full": {"description": "Suite completa"},
        }
    }
    (data_dir / "tiers.json").write_text(json.dumps(tiers, indent=2) + "\n", encoding="utf-8")

    quarantine = {
        "cases": [
            {
                "id": "SYN-355",
                "reason": "Animacion transitoria no determinista",
                "since": "2026-11-01",
                "evidence": "run-001",
            },
            {
                "id": "SYN-710",
                "reason": "Dependencia de latencia externa",
                "since": "2026-11-02",
                "evidence": "run-002",
            },
        ]
    }
    (data_dir / "quarantine.json").write_text(
        json.dumps(quarantine, indent=2) + "\n", encoding="utf-8"
    )

    module_map = {
        "mappings": [
            {"prefix": "src/features/cart", "modules": ["pedidos"]},
            {"prefix": "src/features/quotations", "modules": ["solicitudes"]},
            {"prefix": "src/shared", "modules": ["todos"]},
        ]
    }
    (data_dir / "module_map.json").write_text(
        json.dumps(module_map, indent=2) + "\n", encoding="utf-8"
    )

    config = {
        "id": "synthetic-suite",
        "name": "Suite Sintetica Multi-Modulo",
        "platform": "android",
        "package": "com.example.suite",
        "appRoot": "app",
        "outputRoot": "reviews",
        "devices": [{"serial": "SYN-SERIAL-01", "label": "Dispositivo Sintetico", "role": "primary"}],
        "session": {"mode": "preauthenticated", "flow": "functional/flows/ensure-session.yaml"},
        "modules": list(modules),
        "caseIdPattern": r"(SYN-\d+)",
        "paths": {
            "plan": "functional/data/plan.json",
            "tiers": "functional/data/tiers.json",
            "quarantine": "functional/data/quarantine.json",
            "moduleMap": "functional/data/module_map.json",
            "cases": "functional/cases",
            "flows": "functional/flows",
        },
        "report": {
            "runPrefix": "functional",
            "title": "Pruebas funcionales — Suite Sintetica",
        },
    }
    config_path = root / "project.json"
    config_path.write_text(json.dumps(config, indent=2) + "\n", encoding="utf-8")
    return project_module.load_project(config_path)


PROJECT = _build_synthetic_suite(Path(_SUITE_TEMP.name))


def make_args(**overrides) -> argparse.Namespace:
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
        "attempts": 3,
        "no_device_setup": False,
        "lint_waits": False,
        "list": False,
        "dry_run": True,
    }
    values.update(overrides)
    return argparse.Namespace(**values)


def select(**overrides) -> dict:
    return plan_module.select_cases(
        PROJECT,
        plan_module.load_plan(PROJECT),
        make_args(**overrides),
        plan_module.load_tiers(PROJECT),
        plan_module.load_quarantine(PROJECT),
        plan_module.load_module_map(PROJECT),
    )


def write_junit(path: Path, cases: list[dict]) -> None:
    testcases = []
    for item in cases:
        attributes = (
            f'id="{item.get("id", "")}" name="{item.get("name", "")}" '
            f'classname="{item.get("classname", "")}" time="{item.get("time", "1.0")}"'
        )
        body = ""
        if item.get("failure"):
            body = f'<failure message="{item["failure"]}"/></testcase>'
            testcases.append(f"<testcase {attributes}>{body}")
        else:
            testcases.append(f"<testcase {attributes}></testcase>")
    content = (
        "<?xml version='1.0' encoding='UTF-8'?>\n"
        f'<testsuite name="suite" tests="{len(testcases)}">'
        + "".join(testcases)
        + "</testsuite>"
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


class JunitParsingTest(unittest.TestCase):
    def test_parse_single_file(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            report_path = Path(temp) / "junit.xml"
            write_junit(
                report_path,
                [
                    {"id": "SYN-50 detalle", "name": "SYN-50 detalle", "time": "12.4"},
                    {
                        "id": "SYN-74 pedidos",
                        "name": "SYN-74 pedidos",
                        "time": "25.0",
                        "failure": "Assertion failed: line not visible",
                    },
                ],
            )
            parsed = batch.parse_junit([report_path])
        self.assertEqual(len(parsed), 2)
        self.assertEqual(parsed[0]["status"], "pass")
        self.assertEqual(parsed[0]["duration_s"], 12.4)
        self.assertEqual(parsed[1]["status"], "fail")
        self.assertIn("Assertion failed", parsed[1]["message"])

    def test_parse_directory_collects_xml(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            write_junit(root / "module" / "junit.xml", [{"name": "SYN-84 pedidos"}])
            (root / "module" / "broken.xml").write_text("<testsuite", encoding="utf-8")
            parsed = batch.parse_junit(batch.junit_report_paths(root / "module" / "junit.xml"))
            self.assertEqual(len(parsed), 1)
            broken = batch.parse_junit(batch.junit_report_paths(root))
        self.assertEqual(len(broken), 1)

    def test_attribute_junit_maps_by_identifier(self) -> None:
        testcases = [
            {"id": "SYN-50 detalle", "name": "detalle", "classname": "", "file": "", "status": "pass"},
            {"id": "", "name": "SYN-74 pedidos", "classname": "", "file": "", "status": "fail"},
            {"id": "otro", "name": "sin identificador", "classname": "", "file": "", "status": "pass"},
        ]
        mapped, unattributed = batch.attribute_junit(
            testcases, ["SYN-50", "SYN-74", "SYN-95"], PROJECT.case_id_pattern
        )
        self.assertEqual(sorted(mapped), ["SYN-50", "SYN-74"])
        self.assertEqual(len(unattributed), 1)

    def test_failed_testcase_wins_over_pass(self) -> None:
        testcases = [
            {"id": "SYN-50", "name": "SYN-50", "classname": "", "file": "", "status": "pass"},
            {"id": "SYN-50", "name": "SYN-50", "classname": "", "file": "", "status": "fail"},
        ]
        mapped, unattributed = batch.attribute_junit(testcases, ["SYN-50"], PROJECT.case_id_pattern)
        self.assertEqual(mapped["SYN-50"]["status"], "fail")
        self.assertEqual(unattributed, [])

    def test_attribute_with_alternative_identifier_pattern(self) -> None:
        testcases = [
            {"id": "FIX-01 caso", "name": "", "classname": "", "file": "", "status": "pass"},
        ]
        mapped, unattributed = batch.attribute_junit(testcases, ["FIX-01"], r"(FIX-\d+)")
        self.assertEqual(sorted(mapped), ["FIX-01"])
        self.assertEqual(unattributed, [])


class SelectionTest(unittest.TestCase):
    def test_full_tier_reports_plan_and_excludes_quarantine(self) -> None:
        selection = select()
        self.assertEqual(len(selection["reported"]), 14)
        self.assertEqual(len(selection["cases"]), 10)
        self.assertEqual(
            sorted(entry["id"] for entry in selection["quarantined"]),
            ["SYN-355", "SYN-710"],
        )

    def test_smoke_tier_lists_critical_cases(self) -> None:
        selection = select(tier="smoke")
        self.assertEqual(len(selection["cases"]), 7)
        self.assertEqual(len(selection["reported"]), 7)
        ids = {case["id"] for case in selection["cases"]}
        self.assertTrue({"SYN-109", "SYN-200", "SYN-74", "SYN-595", "SYN-429"} <= ids)
        self.assertNotIn("SYN-710", ids)

    def test_smoke_tier_declares_justification(self) -> None:
        entries = plan_module.load_tiers(PROJECT)["tiers"]["smoke"]["cases"]
        self.assertEqual(len(entries), 7)
        for entry in entries:
            self.assertTrue(entry["id"].startswith("SYN-"))
            self.assertGreater(len(entry["justification"]), 10)

    def test_smoke_tier_intersects_module(self) -> None:
        selection = select(tier="smoke", module="pedidos")
        ids = [case["id"] for case in selection["cases"]]
        self.assertEqual(ids, ["SYN-74", "SYN-788"])
        self.assertEqual(selection["quarantined"], [])

    def test_module_filter(self) -> None:
        selection = select(module="pedidos")
        self.assertEqual(selection["modules"], ["pedidos"])
        self.assertTrue(all(case["module"] == "pedidos" for case in selection["cases"]))
        self.assertTrue(all(case["module"] == "pedidos" for case in selection["reported"]))

    def test_unknown_module_fails(self) -> None:
        with self.assertRaises(RunnerError):
            select(module="inexistente")

    def test_case_filter(self) -> None:
        selection = select(case="syn-74,SYN-50")
        self.assertEqual([case["id"] for case in selection["cases"]], ["SYN-50", "SYN-74"])

    def test_include_quarantine(self) -> None:
        selection = select(module="ux", include_quarantine=True)
        ids = {case["id"] for case in selection["cases"]}
        self.assertIn("SYN-355", ids)
        self.assertEqual(selection["quarantined"], [])

    def test_quarantine_keeps_reason_and_evidence(self) -> None:
        selection = select(module="ux")
        entries = {entry["id"]: entry for entry in selection["quarantined"]}
        self.assertEqual(sorted(entries), ["SYN-355", "SYN-710"])
        for entry in entries.values():
            self.assertTrue(entry["reason"])
            self.assertTrue(entry["since"])
            self.assertTrue(entry["evidence"])


class ChangedSinceTest(unittest.TestCase):
    def test_prefix_maps_to_modules(self) -> None:
        module_map = plan_module.load_module_map(PROJECT)
        modules, detail = plan_module.modules_for_changes(
            ["src/features/cart/components/CartItem.tsx", "src/features/quotations/api/create.ts"],
            module_map,
        )
        self.assertEqual(modules, ["pedidos", "solicitudes"])
        self.assertEqual(detail["src/features/cart"], 1)
        self.assertEqual(detail["src/features/quotations"], 1)

    def test_shared_maps_to_todos(self) -> None:
        modules, _detail = plan_module.modules_for_changes(
            ["src/shared/components/Button.tsx"], plan_module.load_module_map(PROJECT)
        )
        self.assertIn("todos", modules)

    def test_no_match_returns_empty(self) -> None:
        modules, detail = plan_module.modules_for_changes(
            ["docs/readme.md"], plan_module.load_module_map(PROJECT)
        )
        self.assertEqual(modules, [])
        self.assertEqual(detail, {})

    def test_changed_since_adds_smoke_and_keeps_scope(self) -> None:
        args = make_args(changed_since="irrelevante")
        original = plan_module.changed_files
        plan_module.changed_files = lambda project, rev: ["src/features/cart/components/CartItem.tsx"]
        try:
            selection = plan_module.select_cases(
                PROJECT,
                plan_module.load_plan(PROJECT),
                args,
                plan_module.load_tiers(PROJECT),
                plan_module.load_quarantine(PROJECT),
                plan_module.load_module_map(PROJECT),
            )
        finally:
            plan_module.changed_files = original
        modules = {case["module"] for case in selection["cases"]}
        self.assertIn("pedidos", modules)
        smoke_ids = {
            case["id"]
            for case in plan_module.apply_tier(
                plan_module.load_plan(PROJECT)["cases"], "smoke", plan_module.load_tiers(PROJECT)
            )
        }
        selected_ids = {case["id"] for case in selection["cases"]}
        self.assertTrue(smoke_ids <= selected_ids)
        self.assertTrue(
            all(case["module"] == "pedidos" for case in selection["cases"] if case["id"] not in smoke_ids)
        )

    def test_changed_since_without_match_falls_back_to_full(self) -> None:
        args = make_args(changed_since="irrelevante")
        original = plan_module.changed_files
        plan_module.changed_files = lambda project, rev: ["docs/readme.md"]
        try:
            selection = plan_module.select_cases(
                PROJECT,
                plan_module.load_plan(PROJECT),
                args,
                plan_module.load_tiers(PROJECT),
                plan_module.load_quarantine(PROJECT),
                plan_module.load_module_map(PROJECT),
            )
        finally:
            plan_module.changed_files = original
        self.assertEqual(len(selection["cases"]), 10)
        self.assertEqual(selection["module_detail"]["fallback"], "full")


class ScreenshotTreeTest(unittest.TestCase):
    def test_strip_inline_line(self) -> None:
        text = (
            "appId: com.example.fixture\n---\n"
            "- runFlow: ../../flows/launch.yaml\n"
            "- takeScreenshot: syn-74-producto-agregado\n"
            "- assertVisible:\n"
            '    id: "demo-line-01"\n'
        )
        cleaned, removed = workspace_module.strip_screenshots(text)
        self.assertEqual(removed, 1)
        self.assertNotIn("takeScreenshot", cleaned)
        self.assertIn("- runFlow: ../../flows/launch.yaml", cleaned)
        self.assertIn('    id: "demo-line-01"', cleaned)
        self.assertEqual(len(cleaned.splitlines()), len(text.splitlines()) - 1)

    def test_strip_block_form_keeps_siblings(self) -> None:
        text = (
            "appId: com.example.fixture\n---\n"
            "- takeScreenshot:\n"
            '    path: "evidencia/a"\n'
            "    label: demo\n"
            '- assertVisible: "Carrito"\n'
        )
        cleaned, removed = workspace_module.strip_screenshots(text)
        self.assertEqual(removed, 3)
        self.assertIn('- assertVisible: "Carrito"', cleaned)

    def test_strip_is_idempotent(self) -> None:
        text = "- takeScreenshot: uno\n- tapOn: dos\n"
        once, _ = workspace_module.strip_screenshots(text)
        twice, removed = workspace_module.strip_screenshots(once)
        self.assertEqual(once, twice)
        self.assertEqual(removed, 0)

    def test_apply_step_timeout_only_fills_missing(self) -> None:
        text = (
            "- extendedWaitUntil:\n"
            '    visible: "A"\n'
            "- extendedWaitUntil:\n"
            '    visible: "B"\n'
            "    timeout: 5000\n"
        )
        updated, added = workspace_module.apply_step_timeout(text, 20000)
        self.assertEqual(added, 1)
        self.assertIn("    timeout: 20000", updated)
        self.assertEqual(updated.count("timeout:"), 2)

    def test_inject_env_header(self) -> None:
        text = "appId: com.example.fixture\nname: SYN-50 detalle\n---\n- launchApp\n"
        updated, injected = workspace_module.inject_env_header(text, {"ITEM_CODE": "001"})
        self.assertTrue(injected)
        self.assertIn('env:\n  ITEM_CODE: "001"\n', updated)
        self.assertLess(updated.index("env:"), updated.index("---"))

    def test_inject_env_header_merges_existing_block(self) -> None:
        text = 'appId: x\nenv:\n  A: "1"\n---\n- launchApp\n'
        updated, injected = workspace_module.inject_env_header(text, {"A": "9", "B": "2"})
        self.assertTrue(injected)
        self.assertEqual(updated.count("A:"), 1)
        self.assertIn('A: "1"', updated)
        self.assertIn('B: "2"', updated)
        self.assertLess(updated.index("B:"), updated.index("---"))

    def test_build_workspace_copies_tree_without_screenshots(self) -> None:
        cases = [
            case for case in plan_module.load_plan(PROJECT)["cases"] if case["id"] in ("SYN-74", "SYN-50")
        ]
        with tempfile.TemporaryDirectory() as temp:
            workspace = workspace_module.build_workspace(
                PROJECT, Path(temp) / "ws", cases, screenshots="on-fail", step_timeout_ms=None
            )
            paths = [Path(item) for item in workspace["paths"].values()]
            for path in paths:
                self.assertTrue(path.exists())
                self.assertNotIn("takeScreenshot", path.read_text(encoding="utf-8"))
            case_syn74 = Path(workspace["paths"]["SYN-74"])
            self.assertEqual(case_syn74.parent.name, "pedidos")
            flows = Path(workspace["root"]) / "flows" / "launch.yaml"
            self.assertTrue(flows.exists())
            self.assertGreater(workspace["screenshots_removed"], 0)
        self.assertIn("SYN-74", workspace["env_injected"])

    def test_build_workspace_regroups_case_by_plan_module(self) -> None:
        cases = [
            case for case in plan_module.load_plan(PROJECT)["cases"] if case["id"] in ("SYN-53", "SYN-74")
        ]
        with tempfile.TemporaryDirectory() as temp:
            workspace = workspace_module.build_workspace(
                PROJECT, Path(temp) / "ws", cases, screenshots="on-fail", step_timeout_ms=None
            )
            offline = Path(workspace["paths"]["SYN-53"])
            self.assertEqual(offline.parent.name, "offline")
            launch = offline.parents[2] / "flows" / "launch.yaml"
            self.assertTrue(launch.exists())
            self.assertIn("../../flows/launch.yaml", offline.read_text(encoding="utf-8"))

    def test_build_workspace_always_mode_keeps_screenshots(self) -> None:
        cases = [case for case in plan_module.load_plan(PROJECT)["cases"] if case["id"] == "SYN-74"]
        with tempfile.TemporaryDirectory() as temp:
            workspace = workspace_module.build_workspace(
                PROJECT, Path(temp) / "ws", cases, screenshots="always", step_timeout_ms=None
            )
            text = Path(workspace["paths"]["SYN-74"]).read_text(encoding="utf-8")
        self.assertIn("takeScreenshot", text)
        self.assertEqual(workspace["screenshots_removed"], 0)


class PercentileTest(unittest.TestCase):
    def test_percentile_interpolates(self) -> None:
        self.assertAlmostEqual(report.percentile([10, 20, 30, 40], 95), 38.5, places=3)

    def test_percentile_edge_cases(self) -> None:
        self.assertEqual(report.percentile([], 95), 0.0)
        self.assertEqual(report.percentile([7.5], 95), 7.5)
        self.assertEqual(report.percentile([1, 2, 3], 50), 2)

    def test_summarize_durations(self) -> None:
        summary = report.summarize_durations([10.0, 20.0, 30.0, 40.0])
        self.assertEqual(summary["count"], 4)
        self.assertEqual(summary["mean_s"], 25.0)
        self.assertEqual(summary["median_s"], 25.0)
        self.assertEqual(summary["p95_s"], 38.5)
        self.assertEqual(summary["sum_s"], 100.0)

    def test_empty_summary(self) -> None:
        summary = report.summarize_durations([])
        self.assertEqual(summary["count"], 0)
        self.assertEqual(summary["p95_s"], 0.0)


class AggregationTest(unittest.TestCase):
    def test_complete_records_adds_static_and_missing(self) -> None:
        plan = plan_module.load_plan(PROJECT)
        cases = [case for case in plan["cases"] if case["module"] == "revisiones"]
        auto = [case for case in cases if case["automation"] == "auto"]
        selection = {
            "cases": auto,
            "reported": cases,
        }
        records = [
            {
                "id": auto[0]["id"],
                "module": "revisiones",
                "automation": "auto",
                "status": "pass",
                "duration_s": 5.0,
            }
        ]
        completed = runner.complete_records(records, selection)
        by_id = {record["id"]: record for record in completed}
        self.assertEqual(len(completed), len(cases))
        self.assertEqual(by_id[auto[1]["id"]]["status"], "error_infra")
        manual_ids = {case["id"] for case in cases if case["automation"] == "manual"}
        for case_id in manual_ids:
            self.assertEqual(by_id[case_id]["status"], "manual")
        order = [record["id"] for record in completed]
        self.assertEqual(order, [case["id"] for case in cases])

    def test_metrics_overhead_and_per_module(self) -> None:
        records = [
            {"id": "SYN-50", "module": "contenido", "automation": "auto", "status": "pass", "duration_s": 10.0},
            {"id": "SYN-74", "module": "pedidos", "automation": "auto", "status": "pass", "duration_s": 30.0},
            {"id": "SYN-55", "module": "contenido", "automation": "manual", "status": "manual"},
        ]
        metrics = report.build_metrics(
            records,
            tier="full",
            mode="batch",
            screenshots="on-fail",
            setup_s=5.0,
            total_s=60.0,
            device_setup={"applied": [], "errors": []},
            quarantined=[
                {"id": "SYN-355", "reason": "inestable", "since": "2026-11-19", "evidence": "run"}
            ],
        )
        self.assertEqual(metrics["cases_executed"], 2)
        self.assertEqual(metrics["durations_s"]["sum_s"], 40.0)
        self.assertEqual(metrics["overhead_s"], 15.0)
        self.assertEqual(metrics["per_module"]["pedidos"]["count"], 1)
        self.assertEqual(len(metrics["quarantined"]), 1)

    def test_summary_counts_statuses(self) -> None:
        records = [
            {"id": "A", "automation": "auto", "status": "pass"},
            {"id": "B", "automation": "auto", "status": "pass_flaky"},
            {"id": "C", "automation": "auto", "status": "fail"},
            {"id": "D", "automation": "auto", "status": "error_infra"},
            {"id": "E", "automation": "manual", "status": "manual"},
            {"id": "F", "automation": "not_implemented", "status": "not_implemented"},
        ]
        summary = report.summarize_records(records)
        self.assertEqual(summary["automated"], 4)
        self.assertEqual(summary["passed"], 1)
        self.assertEqual(summary["pass_flaky"], 1)
        self.assertEqual(summary["failed"], 1)
        self.assertEqual(summary["error_infra"], 1)
        self.assertEqual(summary["manual"], 1)
        self.assertEqual(summary["not_implemented"], 1)
        self.assertEqual(summary["pass_rate_pct"], 50.0)

    def test_merge_retry_marks_flaky(self) -> None:
        outcome = {
            "status": "fail",
            "duration_s": 60.0,
            "attempts": [{"attempt": 1, "status": "fail", "failure": {"message": "x"}}],
            "artifacts": ["a"],
            "failure": {"message": "x"},
        }
        retry = {
            "status": "pass",
            "duration_s": 45.0,
            "attempts": [{"attempt": 1, "status": "pass"}],
            "artifacts": ["b"],
        }
        merged = batch.merge_retry(outcome, retry)
        self.assertEqual(merged["status"], "pass_flaky")
        self.assertEqual(merged["attempt_count"], 2)
        self.assertEqual(merged["duration_s"], 105.0)
        self.assertEqual([item["attempt"] for item in merged["attempts"]], [1, 2])
        self.assertEqual(merged["artifacts"], ["a", "b"])

    def test_split_for_devices_keeps_modules_together(self) -> None:
        cases = [
            case
            for case in plan_module.load_plan(PROJECT)["cases"]
            if case["automation"] == "auto" and case["module"] in ("pedidos", "contenido")
        ]
        assignment = runner.split_for_devices(cases, ["s1", "s2"], True)
        self.assertEqual(sorted(assignment), ["s1", "s2"])
        for group in assignment.values():
            self.assertEqual(len({case["module"] for case in group}), 1)
        total = sum(len(group) for group in assignment.values())
        self.assertEqual(total, len(cases))


class BatchPipelineTest(unittest.TestCase):
    def setUp(self) -> None:
        self.screen_patch = mock.patch(
            "engine.deviceinfo.screen_env_for",
            return_value={"env": {}, "source": "none", "collected_at": None, "warnings": []},
        )
        self.screen_patch.start()
        self.addCleanup(self.screen_patch.stop)

    def _cases(self, ids: tuple[str, ...]) -> list[dict]:
        return [case for case in plan_module.load_plan(PROJECT)["cases"] if case["id"] in ids]

    def _run(self, temp: Path, outcomes: dict, ids: tuple[str, ...], attempts: int = 1) -> dict:
        cases = self._cases(ids)

        def fake_run_command(command, cwd=None, timeout=None, env=None):
            output_index = command.index("--output") + 1
            report_path = Path(command[output_index])
            write_junit(
                report_path,
                [
                    {
                        "name": f"{case_id} caso",
                        "id": f"{case_id} caso",
                        "time": "7.5",
                        "failure": outcomes.get(case_id),
                    }
                    for case_id in ids
                    if outcomes.get(case_id) != "missing"
                ],
            )
            return 0, "batch ok", 8.0

        originals = (
            device.run_command,
            device.probe_device,
            device.prepare_device,
            device.restore_device,
            device.run_session_check,
        )
        device.run_command = fake_run_command
        device.probe_device = lambda project, serial: {
            "serial": serial,
            "model": "stub",
            "android": "14",
            "resolution": "1080x2400",
            "density_dpi": "440",
            "package": project.package,
            "version_name": "1.0.0",
            "version_code": "1",
        }
        device.prepare_device = lambda project, serial: {
            "applied": ["global:x=0"],
            "errors": [],
            "previous": {},
            "duration_s": 0.5,
        }
        device.restore_device = lambda project, serial, state: []
        device.run_session_check = lambda project, maestro, serial, raw_dir, timeout: (True, "ok")
        try:
            return runner.run_suite(
                PROJECT, "maestro", make_args(attempts=attempts), cases, temp, "SERIAL"
            )
        finally:
            (
                device.run_command,
                device.probe_device,
                device.prepare_device,
                device.restore_device,
                device.run_session_check,
            ) = originals

    def test_single_mode_passes_env_and_flow(self) -> None:
        cases = self._cases(("SYN-816",))
        commands: list[list[str]] = []

        def fake_run_command(command, cwd=None, timeout=None, env=None):
            commands.append(list(command))
            report_path = Path(command[command.index("--output") + 1])
            write_junit(report_path, [{"name": "SYN-816 liberacion", "time": "9.0"}])
            return 0, "single ok", 9.0

        originals = (
            device.run_command,
            device.probe_device,
            device.prepare_device,
            device.restore_device,
            device.run_session_check,
        )
        device.run_command = fake_run_command
        device.probe_device = lambda project, serial: {
            "serial": serial,
            "model": "stub",
            "android": "14",
            "resolution": "1",
            "density_dpi": "1",
            "package": project.package,
            "version_name": "1.0.0",
            "version_code": "1",
        }
        device.prepare_device = lambda project, serial: {
            "applied": [],
            "errors": [],
            "previous": {},
            "duration_s": 0.0,
        }
        device.restore_device = lambda project, serial, state: []
        device.run_session_check = lambda project, maestro, serial, raw_dir, timeout: (True, "ok")
        try:
            with tempfile.TemporaryDirectory() as temp:
                block = runner.run_suite(
                    PROJECT, "maestro", make_args(batch=False), cases, Path(temp), "SERIAL"
                )
        finally:
            (
                device.run_command,
                device.probe_device,
                device.prepare_device,
                device.restore_device,
                device.run_session_check,
            ) = originals
        self.assertEqual(block["records"][0]["status"], "pass")
        maestro_commands = [command for command in commands if command and command[0] == "maestro"]
        self.assertTrue(maestro_commands)
        self.assertIn("-e", maestro_commands[0])
        self.assertIn("APPROVED_FOLIO=REF-2026-0001", maestro_commands[0])
        self.assertTrue(maestro_commands[0][-1].endswith("SYN-816.yaml"))

    def test_batch_reads_junit_and_marks_failures(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            block = self._run(Path(temp), {"SYN-594": "Element not found"}, ("SYN-594", "SYN-595"))
        statuses = {record["id"]: record["status"] for record in block["records"]}
        self.assertEqual(statuses, {"SYN-594": "fail", "SYN-595": "pass"})
        self.assertEqual(block["records"][0]["attempt_count"], 1)
        self.assertEqual(block["setup"]["applied"], ["global:x=0"])

    def test_batch_retry_marks_pass_flaky(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            block = self._run(Path(temp), {"SYN-594": "Element not found"}, ("SYN-594",), attempts=2)
        record = block["records"][0]
        self.assertEqual(record["status"], "pass_flaky")
        self.assertEqual(record["attempt_count"], 2)
        self.assertIn("Element not found", record["flaky_reason"])

    def test_batch_missing_testcase_is_error_infra(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            block = self._run(Path(temp), {"SYN-594": "missing"}, ("SYN-594",))
        record = block["records"][0]
        self.assertEqual(record["status"], "error_infra")
        self.assertIn("no contiene un testcase atribuible", record["failure"]["message"])
        self.assertTrue(record["log"].endswith("maestro.log"))

    def test_report_and_metrics_include_performance(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            block = self._run(Path(temp), {}, ("SYN-594", "SYN-595"))
            selection = {
                "tier": "module",
                "modules": ["revisiones"],
                "module_detail": {"source": "module"},
                "quarantined": [
                    {"id": "SYN-355", "reason": "toast efimero", "since": "2026-11-19", "evidence": "run"}
                ],
            }
            result = runner.assemble_result(
                "functional-test",
                make_args(tier="module"),
                selection,
                [block],
                "2026-11-19T00:00:00Z",
                "2.0.0",
                0,
            )
            text = report.build_report(PROJECT, result, [], None)
        self.assertEqual(result["metrics"]["mode"], "batch")
        self.assertEqual(result["metrics"]["cases_executed"], 2)
        self.assertIn("## Rendimiento de la corrida", text)
        self.assertIn("## Cuarentena", text)
        self.assertIn("SYN-355", text)
        self.assertIn("| p95 por caso (s) |", text)
        self.assertEqual(result["quarantined_ids"], ["SYN-355"])
        self.assertEqual(result["quarantined_cases"][0]["status"], "quarantined")
        self.assertIn("| SYN-355 |  | auto | quarantined | — | — |", text)
        self.assertIn(PROJECT.report_title, text)


class JsonFixturesTest(unittest.TestCase):
    def test_data_files_are_valid_and_consistent(self) -> None:
        plan_ids = {case["id"] for case in plan_module.load_plan(PROJECT)["cases"]}
        tiers = plan_module.load_tiers(PROJECT)
        self.assertEqual(sorted(tiers["tiers"]), ["full", "module", "smoke"])
        for entry in tiers["tiers"]["smoke"]["cases"]:
            self.assertIn(entry["id"], plan_ids)
        for entry in plan_module.load_quarantine(PROJECT):
            self.assertIn(entry["id"], plan_ids)
            for key in ("reason", "since", "evidence"):
                self.assertTrue(entry[key])
        module_map = json.loads(PROJECT.module_map_path.read_text(encoding="utf-8"))
        known_modules = {case["module"] for case in plan_module.load_plan(PROJECT)["cases"]} | {"todos"}
        for entry in module_map["mappings"]:
            self.assertFalse(entry["prefix"].endswith("/"))
            for module in entry["modules"]:
                self.assertIn(module, known_modules)


if __name__ == "__main__":
    unittest.main()
