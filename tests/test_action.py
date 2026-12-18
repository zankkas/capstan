#!/usr/bin/env python3
"""`action.yml` is a shipped interface: validate its shape and smoke-run its step.

The structural checks need no YAML library (capstan has zero runtime dependencies).
The smoke test extracts the composite `run` block and executes it against temp git
repositories and a fake `gh`, so the wiring between inputs, CLI and outputs is
exercised, not merely described.
"""
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ACTION = ROOT / "action.yml"
INPUTS = ["mode", "issue", "repo", "owner", "path", "strict", "base"]
OUTPUTS = ["status", "decision"]


def block(text: str, key: str) -> str:
    lines = text.splitlines()
    try:
        start = lines.index(f"{key}:")
    except ValueError:
        return ""
    collected = []
    for line in lines[start + 1:]:
        if line and not line.startswith((" ", "\t")):
            break
        collected.append(line)
    return "\n".join(collected)


def run_block(text: str) -> str:
    lines = text.splitlines()
    try:
        start = next(i for i, line in enumerate(lines) if line.strip() == "run: |")
    except StopIteration:
        return ""
    collected = []
    for line in lines[start + 1:]:
        if not line.strip():
            collected.append("")
            continue
        if not line.startswith(" " * 8):
            break
        collected.append(line[8:])
    return "\n".join(collected)


def output_values(path: Path) -> dict[str, str]:
    values = {}
    for line in path.read_text().splitlines():
        if "=" in line:
            key, value = line.split("=", 1)
            values[key] = value
    return values


class Structure(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = ACTION.read_text()

    def test_file_has_identity(self):
        self.assertIn("name:", self.text)
        self.assertIn("description:", self.text)

    def test_name_avoids_the_marketplace_collision(self):
        self.assertRegex(self.text, r'(?m)^name: "Capstan Agent Guardrails"$')

    def test_branding_is_shield_blue(self):
        branding = block(self.text, "branding")
        self.assertRegex(branding, r'icon:\s*"?shield"?')
        self.assertRegex(branding, r'color:\s*"?blue"?')

    def test_inputs_are_the_documented_seven(self):
        found = re.findall(r"^  ([a-z_]+):\s*$", block(self.text, "inputs"), re.M)
        self.assertEqual(found, INPUTS)
        self.assertIn("base:", block(self.text, "inputs"))

    def test_outputs_are_status_and_decision(self):
        found = re.findall(r"^  ([a-z_]+):\s*$", block(self.text, "outputs"), re.M)
        self.assertEqual(found, OUTPUTS)
        outputs = block(self.text, "outputs")
        self.assertIn("steps.capstan.outputs.status", outputs)
        self.assertIn("steps.capstan.outputs.decision", outputs)

    def test_mode_offers_gate_and_scan(self):
        inputs = block(self.text, "inputs")
        self.assertIn("gate", inputs)
        self.assertIn("scan", inputs)
        self.assertIn("check", inputs)
        self.assertIn("diff-guard", inputs)
        self.assertRegex(inputs, r'default:\s*"gate"')

    def test_base_input_defaults_to_the_pr_base_or_main(self):
        inputs = block(self.text, "inputs")
        self.assertIn("origin/${{ github.base_ref || 'main' }}", inputs)
        script = run_block(self.text)
        self.assertIn('CAPSTAN_BASE', script)
        self.assertIn('CAPSTAN_BASE_REF', script)
        self.assertIn('base="origin/${CAPSTAN_BASE_REF:-main}"', script)

    def test_every_referenced_input_is_declared(self):
        declared = set(re.findall(r"^  ([a-z_]+):\s*$", block(self.text, "inputs"), re.M))
        used = set(re.findall(r"\$\{\{\s*inputs\.([a-z_]+)\s*\}\}", self.text))
        self.assertTrue(used)
        self.assertLessEqual(used, declared, f"undeclared inputs referenced: {used - declared}")

    def test_runs_is_a_composite_that_calls_the_cli_directly(self):
        runs = block(self.text, "runs")
        self.assertRegex(runs, r'using:\s*"?composite"?')
        self.assertIn("python3 -m capstan.cli", runs)
        self.assertIn("shell: bash", runs)

    def test_no_node_or_nested_action(self):
        lowered = self.text.lower()
        self.assertNotIn("node", lowered)
        self.assertNotIn("npm", lowered)
        self.assertNotIn("uses:", self.text)

    def test_the_step_passes_the_token_to_gh(self):
        self.assertIn("GH_TOKEN: ${{ github.token }}", self.text)

    def test_the_step_script_is_extracted_and_non_trivial(self):
        script = run_block(self.text)
        self.assertIn("CAPSTAN_MODE", script)
        self.assertIn("GITHUB_OUTPUT", script)
        self.assertIn("exit", script)


class Smoke(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.script = run_block(ACTION.read_text())
        cls.bash = shutil.which("bash")
        if not cls.bash or not cls.script:
            raise unittest.SkipTest("bash or the composite run block is unavailable")

    def run_action(self, cwd, overrides, prepend_path=None):
        directory = tempfile.mkdtemp(prefix="capstan-action-")
        self.addCleanup(shutil.rmtree, directory, True)
        output = Path(directory) / "github_output"
        output.write_text("")
        env = os.environ.copy()
        env.update({
            "PYTHONPATH": str(ROOT),
            "PYTHONSAFEPATH": "1",
            "PYTHONDONTWRITEBYTECODE": "1",
            "GITHUB_OUTPUT": str(output),
            "CAPSTAN_DEFAULT_REPO": "me/repo",
        })
        if prepend_path is not None:
            env["PATH"] = f"{prepend_path}{os.pathsep}{env.get('PATH', '')}"
        env.update(overrides)
        completed = subprocess.run([self.bash, "-c", self.script], cwd=cwd, env=env,
                                   capture_output=True, text=True, check=False)
        return completed, output_values(output)

    def repo(self, files):
        directory = tempfile.mkdtemp(prefix="capstan-scan-")
        self.addCleanup(shutil.rmtree, directory, True)
        repo = Path(directory) / "repo"
        repo.mkdir()
        subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
        for name, text in files.items():
            path = repo / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
            subprocess.run(["git", "add", name], cwd=repo, check=True)
        return repo

    def fake_gh(self, comments):
        directory = tempfile.mkdtemp(prefix="capstan-gh-")
        self.addCleanup(shutil.rmtree, directory, True)
        fixture = Path(directory) / "comments.json"
        fixture.write_text(json.dumps({"comments": comments}))
        binary = Path(directory) / "gh"
        binary.write_text(f'#!/bin/sh\ncat "{fixture}"\n')
        binary.chmod(0o755)
        return directory

    def git_repo(self, base_files, changes):
        """A real temp repo with a `main` base commit and a `feature` change commit."""
        directory = tempfile.mkdtemp(prefix="capstan-action-git-")
        self.addCleanup(shutil.rmtree, directory, True)
        repo = Path(directory) / "repo"
        repo.mkdir()
        env = os.environ.copy()
        env.update({
            "GIT_AUTHOR_NAME": "Test", "GIT_AUTHOR_EMAIL": "test@example.com",
            "GIT_COMMITTER_NAME": "Test", "GIT_COMMITTER_EMAIL": "test@example.com",
            "GIT_CONFIG_NOSYSTEM": "1",
        })

        def git(*args):
            subprocess.run(["git", *args], cwd=repo, env=env, check=True,
                           capture_output=True, text=True)

        git("init", "-q", "-b", "main")
        git("config", "user.name", "Test")
        git("config", "user.email", "test@example.com")
        git("config", "commit.gpgsign", "false")
        for name, text in base_files.items():
            path = repo / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
        git("add", "-A")
        git("commit", "-q", "-m", "base")
        git("checkout", "-q", "-b", "feature")
        for name, text in changes.items():
            path = repo / name
            if text is None:
                path.unlink(missing_ok=True)
                continue
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
        git("add", "-A")
        git("commit", "-q", "-m", "feature change")
        return repo

    # --- scan mode ---------------------------------------------------------

    def test_scan_clean_exits_zero_with_clean_status(self):
        repo = self.repo({"README.md": "nothing secret here\n"})
        completed, outputs = self.run_action(
            repo, {"CAPSTAN_MODE": "scan", "CAPSTAN_PATH": ".", "CAPSTAN_STRICT": "false"})
        self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
        self.assertEqual(outputs.get("status"), "clean")
        self.assertEqual(outputs.get("decision"), "")
        self.assertIn('"scan": []', completed.stdout)

    def test_scan_finding_exits_one_with_findings_status(self):
        token = "ghp_" + "a1b2c3d4e5" * 4
        repo = self.repo({"leak.txt": f'token = "{token}"\n'})
        completed, outputs = self.run_action(
            repo, {"CAPSTAN_MODE": "scan", "CAPSTAN_PATH": ".", "CAPSTAN_STRICT": "false"})
        self.assertEqual(completed.returncode, 1, completed.stdout + completed.stderr)
        self.assertEqual(outputs.get("status"), "findings")
        self.assertIn("leak.txt", completed.stdout)
        self.assertNotIn(token, completed.stdout)

    def test_strict_input_reaches_the_scanner(self):
        token = "ghp_" + "a1b2c3d4e5" * 4
        repo = self.repo({"tests/fixture.py": f'k = "{token}"\n'})
        default, outputs = self.run_action(
            repo, {"CAPSTAN_MODE": "scan", "CAPSTAN_PATH": ".", "CAPSTAN_STRICT": "false"})
        self.assertEqual((default.returncode, outputs.get("status")), (0, "clean"))
        strict, strict_outputs = self.run_action(
            repo, {"CAPSTAN_MODE": "scan", "CAPSTAN_PATH": ".", "CAPSTAN_STRICT": "true"})
        self.assertEqual((strict.returncode, strict_outputs.get("status")), (1, "findings"))

    def test_scan_path_input_selects_a_subdirectory(self):
        outer = tempfile.mkdtemp(prefix="capstan-outer-")
        self.addCleanup(shutil.rmtree, outer, True)
        subprocess.run(["git", "init", "-q"], cwd=outer, check=True)
        inner = Path(outer) / "nested"
        inner.mkdir()
        (Path(outer) / "leak.txt").write_text('k = "AKIA' + "ABCDEFGHIJKLMNOP" + '"\n')
        (inner / "clean.txt").write_text("nothing secret here\n")
        subprocess.run(["git", "add", "leak.txt", "nested/clean.txt"], cwd=outer, check=True)
        completed, outputs = self.run_action(
            Path(outer), {"CAPSTAN_MODE": "scan", "CAPSTAN_PATH": "nested",
                          "CAPSTAN_STRICT": "false"})
        self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
        self.assertEqual(outputs.get("status"), "clean")

    # --- gate mode ---------------------------------------------------------

    def comment(self, login, body):
        return {"author": {"login": login}, "body": body,
                "createdAt": "2026-12-17T10:00:00Z", "url": "https://example.test/c/1"}

    def test_gate_approved_sets_outputs_and_exits_zero(self):
        bin_dir = self.fake_gh([self.comment("me", "/approve")])
        repo = self.repo({"a.txt": "x\n"})
        completed, outputs = self.run_action(
            repo, {"CAPSTAN_MODE": "gate", "CAPSTAN_ISSUE": "5", "CAPSTAN_REPO": "me/repo",
                   "CAPSTAN_OWNER": "", "CAPSTAN_STRICT": "false"},
            prepend_path=bin_dir)
        self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
        self.assertEqual(outputs.get("status"), "approved")
        self.assertEqual(outputs.get("decision"), "approve")
        payload = json.loads(completed.stdout)
        self.assertEqual((payload["issue"], payload["repo"]), (5, "me/repo"))

    def test_gate_unauthorized_sets_status_and_exits_one(self):
        bin_dir = self.fake_gh([self.comment("stranger", "/approve")])
        repo = self.repo({"a.txt": "x\n"})
        completed, outputs = self.run_action(
            repo, {"CAPSTAN_MODE": "gate", "CAPSTAN_ISSUE": "5", "CAPSTAN_REPO": "me/repo",
                   "CAPSTAN_OWNER": "", "CAPSTAN_STRICT": "false"},
            prepend_path=bin_dir)
        self.assertEqual(completed.returncode, 1, completed.stdout + completed.stderr)
        self.assertEqual(outputs.get("status"), "unauthorized")
        self.assertEqual(outputs.get("decision"), "approve")

    def test_gate_pending_sets_empty_decision_and_exits_one(self):
        bin_dir = self.fake_gh([])
        repo = self.repo({"a.txt": "x\n"})
        completed, outputs = self.run_action(
            repo, {"CAPSTAN_MODE": "gate", "CAPSTAN_ISSUE": "5", "CAPSTAN_REPO": "me/repo",
                   "CAPSTAN_OWNER": "", "CAPSTAN_STRICT": "false"},
            prepend_path=bin_dir)
        self.assertEqual(completed.returncode, 1, completed.stdout + completed.stderr)
        self.assertEqual(outputs.get("status"), "pending")
        self.assertEqual(outputs.get("decision"), "")

    def test_gate_without_an_issue_is_a_usage_error_reported_as_error(self):
        bin_dir = self.fake_gh([])
        repo = self.repo({"a.txt": "x\n"})
        completed, outputs = self.run_action(
            repo, {"CAPSTAN_MODE": "gate", "CAPSTAN_ISSUE": "", "CAPSTAN_REPO": "me/repo",
                   "CAPSTAN_OWNER": "", "CAPSTAN_STRICT": "false"},
            prepend_path=bin_dir)
        self.assertEqual(completed.returncode, 2, completed.stdout + completed.stderr)
        self.assertEqual(outputs.get("status"), "error")
        self.assertEqual(outputs.get("decision"), "")

    def test_unknown_mode_exits_two_and_sets_error(self):
        repo = self.repo({"a.txt": "x\n"})
        completed, outputs = self.run_action(repo, {"CAPSTAN_MODE": "deploy"})
        self.assertEqual(completed.returncode, 2)
        self.assertEqual(outputs.get("status"), "error")
        self.assertEqual(outputs.get("decision"), "")
        self.assertIn("unknown mode", completed.stderr)

    # --- check mode ---------------------------------------------------------

    def test_check_clean_sets_clean_status_and_exits_zero(self):
        repo = self.git_repo({"README.md": "hello\n"}, {"README.md": "hello\nworld\n"})
        completed, outputs = self.run_action(
            repo, {"CAPSTAN_MODE": "check", "CAPSTAN_PATH": ".",
                   "CAPSTAN_BASE": "main", "CAPSTAN_STRICT": "false"})
        self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
        self.assertEqual(outputs.get("status"), "clean")
        self.assertEqual(outputs.get("decision"), "")

    def test_check_finding_sets_findings_status_and_exits_one(self):
        repo = self.git_repo(
            {"capstan.toml": '[check]\nprotected_paths = ["secrets/**"]\n',
             "README.md": "hello\n"},
            {"secrets/key.txt": "value\n"},
        )
        completed, outputs = self.run_action(
            repo, {"CAPSTAN_MODE": "check", "CAPSTAN_PATH": ".",
                   "CAPSTAN_BASE": "main", "CAPSTAN_STRICT": "false"})
        self.assertEqual(completed.returncode, 1, completed.stdout + completed.stderr)
        self.assertEqual(outputs.get("status"), "findings")
        self.assertEqual(outputs.get("decision"), "")
        self.assertIn("protected path touched", completed.stdout)
        self.assertIn("secrets/key.txt", completed.stdout)

    # --- diff-guard mode ----------------------------------------------------

    def test_diff_guard_low_risk_sets_status_low_and_exits_zero(self):
        repo = self.git_repo({"README.md": "one\n"}, {"README.md": "two\n"})
        completed, outputs = self.run_action(
            repo, {"CAPSTAN_MODE": "diff-guard", "CAPSTAN_PATH": ".",
                   "CAPSTAN_BASE": "main", "CAPSTAN_STRICT": "false"})
        self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
        self.assertEqual(outputs.get("status"), "low")
        self.assertEqual(outputs.get("decision"), "")

    def test_diff_guard_high_risk_sets_status_high_and_exits_one(self):
        repo = self.git_repo(
            {"README.md": "one\n"},
            {"src/auth/login.py": "def login():\n    return True\n"},
        )
        completed, outputs = self.run_action(
            repo, {"CAPSTAN_MODE": "diff-guard", "CAPSTAN_PATH": ".",
                   "CAPSTAN_BASE": "main", "CAPSTAN_STRICT": "false"})
        self.assertEqual(completed.returncode, 1, completed.stdout + completed.stderr)
        self.assertEqual(outputs.get("status"), "high")
        self.assertEqual(outputs.get("decision"), "")
        self.assertIn("requires owner /approve", completed.stdout)

    def test_diff_guard_with_issue_routes_the_owner_decision(self):
        repo = self.git_repo(
            {"README.md": "one\n"},
            {"src/auth/login.py": "def login():\n    return True\n"},
        )
        bin_dir = self.fake_gh([self.comment("me", "/approve")])
        completed, outputs = self.run_action(
            repo, {"CAPSTAN_MODE": "diff-guard", "CAPSTAN_PATH": ".",
                   "CAPSTAN_BASE": "main", "CAPSTAN_ISSUE": "7",
                   "CAPSTAN_REPO": "me/repo", "CAPSTAN_OWNER": "me"},
            prepend_path=bin_dir,
        )
        self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
        self.assertEqual(outputs.get("status"), "high")
        self.assertEqual(outputs.get("decision"), "approve")


if __name__ == "__main__":
    unittest.main()
