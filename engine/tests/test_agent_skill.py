"""Comprueba que el skill sea portable entre agentes (formato Agent Skills)."""

from __future__ import annotations

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SKILL_ID = "qa-studio-app-scan"
SKILL_DIR = ROOT / ".agents" / "skills" / SKILL_ID


class AgentSkillTest(unittest.TestCase):
    def test_standard_location_and_frontmatter(self) -> None:
        path = SKILL_DIR / "SKILL.md"
        self.assertTrue(path.is_file())
        text = path.read_text(encoding="utf-8")
        self.assertTrue(text.startswith("---\n"))
        frontmatter = text.split("---", 2)[1]
        name = re.search(r"^name:\s*(\S+)\s*$", frontmatter, re.MULTILINE)
        description = re.search(r"^description:\s*(.+)$", frontmatter, re.MULTILINE)
        self.assertIsNotNone(name)
        self.assertEqual(name.group(1), SKILL_ID)
        self.assertEqual(SKILL_DIR.name, name.group(1))
        self.assertIsNotNone(description)
        self.assertLessEqual(len(description.group(1)), 1024)

    def test_agent_compatibility_links_resolve(self) -> None:
        for source in (".opencode/skills", ".claude/skills"):
            link = ROOT / source / SKILL_ID
            self.assertTrue(link.is_symlink(), f"falta enlace {link}")
            self.assertTrue((link / "SKILL.md").is_file(), f"enlace roto {link}")

    def test_skill_is_agent_agnostic(self) -> None:
        body = (SKILL_DIR / "SKILL.md").read_text(encoding="utf-8").split("---", 2)[2]
        self.assertNotIn("opencode", body.lower())
        self.assertIn("device scan", body)
        self.assertIn("adb", body)

    def test_agent_entry_points_reference_the_skill(self) -> None:
        for name in ("AGENTS.md", "CLAUDE.md", "GEMINI.md"):
            path = ROOT / name
            self.assertTrue(path.is_file(), f"falta {name}")
            self.assertIn(
                ".agents/skills/qa-studio-app-scan/SKILL.md",
                path.read_text(encoding="utf-8"),
            )
        copilot = ROOT / ".github" / "copilot-instructions.md"
        self.assertTrue(copilot.is_file())
        self.assertIn(
            ".agents/skills/qa-studio-app-scan/SKILL.md",
            copilot.read_text(encoding="utf-8"),
        )


if __name__ == "__main__":
    unittest.main()
