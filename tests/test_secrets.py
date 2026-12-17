#!/usr/bin/env python3
"""Secrets: the interface, the two adapters' readiness, and the gate.

The property worth stating twice: no test here reads a value out of a digest,
and the child-process test proves a launched command does not inherit the
parent's environment.
"""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from unittest import mock

from capstan import schema, secrets


class FakeAdapter:
    name = "fake"
    file = Path("/tmp/fake")

    def __init__(self, values=None, findings=None):
        self._values = values or {}
        self._findings = findings or []

    def readiness(self):
        return list(self._findings)

    def values(self):
        return dict(self._values)


class Facade(unittest.TestCase):
    def test_get_returns_the_value(self):
        self.assertEqual(secrets.Secrets(FakeAdapter({"k": "v"})).get("k"), "v")

    def test_missing_secret_is_named(self):
        with self.assertRaisesRegex(secrets.SecretsError, "no secret named 'k'"):
            secrets.Secrets(FakeAdapter()).get("k")

    def test_digest_proves_readability_without_revealing(self):
        layer = secrets.Secrets(FakeAdapter({"k": "hunter2"}))
        digest = layer.digest("k")
        self.assertEqual(digest, secrets.hashlib.sha256(b"hunter2").hexdigest()[:12])
        self.assertNotIn("hunter2", digest)
        self.assertEqual(len(digest), 12)

    def test_names_are_sorted(self):
        layer = secrets.Secrets(FakeAdapter({"b": "1", "a": "2"}))
        self.assertEqual(layer.names(), ["a", "b"])

    def test_child_gets_the_named_secret_and_not_the_parent_environment(self):
        os.environ["CAPSTAN_TEST_SENTINEL"] = "must-not-leak"
        self.addCleanup(os.environ.pop, "CAPSTAN_TEST_SENTINEL", None)
        layer = secrets.Secrets(FakeAdapter({"api": "s3cret-value"}))
        completed = layer.exec(["/usr/bin/env"], env={"API_KEY": "api"})
        self.assertNotIn("must-not-leak", completed.stdout)
        self.assertIn("API_KEY=s3cret-value", completed.stdout)
        self.assertEqual(completed.stdout.count("API_KEY="), 1)

    def test_child_gets_a_written_out_path(self):
        layer = secrets.Secrets(FakeAdapter())
        completed = layer.exec(["/usr/bin/env"])
        self.assertIn(f"PATH={secrets.child_path()}", completed.stdout)

    def test_the_path_is_written_per_platform(self):
        """A Linux child has no Homebrew prefix; a macOS child needs one."""
        self.assertIn("/opt/homebrew/bin", secrets.child_path("darwin"))
        self.assertNotIn("homebrew", secrets.child_path("linux"))
        self.assertTrue(secrets.child_path("linux").startswith("/usr/local/bin"))

    def test_child_runs_in_the_requested_directory(self):
        with tempfile.TemporaryDirectory() as directory:
            layer = secrets.Secrets(FakeAdapter({"api": "s3cret-value"}))
            completed = layer.exec(
                [sys.executable, "-c", "import os; print(os.getcwd())"], cwd=directory)
            self.assertEqual(completed.returncode, 0)
            self.assertEqual(completed.stdout.strip(), str(Path(directory).resolve()))


class EnvFileAdapter(unittest.TestCase):
    def test_parses_values_and_ignores_comments(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "secrets.env"
            path.write_text("# a comment\nA=1\nB=\"two words\"\n\n")
            path.chmod(0o600)
            adapter = secrets.EnvFile(file=path)
            self.assertEqual(adapter.values(), {"A": "1", "B": "two words"})
            self.assertEqual(adapter.readiness(), [])

    def test_bad_permissions_are_named(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "secrets.env"
            path.write_text("A=1\n")
            path.chmod(0o644)
            findings = secrets.EnvFile(file=path).readiness()
            self.assertTrue(any("not 0600" in finding for finding in findings), findings)

    def test_line_without_equals_is_an_error(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "secrets.env"
            path.write_text("nonsense\n")
            path.chmod(0o600)
            with self.assertRaisesRegex(secrets.SecretsError, ":1 is not KEY=VALUE"):
                secrets.EnvFile(file=path).values()


class SopsAgeAdapter(unittest.TestCase):
    def test_missing_identity_and_file_are_both_reported(self):
        with tempfile.TemporaryDirectory() as directory:
            findings = secrets.SopsAge(file=Path(directory) / "s.enc.yaml",
                                       key_file=Path(directory) / "age.key").readiness()
            self.assertTrue(any("no age identity" in finding for finding in findings), findings)
            self.assertTrue(any("no encrypted secrets" in finding for finding in findings), findings)

    def test_identity_must_be_0600(self):
        with tempfile.TemporaryDirectory() as directory:
            key = Path(directory) / "age.key"
            key.write_text("AGE-SECRET-KEY-1 not really")
            key.chmod(0o644)
            target = Path(directory) / "s.enc.yaml"
            target.write_text("{}")
            findings = secrets.SopsAge(file=target, key_file=key).readiness()
            self.assertTrue(any("not 0600" in finding for finding in findings), findings)


class Gate(unittest.TestCase):
    def setUp(self):
        self._directory = tempfile.TemporaryDirectory()
        self.workspace = Path(self._directory.name)
        subprocess.run(["git", "init", "-q"], cwd=self.workspace, check=True)

    def tearDown(self):
        self._directory.cleanup()

    def _track(self, name, text):
        path = self.workspace / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        subprocess.run(["git", "add", name], cwd=self.workspace, check=True)

    def test_clean_workspace_passes(self):
        self._track("notes.md", "nothing to see here\n")
        self.assertEqual(secrets.scan(self.workspace), [])

    def test_a_github_token_is_found_and_its_value_is_not_printed(self):
        token = "ghp_" + "a1b2c3d4e5" * 4
        self._track("config.py", f'token = "{token}"\n')
        findings = secrets.scan(self.workspace)
        self.assertEqual(len(findings), 1)
        self.assertIn("config.py:1", findings[0])
        self.assertIn("github token", findings[0])
        self.assertNotIn(token, findings[0])

    def test_private_key_header_is_found(self):
        self._track("id_rsa", "-----BEGIN OPENSSH PRIVATE KEY-----\nabc\n")
        self.assertTrue(secrets.scan(self.workspace))

    def test_prose_that_merely_mentions_secrets_is_not_a_finding(self):
        self._track("README.md", "Put the token in secrets.env and never commit it.\n")
        self.assertEqual(secrets.scan(self.workspace), [])

    def test_tests_are_skipped_unless_strict(self):
        self._track("tests/fixture.py", 'k = "AKIA' + "ABCDEFGHIJKLMNOP" + '"\n')
        self.assertEqual(secrets.scan(self.workspace), [])
        self.assertEqual(len(secrets.scan(self.workspace, allow=())), 1)

    def test_untracked_files_are_out_of_scope(self):
        (self.workspace / "scratch.txt").write_text('k = "AKIA' + "ABCDEFGHIJKLMNOP" + '"\n')
        self.assertEqual(secrets.scan(self.workspace), [])

    def test_openrouter_and_project_openai_keys_are_found(self):
        or_key = "sk-or-v1-" + "a1b2c3d4e5" * 4
        proj_key = "sk-proj-" + "A1b2C3d4E5_" * 4
        self._track("app.env", f"A={or_key}\nB={proj_key}\n")
        findings = secrets.scan(self.workspace)
        self.assertEqual(len(findings), 2, findings)
        self.assertNotIn(or_key, findings[0])
        self.assertNotIn(proj_key, findings[1])


class BitwardenAdapter(unittest.TestCase):
    def test_missing_binary_and_token_are_reported(self):
        with tempfile.TemporaryDirectory() as directory:
            adapter = secrets.Bitwarden(token_file=Path(directory) / "bws.token")
            with mock.patch.object(secrets, "find_bws", return_value=None):
                findings = adapter.readiness()
            self.assertTrue(any("bws is missing" in f for f in findings), findings)
            self.assertTrue(any("no Bitwarden token" in f for f in findings), findings)

    def test_find_bws_falls_back_to_local_bin(self):
        with tempfile.TemporaryDirectory() as directory:
            local_bws = Path(directory) / ".local" / "bin" / "bws"
            local_bws.parent.mkdir(parents=True)
            local_bws.write_text("#!/bin/sh\n")
            local_bws.chmod(0o755)
            with mock.patch.object(secrets, "which", return_value=None), \
                 mock.patch.object(secrets, "_bws_candidates", return_value=(local_bws,)):
                self.assertEqual(secrets.find_bws(), str(local_bws))

    def test_token_must_be_0600_and_non_empty(self):
        with tempfile.TemporaryDirectory() as directory:
            tok = Path(directory) / "bws.token"
            tok.write_text("0.token.secret\n")
            tok.chmod(0o644)
            adapter = secrets.Bitwarden(token_file=tok)
            with mock.patch.object(secrets, "find_bws", return_value="/usr/local/bin/bws"):
                findings = adapter.readiness()
            self.assertTrue(any("not 0600" in f for f in findings), findings)

            tok.chmod(0o600)
            tok.write_text("   \n")
            with mock.patch.object(secrets, "find_bws", return_value="/usr/local/bin/bws"):
                empty_findings = adapter.readiness()
            self.assertTrue(any("is empty" in f for f in empty_findings), empty_findings)

    def test_values_calls_bws_and_child_exec_strips_access_token(self):
        with tempfile.TemporaryDirectory() as directory:
            tok = Path(directory) / "bws.token"
            raw_token = "0.project.access-token-secret"
            tok.write_text(raw_token + "\n")
            tok.chmod(0o600)
            fake_completed = subprocess.CompletedProcess(
                args=["bws"],
                returncode=0,
                stdout='[{"key":"OPENROUTER_API_KEY","value":"sk-or-value"}]',
                stderr="",
            )
            captured = {}

            def fake_run(argv, **kwargs):
                captured["argv"] = argv
                captured["env"] = kwargs["env"]
                captured["timeout"] = kwargs["timeout"]
                return fake_completed

            with mock.patch.dict(os.environ, {"HTTPS_PROXY": "http://127.0.0.1:8888"}), \
                 mock.patch.object(secrets, "find_bws", return_value="/usr/local/bin/bws"), \
                 mock.patch.object(secrets.subprocess, "run", side_effect=fake_run):
                layer = secrets.build(
                    schema.parse({"secrets": {
                        "provider": "bitwarden",
                        "token_file": str(tok),
                        "project_id": "proj-123",
                        "server_url": "https://vault.example.com",
                    }}),
                    Path(directory),
                )
                self.assertEqual(layer.get("OPENROUTER_API_KEY"), "sk-or-value")

            self.assertEqual(captured["timeout"], 30)
            self.assertEqual(captured["env"]["BWS_ACCESS_TOKEN"], raw_token)
            self.assertEqual(captured["env"]["HTTPS_PROXY"], "http://127.0.0.1:8888")
            self.assertIn("--server-url", captured["argv"])
            self.assertIn("proj-123", captured["argv"])

            env_out = layer.exec(["/usr/bin/env"], env={"LLM_KEY": "OPENROUTER_API_KEY"}).stdout
            self.assertIn("LLM_KEY=sk-or-value", env_out)
            self.assertNotIn("BWS_ACCESS_TOKEN", env_out)
            self.assertNotIn(raw_token, env_out)

    def test_bws_timeout_is_clean_error(self):
        with tempfile.TemporaryDirectory() as directory:
            tok = Path(directory) / "bws.token"
            tok.write_text("0.project.tok")
            tok.chmod(0o600)
            adapter = secrets.Bitwarden(token_file=tok)
            with mock.patch.object(secrets, "find_bws", return_value="/usr/local/bin/bws"), \
                 mock.patch.object(secrets.subprocess, "run",
                                   side_effect=subprocess.TimeoutExpired(cmd="bws", timeout=30)):
                with self.assertRaisesRegex(secrets.SecretsError, "timed out after 30s"):
                    adapter.values()

    def test_bws_error_never_leaks_token(self):
        with tempfile.TemporaryDirectory() as directory:
            tok = Path(directory) / "bws.token"
            raw_token = "0.project.do-not-leak"
            tok.write_text(raw_token)
            tok.chmod(0o600)
            adapter = secrets.Bitwarden(token_file=tok)
            failed = subprocess.CompletedProcess(
                args=["bws"], returncode=1, stdout="",
                stderr=f"auth error for token {raw_token}\n",
            )
            with mock.patch.object(secrets, "find_bws", return_value="/usr/local/bin/bws"), \
                 mock.patch.object(secrets.subprocess, "run", return_value=failed):
                with self.assertRaises(secrets.SecretsError) as ctx:
                    adapter.values()
            self.assertNotIn(raw_token, str(ctx.exception))

    def test_register_adapter_allows_custom_provider(self):
        sentinel = FakeAdapter({"CUSTOM": "ok"})
        secrets.register_adapter("custom-vault", lambda _spec, _ws: sentinel)
        try:
            custom_spec = schema.Schema(secrets_provider="custom-vault")
            self.assertEqual(secrets.build(custom_spec, Path(".")).get("CUSTOM"), "ok")
        finally:
            secrets.ADAPTER_FACTORIES.pop("custom-vault", None)


if __name__ == "__main__":
    unittest.main()
