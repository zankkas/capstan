#!/usr/bin/env python3
"""The supervisor writes unit files that are valid by construction and stop cleanly.

Everything here runs with no launchd, no systemd and no engine: the unit files are
pure functions, and the commands are asserted as data before anything is run.
"""
import plistlib
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

from capstan import engine, supervisor

CTX = supervisor.Context(
    workspace=Path("/w"), path="/usr/local/bin:/usr/bin:/bin",
    config=Path("/w/capstan.toml"),
    engine_dir=Path("/w/.engine"), python="/usr/bin/python3",
    entry="/w/bin/capstan", key_file="/home/u/.capstan/age.key",
    state=Path("/home/u/.capstan"), port=4780, provider="faux", schedule=900,
    loop_state=Path("/home/u/.capstan/loop"))


class Schedule(unittest.TestCase):
    def test_minutes_and_hours(self):
        self.assertEqual(supervisor.interval("every 15 minutes"), 900)
        self.assertEqual(supervisor.interval("every 2 hours"), 7200)
        self.assertEqual(supervisor.interval("every 5 min"), 300)

    def test_anything_else_is_refused_with_the_form(self):
        with self.assertRaisesRegex(supervisor.SupervisorError, "every N minutes"):
            supervisor.interval("nightly at 3")

    def test_the_port_comes_from_the_url_the_loop_already_has(self):
        self.assertEqual(supervisor.port_of("http://127.0.0.1:4790"), 4790)
        self.assertEqual(supervisor.port_of("http://127.0.0.1"), 4780)


class MacOS(unittest.TestCase):
    def tick(self):
        return plistlib.loads(supervisor.macos_tick(CTX).encode())

    def engine(self):
        return plistlib.loads(supervisor.macos_engine(CTX).encode())

    def test_the_tick_runs_the_loop_against_an_absolute_config(self):
        payload = self.tick()
        self.assertEqual(payload["Label"], supervisor.TICK_LABEL)
        self.assertIn("--tick", payload["ProgramArguments"])
        self.assertIn("--commit", payload["ProgramArguments"])
        argv = payload["ProgramArguments"]
        self.assertEqual(argv[argv.index("--config") + 1], "/w/capstan.toml")
        self.assertEqual(payload["StartInterval"], 900)
        self.assertTrue(payload["RunAtLoad"])

    def test_the_tick_is_told_where_its_ledger_lives(self):
        """One ledger for the scheduler and the shell, or the loop wakes everything twice."""
        argv = self.tick()["ProgramArguments"]
        self.assertEqual(argv[argv.index("--state-dir") + 1], "/home/u/.capstan/loop")

    def test_the_environment_is_written_out_not_inherited(self):
        env = self.tick()["EnvironmentVariables"]
        self.assertEqual(env["PATH"], "/usr/local/bin:/usr/bin:/bin")
        self.assertEqual(env["SOPS_AGE_KEY_FILE"], "/home/u/.capstan/age.key")
        self.assertEqual(set(env), {"PATH", "SOPS_AGE_KEY_FILE", "LANG"})

    def test_the_engine_is_kept_alive_and_starts_the_hidden_command(self):
        payload = self.engine()
        self.assertTrue(payload["KeepAlive"])
        self.assertIn("--serve", payload["ProgramArguments"])
        self.assertEqual(payload["EnvironmentVariables"]["DPI_PROVIDER"], "faux")

    def test_the_engine_is_told_which_config_to_read(self):
        """Without it the engine loads the default vocabulary and an empty secrets layer."""
        argv = self.engine()["ProgramArguments"]
        self.assertEqual(argv[argv.index("--config") + 1], "/w/capstan.toml")

    def test_logs_land_somewhere_a_person_can_find(self):
        self.assertEqual(self.tick()["StandardOutPath"], "/home/u/.capstan/logs/tick.log")


class Systemd(unittest.TestCase):
    def test_the_tick_is_a_oneshot_with_the_environment_written_out(self):
        unit = supervisor.systemd_tick(CTX)
        self.assertIn("Type=oneshot", unit)
        self.assertIn("loop --tick --commit", unit)
        self.assertIn("/home/u/.capstan/loop", unit)
        self.assertIn("SOPS_AGE_KEY_FILE=/home/u/.capstan/age.key", unit)
        self.assertIn("WorkingDirectory=/w", unit)

    def test_the_timer_carries_the_interval(self):
        self.assertIn("OnUnitActiveSec=900s", supervisor.systemd_timer(CTX))

    def test_the_first_fire_does_not_wait_a_whole_interval(self):
        """A re-install inherits the timer's stamp; `OnActiveSec` is what makes the
        first fire arrive after two minutes instead of after one schedule."""
        self.assertIn("OnActiveSec=2min", supervisor.systemd_timer(CTX))

    def test_the_engine_restarts_on_failure_and_knows_its_provider(self):
        unit = supervisor.systemd_engine(CTX)
        self.assertIn("Restart=on-failure", unit)
        self.assertIn("Environment=DPI_PROVIDER=faux", unit)

    def test_recipes_flag_adds_dpi_recipes_env(self):
        ctx = replace(CTX, recipes=True)
        self.assertEqual(plistlib.loads(supervisor.macos_engine(ctx).encode())["EnvironmentVariables"]["DPI_RECIPES"], "1")
        self.assertIn("Environment=DPI_RECIPES=1", supervisor.systemd_engine(ctx))

    def test_systemd_quotes_paths_with_spaces(self):
        ctx = replace(CTX, path="/opt/my tools/bin:/usr/bin")
        unit = supervisor.systemd_tick(ctx)
        self.assertIn('"PATH=/opt/my tools/bin:/usr/bin"', unit)

    def test_the_linux_path_is_the_linux_path(self):
        """A Linux child has no Homebrew prefix; the unit writes the right one."""
        self.assertIn("PATH=/usr/local/bin:/usr/bin:/bin", supervisor.systemd_tick(CTX))


class SearchPath(unittest.TestCase):
    def test_the_host_s_directories_come_first_and_the_fallbacks_fill_in(self):
        path = supervisor.path_for(["/home/u/.local/share/mise/shims/gh", "/usr/bin/node"],
                                   "linux")
        self.assertEqual(path, "/home/u/.local/share/mise/shims:/usr/bin:/usr/local/bin:/bin")

    def test_missing_binaries_are_skipped_not_guessed(self):
        path = supervisor.path_for([None, "/usr/bin/gh"], "linux")
        self.assertEqual(path, "/usr/bin:/usr/local/bin:/bin")

    def test_the_linux_path_never_contains_a_homebrew_prefix(self):
        self.assertNotIn("homebrew", supervisor.path_for(["/usr/bin/gh"], "linux"))


class Files(unittest.TestCase):
    def test_macos_writes_two_plists(self):
        with mock.patch.object(supervisor, "MACOS_AGENTS", "/tmp/agents"):
            written = supervisor.files(CTX, "darwin")
        self.assertEqual(sorted(path.name for path in written),
                         ["io.capstan.engine.plist", "io.capstan.tick.plist"])
        for content in written.values():
            plistlib.loads(content.encode())

    def test_linux_writes_a_service_a_timer_and_the_engine(self):
        with mock.patch.object(supervisor, "LINUX_UNITS", "/tmp/units"):
            written = supervisor.files(CTX, "linux")
        self.assertEqual(sorted(path.name for path in written),
                         ["capstan-engine.service", "capstan-tick.service", "capstan-tick.timer"])


class Commands(unittest.TestCase):
    def test_install_bootstraps_the_engine_before_the_tick(self):
        commands = supervisor.install_commands("darwin")
        self.assertIn("io.capstan.engine.plist", commands[0][-1])
        self.assertIn("bootstrap", commands[0])
        self.assertIn("io.capstan.tick.plist", commands[1][-1])

    def test_stop_disables_as_well_as_stops_on_linux(self):
        """A kill switch that a reboot undoes is not a kill switch."""
        commands = supervisor.stop_commands("linux")
        self.assertEqual(commands[-1][:4], ["systemctl", "--user", "disable", "--now"])
        joined = " ".join(commands[-1])
        self.assertIn("capstan-tick.timer", joined)
        self.assertIn("capstan-engine.service", joined)

    def test_stop_unloads_both_labels_on_macos(self):
        joined = " ".join(" ".join(argv) for argv in supervisor.stop_commands("darwin"))
        self.assertIn(supervisor.TICK_LABEL, joined)
        self.assertIn(supervisor.ENGINE_LABEL, joined)


class Stray(unittest.TestCase):
    def ps(self, text):
        return mock.Mock(returncode=0, stdout=text)

    def test_only_the_engine_at_that_checkout_is_matched(self):
        """The host may run another Pi Durable engine — another checkout stays untouched."""
        listing = "\n".join([
            "  111 /opt/homebrew/bin/node /w/.engine/apps/dpi-backend/node_modules/.bin/tsx /w/.engine/apps/dpi-backend/src/main.ts",
            "  222 /opt/homebrew/bin/node /home/u/src/durable-pi/apps/dpi-backend/node_modules/tsx src/main.ts",
            "  333 /opt/homebrew/bin/node /w/.engine-two/apps/dpi-backend/node_modules/.bin/tsx /w/.engine-two/apps/dpi-backend/src/main.ts",
            "  444 vim notes.md",
        ])
        with mock.patch.object(supervisor.subprocess, "run", return_value=self.ps(listing)):
            self.assertEqual(supervisor.stray_engines("/w/.engine"), [111])


class Install(unittest.TestCase):
    def completed(self, code=0, detail=""):
        return mock.Mock(returncode=code, stdout=detail, stderr=detail)

    def test_install_writes_the_files_and_reports_a_failed_load(self):
        with tempfile.TemporaryDirectory() as directory:
            context = replace(CTX, state=Path(directory))
            with mock.patch.object(supervisor, "MACOS_AGENTS", directory), \
                 mock.patch.object(supervisor.subprocess, "run",
                                   side_effect=[self.completed(1), self.completed(1),
                                                self.completed(0),
                                                self.completed(1, "Bootstrap failed: 5")]):
                findings = supervisor.install(context, "darwin", log=lambda line: None)
        self.assertEqual(len(findings), 1)
        self.assertIn("Bootstrap failed", findings[0])

    def test_install_creates_the_log_directory(self):
        with tempfile.TemporaryDirectory() as directory:
            context = replace(CTX, state=Path(directory))
            with mock.patch.object(supervisor, "MACOS_AGENTS", directory), \
                 mock.patch.object(supervisor.subprocess, "run", return_value=self.completed()):
                supervisor.install(context, "darwin", log=lambda line: None)
            self.assertTrue((Path(directory) / "logs").is_dir())


class Stop(unittest.TestCase):
    def test_stop_kills_a_stray_engine_and_waits_for_the_port(self):
        with mock.patch.object(supervisor.subprocess, "run", return_value=mock.Mock(returncode=0)), \
             mock.patch.object(supervisor, "stray_engines", return_value=[4242]) as strays, \
             mock.patch.object(supervisor.os, "kill") as kill, \
             mock.patch.object(supervisor, "port_open", return_value=False):
            findings = supervisor.stop("darwin", 4780, "/w/.engine", log=lambda line: None)
        kill.assert_called_once_with(4242, supervisor.signal.SIGTERM)
        strays.assert_called_once_with("/w/.engine")
        self.assertEqual(findings, [])

    def test_a_port_capstan_does_not_hold_is_a_finding_not_a_kill(self):
        with mock.patch.object(supervisor.subprocess, "run", return_value=mock.Mock(returncode=0)), \
             mock.patch.object(supervisor, "stray_engines", return_value=[]), \
             mock.patch.object(supervisor, "port_open", return_value=True):
            findings = supervisor.stop("linux", 4780, "/w/.engine", log=lambda line: None)
        self.assertEqual(len(findings), 1)
        self.assertIn("still listening", findings[0])


class Status(unittest.TestCase):
    def test_a_closed_port_is_a_finding(self):
        with mock.patch.object(supervisor, "probes", return_value={}), \
             mock.patch.object(supervisor, "port_open", return_value=False):
            findings = supervisor.status("darwin", 4780, log=lambda line: None)
        self.assertTrue(any("nothing is answering" in finding for finding in findings))

    def test_both_units_loaded_and_a_live_port_is_clean(self):
        quiet = mock.Mock(returncode=0, stdout="", stderr="")
        with mock.patch.object(supervisor, "probes", return_value={"tick": ["true"]}), \
             mock.patch.object(supervisor.subprocess, "run", return_value=quiet), \
             mock.patch.object(supervisor, "port_open", return_value=True):
            self.assertEqual(supervisor.status("darwin", 4780, log=lambda line: None), [])


class Serve(unittest.TestCase):
    def test_the_backend_is_started_by_absolute_path(self):
        with tempfile.TemporaryDirectory() as directory:
            tsx = Path(directory) / "apps" / "dpi-backend" / "node_modules" / ".bin" / "tsx"
            tsx.parent.mkdir(parents=True)
            tsx.write_text("#!/bin/sh\n")
            argv = engine.serve_argv(directory, 4790, "/tmp/data", directory)
        # Resolved, because a unit has no cwd and a symlinked temp dir would not exist
        # for launchd; on macOS /var is /private/var.
        self.assertEqual(argv[0], str(tsx.resolve()))
        self.assertIn("--port", argv)
        self.assertIn("4790", argv)

    def test_an_engine_without_dependencies_says_what_to_run(self):
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaisesRegex(engine.EngineError, "--install --commit"):
                engine.serve_argv(directory, 4790, "/tmp/data", directory)


if __name__ == "__main__":
    unittest.main()
