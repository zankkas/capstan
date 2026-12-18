#!/usr/bin/env python3
"""`capstan diff-guard` catches real merge conflicts and deterministic risk signals."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from subprocess import CompletedProcess
from unittest import mock

from capstan import gitops

ROOT = Path(__file__).resolve().parent.parent


def run_cli(argv, cwd=None, env=None):
    environment = os.environ.copy()
    environment.update(env or {})
    environment["PYTHONPATH"] = str(ROOT) + os.pathsep + environment.get("PYTHONPATH", "")
    environment["PYTHONDONTWRITEBYTECODE"] = "1"
    return subprocess.run(
        [sys.executable, "-m", "capstan.cli", *argv],
        cwd=str(cwd or ROOT),
        env=environment,
        capture_output=True,
        text=True,
        check=False,
    )


def comment(login, body, url="https://example.test/comment/1"):
    return {
        "author": {"login": login},
        "body": body,
        "createdAt": "2026-12-18T10:00:00Z",
        "url": url,
    }


class DiffGuardCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="capstan-diffguard-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.repo = self.tmp / "repo"
        self.repo.mkdir()
        self._git("init", "-q", "-b", "main")
        self._git("config", "user.name", "Test")
        self._git("config", "user.email", "test@example.com")
        self._git("config", "commit.gpgsign", "false")

    def _git(self, *args):
        environment = os.environ.copy()
        environment.update({
            "GIT_AUTHOR_NAME": "Test", "GIT_AUTHOR_EMAIL": "test@example.com",
            "GIT_COMMITTER_NAME": "Test", "GIT_COMMITTER_EMAIL": "test@example.com",
            "GIT_CONFIG_NOSYSTEM": "1",
        })
        return subprocess.run(
            ["git", *args], cwd=self.repo, env=environment,
            capture_output=True, text=True, check=True,
        )

    def write(self, rel, text):
        path = self.repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def commit(self, message):
        self._git("add", "-A")
        self._git("commit", "-q", "-m", message)

    def base(self, files):
        for name, text in files.items():
            self.write(name, text)
        self.commit("base")

    def feature(self, files):
        self._git("checkout", "-q", "-b", "feature")
        for name, text in files.items():
            if text is None:
                (self.repo / name).unlink(missing_ok=True)
            else:
                self.write(name, text)
        self.commit("feature change")

    def guard(self, *extra, env=None, cwd=None):
        return run_cli(
            ["diff-guard", "--workspace", str(self.repo), "--base", "main", *extra],
            cwd=cwd or ROOT,
            env=env,
        )

    def payload(self, completed):
        try:
            return json.loads(completed.stdout)
        except ValueError:
            self.fail(f"not JSON: {completed.stdout!r}\nstderr: {completed.stderr!r}")

    def fake_gh(self, comments):
        bin_dir = self.tmp / "bin"
        bin_dir.mkdir(exist_ok=True)
        fixture = bin_dir / "comments.json"
        fixture.write_text(json.dumps({"comments": comments}))
        binary = bin_dir / "gh"
        binary.write_text(f'#!/bin/sh\ncat "{fixture}"\n')
        binary.chmod(0o755)
        return {"PATH": f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}"}

    # --- conflict detection ------------------------------------------------

    def conflict_repo(self):
        self.base({"app.txt": "line one\nline two\nline three\n", "README.md": "docs\n"})
        self._git("checkout", "-q", "-b", "feature")
        self.write("app.txt", "line one\nfeature change\nline three\n")
        self.commit("feature change")
        self._git("checkout", "-q", "main")
        self.write("app.txt", "line one\nmain change\nline three\n")
        self.commit("main change")
        self._git("checkout", "-q", "feature")

    def test_clean_docs_diff_is_low_risk(self):
        self.base({"README.md": "one\n"})
        self.feature({"README.md": "two\n"})
        completed = self.guard("--json")
        self.assertEqual(completed.returncode, 0, completed.stderr)
        data = self.payload(completed)
        self.assertEqual(data["risk"], "low")
        self.assertTrue(data["ok"])
        self.assertEqual(data["conflicts"], [])
        self.assertEqual(data["signals"], [])
        self.assertEqual(data["findings"], [])
        self.assertNotIn("gate", data)

    def test_real_merge_conflict_is_detected_by_merge_tree(self):
        self.conflict_repo()
        completed = self.guard("--json")
        self.assertEqual(completed.returncode, 1, completed.stderr)
        data = self.payload(completed)
        self.assertEqual(data["risk"], "conflict")
        self.assertFalse(data["ok"])
        self.assertIn("app.txt", data["conflicts"])
        joined = "\n".join(data["findings"])
        self.assertIn("merge conflict: app.txt", joined)
        self.assertIn("requires owner /approve", joined)

    def test_owner_approval_never_clears_a_conflict(self):
        self.conflict_repo()
        env = self.fake_gh([comment("me", "/approve")])
        completed = self.guard(
            "--json", "--issue", "7", "--repo", "me/repo", "--owner", "me", env=env
        )
        self.assertEqual(completed.returncode, 1, completed.stderr)
        data = self.payload(completed)
        self.assertEqual(data["risk"], "conflict")
        self.assertFalse(data["ok"])
        self.assertTrue(data["cleared_by_approval"])
        self.assertEqual(data["gate"]["status"], "approved")
        self.assertIn("does not clear a merge conflict", "\n".join(data["findings"]))

    # --- risk signals --------------------------------------------------------

    def test_risky_workflow_path_is_high_risk(self):
        self.base({"README.md": "docs\n"})
        self.feature({".github/workflows/ci.yml": "name: ci\non: [push]\njobs: {}\n"})
        completed = self.guard("--json")
        self.assertEqual(completed.returncode, 1, completed.stderr)
        data = self.payload(completed)
        self.assertEqual(data["risk"], "high")
        self.assertFalse(data["ok"])
        kinds = {(signal["kind"], signal["file"]) for signal in data["signals"]}
        self.assertIn(("risky_path", ".github/workflows/ci.yml"), kinds)
        self.assertIn("requires owner /approve", "\n".join(data["findings"]))

    def test_nested_auth_path_matches_default_risky_glob(self):
        self.base({"README.md": "docs\n"})
        self.feature({"src/auth/login.py": "def login():\n    return True\n"})
        completed = self.guard("--json")
        self.assertEqual(completed.returncode, 1, completed.stderr)
        data = self.payload(completed)
        self.assertEqual(data["risk"], "high")
        risky = [signal for signal in data["signals"] if signal["kind"] == "risky_path"]
        self.assertTrue(any(signal["file"] == "src/auth/login.py" for signal in risky))
        self.assertIn("**/auth/**", risky[0]["detail"])

    def test_secret_named_path_matches_default_risky_glob(self):
        self.base({"README.md": "docs\n"})
        self.feature({"config/secrets.yaml": "placeholder: true\n"})
        completed = self.guard("--json")
        self.assertEqual(completed.returncode, 1, completed.stderr)
        self.assertEqual(self.payload(completed)["risk"], "high")

    def test_pyproject_dependency_addition_is_high_risk(self):
        self.base({"pyproject.toml": '[project]\nname = "demo"\ndependencies = []\n'})
        self.feature({
            "pyproject.toml": (
                '[project]\nname = "demo"\n'
                'dependencies = ["requests>=2.0"]\n'
            )
        })
        completed = self.guard("--json")
        self.assertEqual(completed.returncode, 1, completed.stderr)
        data = self.payload(completed)
        self.assertEqual(data["risk"], "high")
        signals = [
            signal for signal in data["signals"]
            if signal["kind"] == "dependency_added"
        ]
        self.assertEqual(
            [(signal["file"], signal["detail"]) for signal in signals],
            [("pyproject.toml", "requests")],
        )
        self.assertIn("added dependency: pyproject.toml (requests)", "\n".join(data["findings"]))

    def test_package_json_dependency_addition_is_high_risk(self):
        self.base({"package.json": '{"name": "demo", "dependencies": {}}'})
        self.feature({
            "package.json": (
                '{"name": "demo", "dependencies": {"lodash": "^4.17.21"}}'
            )
        })
        completed = self.guard("--json")
        self.assertEqual(completed.returncode, 1, completed.stderr)
        data = self.payload(completed)
        self.assertEqual(data["risk"], "high")
        signals = [
            (signal["file"], signal["detail"]) for signal in data["signals"]
            if signal["kind"] == "dependency_added"
        ]
        self.assertEqual(signals, [("package.json", "lodash")])

    def test_requirements_addition_is_high_risk(self):
        self.base({"requirements.txt": "flask==3.0.0\n"})
        self.feature({"requirements.txt": "flask==3.0.0\nrequests==2.32.0\n"})
        completed = self.guard("--json")
        self.assertEqual(completed.returncode, 1, completed.stderr)
        data = self.payload(completed)
        self.assertEqual(data["risk"], "high")
        details = [
            signal["detail"] for signal in data["signals"]
            if signal["kind"] == "dependency_added"
        ]
        self.assertIn("requests", details)

    def test_cargo_dependency_addition_is_high_risk(self):
        self.base({"Cargo.toml": '[package]\nname = "demo"\nversion = "0.1.0"\n'})
        self.feature({
            "Cargo.toml": (
                '[package]\nname = "demo"\nversion = "0.1.0"\n\n'
                '[dependencies]\nserde = "1"\n'
            )
        })
        completed = self.guard("--json")
        self.assertEqual(completed.returncode, 1, completed.stderr)
        data = self.payload(completed)
        self.assertEqual(data["risk"], "high")
        details = [
            signal["detail"] for signal in data["signals"]
            if signal["kind"] == "dependency_added"
        ]
        self.assertEqual(details, ["serde"])

    def test_go_mod_dependency_addition_is_high_risk(self):
        self.base({"go.mod": "module example.com/demo\n\ngo 1.22\n"})
        self.feature({
            "go.mod": (
                "module example.com/demo\n\ngo 1.22\n\n"
                "require github.com/pkg/errors v0.9.1\n"
            )
        })
        completed = self.guard("--json")
        self.assertEqual(completed.returncode, 1, completed.stderr)
        data = self.payload(completed)
        self.assertEqual(data["risk"], "high")
        details = [
            signal["detail"] for signal in data["signals"]
            if signal["kind"] == "dependency_added"
        ]
        self.assertEqual(details, ["github.com/pkg/errors"])

    def test_ci_permissions_edit_is_high_risk(self):
        workflow = (
            "name: ci\non: [push]\npermissions:\n  contents: read\njobs: {}\n"
        )
        self.base({
            "README.md": "docs\n",
            "capstan.toml": "[check]\nrisky_paths = []\n",
            ".github/workflows/ci.yml": workflow,
        })
        self.feature({
            ".github/workflows/ci.yml": workflow.replace("contents: read", "contents: write"),
        })
        completed = self.guard("--json")
        self.assertEqual(completed.returncode, 1, completed.stderr)
        data = self.payload(completed)
        self.assertEqual(data["risk"], "high")
        self.assertEqual(
            [(signal["kind"], signal["file"]) for signal in data["signals"]],
            [("ci_permissions", ".github/workflows/ci.yml")],
        )
        self.assertIn("CI permissions edit: .github/workflows/ci.yml", "\n".join(data["findings"]))

    def test_workflow_change_without_permission_edit_is_low_when_risky_paths_empty(self):
        workflow = (
            "name: ci\non: [push]\npermissions:\n  contents: read\njobs: {}\n"
        )
        self.base({
            "README.md": "docs\n",
            "capstan.toml": "[check]\nrisky_paths = []\n",
            ".github/workflows/ci.yml": workflow,
        })
        self.feature({
            ".github/workflows/ci.yml": workflow + "# a comment\n",
        })
        completed = self.guard("--json")
        self.assertEqual(completed.returncode, 0, completed.stderr)
        data = self.payload(completed)
        self.assertEqual(data["risk"], "low")
        self.assertEqual(data["signals"], [])

    # --- gate clearance -----------------------------------------------------

    def high_risk_repo(self):
        self.base({
            "README.md": "docs\n",
            "capstan.toml": '[tracker]\nrepo = "me/repo"\n',
        })
        self.feature({"src/auth/login.py": "def login():\n    return True\n"})

    def test_high_risk_with_pending_gate_still_requires_owner_approve(self):
        self.high_risk_repo()
        env = self.fake_gh([])
        completed = self.guard(
            "--json", "--issue", "7", "--owner", "me", env=env
        )
        self.assertEqual(completed.returncode, 1, completed.stderr)
        data = self.payload(completed)
        self.assertEqual(data["risk"], "high")
        self.assertFalse(data["ok"])
        self.assertFalse(data["cleared_by_approval"])
        self.assertEqual(data["gate"]["status"], "pending")
        self.assertIn("requires owner /approve", "\n".join(data["findings"]))

    def test_unauthorized_decision_does_not_clear_high_risk(self):
        self.high_risk_repo()
        env = self.fake_gh([comment("stranger", "/approve")])
        completed = self.guard(
            "--json", "--issue", "7", "--owner", "me", env=env
        )
        self.assertEqual(completed.returncode, 1, completed.stderr)
        data = self.payload(completed)
        self.assertEqual(data["gate"]["status"], "unauthorized")
        self.assertFalse(data["cleared_by_approval"])
        self.assertIn("gate status: unauthorized", "\n".join(data["findings"]))

    def test_owner_approval_clears_a_non_conflicting_high_risk_diff(self):
        self.high_risk_repo()
        env = self.fake_gh([
            comment("me", "/approve", url="https://example.test/comment/42")
        ])
        completed = self.guard(
            "--json", "--issue", "7", "--owner", "me", env=env
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        data = self.payload(completed)
        self.assertEqual(data["risk"], "high")
        self.assertTrue(data["ok"])
        self.assertTrue(data["cleared_by_approval"])
        self.assertEqual(data["findings"], [])
        self.assertEqual(data["gate"]["decision"], "approve")
        self.assertEqual(data["gate"]["author"], "me")
        self.assertEqual(data["gate"]["url"], "https://example.test/comment/42")
        self.assertEqual(data["gate"]["status"], "approved")

    def test_low_risk_passes_even_when_the_gate_is_pending(self):
        self.base({
            "README.md": "one\n",
            "capstan.toml": '[tracker]\nrepo = "me/repo"\n',
        })
        self.feature({"README.md": "two\n"})
        env = self.fake_gh([])
        completed = self.guard("--json", "--issue", "7", "--owner", "me", env=env)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        data = self.payload(completed)
        self.assertEqual(data["risk"], "low")
        self.assertTrue(data["ok"])
        self.assertEqual(data["gate"]["status"], "pending")

    def test_issue_without_a_repository_is_a_usage_error(self):
        self.base({"README.md": "one\n"})
        self.feature({"README.md": "two\n"})
        completed = self.guard("--issue", "7", "--json")
        self.assertEqual(completed.returncode, 2)
        self.assertIn("no repository", completed.stderr)

    def test_bad_base_is_a_usage_error(self):
        self.base({"README.md": "one\n"})
        self.feature({"README.md": "two\n"})
        completed = run_cli([
            "diff-guard", "--workspace", str(self.repo), "--base", "nope", "--json",
        ])
        self.assertEqual(completed.returncode, 2)
        self.assertIn("cannot be resolved", completed.stderr)

    def test_human_output_states_requires_owner_approve(self):
        self.base({"README.md": "docs\n"})
        self.feature({"src/auth/login.py": "def login():\n    return True\n"})
        completed = self.guard()
        self.assertEqual(completed.returncode, 1)
        self.assertIn("high risk", completed.stdout)
        self.assertIn("requires owner /approve", completed.stdout)
        self.assertIn("src/auth/login.py", completed.stdout)


class GlobMatching(unittest.TestCase):
    def test_default_gitignore_style_patterns(self):
        self.assertTrue(gitops.matches("src/auth/login.py", "**/auth/**"))
        self.assertTrue(gitops.matches("auth/login.py", "**/auth/**"))
        self.assertTrue(gitops.matches("config/secrets.yaml", "**/*secret*"))
        self.assertTrue(gitops.matches("secrets.yaml", "**/*secret*"))
        self.assertTrue(gitops.matches("capstan.toml", "capstan.toml"))
        self.assertTrue(gitops.matches("service/capstan.toml", "capstan.toml"))
        self.assertTrue(gitops.matches(".github/workflows/ci.yml", ".github/workflows/**"))
        self.assertTrue(gitops.matches("requirements-dev.txt", "requirements*.txt"))
        self.assertTrue(gitops.matches(".github/workflows/ci.yml", "/.github/workflows/**"))
        self.assertTrue(gitops.matches("capstan.toml", "/capstan.toml"))
        self.assertFalse(gitops.matches("nested/capstan.toml", "/capstan.toml"))
        self.assertFalse(gitops.matches("src/main.py", "**/auth/**"))
        self.assertFalse(gitops.matches("docs/notes.md", ".github/workflows/**"))


class MergeTreeFallback(unittest.TestCase):
    def test_unsupported_write_tree_falls_back_to_legacy_merge_tree(self):
        calls = []

        def fake_run(workspace, args):
            calls.append(args)
            if args[:2] == ["merge-tree", "--write-tree"]:
                return CompletedProcess(
                    args, 129, "", "error: unknown option `write-tree'"
                )
            if args[:2] == ["rev-parse", "--verify"]:
                return CompletedProcess(args, 0, "0" * 40 + "\n", "")
            if args[0] == "merge-base":
                return CompletedProcess(args, 0, "0" * 40 + "\n", "")
            if args[0] == "merge-tree":
                return CompletedProcess(
                    args,
                    0,
                    "merged\nchanged in both\n"
                    "  base  0000000 100644 app.txt\n"
                    "  our   1111111 100644 app.txt\n"
                    "  their 2222222 100644 app.txt\n",
                    "",
                )
            raise AssertionError(f"unexpected git args: {args}")

        with mock.patch.object(gitops, "run_git", side_effect=fake_run):
            result = gitops.merge_tree(Path("."), "main")
        self.assertTrue(result.fallback)
        self.assertTrue(result.conflict)
        self.assertEqual(result.conflicts, ["app.txt"])
        self.assertTrue(any(args[:2] == ["merge-tree", "--write-tree"] for args in calls))
        self.assertTrue(any(len(args) == 4 and args[0] == "merge-tree" for args in calls))


if __name__ == "__main__":
    unittest.main()
