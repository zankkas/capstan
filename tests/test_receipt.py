#!/usr/bin/env python3
"""`capstan receipt` emits a canonical, verifiable audit artifact and guards writes."""
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from capstan.commands import receipt as receipt_command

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


def expected_digest(payload):
    unsigned = {key: value for key, value in payload.items() if key != "sha256"}
    canonical = json.dumps(unsigned, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class ReceiptCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="capstan-receipt-"))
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

    def tool_env(self, comments=None):
        """Fake gh/sops/age so preflight passes and the gate reads a fixed fixture."""
        bin_dir = self.tmp / "bin"
        bin_dir.mkdir(exist_ok=True)
        fixture = bin_dir / "comments.json"
        fixture.write_text(json.dumps({"comments": comments or []}))
        gh = bin_dir / "gh"
        gh.write_text(
            "#!/bin/sh\n"
            'if [ "$1" = "auth" ] && [ "$2" = "status" ]; then\n'
            '  echo "github.com"\n'
            "  echo \"  Token scopes: 'repo'\"\n"
            "  exit 0\n"
            "fi\n"
            f'cat "{fixture}"\n'
        )
        gh.chmod(0o755)
        for name in ("sops", "age"):
            tool = bin_dir / name
            tool.write_text("#!/bin/sh\nexit 0\n")
            tool.chmod(0o755)
        return {"PATH": f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}"}

    def receipt(self, *extra, env=None, cwd=None):
        return run_cli(
            ["receipt", "--workspace", str(self.repo), "--base", "main", *extra],
            cwd=cwd or ROOT,
            env=env,
        )

    def payload(self, completed):
        try:
            return json.loads(completed.stdout)
        except ValueError:
            self.fail(f"not JSON: {completed.stdout!r}\nstderr: {completed.stderr!r}")

    def assert_digest(self, data):
        self.assertIn("sha256", data)
        self.assertEqual(data["sha256"], expected_digest(data))

    # --- shape and canonical digest ----------------------------------------

    def test_receipt_shape_and_sha256_cover_canonical_payload(self):
        self.base({
            "README.md": "hello\n",
            "capstan.toml": '[check]\nprotected_paths = ["secrets/**"]\n',
        })
        self.feature({"README.md": "hello\nworld\n"})
        completed = self.receipt("--json", env=self.tool_env())
        self.assertEqual(completed.returncode, 0, completed.stderr)
        data = self.payload(completed)
        self.assertEqual(
            set(data),
            {"schema_version", "commit_sha", "generated_at", "checks", "sha256"},
        )
        self.assertEqual(data["schema_version"], "1.0")
        head = self._git("rev-parse", "HEAD").stdout.strip()
        self.assertEqual(data["commit_sha"], head)
        self.assertRegex(data["generated_at"], r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
        self.assertEqual(
            set(data["checks"]),
            {"preflight", "secrets_scan", "check", "diff_guard"},
        )
        for name in ("preflight", "secrets_scan", "check", "diff_guard"):
            self.assertTrue(data["checks"][name]["ok"], name)
        self.assertEqual(data["checks"]["secrets_scan"]["findings"], [])
        self.assertEqual(data["checks"]["check"]["changed_lines"], 1)
        self.assertEqual(data["checks"]["diff_guard"]["risk"], "low")
        self.assertIn("groups", data["checks"]["preflight"])
        self.assert_digest(data)

    def test_canonical_json_is_sorted_and_compact(self):
        payload = {"b": 1, "a": {"z": [2, 1]}}
        self.assertEqual(receipt_command.canonical_json(payload), '{"a":{"z":[2,1]},"b":1}')
        self.assertEqual(receipt_command.digest(payload), expected_digest({**payload, "sha256": ""}))

    # --- --out and workspace guard -----------------------------------------

    def test_out_writes_the_receipt_inside_the_workspace(self):
        self.base({"README.md": "hello\n"})
        self.feature({"README.md": "hello\nworld\n"})
        completed = self.receipt("--out", "audit/receipt.json", env=self.tool_env())
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertEqual(completed.stdout, "")
        target = self.repo / "audit" / "receipt.json"
        self.assertTrue(target.is_file())
        data = json.loads(target.read_text())
        self.assertEqual(data["checks"]["check"]["changed_lines"], 1)
        self.assert_digest(data)

    def test_out_outside_the_workspace_is_refused(self):
        self.base({"README.md": "hello\n"})
        self.feature({"README.md": "hello\nworld\n"})
        outside = self.tmp / "escape.json"
        absolute = self.tmp / "absolute.json"
        for target in ("../escape.json", str(absolute)):
            with self.subTest(target=target):
                completed = self.receipt("--out", target, env=self.tool_env())
                self.assertEqual(completed.returncode, 2)
                self.assertIn("escapes workspace", completed.stderr)
        self.assertFalse(outside.exists())
        self.assertFalse(absolute.exists())

    def test_out_symlink_escaping_the_workspace_is_refused(self):
        self.base({"README.md": "hello\n"})
        self.feature({"README.md": "hello\nworld\n"})
        outside = self.tmp / "target.json"
        (self.repo / "link.json").symlink_to(outside)
        completed = self.receipt("--out", "link.json", env=self.tool_env())
        self.assertEqual(completed.returncode, 2)
        self.assertIn("escapes workspace", completed.stderr)
        self.assertFalse(outside.exists())

    def test_out_without_a_resolved_workspace_is_refused(self):
        empty = self.tmp / "empty"
        empty.mkdir()
        completed = run_cli(
            ["receipt", "--base", "main", "--out", "out.json"],
            cwd=empty,
            env=self.tool_env(),
        )
        self.assertEqual(completed.returncode, 2)
        self.assertIn("no workspace", completed.stderr)
        self.assertFalse((empty / "out.json").exists())

    # --- failing checks are recorded and fail closed -----------------------

    def test_failing_check_still_writes_receipt_and_exits_one(self):
        self.base({
            "README.md": "hello\n",
            "capstan.toml": '[check]\nprotected_paths = ["secrets/**"]\n',
        })
        self.feature({"secrets/key.txt": "x\n"})
        completed = self.receipt("--out", "receipt.json", env=self.tool_env())
        self.assertEqual(completed.returncode, 1, completed.stderr)
        target = self.repo / "receipt.json"
        self.assertTrue(target.is_file())
        data = json.loads(target.read_text())
        self.assertFalse(data["checks"]["check"]["ok"])
        self.assertIn(
            "protected path touched: secrets/key.txt",
            "\n".join(data["checks"]["check"]["findings"]),
        )
        self.assert_digest(data)

    def test_secret_scan_finding_marks_the_receipt_not_ok(self):
        token = "ghp_" + "a1b2c3d4e5" * 4
        self.base({"README.md": "hello\n"})
        self.feature({"leak.txt": f'token = "{token}"\n'})
        completed = self.receipt("--json", env=self.tool_env())
        self.assertEqual(completed.returncode, 1, completed.stderr)
        data = self.payload(completed)
        self.assertFalse(data["checks"]["secrets_scan"]["ok"])
        self.assertIn("leak.txt", "\n".join(data["checks"]["secrets_scan"]["findings"]))
        self.assertNotIn(token, completed.stdout)
        self.assert_digest(data)

    def test_bad_config_is_a_usage_error(self):
        self.base({
            "README.md": "hello\n",
            "capstan.toml": "[check]\nmax_deleted_lines = -3\n",
        })
        self.feature({"README.md": "hello\nworld\n"})
        completed = self.receipt("--json", env=self.tool_env())
        self.assertEqual(completed.returncode, 2)
        self.assertIn("max_deleted_lines", completed.stderr)

    # --- optional gate ------------------------------------------------------

    def high_risk_repo(self):
        self.base({
            "README.md": "docs\n",
            "capstan.toml": '[tracker]\nrepo = "me/repo"\n',
        })
        self.feature({"src/auth/login.py": "def login():\n    return True\n"})

    def test_approved_gate_is_recorded_and_clears_the_receipt(self):
        self.high_risk_repo()
        comments = [{
            "author": {"login": "me"},
            "body": "/approve",
            "createdAt": "2026-12-18T10:00:00Z",
            "url": "https://example.test/comment/42",
        }]
        completed = self.receipt(
            "--json", "--issue", "7", "--owner", "me", env=self.tool_env(comments)
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        data = self.payload(completed)
        self.assertEqual(data["checks"]["gate"]["status"], "approved")
        self.assertEqual(data["checks"]["gate"]["decision"], "approve")
        self.assertEqual(data["checks"]["gate"]["author"], "me")
        self.assertEqual(data["checks"]["gate"]["url"], "https://example.test/comment/42")
        self.assertEqual(data["checks"]["diff_guard"]["risk"], "high")
        self.assertTrue(data["checks"]["diff_guard"]["cleared_by_approval"])
        self.assert_digest(data)

    def test_pending_gate_marks_the_receipt_not_ok(self):
        self.high_risk_repo()
        completed = self.receipt(
            "--json", "--issue", "7", "--owner", "me", env=self.tool_env([])
        )
        self.assertEqual(completed.returncode, 1, completed.stderr)
        data = self.payload(completed)
        self.assertEqual(data["checks"]["gate"]["status"], "pending")
        self.assertFalse(data["checks"]["diff_guard"]["ok"])
        self.assertIn(
            "requires owner /approve",
            "\n".join(data["checks"]["diff_guard"]["findings"]),
        )
        self.assert_digest(data)

    def test_issue_without_repo_is_a_usage_error(self):
        self.base({"README.md": "one\n"})
        self.feature({"README.md": "two\n"})
        completed = self.receipt("--issue", "7", env=self.tool_env())
        self.assertEqual(completed.returncode, 2)
        self.assertIn("no repository", completed.stderr)


if __name__ == "__main__":
    unittest.main()
