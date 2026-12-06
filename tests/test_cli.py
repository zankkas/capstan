#!/usr/bin/env python3
"""The safety property worth a test: `--create` writes nothing without `--commit`."""
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout, redirect_stderr
from unittest import mock

from pathlib import Path

from capstan import cli, github, schema
from capstan.commands import gate as gate_command
from capstan.commands import secrets as secrets_command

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


def run(argv, snapshots):
    """Run the CLI against a snapshot queue, returning (code, out, err, writes)."""
    writes = []
    queue = list(snapshots)
    out, err = io.StringIO(), io.StringIO()
    with mock.patch.object(cli.github, "project", side_effect=lambda *a: queue.pop(0)), \
         mock.patch.object(cli.github, "has_scope", return_value=True), \
         mock.patch.object(cli.github, "execute", side_effect=lambda *a: writes.append(a[1])), \
         redirect_stdout(out), redirect_stderr(err):
        code = cli.main(argv)
    return code, out.getvalue(), err.getvalue(), writes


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
        results = {"platform": [], "supervisor": [], "python": [], "git": [],
                   "gh": ["gh is missing; the loop reads and writes its work through GitHub"],
                   "disk": []}
        with mock.patch.object(cli.preflight, "run", return_value=results), \
             mock.patch.object(cli.github, "has_scope",
                               side_effect=AssertionError("asked a missing gh about scopes")), \
             redirect_stdout(io.StringIO()) as out:
            code = cli.main(["preflight"])
        self.assertEqual(code, cli.DRIFT)
        self.assertIn("gh is missing", out.getvalue())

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
        with mock.patch.object(cli.github, "has_scope", return_value=False), \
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
             redirect_stdout(io.StringIO()) as out:
            code = cli.main(["secrets", "--install"])
        self.assertEqual(code, cli.OK)
        self.assertIn("dry run", out.getvalue())
        run.assert_not_called()


class Supervisor(unittest.TestCase):
    def config(self, directory):
        path = Path(directory) / "capstan.toml"
        path.write_text('[loop]\nworkspace = "."\nrepos = ["me/repo"]\nmodel = "faux/echo"\n')
        return path

    def run_cli(self, argv, directory):
        with mock.patch.object(cli.supervisor, "MACOS_AGENTS", str(Path(directory) / "agents")), \
             mock.patch.object(cli.supervisor, "platform_name", return_value="darwin"), \
             redirect_stdout(io.StringIO()) as out, redirect_stderr(io.StringIO()) as err:
            code = cli.main(argv)
        return code, out.getvalue(), err.getvalue()

    def test_install_is_a_plan_without_commit_and_writes_nothing(self):
        with tempfile.TemporaryDirectory() as directory:
            config = self.config(directory)
            code, out, _ = self.run_cli(["supervisor", "--install", "--config", str(config)], directory)
            self.assertEqual(code, cli.OK)
            self.assertIn("would write", out)
            self.assertFalse((Path(directory) / "agents").exists())

    def test_install_writes_the_units_and_reads_the_host_back(self):
        with tempfile.TemporaryDirectory() as directory:
            config = self.config(directory)
            with mock.patch.object(cli.supervisor.subprocess, "run",
                                   return_value=mock.Mock(returncode=0, stdout="", stderr="")), \
                 mock.patch.object(cli.supervisor, "wait_until_up", return_value=True), \
                 mock.patch.object(cli.supervisor, "port_open", return_value=True), \
                 mock.patch.object(cli.supervisor, "status", return_value=[]), \
                 mock.patch.object(cli.secrets, "build",
                                   return_value=mock.Mock(get=lambda name: "token")), \
                 mock.patch.object(cli.loop, "ensure_session", return_value=None), \
                 mock.patch.object(cli.engine, "check", return_value=[]):
                code, out, _ = self.run_cli(
                    ["supervisor", "--install", "--commit", "--config", str(config)], directory)
            self.assertEqual(code, cli.OK, out)
            written = sorted(path.name for path in (Path(directory) / "agents").iterdir())
            self.assertEqual(written, ["io.capstan.engine.plist", "io.capstan.tick.plist"])
            self.assertIn("verified", out)

    def test_a_session_it_could_not_create_is_a_finding_not_a_footnote(self):
        """The install printed the engine's silence and then said it was verified."""
        with tempfile.TemporaryDirectory() as directory:
            config = self.config(directory)
            with mock.patch.object(cli.supervisor.subprocess, "run",
                                   return_value=mock.Mock(returncode=0, stdout="", stderr="")), \
                 mock.patch.object(cli.supervisor, "wait_until_up", return_value=True), \
                 mock.patch.object(cli.supervisor, "port_open", return_value=True), \
                 mock.patch.object(cli.supervisor, "status", return_value=[]), \
                 mock.patch.object(cli.secrets, "build",
                                   return_value=mock.Mock(get=lambda name: "token")), \
                 mock.patch.object(cli.loop, "ensure_session",
                                   return_value="the engine is not answering at http://127.0.0.1:4780"), \
                 mock.patch.object(cli.engine, "check", return_value=[]):
                code, out, _ = self.run_cli(
                    ["supervisor", "--install", "--commit", "--config", str(config)], directory)
            self.assertEqual(code, cli.DRIFT)
            self.assertIn("does not agree", out)
            self.assertIn("not answering", out)

    def test_an_engine_that_died_after_answering_is_reported_with_its_error(self):
        """One open socket is not a running engine: the port is read again at the end."""
        with tempfile.TemporaryDirectory() as directory:
            config = self.config(directory)
            with mock.patch.object(cli.supervisor.subprocess, "run",
                                   return_value=mock.Mock(returncode=0, stdout="", stderr="")), \
                 mock.patch.object(cli.supervisor, "wait_until_up", return_value=True), \
                 mock.patch.object(cli.supervisor, "port_open", return_value=False), \
                 mock.patch.object(cli.supervisor, "status", return_value=[]), \
                 mock.patch.object(cli.secrets, "build",
                                   return_value=mock.Mock(get=lambda name: "token")), \
                 mock.patch.object(cli.loop, "ensure_session", return_value=None), \
                 mock.patch.object(cli.engine, "check", return_value=[]):
                code, out, _ = self.run_cli(
                    ["supervisor", "--install", "--commit", "--config", str(config)], directory)
            self.assertEqual(code, cli.DRIFT)
            self.assertIn("did not answer", out)

    def test_the_ledger_comes_from_the_config_not_from_a_flag(self):
        """`[loop] state` is read by the tick unit; a hand-run loop reads the same key."""
        with tempfile.TemporaryDirectory() as directory:
            config = Path(directory) / "capstan.toml"
            config.write_text('[loop]\nworkspace = "."\nrepos = ["me/repo"]\n'
                              'model = "faux/echo"\nstate = "~/ledger"\n')
            with mock.patch.object(cli.supervisor, "MACOS_AGENTS", str(Path(directory) / "agents")), \
                 mock.patch.object(cli.supervisor, "platform_name", return_value="darwin"), \
                 mock.patch.object(cli.engine, "check", return_value=[]), \
                 mock.patch.object(cli.supervisor.subprocess, "run",
                                   return_value=mock.Mock(returncode=0, stdout="", stderr="")), \
                 mock.patch.object(cli.supervisor, "wait_until_up", return_value=True), \
                 mock.patch.object(cli.supervisor, "port_open", return_value=True), \
                 mock.patch.object(cli.supervisor, "status", return_value=[]), \
                 mock.patch.object(cli.secrets, "build",
                                   return_value=mock.Mock(get=lambda name: "t")), \
                 mock.patch.object(cli.loop, "ensure_session", return_value=None), \
                 redirect_stdout(io.StringIO()):
                cli.main(["supervisor", "--install", "--commit", "--config", str(config),
                          "--directory", directory])
            written = (Path(directory) / "agents" / "io.capstan.tick.plist").read_text()
        self.assertIn(str(Path("~/ledger").expanduser().resolve()), written)
        self.assertIn("--state-dir", written)

    def test_commit_without_install_or_remove_is_refused(self):
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as raised:
            cli.main(["supervisor", "--commit"])
        self.assertEqual(raised.exception.code, 2)

    def test_a_missing_config_is_a_usage_error(self):
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()) as err:
            code = cli.main(["supervisor", "--install", "--config", "/nonexistent/capstan.toml"])
        self.assertEqual(code, cli.USAGE)
        self.assertIn("does not exist", err.getvalue())

    def test_stop_does_not_ask_for_commit(self):
        with tempfile.TemporaryDirectory() as directory:
            config = self.config(directory)
            with mock.patch.object(cli.supervisor, "stop", return_value=[]) as stop:
                code, out, _ = self.run_cli(["stop", "--config", str(config)], directory)
            self.assertEqual(code, cli.OK, out)
            stop.assert_called_once()

    def test_install_refuses_to_point_units_at_a_missing_engine(self):
        with tempfile.TemporaryDirectory() as directory:
            config = self.config(directory)
            with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()) as err:
                code = cli.main(["supervisor", "--install", "--commit", "--config", str(config),
                                 "--directory", str(Path(directory) / "absent")])
            self.assertEqual(code, cli.DRIFT)
            self.assertIn("install the engine first", err.getvalue())

    def test_serve_refuses_a_checkout_capstan_does_not_recognise(self):
        with tempfile.TemporaryDirectory() as directory:
            with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                code = cli.main(["engine", "--serve", "--directory", directory])
            self.assertEqual(code, cli.DRIFT)


class GateCommand(unittest.TestCase):
    """`capstan gate` is the shell-shaped way to answer the same question the mirror asks."""

    SPEC = schema.Schema(owner="me", number=1, repo="me/repo",
                         loop=schema.LoopConfig(workspace=".", engine="http://x", session="s"))
    RUNS = {"7": {"status": "waiting", "approval": "pending", "phase": "approve"}}

    def seed(self, directory):
        state = {"seen": [], "verdicts": {}, "woken": {}, "mirrors": {}, "decided": {}}
        state["woken"]["k"] = {"repo": "me/repo", "number": 1, "title": "Fix it", "taskId": 7}
        state["mirrors"]["k"] = {"number": 9, "closed": False}
        (Path(directory) / "state.json").write_text(json.dumps(state))

    def run_cli(self, argv, directory, runs=None):
        engine = mock.Mock()
        engine.runs.return_value = self.RUNS if runs is None else runs
        engine.approval.return_value = (200, {})
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(cli.schema, "load", return_value=self.SPEC), \
             mock.patch.object(gate_command.secrets, "build",
                               return_value=mock.Mock(get=lambda name: "t")), \
             mock.patch.object(gate_command.loop, "Engine", return_value=engine), \
             redirect_stdout(out), redirect_stderr(err):
            code = cli.main(["gate", "--state-dir", directory, *argv])
        return code, out.getvalue(), err.getvalue(), engine

    def test_a_parked_run_is_listed_with_the_two_ways_to_decide_it(self):
        with tempfile.TemporaryDirectory() as directory:
            self.seed(directory)
            code, out, _, engine = self.run_cli([], directory)
        self.assertEqual(code, cli.OK)
        self.assertIn("run #7", out)
        self.assertIn("mirror #9", out)
        self.assertIn("/approve", out)
        engine.approval.assert_not_called()

    def test_a_decision_without_commit_is_a_plan(self):
        with tempfile.TemporaryDirectory() as directory:
            self.seed(directory)
            code, out, _, engine = self.run_cli(["--approve", "7"], directory)
        self.assertEqual(code, cli.OK)
        self.assertIn("dry run", out)
        engine.approval.assert_not_called()

    def test_a_committed_decision_reaches_the_engine_and_the_ledger(self):
        with tempfile.TemporaryDirectory() as directory:
            self.seed(directory)
            code, _, _, engine = self.run_cli(["--approve", "7", "--commit"], directory)
            decided = json.loads((Path(directory) / "state.json").read_text())["decided"]
        self.assertEqual(code, cli.OK)
        engine.approval.assert_called_once_with(7, True)
        self.assertTrue(decided["k"]["approved"])

    def test_a_run_that_is_not_parked_is_refused(self):
        with tempfile.TemporaryDirectory() as directory:
            self.seed(directory)
            code, _, err, engine = self.run_cli(["--approve", "99", "--commit"], directory)
        self.assertEqual(code, cli.DRIFT)
        self.assertIn("not parked", err)
        engine.approval.assert_not_called()

    def test_commit_without_a_decision_is_refused(self):
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as raised:
            cli.main(["gate", "--commit"])
        self.assertEqual(raised.exception.code, 2)


class Config(unittest.TestCase):
    def test_missing_coordinates_is_a_usage_error(self):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = cli.main(["tracker"])
        self.assertEqual(code, cli.USAGE)
        self.assertIn("capstan.toml", err.getvalue())

    def test_commit_without_apply_is_refused(self):
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as raised:
            cli.main(ARGS + ["--commit"])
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
                 mock.patch.object(secrets_command, "which", return_value="/usr/local/bin/bws"), \
                 mock.patch.object(secrets_command.secrets, "which", return_value="/usr/local/bin/bws"), \
                 mock.patch("sys.stdin", io.StringIO("0.tok.val\n")), \
                 redirect_stdout(io.StringIO()) as out, redirect_stderr(io.StringIO()):
                code = cli.main(["secrets", "--workspace", directory, "--init", "--commit"])
            self.assertEqual(code, cli.OK)
            self.assertEqual(oct(tok.stat().st_mode & 0o777), "0o600")
            self.assertEqual(tok.read_text().strip(), "0.tok.val")
            self.assertNotIn("0.tok.val", out.getvalue())

            with mock.patch.object(cli.schema, "load", return_value=spec), \
                 redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()) as err:
                set_code = cli.main(["secrets", "--workspace", directory, "--set", "API_KEY", "--commit"])
            self.assertEqual(set_code, cli.USAGE)
            self.assertIn("Bitwarden Secrets Manager", err.getvalue())


# --- the loop command -------------------------------------------------------

LOADED = schema.Schema(
    owner="me", number=1, repo="me/repo", label="run",
    loop=schema.LoopConfig(repos=("me/repo",), workspace=".", budget=1.0, judge="rules"),
)

BOARD = dict(COMPLETE, fields=[{
    "name": "Status", "type": "single_select", "id": "F1",
    "options": [{"id": "O1", "name": "Todo"}, {"id": "O2", "name": "In Progress"},
                {"id": "O3", "name": "Done"}]}])

SPEC_ISSUE = {
    "number": 3, "title": "Wake once per event", "url": "https://x/3",
    "updatedAt": "2026-11-28T10:00:00Z", "labels": [{"name": "bug"}],
    "body": "The watcher wakes twice for one issue.\n\n## Files\ncapstan/loop.py\n\n"
            "## Rollback\nrevert the commit\n\n## Acceptance\none wake per issue\n",
}


class FakeLayer:
    def get(self, name):
        return "token"


class FakeEngine:
    started: list = []
    session = "capstan"

    def __init__(self, base, session, token):
        self.base, self.session, self.token = base, session, token
        FakeEngine.started = []

    def live_runs(self):
        return 0

    def start(self, job, payload=None):
        FakeEngine.started.append(job)
        return 201, {"taskId": 7}

    def runs(self):
        return {"7": {"status": "running", "phase": "plan", "phases": [], "startedAt": 1}}


def loop_run(argv, directory, writes):
    reads = [[SPEC_ISSUE], [], []]

    def read(args):
        return reads.pop(0) if reads else []

    def record(name):
        def call(*args):
            writes.append((name, *args))
            return {"issue_create": "https://github.com/me/repo/issues/9",
                    "item_add": "PVTI_1"}.get(name)
        return call

    out, err = io.StringIO(), io.StringIO()
    with mock.patch.object(cli.schema, "load", return_value=LOADED), \
         mock.patch.object(cli.github, "project", return_value=BOARD), \
         mock.patch.object(cli.github, "read_json", side_effect=read), \
         mock.patch.object(cli.github, "issue_create", side_effect=record("issue_create")), \
         mock.patch.object(cli.github, "item_add", side_effect=record("item_add")), \
         mock.patch.object(cli.github, "item_status", side_effect=record("item_status")), \
         mock.patch.object(cli.github, "issue_close", side_effect=record("issue_close")), \
         mock.patch.object(cli.secrets, "build", return_value=FakeLayer()), \
         mock.patch.object(cli.loop, "Engine", FakeEngine), \
         redirect_stdout(out), redirect_stderr(err):
        code = cli.main(["loop", "--tick", "--state-dir", directory, *argv])
    return code, out.getvalue(), err.getvalue()


class Loop(unittest.TestCase):
    def test_a_tick_without_commit_writes_nothing(self):
        with tempfile.TemporaryDirectory() as directory:
            writes = []
            code, out, _ = loop_run([], directory, writes)
            self.assertEqual((code, writes, FakeEngine.started), (cli.OK, [], []))
            self.assertIn("dry run, nothing written", out)
            self.assertFalse((Path(directory) / "state.json").exists())

    def test_a_committed_tick_wakes_once_and_mirrors_the_run(self):
        with tempfile.TemporaryDirectory() as directory:
            writes = []
            code, out, err = loop_run(["--commit"], directory, writes)
            self.assertEqual(code, cli.OK, out + err)
            self.assertEqual(FakeEngine.started, ["release-check"])
            self.assertIn("issue_create", [call[0] for call in writes])
            state = json.loads((Path(directory) / "state.json").read_text())
            self.assertEqual(len(state["woken"]), 1)
            self.assertEqual(len(state["mirrors"]), 1)

    def test_a_committed_tick_makes_the_session_it_wakes_into(self):
        """The engine needs a session; `[loop] model` is enough to create it, so a tick
        works before the supervisor exists instead of failing on a session nobody made."""
        loaded = schema.Schema(owner="me", number=1, repo="me/repo", label="run",
                               loop=schema.LoopConfig(repos=("me/repo",), workspace=".",
                                                      budget=1.0, judge="rules",
                                                      model="faux/echo"))
        out = io.StringIO()
        with tempfile.TemporaryDirectory() as directory, \
             mock.patch.object(cli.schema, "load", return_value=loaded), \
             mock.patch.object(cli.github, "read_json", return_value=[]), \
             mock.patch.object(cli.github, "project", return_value=BOARD), \
             mock.patch.object(cli.secrets, "build", return_value=FakeLayer()), \
             mock.patch.object(cli.loop, "Engine", FakeEngine), \
             mock.patch.object(cli.loop, "ensure_session",
                               return_value="created session 'capstan' with faux/echo"), \
             redirect_stdout(out), redirect_stderr(io.StringIO()):
            code = cli.main(["loop", "--tick", "--commit", "--state-dir", directory])
        self.assertEqual(code, cli.OK)
        self.assertIn("created session", out.getvalue())

    def test_a_second_tick_does_not_wake_the_same_issue_again(self):
        with tempfile.TemporaryDirectory() as directory:
            loop_run(["--commit"], directory, [])
            self.assertEqual(len(FakeEngine.started), 1)
            # The same issue at the same updatedAt is already seen, so the tick is empty.
            self.assertEqual(loop_run(["--commit"], directory, [])[0], cli.OK)
            self.assertEqual(FakeEngine.started, [])

    def test_commit_without_tick_or_sync_is_refused(self):
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as raised:
            cli.main(["loop", "--commit"])
        self.assertEqual(raised.exception.code, 2)

    def test_a_tick_needs_a_named_board(self):
        bare = schema.Schema(loop=schema.LoopConfig(repos=("me/repo",)))
        with mock.patch.object(cli.schema, "load", return_value=bare), \
             redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()) as err:
            code = cli.main(["loop", "--tick"])
        self.assertEqual(code, cli.USAGE)
        self.assertIn("board is not named", err.getvalue())

    def test_a_kill_switch_stops_the_wake(self):
        with tempfile.TemporaryDirectory() as directory:
            (Path(directory) / "KILL").write_text("")
            code, out, _ = loop_run(["--commit"], directory, [])
            self.assertEqual((code, FakeEngine.started), (cli.DRIFT, []))
            self.assertIn("kill switch", out)

    def test_an_engine_that_is_down_does_not_consume_the_candidate(self):
        """A transient outage must not lose the wake: the next tick has to try again."""
        with tempfile.TemporaryDirectory() as directory:
            writes = []
            engine = FakeEngine
            engine.live_runs = lambda self: None
            try:
                code, out, _ = loop_run(["--commit"], directory, writes)
            finally:
                engine.live_runs = lambda self: 0
            self.assertEqual(code, cli.DRIFT)
            state = json.loads((Path(directory) / "state.json").read_text())
            self.assertEqual(state["seen"], [])
            self.assertEqual(state["woken"], {})


if __name__ == "__main__":
    unittest.main()
