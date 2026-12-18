#!/usr/bin/env python3
"""`capstan check` fails closed on protected paths, size ceilings and required commands."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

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


class CheckCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="capstan-check-"))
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

    def check(self, *extra, cwd=None):
        return run_cli(
            ["check", "--workspace", str(self.repo), "--base", "main", *extra],
            cwd=cwd or ROOT,
        )

    def payload(self, completed):
        try:
            return json.loads(completed.stdout)
        except ValueError:
            self.fail(f"not JSON: {completed.stdout!r}\nstderr: {completed.stderr!r}")

    def test_clean_diff_passes_with_json_summary(self):
        self.base({
            "README.md": "hello\n",
            "capstan.toml": '[check]\nprotected_paths = ["secrets/**"]\nrequired_commands = ["true"]\n',
        })
        self.feature({"README.md": "hello\nworld\n"})
        completed = self.check("--json")
        self.assertEqual(completed.returncode, 0, completed.stderr)
        data = self.payload(completed)
        self.assertTrue(data["ok"])
        self.assertEqual(data["findings"], [])
        self.assertEqual(data["base"], "main")
        self.assertEqual(data["changed_lines"], 1)
        self.assertEqual(data["added_lines"], 1)
        self.assertEqual(data["deleted_lines"], 0)
        self.assertEqual([entry["path"] for entry in data["files"]], ["README.md"])
        self.assertEqual(data["commands"], [{"command": "true", "exit_code": 0, "ok": True}])

    def test_protected_path_touch_fails_closed(self):
        self.base({
            "README.md": "hello\n",
            "capstan.toml": '[check]\nprotected_paths = ["secrets/**", "capstan.toml"]\n',
        })
        self.feature({"secrets/token.txt": "not a real secret\n"})
        completed = self.check("--json")
        self.assertEqual(completed.returncode, 1, completed.stderr)
        data = self.payload(completed)
        self.assertFalse(data["ok"])
        joined = "\n".join(data["findings"])
        self.assertIn("protected path touched", joined)
        self.assertIn("secrets/token.txt", joined)
        self.assertEqual(data["protected"][0]["path"], "secrets/token.txt")
        self.assertEqual(data["protected"][0]["patterns"], ["secrets/**"])

    def test_bulk_delete_ceiling_fails_closed(self):
        self.base({
            "README.md": "".join(f"line {number}\n" for number in range(10)),
            "capstan.toml": "[check]\nmax_deleted_lines = 5\n",
        })
        self.feature({"README.md": "kept\n"})
        completed = self.check("--json")
        self.assertEqual(completed.returncode, 1, completed.stderr)
        data = self.payload(completed)
        self.assertEqual(data["deleted_lines"], 10)
        joined = "\n".join(data["findings"])
        self.assertIn("deleted lines 10 exceed max_deleted_lines 5", joined)

    def test_changed_lines_ceiling_fails_closed(self):
        self.base({
            "README.md": "base\n",
            "capstan.toml": "[check]\nmax_changed_lines = 4\n",
        })
        self.feature({"README.md": "base\n1\n2\n3\n4\n5\n"})
        completed = self.check("--json")
        self.assertEqual(completed.returncode, 1, completed.stderr)
        data = self.payload(completed)
        self.assertEqual(data["changed_lines"], 5)
        self.assertIn("changed lines 5 exceed max_changed_lines 4", "\n".join(data["findings"]))

    def test_changed_lines_at_the_ceiling_passes(self):
        self.base({
            "README.md": "base\n",
            "capstan.toml": "[check]\nmax_changed_lines = 5\n",
        })
        self.feature({"README.md": "base\n1\n2\n3\n4\n5\n"})
        completed = self.check("--json")
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertTrue(self.payload(completed)["ok"])

    def test_required_command_failure_fails_closed(self):
        self.base({
            "README.md": "hello\n",
            "capstan.toml": (
                "[check]\n"
                'required_commands = ["true", "sh -c \'exit 3\'"]\n'
            ),
        })
        self.feature({"README.md": "hello\nworld\n"})
        completed = self.check("--json")
        self.assertEqual(completed.returncode, 1, completed.stderr)
        data = self.payload(completed)
        self.assertEqual([entry["exit_code"] for entry in data["commands"]], [0, 3])
        self.assertEqual([entry["ok"] for entry in data["commands"]], [True, False])
        self.assertIn(
            "required command failed (exit 3): sh -c 'exit 3'",
            "\n".join(data["findings"]),
        )

    def test_required_command_runs_in_the_workspace(self):
        self.base({
            "marker.txt": "here\n",
            "README.md": "hello\n",
            "capstan.toml": '[check]\nrequired_commands = ["test -f marker.txt"]\n',
        })
        self.feature({"README.md": "hello\nworld\n"})
        completed = self.check("--json")
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertTrue(self.payload(completed)["commands"][0]["ok"])

    def test_no_check_table_is_backwards_compatible(self):
        self.base({"README.md": "hello\n"})
        self.feature({"README.md": "hello\n" + "more\n" * 20})
        completed = self.check("--json")
        self.assertEqual(completed.returncode, 0, completed.stderr)
        data = self.payload(completed)
        self.assertTrue(data["ok"])
        self.assertEqual(data["findings"], [])

    def test_config_is_loaded_from_the_workspace_directory(self):
        self.base({
            "README.md": "hello\n",
            "capstan.toml": '[check]\nprotected_paths = ["secrets/**"]\n',
        })
        self.feature({"secrets/key.txt": "x\n"})
        # cwd is the capstan checkout, which has no capstan.toml: the --workspace file wins.
        completed = self.check("--json", cwd=ROOT)
        self.assertEqual(completed.returncode, 1, completed.stderr)
        self.assertIn("protected path touched", completed.stdout)

    def test_explicit_config_and_workspace_flags(self):
        custom = self.tmp / "rules.toml"
        custom.write_text('[check]\nprotected_paths = ["secrets/**"]\n')
        self.base({"README.md": "hello\n"})
        self.feature({"secrets/key.txt": "x\n"})
        completed = run_cli([
            "check", "--workspace", str(self.repo), "--config", str(custom),
            "--base", "main", "--json",
        ])
        self.assertEqual(completed.returncode, 1, completed.stderr)
        self.assertIn("protected path touched", completed.stdout)

    def test_default_base_is_origin_main(self):
        self.base({"README.md": "hello\n"})
        self._git("update-ref", "refs/remotes/origin/main", "HEAD")
        self.feature({"README.md": "hello\nworld\n"})
        completed = run_cli(["check", "--workspace", str(self.repo), "--json"])
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertEqual(self.payload(completed)["base"], "origin/main")

    def test_unresolvable_base_is_a_usage_error(self):
        self.base({"README.md": "hello\n"})
        self.feature({"README.md": "hello\nworld\n"})
        completed = run_cli([
            "check", "--workspace", str(self.repo), "--base", "no-such-ref", "--json",
        ])
        self.assertEqual(completed.returncode, 2)
        self.assertIn("cannot be resolved", completed.stderr)

    def test_invalid_check_config_is_a_usage_error(self):
        self.base({
            "README.md": "hello\n",
            "capstan.toml": "[check]\nmax_changed_lines = -1\n",
        })
        self.feature({"README.md": "hello\nworld\n"})
        completed = self.check("--json")
        self.assertEqual(completed.returncode, 2)
        self.assertIn("max_changed_lines", completed.stderr)

    def test_retired_loop_table_is_a_usage_error(self):
        self.base({
            "README.md": "hello\n",
            "capstan.toml": '[check]\nprotected_paths = []\n[loop]\nworkspace = "."\n',
        })
        self.feature({"README.md": "hello\nworld\n"})
        completed = self.check("--json")
        self.assertEqual(completed.returncode, 2)
        self.assertIn("unknown table", completed.stderr)
        self.assertIn("loop", completed.stderr)

    def test_human_output_names_findings(self):
        self.base({
            "README.md": "hello\n",
            "capstan.toml": '[check]\nprotected_paths = ["secrets/**"]\n',
        })
        self.feature({"secrets/key.txt": "x\n"})
        completed = self.check()
        self.assertEqual(completed.returncode, 1, completed.stderr)
        self.assertIn("protected path touched: secrets/key.txt", completed.stdout)
        self.assertIn("check: 1 finding(s)", completed.stdout)


if __name__ == "__main__":
    unittest.main()
