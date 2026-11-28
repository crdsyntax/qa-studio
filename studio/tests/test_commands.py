"""Lista blanca de comandos, validacion de parametros y parsers de salida."""

from __future__ import annotations

import unittest

from _support import QA_ROOT

from studio import catalog, commands

ALLOWED_FLAGS = {
    "--tier",
    "--module",
    "--case",
    "--screenshots",
    "--no-batch",
    "--include-quarantine",
    "--dry-run",
    "--out",
    "--strict",
    "--check",
    "--title",
    "--jira-parent",
    "--priority",
    "--no-plan",
    "--ids",
    "--csv",
}
FORBIDDEN_FLAGS = {
    "--project",
    "--serial",
    "--devices",
    "--package",
    "--maestro",
    "--changed-since",
    "--label",
    "--attempts",
    "--case-timeout",
    "--module-timeout",
    "--step-timeout",
}


def flags(argv: list[str]) -> set[str]:
    return {item for item in argv if item.startswith("--")}


def record():
    records = catalog.load_projects(QA_ROOT / "projects")
    found = catalog.find_project(records, "_fixture")
    assert found is not None
    return found


class RunPlanTest(unittest.TestCase):
    def test_command_is_allowlisted(self) -> None:
        plan = commands.build_run(
            record(),
            {
                "tier": "smoke",
                "modules": ["demo"],
                "cases": ["FIX-01"],
                "screenshots": "never",
                "mode": "single",
                "include_quarantine": True,
                "dry_run": True,
            },
            "abcd1234",
        )
        self.assertEqual(plan.argv[0], "run")
        self.assertTrue(plan.out_rel.startswith("functional-"))
        self.assertTrue(plan.out_rel.endswith("-studio-abcd1234"))
        self.assertIn("--out", plan.argv)
        self.assertIn("--no-batch", plan.argv)
        self.assertIn("--include-quarantine", plan.argv)
        self.assertIn("--dry-run", plan.argv)
        self.assertTrue(flags(plan.argv) <= ALLOWED_FLAGS)
        self.assertFalse(flags(plan.argv) & FORBIDDEN_FLAGS)
        self.assertEqual(plan.seed_argv[0], "plan")
        self.assertNotIn("--out", plan.seed_argv)
        self.assertNotIn("--dry-run", plan.seed_argv)
        self.assertTrue(flags(plan.seed_argv) <= ALLOWED_FLAGS)

    def test_defaults(self) -> None:
        plan = commands.build_run(record(), {}, "0000aaaa")
        self.assertIn("--tier", plan.argv)
        self.assertEqual(plan.argv[plan.argv.index("--tier") + 1], "full")
        self.assertEqual(plan.argv[plan.argv.index("--screenshots") + 1], "on-fail")
        self.assertNotIn("--dry-run", plan.argv)

    def test_rejects_unknown_and_invalid_values(self) -> None:
        cases = [
            ({"maestro": "/bin/sh"}, "maestro"),
            ({"out": "/tmp"}, "out"),
            ({"serial": "x"}, "serial"),
            ({"devices": "x"}, "devices"),
            ({"label": "x"}, "label"),
            ({"attempts": 1}, "attempts"),
            ({"tier": "todo"}, "tier"),
            ({"tier": "module"}, "modules"),
            ({"modules": ["../../etc"]}, "modules"),
            ({"cases": ["FIX-01 --dry-run"]}, "cases"),
            ({"mode": "paralelo"}, "mode"),
            ({"screenshots": "siempre"}, "screenshots"),
            ({"dry_run": "si"}, "dry_run"),
            ({"include_quarantine": 1}, "include_quarantine"),
        ]
        for body, field in cases:
            with self.assertRaises(commands.ValidationError, msg=str(body)) as caught:
                commands.build_run(record(), body, "abcd1234")
            self.assertEqual(caught.exception.field, field, body)

    def test_rejects_non_object_body(self) -> None:
        with self.assertRaises(commands.ValidationError):
            commands.build_run(record(), ["tier"], "abcd1234")


class ActionTest(unittest.TestCase):
    def test_new_is_allowlisted(self) -> None:
        captured = {}

        def fake_run(config, config_path, workdir, argv, timeout=None):
            captured["argv"] = argv
            return commands.engineproc.EngineResult(0, "", "", tuple(argv))

        original = commands.engineproc.run_engine
        commands.engineproc.run_engine = fake_run
        try:
            commands.action_new(
                _config(),
                record(),
                {"id": "FIX-90", "module": "demo", "title": "Caso", "jira_parent": "FIX-9"},
            )
        finally:
            commands.engineproc.run_engine = original
        argv = captured["argv"]
        self.assertEqual(argv[:2], ["cases", "new"])
        self.assertIn("FIX-90", argv)
        self.assertTrue(flags(argv) <= ALLOWED_FLAGS)
        self.assertNotIn("--project", argv)

    def test_import_csv_is_validated_before_execution(self) -> None:
        config = _config()
        with self.assertRaises(commands.ValidationError) as caught:
            commands.action_import(config, record(), {"csv": "id,title\nFIX-90,Caso\n"})
        self.assertEqual(caught.exception.field, "csv")
        with self.assertRaises(commands.ValidationError) as caught:
            commands.action_import(config, record(), {"csv": "id,title,module\n"})
        self.assertEqual(caught.exception.field, "csv")
        with self.assertRaises(commands.ValidationError) as caught:
            commands.action_import(config, record(), {"csv": "id,title,module\nFIX-90,Caso,demo\n", "ids": ["FIX-91"], "module": "demo"})
        self.assertEqual(caught.exception.field, "csv")


def _config():
    from studio.config import StudioConfig

    return StudioConfig()


class ParserTest(unittest.TestCase):
    def test_parse_issues(self) -> None:
        text = (
            "functional/models/demo/FIX-90.yaml:12: error schema-required: falta 'title'\n"
            "functional/models/demo/FIX-91.yaml:3: warning priority-value: prioridad desconocida\n"
            "errores=1 advertencias=1\n"
        )
        parsed = commands.parse_issues(text)
        self.assertEqual(parsed["errors"], 1)
        self.assertEqual(parsed["warnings"], 1)
        self.assertEqual(len(parsed["issues"]), 2)
        self.assertEqual(parsed["issues"][0]["line"], 12)
        self.assertEqual(parsed["issues"][0]["severity"], "error")
        self.assertEqual(parsed["issues"][0]["rule"], "schema-required")

    def test_parse_compile(self) -> None:
        text = (
            "FIX-90     skipped    functional/cases/demo/FIX-90.yaml\n"
            "FIX-91     missing    functional/cases/demo/FIX-91.yaml\n"
            "check=1 modelos=2 ok=0 skipped=1 divergentes=1\n"
        )
        rows = commands.parse_compile(text)
        self.assertEqual([row["id"] for row in rows], ["FIX-90", "FIX-91"])
        self.assertEqual(rows[1]["status"], "missing")

    def test_parse_creation(self) -> None:
        stdout = (
            "created /tmp/models/demo/FIX-90.yaml id=FIX-90\n"
            "plan updated=1 path=/tmp/functional/data/plan.json\n"
        )
        stderr = "ERROR: FIX-90: ya existe en el proyecto\n"
        parsed = commands.parse_creation(stdout, stderr)
        self.assertEqual(parsed["items"][0]["id"], "FIX-90")
        self.assertEqual(parsed["items"][0]["state"], "created")
        self.assertEqual(len(parsed["errors"]), 1)
        self.assertEqual(parsed["errors"][0]["id"], "FIX-90")
        self.assertTrue(parsed["notes"][0].startswith("plan updated="))

    def test_parse_selection(self) -> None:
        text = (
            "tier=smoke\n"
            "case FIX-01 demo cases/demo/FIX-01.yaml\n"
            "quarantined FIX-02 caso inestable\n"
        )
        parsed = commands.parse_selection(text)
        self.assertEqual(parsed["cases"][0], {"id": "FIX-01", "module": "demo", "status": "planned", "duration_s": None})
        self.assertEqual(parsed["quarantined"][0]["id"], "FIX-02")
        self.assertEqual(parsed["quarantined"][0]["reason"], "caso inestable")


if __name__ == "__main__":
    unittest.main()
