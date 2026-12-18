#!/usr/bin/env python3
"""CLI contracts: dry-run safety, workspace guards, clean-env exec, and the v2 surface."""
import argparse
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

from capstan import cli, github, schema
from capstan.commands import secrets as secrets_command

ROOT = Path(__file__).resolve().parent.parent
ENV_BIN = shutil.which("env") or "/usr/bin/env"

BARE = {
    "id": "P1",
    "title": "Work",
    "fields": [{"name": "Title", "type": "text"}],
    "labels": ["bug"],
}
COMPLETE = {
    "id": "P1",
    "title": "Work",
    "fields": [{"name": "Status", "type": "single_select", "id": "F1",
                "options": [{"name": "Todo"}, {"name": "In Progress"}, {"name": "Done"}]}],
    "labels": ["run", "bug"],
}
ARGS = ["tracker", "--owner", "me", "--number", "1", "--repo", "me/repo"]


def process(argv, *, cwd=None, env=None):
    """Run the real CLI in a child process, with the package importable anywhere."""
    environment = os.environ.copy()
    environment.update(env or {})
    environment["PYTHONPATH"] = str(ROOT) + os.pathsep + environment.get("PYTHONPATH", "")
    environment["PYTHONDONTWRITEBYTECODE"] = "1"
    return subprocess.run([sys.executable, "-m", "capstan.cli", *argv],
                          cwd=str(cwd or ROOT), env=environment,
                          capture_output=True, text=True, check=False)


def env_workspace(directory, values):
    workspace = Path(directory)
    (workspace / "capstan.toml").write_text('[secrets]\nprovider = "env-file"\n')
    lines = "".join(f"{name}={value}\n" for name, value in values.items())
    (workspace / "secrets.env").write_text(lines)
    (workspace / "secrets.env").chmod(0o600)
    return workspace, workspace / "capstan.toml"


def run(argv, snapshots):
    """Run the CLI against a snapshot queue, returning (code, out, err, writes)."""
    writes = []
    queue = list(snapshots)
    out, err = io.StringIO(), io.StringIO()
    with mock.patch.object(cli.schema, "load", return_value=schema.DEFAULT), \
         mock.patch.object(cli.github, "project", side_effect=lambda *a: queue.pop(0)), \
         mock.patch.object(cli.github, "has_scope", return_value=True), \
         mock.patch.object(cli.github, "execute", side_effect=lambda *a: writes.append(a[1])), \
         redirect_stdout(out), redirect_stderr(err):
        code = cli.main(argv)
    return code, out.getvalue(), err.getvalue(), writes


class Surface(unittest.TestCase):
    def test_the_seven_v2_commands_exist(self):
        parser = cli.build_parser()
        subparsers = next(action for action in parser._actions
                          if isinstance(action, argparse._SubParsersAction))
        self.assertEqual(list(subparsers.choices),
                         ["preflight", "tracker", "secrets", "gate",
                          "check", "diff-guard", "receipt"])

    def test_retired_pi_durable_commands_are_gone(self):
        for command in ("engine", "loop", "supervisor", "stop"):
            with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as raised:
                cli.main([command])
            self.assertEqual(raised.exception.code, 2, command)


class Check(unittest.TestCase):
    def test_drift_is_a_failure_exit(self):
        code, out, _, writes = run(ARGS, [BARE])
        self.assertEqual(code, cli.DRIFT)
        self.assertIn("finding(s)", out)
        self.assertEqual(writes, [])

    def test_complete_board_passes(self):
        code, out, _, _ = run(ARGS, [COMPLETE])
        self.assertEqual(code, cli.OK)
        self.assertIn("tracker: ok", out)


class Preflight(unittest.TestCase):
    def test_a_missing_gh_is_a_finding_not_a_traceback(self):
        """The first command a stranger runs on a bare machine used to end in a stack."""
        results = {"python": [], "git": [],
                   "gh": ["gh is missing; the board checks and the human gate read GitHub through it"],
                   "secrets": []}
        with mock.patch.object(cli.preflight, "run", return_value=results), \
             mock.patch.object(cli.github, "has_scope",
                               side_effect=AssertionError("asked a missing gh about scopes")), \
             redirect_stdout(io.StringIO()) as out:
            code = cli.main(["preflight"])
        self.assertEqual(code, cli.DRIFT)
        self.assertIn("gh is missing", out.getvalue())

    def test_missing_project_scope_is_advice_not_a_failure(self):
        results = {"python": [], "git": [], "gh": [], "secrets": []}
        with mock.patch.object(cli.preflight, "run", return_value=results), \
             mock.patch.object(cli.github, "has_scope", return_value=False), \
             redirect_stdout(io.StringIO()) as out:
            code = cli.main(["preflight"])
        self.assertEqual(code, cli.OK, out.getvalue())
        self.assertIn("gh auth refresh -s project", out.getvalue())
        self.assertIn("tracker --create --commit", out.getvalue())

    def test_a_gh_that_is_not_installed_is_a_finding(self):
        with mock.patch.object(github.subprocess, "run", side_effect=FileNotFoundError("gh")):
            with self.assertRaisesRegex(github.GitHubError, "gh is not installed"):
                github.labels("me/repo")


class Create(unittest.TestCase):
    def test_apply_without_commit_writes_nothing(self):
        code, out, _, writes = run(ARGS + ["--create"], [BARE])
        self.assertEqual(writes, [])
        self.assertEqual(code, cli.OK)
        self.assertIn("dry run, nothing written", out)
        self.assertIn("create field 'Status'", out)

    def test_apply_on_a_matched_board_says_nothing_to_do(self):
        code, out, _, writes = run(ARGS + ["--create"], [COMPLETE])
        self.assertEqual((code, writes), (cli.OK, []))
        self.assertIn("nothing to do", out)

    def test_a_read_only_token_is_told_before_it_tries(self):
        with mock.patch.object(cli.schema, "load", return_value=schema.DEFAULT), \
             mock.patch.object(cli.github, "has_scope", return_value=False), \
             mock.patch.object(cli.github, "project", return_value=BARE), \
             mock.patch.object(cli.github, "execute") as execute, \
             redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()) as err:
            code = cli.main(ARGS + ["--create", "--commit"])
        self.assertEqual(code, cli.DRIFT)
        self.assertIn("gh auth refresh -s project", err.getvalue())
        execute.assert_not_called()

    def test_a_populated_board_needs_its_title_before_it_is_written(self):
        live = dict(BARE, items=114)
        code, out, err, writes = run(ARGS + ["--create", "--commit"], [live])
        self.assertEqual((code, writes), (cli.DRIFT, []))
        self.assertIn("--confirm", err)

    def test_the_right_title_lets_it_through(self):
        live = dict(COMPLETE, items=114)
        code, out, err, writes = run(ARGS + ["--create", "--commit", "--confirm", "Work"],
                                     [live, COMPLETE])
        self.assertEqual(code, cli.OK)
        self.assertEqual(writes, [])

    def test_an_empty_board_needs_no_confirmation(self):
        code, out, _, writes = run(ARGS + ["--create", "--commit"], [BARE, COMPLETE])
        self.assertEqual(len(writes), 2)
        self.assertEqual(code, cli.OK)

    def test_commit_writes_then_verifies(self):
        code, out, _, writes = run(ARGS + ["--create", "--commit"], [BARE, COMPLETE])
        self.assertEqual(len(writes), 2)
        self.assertIn("verified: board now carries the schema", out)
        self.assertEqual(code, cli.OK)

    def test_commit_that_does_not_converge_fails(self):
        code, out, _, writes = run(ARGS + ["--create", "--commit"], [BARE, BARE])
        self.assertEqual(len(writes), 2)
        self.assertEqual(code, cli.DRIFT)
        self.assertIn("still does not match", out)

    def test_manual_step_blocks_the_run(self):
        broken = dict(BARE, fields=[{"name": "Status", "type": "text", "id": "F1"}])
        code, out, _, writes = run(ARGS + ["--create", "--commit"], [broken, broken])
        self.assertEqual(code, cli.DRIFT)
        self.assertIn("manual:", out)
        self.assertIn("will not retype", out)
        self.assertEqual(len(writes), 1)  # the label only


class PackageManager(unittest.TestCase):
    """The install command is a host question, and Arch is a Linux too."""

    def pick(self, available):
        with mock.patch.object(secrets_command, "which",
                                side_effect=lambda b: b if b in available else None):
            return secrets_command.install_command(["sops", "age"])

    def test_brew_is_run(self):
        argv, may_run = self.pick({"brew"})
        self.assertEqual(argv, ["brew", "install", "sops", "age"])
        self.assertTrue(may_run)

    def test_apt_is_printed_not_run(self):
        argv, may_run = self.pick({"apt-get"})
        self.assertEqual(argv[:4], ["sudo", "apt-get", "install", "-y"])
        self.assertFalse(may_run)

    def test_pacman_is_printed_not_run(self):
        argv, may_run = self.pick({"pacman"})
        self.assertEqual(argv[:4], ["sudo", "pacman", "-S", "--noconfirm"])
        self.assertFalse(may_run)

    def test_an_unknown_host_is_not_guessed_at(self):
        self.assertIsNone(self.pick(set()))

    def test_secrets_install_without_commit_is_a_dry_run(self):
        with mock.patch("capstan.commands.secrets.which", side_effect=lambda cmd: "/opt/homebrew/bin/brew" if cmd == "brew" else None), \
             mock.patch("capstan.commands.secrets.subprocess.run") as run, \
             mock.patch.object(cli.schema, "load", return_value=schema.DEFAULT), \
             redirect_stdout(io.StringIO()) as out:
            code = cli.main(["secrets", "--install"])
        self.assertEqual(code, cli.OK)
        self.assertIn("dry run", out.getvalue())
        run.assert_not_called()


class Config(unittest.TestCase):
    def test_missing_coordinates_is_a_usage_error(self):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(cli.schema, "load", return_value=schema.DEFAULT), \
             redirect_stdout(out), redirect_stderr(err):
            code = cli.main(["tracker"])
        self.assertEqual(code, cli.USAGE)
        self.assertIn("capstan.toml", err.getvalue())

    def test_commit_without_apply_is_refused(self):
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as raised:
            cli.main(ARGS + ["--commit"])
        self.assertEqual(raised.exception.code, 2)

    def test_secrets_commit_without_an_action_is_refused(self):
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as raised:
            cli.main(["secrets", "--commit"])
        self.assertEqual(raised.exception.code, 2)


class SecretsInit(unittest.TestCase):
    """Tier 0 is the honest answer on a host with no sops, so init must not need it."""

    def test_tier_zero_creates_the_env_file_without_sops_or_an_age_key(self):
        with tempfile.TemporaryDirectory() as directory:
            spec = schema.Schema(secrets_tier=0, key_file=str(Path(directory) / "age.key"))
            with mock.patch.object(cli.schema, "load", return_value=spec), \
                 mock.patch.object(secrets_command.secrets, "missing_tools",
                                   side_effect=AssertionError("tier 0 asked for sops")), \
                 mock.patch.object(secrets_command.secrets, "create_identity") as identity, \
                 redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                code = cli.main(["secrets", "--workspace", directory, "--init", "--commit"])
            self.assertEqual(code, cli.OK)
            self.assertTrue((Path(directory) / "secrets.env").exists())
            identity.assert_not_called()

    def test_tier_one_fails_closed_when_its_tools_are_missing(self):
        with tempfile.TemporaryDirectory() as directory:
            with mock.patch.object(secrets_command.secrets, "missing_tools",
                                   return_value=["sops", "age"]), \
                 redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()) as err:
                code = cli.main(["secrets", "--workspace", directory, "--init", "--commit"])
            self.assertEqual(code, cli.DRIFT)
            self.assertIn("not installed", err.getvalue())

    def test_the_header_names_the_file_this_tier_actually_uses(self):
        """Tier 0 reads `secrets.env`; printing the tier-1 name describes a file nobody has."""
        with tempfile.TemporaryDirectory() as directory:
            spec = schema.Schema(secrets_tier=0, key_file=str(Path(directory) / "age.key"))
            with mock.patch.object(cli.schema, "load", return_value=spec), \
                 redirect_stdout(io.StringIO()) as out, redirect_stderr(io.StringIO()):
                cli.main(["secrets", "--workspace", directory])
        self.assertIn("secrets.env", out.getvalue())
        self.assertNotIn("secrets.enc.yaml", out.getvalue())

    def test_the_plan_is_not_a_failure(self):
        """`--init` without `--commit` printed a plan and exited 1, so a scripted
        install stopped on a step that had changed nothing. A plan is exit 0."""
        with tempfile.TemporaryDirectory() as directory:
            spec = schema.Schema(secrets_tier=0, key_file=str(Path(directory) / "age.key"))
            with mock.patch.object(cli.schema, "load", return_value=spec), \
                 redirect_stdout(io.StringIO()) as out, redirect_stderr(io.StringIO()):
                code = cli.main(["secrets", "--workspace", directory, "--init"])
            self.assertEqual(code, cli.OK)
            self.assertIn("dry run, nothing written", out.getvalue())
            self.assertFalse((Path(directory) / "secrets.env").exists())

    def test_bitwarden_init_commit_stores_0600_token_and_set_refuses(self):
        with tempfile.TemporaryDirectory() as directory:
            tok = Path(directory) / "bws.token"
            spec = schema.Schema(secrets_provider="bitwarden", bws_token_file=str(tok))
            with mock.patch.object(cli.schema, "load", return_value=spec), \
                 mock.patch.object(secrets_command.secrets, "find_bws", return_value="/usr/local/bin/bws"), \
                 mock.patch("sys.stdin", io.StringIO("0.tok.val\n")), \
                 redirect_stdout(io.StringIO()) as out, redirect_stderr(io.StringIO()):
                code = cli.main(["secrets", "--workspace", directory, "--init", "--commit"])
            self.assertEqual(code, cli.OK)
            self.assertEqual(oct(tok.stat().st_mode & 0o777), "0o600")
            self.assertEqual(tok.read_text().strip(), "0.tok.val")
            self.assertNotIn("0.tok.val", out.getvalue())

            with mock.patch.object(cli.schema, "load", return_value=spec), \
                 mock.patch.object(secrets_command.secrets, "find_bws", return_value="/usr/local/bin/bws"), \
                 redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()) as err:
                set_code = cli.main(["secrets", "--workspace", directory, "--set", "API_KEY", "--commit"])
            self.assertEqual(set_code, cli.USAGE)
            self.assertIn("Bitwarden Secrets Manager", err.getvalue())


class SecretsWorkspaceGuard(unittest.TestCase):
    def test_mutating_secrets_without_a_workspace_is_refused(self):
        with tempfile.TemporaryDirectory() as directory:
            completed = process(["secrets", "--init"], cwd=directory)
            self.assertEqual(completed.returncode, cli.USAGE, completed.stdout + completed.stderr)
            self.assertIn("no workspace", completed.stderr)
            self.assertFalse((Path(directory) / "secrets.env").exists())

    def test_set_without_a_workspace_is_refused(self):
        with tempfile.TemporaryDirectory() as directory:
            completed = process(["secrets", "--set", "KEY", "--commit"], cwd=directory)
            self.assertEqual(completed.returncode, cli.USAGE, completed.stdout + completed.stderr)
            self.assertIn("no workspace", completed.stderr)
            self.assertFalse((Path(directory) / "secrets.env").exists())

    def test_config_root_is_the_default_workspace_for_init(self):
        with tempfile.TemporaryDirectory() as directory:
            workspace = Path(directory)
            config = workspace / "capstan.toml"
            config.write_text('[secrets]\nprovider = "env-file"\n')
            completed = process(["secrets", "--config", str(config), "--init"])
            self.assertEqual(completed.returncode, cli.OK, completed.stdout + completed.stderr)
            self.assertIn(str(workspace.resolve()), completed.stdout)
            self.assertIn("secrets.env", completed.stdout)
            self.assertIn("dry run, nothing written", completed.stdout)

    def test_init_with_config_root_writes_inside_that_workspace(self):
        with tempfile.TemporaryDirectory() as directory:
            workspace = Path(directory)
            config = workspace / "capstan.toml"
            config.write_text('[secrets]\nprovider = "env-file"\n')
            completed = process(["secrets", "--config", str(config), "--init", "--commit"])
            self.assertEqual(completed.returncode, cli.OK, completed.stdout + completed.stderr)
            target = workspace / "secrets.env"
            self.assertTrue(target.exists())
            self.assertEqual(oct(target.stat().st_mode & 0o777), "0o600")

    def test_configured_secrets_file_cannot_escape_the_workspace(self):
        with tempfile.TemporaryDirectory() as directory:
            workspace = Path(directory) / "ws"
            workspace.mkdir()
            config = workspace / "capstan.toml"
            config.write_text('[secrets]\nfile = "../escape.enc.yaml"\n')
            completed = process(["secrets", "--config", str(config), "--init", "--commit"])
            self.assertEqual(completed.returncode, cli.USAGE, completed.stdout + completed.stderr)
            self.assertIn("escapes workspace", completed.stderr)
            self.assertFalse((Path(directory) / "escape.enc.yaml").exists())

    def test_explicit_missing_workspace_is_a_usage_error(self):
        completed = process(["secrets", "--workspace", "/nonexistent/capstan-ws", "--scan"])
        self.assertEqual(completed.returncode, cli.USAGE)
        self.assertIn("does not exist", completed.stderr)

    def test_set_without_commit_is_a_plan_and_writes_nothing(self):
        with tempfile.TemporaryDirectory() as directory:
            workspace, config = env_workspace(directory, {"TOKEN": "original"})
            completed = process(["secrets", "--config", str(config), "--set", "TOKEN"])
            self.assertEqual(completed.returncode, cli.OK, completed.stdout + completed.stderr)
            self.assertIn("dry run, nothing written", completed.stdout)
            self.assertEqual((workspace / "secrets.env").read_text(), "TOKEN=original\n")

    def test_read_only_scan_falls_back_to_the_current_directory(self):
        with tempfile.TemporaryDirectory() as directory:
            repo = Path(directory)
            subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
            (repo / "README.md").write_text("nothing secret here\n")
            subprocess.run(["git", "add", "README.md"], cwd=repo, check=True)
            completed = process(["secrets", "--scan"], cwd=repo)
            self.assertEqual(completed.returncode, cli.OK, completed.stdout + completed.stderr)
            self.assertIn("scan: ok", completed.stdout)

    def test_read_only_scan_reports_a_finding(self):
        with tempfile.TemporaryDirectory() as directory:
            repo = Path(directory)
            subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
            token = "ghp_" + "a1b2c3d4e5" * 4
            (repo / "leak.txt").write_text(f'token = "{token}"\n')
            subprocess.run(["git", "add", "leak.txt"], cwd=repo, check=True)
            completed = process(["secrets", "--scan"], cwd=repo)
            self.assertEqual(completed.returncode, cli.DRIFT)
            self.assertIn("leak.txt:1", completed.stdout)
            self.assertNotIn(token, completed.stdout)


class SecretsExec(unittest.TestCase):
    def test_exec_injects_only_named_secrets_into_a_clean_child(self):
        with tempfile.TemporaryDirectory() as directory:
            workspace, config = env_workspace(directory, {"TOKEN": "secret-value",
                                                          "OTHER": "other-secret"})
            completed = process(
                ["secrets", "--config", str(config), "--exec", "--keys", "TOKEN", "--", ENV_BIN],
                cwd=workspace,
                env={"CAPSTAN_TEST_SENTINEL": "must-not-leak",
                     "BWS_ACCESS_TOKEN": "0.project.vault-token",
                     "SOPS_AGE_KEY_FILE": "/tmp/should-not-leak"},
            )
            self.assertEqual(completed.returncode, 0, completed.stderr)
            environ = dict(line.split("=", 1) for line in completed.stdout.splitlines() if "=" in line)
            self.assertEqual(environ.get("TOKEN"), "secret-value")
            self.assertNotIn("OTHER", environ)
            self.assertNotIn("CAPSTAN_TEST_SENTINEL", environ)
            self.assertNotIn("BWS_ACCESS_TOKEN", environ)
            self.assertNotIn("SOPS_AGE_KEY_FILE", environ)
            self.assertNotIn("must-not-leak", completed.stdout)
            self.assertNotIn("0.project.vault-token", completed.stdout)

    def test_exec_runs_in_the_workspace(self):
        with tempfile.TemporaryDirectory() as directory:
            workspace, config = env_workspace(directory, {"TOKEN": "secret-value"})
            completed = process(
                ["secrets", "--config", str(config), "--exec", "--keys", "TOKEN", "--",
                 sys.executable, "-c", "import os; print(os.getcwd())"])
            self.assertEqual(completed.returncode, 0, completed.stderr)
            self.assertEqual(completed.stdout.strip(), str(workspace.resolve()))

    def test_exec_propagates_the_child_exit_code(self):
        with tempfile.TemporaryDirectory() as directory:
            workspace, config = env_workspace(directory, {"TOKEN": "secret-value"})
            completed = process(
                ["secrets", "--config", str(config), "--exec", "--keys", "TOKEN", "--",
                 sys.executable, "-c", "raise SystemExit(7)"])
            self.assertEqual(completed.returncode, 7)

    def test_exec_missing_secret_fails_before_the_child_starts(self):
        with tempfile.TemporaryDirectory() as directory:
            workspace, config = env_workspace(directory, {"TOKEN": "secret-value"})
            completed = process(
                ["secrets", "--config", str(config), "--exec", "--keys", "MISSING", "--",
                 sys.executable, "-c", "open('ran.txt', 'w').write('x')"])
            self.assertEqual(completed.returncode, cli.DRIFT)
            self.assertIn("no secret named 'MISSING'", completed.stderr)
            self.assertFalse((workspace / "ran.txt").exists())

    def test_exec_without_a_workspace_is_refused(self):
        with tempfile.TemporaryDirectory() as directory:
            completed = process(["secrets", "--exec", "--keys", "TOKEN", "--", ENV_BIN],
                                cwd=directory)
            self.assertEqual(completed.returncode, cli.USAGE, completed.stdout + completed.stderr)
            self.assertIn("no workspace", completed.stderr)

    def test_exec_rejects_an_invalid_environment_name(self):
        with tempfile.TemporaryDirectory() as directory:
            workspace, config = env_workspace(directory, {"TOKEN": "secret-value"})
            completed = process(
                ["secrets", "--config", str(config), "--exec", "--keys", "BAD-NAME", "--", ENV_BIN])
            self.assertEqual(completed.returncode, cli.USAGE)
            self.assertIn("environment variable name", completed.stderr)

    def test_exec_without_a_command_is_a_usage_error(self):
        with tempfile.TemporaryDirectory() as directory:
            workspace, config = env_workspace(directory, {"TOKEN": "secret-value"})
            completed = process(["secrets", "--config", str(config), "--exec", "--keys", "TOKEN"])
            self.assertEqual(completed.returncode, cli.USAGE)
            self.assertIn("needs a command", completed.stderr)

    def test_exec_refuses_json(self):
        with tempfile.TemporaryDirectory() as directory:
            workspace, config = env_workspace(directory, {"TOKEN": "secret-value"})
            completed = process(
                ["secrets", "--config", str(config), "--exec", "--keys", "TOKEN", "--json", "--", ENV_BIN])
            self.assertEqual(completed.returncode, cli.USAGE)
            self.assertIn("--json", completed.stderr)

    def test_exec_with_no_keys_still_runs_a_clean_child(self):
        with tempfile.TemporaryDirectory() as directory:
            workspace, config = env_workspace(directory, {"TOKEN": "secret-value"})
            completed = process(
                ["secrets", "--config", str(config), "--exec", "--", ENV_BIN],
                env={"CAPSTAN_TEST_SENTINEL": "must-not-leak"})
            self.assertEqual(completed.returncode, 0, completed.stderr)
            self.assertNotIn("CAPSTAN_TEST_SENTINEL", completed.stdout)
            self.assertNotIn("TOKEN=", completed.stdout)


if __name__ == "__main__":
    unittest.main()
