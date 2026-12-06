"""The supervisor: one unit per process, and one command that stops both.

Two units, because a tick is periodic and the engine is long-lived. A supervisor
expresses one lifecycle per unit, and one unit doing both could not say which
half failed.

The rule that shapes every line: **the unit environment is written out, never
inherited.** launchd and systemd read no shell profile, so PATH, LANG and the age
key file are all explicit — a missing PATH is the failure that looks like
"it just did not run", and storing `SOPS_AGE_KEY_FILE` here keeps the key path
out of shell profiles.

`capstan stop` is the one command that asks for nothing: a kill switch that can
fail on an unanswered prompt is not a control. It only ever stops capstan's own
units and its own engine, and it says what it stopped.
"""
from __future__ import annotations

import os
import plistlib
import re
import signal
import socket
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

from .schema import PROVIDERS
from .secrets import child_path

TICK_LABEL = "io.capstan.tick"
ENGINE_LABEL = "io.capstan.engine"
TICK_UNIT = "capstan-tick"
ENGINE_UNIT = "capstan-engine"

DEFAULT_STATE = "~/.capstan"
DEFAULT_PROVIDER = "openrouter"

MACOS_AGENTS = "~/Library/LaunchAgents"
LINUX_UNITS = "~/.config/systemd/user"

# What a process must look like for `stop` to believe it is capstan's engine.
# Shape alone is not enough: a host can run another Pi Durable engine, and a
# kill switch that stops somebody else's work is a defect, not a control.
# The checkout capstan installed is the identity.
ENGINE_ENTRYPOINT = ("apps", "dpi-backend", "src", "main.ts")


class SupervisorError(RuntimeError):
    """The host cannot carry what was asked, and the fix is a person's."""


EVERY = re.compile(r"^every\s+([1-9][0-9]*)\s*(minutes?|min|hours?|h)$", re.IGNORECASE)


def interval(schedule: str) -> int:
    """`every 15 minutes` → 900. The one schedule form slice 5 stored."""
    match = EVERY.match((schedule or "").strip())
    if not match:
        raise SupervisorError(f"[loop] schedule {schedule!r} is not 'every N minutes' or 'every N hours'")
    count, unit = int(match.group(1)), match.group(2).lower()
    return count * (3600 if unit.startswith("h") else 60)


def port_of(url: str) -> int:
    return urlparse(url).port or 4780


@dataclass(frozen=True)
class Context:
    """Everything a unit file must name. Absolute paths only: a unit has no cwd."""

    workspace: Path
    path: str
    config: Path
    engine_dir: Path
    python: str
    entry: str
    key_file: str
    state: Path
    port: int
    provider: str
    schedule: int
    loop_state: Path
    recipes: bool = False

    @property
    def logs(self) -> Path:
        return self.state / "logs"

    def tick_argv(self) -> list[str]:
        return [self.python, self.entry, "loop", "--tick", "--commit",
                "--config", str(self.config), "--state-dir", str(self.loop_state)]

    def engine_argv(self) -> list[str]:
        # `--config` and `--workspace` are not optional here: a unit has no cwd, so
        # without them the engine loads defaults and reads secrets from the wrong folder.
        return [self.python, self.entry, "engine", "--serve",
                "--directory", str(self.engine_dir), "--port", str(self.port),
                "--data-dir", str(self.state / "data"), "--start-dirs", str(self.workspace),
                "--workspace", str(self.workspace), "--config", str(self.config)]



def path_for(binaries, platform: str | None = None) -> str:
    """The host's real directories first, then the platform fallback.

    Written by resolution, not by assumption: `gh` on an Arch seat lives in a
    mise shim directory, and a unit that lists only /usr/bin starts a tick that
    dies on FileNotFoundError with a stack trace nobody reads.
    """
    directories: list[str] = []
    for binary in binaries:
        if not binary:
            continue
        directory = str(Path(binary).expanduser().parent)
        if directory not in directories:
            directories.append(directory)
    for fallback in child_path(platform).split(":"):
        if fallback not in directories:
            directories.append(fallback)
    return ":".join(directories)


def environment(ctx: Context, platform: str) -> dict[str, str]:
    """Named, not inherited. Every key a unit needs and no key it does not."""
    env = {
        "PATH": ctx.path,
        "LANG": "en_US.UTF-8",
    }
    if ctx.key_file:
        env["SOPS_AGE_KEY_FILE"] = ctx.key_file
    return env


# --- macOS -------------------------------------------------------------------


def macos_tick(ctx: Context) -> str:
    payload = {
        "Label": TICK_LABEL,
        "ProgramArguments": ctx.tick_argv(),
        "WorkingDirectory": str(ctx.workspace),
        "EnvironmentVariables": environment(ctx, "darwin"),
        "StartInterval": ctx.schedule,
        # A first fire on install is the difference between "installed" and "observed".
        "RunAtLoad": True,
        "StandardOutPath": str(ctx.logs / "tick.log"),
        "StandardErrorPath": str(ctx.logs / "tick.err.log"),
        "ProcessType": "Background",
    }
    return _plist(payload)


def macos_engine(ctx: Context) -> str:
    env = {**environment(ctx, "darwin"), "DPI_PROVIDER": ctx.provider}
    if ctx.recipes:
        env["DPI_RECIPES"] = "1"
    payload = {
        "Label": ENGINE_LABEL,
        "ProgramArguments": ctx.engine_argv(),
        "WorkingDirectory": str(ctx.workspace),
        "EnvironmentVariables": env,
        "RunAtLoad": True,
        "KeepAlive": True,
        "StandardOutPath": str(ctx.logs / "engine.log"),
        "StandardErrorPath": str(ctx.logs / "engine.err.log"),
        "ProcessType": "Background",
    }
    return _plist(payload)


def _plist(payload: dict) -> str:
    """plistlib writes the XML, so a malformed unit is impossible by construction."""
    return plistlib.dumps(payload, fmt=plistlib.FMT_XML, sort_keys=False).decode()


# --- Linux -------------------------------------------------------------------


def systemd_tick(ctx: Context) -> str:
    return "\n".join([
        "[Unit]",
        "Description=capstan loop tick",
        "After=network-online.target",
        "",
        "[Service]",
        "Type=oneshot",
        f"WorkingDirectory={ctx.workspace}",
        f"Environment={_env_line(ctx)}",
        f"ExecStart={_join(ctx.tick_argv())}",
        "TimeoutStartSec=900",
        "",
    ])


def systemd_timer(ctx: Context) -> str:
    return "\n".join([
        "[Unit]",
        "Description=capstan loop schedule",
        "",
        "[Timer]",
        # Two ways to be early: after a boot, and after the timer itself starts. Without
        # `OnActiveSec` a re-install inherits the interval stamp and the first fire can
        # wait a whole schedule — which reads as "the schedule does not work".
        "OnBootSec=2min",
        "OnActiveSec=2min",
        f"OnUnitActiveSec={ctx.schedule}s",
        "AccuracySec=30s",
        "Persistent=true",
        "",
        "[Install]",
        "WantedBy=timers.target",
        "",
    ])


def systemd_engine(ctx: Context) -> str:
    lines = [
        "[Unit]",
        "Description=capstan engine (Pi Durable, pinned)",
        "After=network-online.target",
        "",
        "[Service]",
        "Type=simple",
        f"WorkingDirectory={ctx.workspace}",
        f"Environment={_env_line(ctx)}",
        f"Environment=DPI_PROVIDER={ctx.provider}",
    ]
    if ctx.recipes:
        lines.append("Environment=DPI_RECIPES=1")
    lines.extend([
        f"ExecStart={_join(ctx.engine_argv())}",
        "Restart=on-failure",
        "RestartSec=10",
        "",
        "[Install]",
        "WantedBy=default.target",
        "",
    ])
    return "\n".join(lines)


def _systemd_quote(value: str) -> str:
    escaped = (value.replace("\\", "\\\\")
                    .replace('"', '\\"')
                    .replace("%", "%%")
                    .replace("$", "$$"))
    return f'"{escaped}"' if any(c in value for c in (' ', '\t', '"', '\\', '%', '$')) else escaped


def _env_line(ctx: Context) -> str:
    return " ".join(_systemd_quote(f"{name}={value}") for name, value in environment(ctx, "linux").items())


def _join(argv: list[str]) -> str:
    return " ".join(_systemd_quote(part) for part in argv)


# --- where the files live, and what the host is told -------------------------


def files(ctx: Context, platform: str) -> dict[Path, str]:
    """The exact files an install writes, and nothing else."""
    if platform == "darwin":
        directory = Path(MACOS_AGENTS).expanduser()
        return {
            directory / f"{TICK_LABEL}.plist": macos_tick(ctx),
            directory / f"{ENGINE_LABEL}.plist": macos_engine(ctx),
        }
    directory = Path(LINUX_UNITS).expanduser()
    return {
        directory / f"{TICK_UNIT}.service": systemd_tick(ctx),
        directory / f"{TICK_UNIT}.timer": systemd_timer(ctx),
        directory / f"{ENGINE_UNIT}.service": systemd_engine(ctx),
    }


def install_commands(platform: str) -> list[list[str]]:
    if platform == "darwin":
        domain = f"gui/{os.getuid()}"
        return [["launchctl", "bootstrap", domain,
                 str(Path(MACOS_AGENTS).expanduser() / f"{name}.plist")]
                for name in (ENGINE_LABEL, TICK_LABEL)]
    return [
        ["systemctl", "--user", "daemon-reload"],
        ["systemctl", "--user", "enable", "--now", f"{ENGINE_UNIT}.service"],
        ["systemctl", "--user", "enable", "--now", f"{TICK_UNIT}.timer"],
    ]


def stop_commands(platform: str) -> list[list[str]]:
    """Stop and disable: a kill switch that a reboot undoes is not a kill switch."""
    if platform == "darwin":
        domain = f"gui/{os.getuid()}"
        return [["launchctl", "bootout", f"{domain}/{name}"]
                for name in (ENGINE_LABEL, TICK_LABEL)]
    return [["systemctl", "--user", "disable", "--now",
             f"{TICK_UNIT}.timer", f"{ENGINE_UNIT}.service"]]


def remove_commands(platform: str) -> list[list[str]]:
    if platform == "darwin":
        return stop_commands(platform)
    return stop_commands(platform) + [["systemctl", "--user", "daemon-reload"]]


def probes(platform: str) -> dict[str, list[str]]:
    """Read-only questions that say whether each half is actually running."""
    if platform == "darwin":
        domain = f"gui/{os.getuid()}"
        return {name: ["launchctl", "print", f"{domain}/{name}"]
                for name in (TICK_LABEL, ENGINE_LABEL)}
    return {f"{TICK_UNIT}.timer": ["systemctl", "--user", "is-active", f"{TICK_UNIT}.timer"],
            f"{ENGINE_UNIT}.service": ["systemctl", "--user", "is-active", f"{ENGINE_UNIT}.service"]}


# --- the runner ---------------------------------------------------------------


def install(ctx: Context, platform: str, log=print) -> list[str]:
    wanted = files(ctx, platform)
    ctx.logs.mkdir(parents=True, exist_ok=True)
    for path, content in wanted.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
        path.chmod(0o644)
        log(f"    wrote: {path}")
    # A unit that is already loaded must go first, or bootstrap refuses the label.
    _run(stop_commands(platform), log, tolerate=True)
    # The last command starts the schedule. The engine has to answer before it, or
    # the first fire races a compiling backend and fails on a fresh install.
    commands = install_commands(platform)
    findings = _run(commands[:-1], log)
    if not findings:
        wait_until_up(ctx.port, seconds=45)
        findings = _run(commands[-1:], log)
    return findings


def remove(ctx: Context, platform: str, log=print) -> list[str]:
    findings = _run(remove_commands(platform), log, tolerate=True)
    for path in files(ctx, platform):
        if path.exists():
            path.unlink()
            log(f"    removed: {path}")
    return findings


def stop(platform: str, port: int, directory: str | Path, log=print) -> list[str]:
    """The kill switch: units, then an engine somebody started by hand, then a read.

    A unit that is not installed is not an error — the last wake may have been
    started by hand, and the point is that nothing survives the command. The hand
    started engine is matched on the checkout capstan installs, never on shape:
    the same host may run another Pi Durable engine, and stopping that one would
    be sabotage dressed as safety.
    """
    findings = _run(stop_commands(platform), log, tolerate=True)
    for pid in stray_engines(directory):
        try:
            os.kill(pid, signal.SIGTERM)
            log(f"    stopped engine pid {pid}")
        except OSError as error:
            findings.append(f"could not stop pid {pid}: {error}")
    for _ in range(30):
        if port_open(port):
            time.sleep(0.1)
            continue
        break
    if port_open(port):
        findings.append(f"port {port} is still listening, and nothing capstan started is holding it")
    return findings


def status(platform: str, port: int, log=print) -> list[str]:
    findings = []
    for name, argv in probes(platform).items():
        completed = subprocess.run(argv, capture_output=True, text=True, check=False)
        if completed.returncode != 0:
            findings.append(f"{name} is not running")
    if not port_open(port):
        findings.append(f"nothing is answering on port {port}")
    return findings


def stray_engines(directory: str | Path) -> list[int]:
    """PIDs whose command line is the engine at `directory`, and nothing else.

    Two conditions, both cheap: the exact entrypoint (`apps/dpi-backend/src/main.ts`)
    under the checkout capstan installed. A process that merely mentions the directory
    or shares a prefix is not enough, and an engine elsewhere is not capstan's to kill.
    """
    entrypoint = str(Path(directory).expanduser().resolve().joinpath(*ENGINE_ENTRYPOINT))
    completed = subprocess.run(["ps", "-axo", "pid=,command="], capture_output=True,
                               text=True, check=False)
    found = []
    for line in completed.stdout.splitlines():
        pid, _, command = line.strip().partition(" ")
        if not pid.isdigit():
            continue
        if any(part == entrypoint for part in command.split()) or (
            f"{entrypoint} " in command or command.endswith(entrypoint)
        ):
            found.append(int(pid))
    return found


def port_open(port: int) -> bool:
    with socket.socket() as probe:
        probe.settimeout(0.4)
        return probe.connect_ex(("127.0.0.1", port)) == 0


def wait_until_up(port: int, seconds: float = 20.0) -> bool:
    """A just-started engine compiles before it listens; a read-back has to wait for it."""
    deadline = time.time() + seconds
    while time.time() < deadline:
        if port_open(port):
            return True
        time.sleep(0.25)
    return False


def platform_name() -> str:
    return "darwin" if sys.platform == "darwin" else "linux"


def _run(commands: list[list[str]], log=print, tolerate: bool = False) -> list[str]:
    findings = []
    for argv in commands:
        completed = subprocess.run(argv, capture_output=True, text=True, check=False)
        detail = (completed.stderr or completed.stdout).strip().splitlines()
        if completed.returncode == 0:
            log(f"    {' '.join(argv)}")
            continue
        if tolerate:
            continue
        findings.append(f"{' '.join(argv)} failed: {detail[-1] if detail else 'no output'}")
    return findings
