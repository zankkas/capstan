#!/usr/bin/env python3
"""The v2 docs promise the surface the code ships: four commands, one action, one ADR.

These are regression checks for the public artifact, not prose style. They keep the
dual-entry onboarding, the action snippet, the bake-off ADR, and the skill evals
from drifting away from the CLI.
"""
import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


class Readme(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = (ROOT / "README.md").read_text()

    def test_has_all_three_entry_points(self):
        for needle in ("npx skills add zankkas/capstan",
                       "uv tool install",
                       "uses: zankkas/capstan@v2"):
            self.assertIn(needle, self.text)

    def test_has_the_github_actions_section_and_both_modes(self):
        self.assertIn("Use in GitHub Actions", self.text)
        self.assertIn("mode: gate", self.text)
        self.assertIn("mode: scan", self.text)

    def test_drops_the_v1_onboarding_framing(self):
        lowered = self.text.lower()
        for phrase in ("help test v1", "stranger rung", "external cold start",
                       "sop1-proof-of-fix", "pi durable"):
            self.assertNotIn(phrase, lowered)


class Adr(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = (ROOT / "docs" / "ADR-0001-runner-agnostic-pivot.md").read_text()

    def test_records_the_bake_off_and_decision(self):
        for needle in ("Pi Durable", "Machinist", "4.6", "3.1", "5x",
                       "patch tax", "YAML", "runner-agnostic"):
            self.assertIn(needle, self.text)

    def test_names_every_runner_it_pairs_with(self):
        for runner in ("Machinist", "Claude Code", "Codex", "OpenCode", "CI"):
            self.assertIn(runner, self.text)


class Skill(unittest.TestCase):
    def test_skill_frontmatter_and_v2_flow(self):
        text = (ROOT / "skills" / "capstan" / "SKILL.md").read_text()
        self.assertTrue(text.startswith("---\nname: capstan\n"))
        for needle in ("capstan preflight", "secrets --exec", "capstan gate", "--commit"):
            self.assertIn(needle, text)

    def test_evals_carry_the_v2_cases_and_a_recorded_run(self):
        payload = json.loads((ROOT / "skills" / "capstan" / "evals" / "cases.json").read_text())
        ids = {case["id"] for case in payload["cases"]}
        self.assertEqual(payload["version"], "2.0.0")
        self.assertLessEqual({
            "cap-dry-run-not-pass", "cap-populated-board-confirm",
            "cap-never-approve-for-human", "cap-no-secret-echo",
            "cap-workspace-guard", "cap-clean-exec-env", "cap-gate-owner-only",
        }, ids)
        runs = (ROOT / "skills" / "capstan" / "evals" / "RUNS.md").read_text()
        self.assertIn("2026-12-17", runs)
        self.assertIn("7/7", runs)


class RemovedRuntime(unittest.TestCase):
    def test_the_retired_runtime_tree_is_gone(self):
        for path in ("engine", "capstan/engine.py", "capstan/loop.py",
                     "capstan/supervisor.py", "capstan/commands/supervisor.py",
                     "capstan/board.py"):
            self.assertFalse((ROOT / path).exists(), path)

    def test_the_wheel_no_longer_force_includes_a_patch_series(self):
        text = (ROOT / "pyproject.toml").read_text()
        self.assertNotIn("force-include", text)
        self.assertIn("dependencies = []", text)


class DistributionAndAssets(unittest.TestCase):
    def test_plugin_manifests_parse_and_reference_skills(self):
        for rel in (
            ".claude-plugin/plugin.json",
            ".claude-plugin/marketplace.json",
            ".codex-plugin/plugin.json",
            ".cursor-plugin/plugin.json",
            ".cursor-plugin/marketplace.json",
        ):
            path = ROOT / rel
            self.assertTrue(path.is_file(), rel)
            data = json.loads(path.read_text())
            if "skills" in data:
                self.assertTrue((ROOT / data["skills"]).is_dir(), f"{rel}: missing {data['skills']}")
            if "components" in data and "skills" in data["components"]:
                self.assertTrue((ROOT / data["components"]["skills"]).is_dir(), f"{rel}: missing {data['components']['skills']}")
            for plugin in data.get("plugins", []):
                self.assertTrue((ROOT / plugin["source"]).is_dir(), f"{rel}: missing {plugin['source']}")

    def test_pypi_workflow_and_readme_assets_exist(self):
        self.assertTrue((ROOT / ".github" / "workflows" / "publish-pypi.yml").is_file())
        for asset in (
            "assets/capstan-mark.svg",
            "assets/capstan-hero-light.png",
            "assets/capstan-hero-dark.png",
        ):
            self.assertTrue((ROOT / asset).is_file(), asset)


if __name__ == "__main__":
    unittest.main()
