"""Preflight: can this machine run the loop at all, before anything is written?

Every check is a pure function of a Host, so the whole layer is testable without
touching the machine it describes.
"""
from __future__ import annotations

from typing import Protocol

# Reading a board and writing it are different powers: `read:project` reads,
# `project` writes. A loop that only inspects a board should not need the write
# scope, and an install that creates fields should say when it does.
REQUIRED_SCOPES = ("repo",)
PROJECT_READ_SCOPES = ("project", "read:project")
MIN_PYTHON = (3, 11)  # the mapping file is TOML, and tomllib is stdlib from 3.11
MIN_FREE_GB = 2.0


class Host(Protocol):
    platform: str
    python: tuple[int, int]

    def has(self, command: str) -> bool: ...
    def run(self, command: list[str]) -> tuple[int, str]: ...
    def disk_free_gb(self, path: str) -> float: ...


def check_platform(host: Host) -> list[str]:
    if host.platform not in ("darwin", "linux"):
        return [f"{host.platform} is not a supported host; the loop needs macOS or Linux"]
    return []


def check_supervisor(host: Host) -> list[str]:
    expected = "launchctl" if host.platform == "darwin" else "systemctl"
    if host.has(expected):
        return []
    return [f"{expected} is missing; nothing can schedule the loop on this host"]


def check_python(host: Host) -> list[str]:
    if host.python >= MIN_PYTHON:
        return []
    major, minor = host.python
    return [f"python {major}.{minor} is too old; the installer needs {MIN_PYTHON[0]}.{MIN_PYTHON[1]}+"]


def check_git(host: Host) -> list[str]:
    if not host.has("git"):
        return ["git is missing; the workspace is a repository"]
    code, output = host.run(["git", "--version"])
    if code != 0:
        return [f"git is present but not runnable: {output.strip()}"]
    return []


def check_gh(host: Host) -> list[str]:
    if not host.has("gh"):
        return ["gh is missing; the loop reads and writes its work through GitHub"]
    code, output = host.run(["gh", "auth", "status"])
    if code != 0:
        return ["gh is not authenticated; run `gh auth login`"]
    scopes = _scopes(output)
    missing = [scope for scope in REQUIRED_SCOPES if scope not in scopes]
    if missing:
        flags = " ".join(f"-s {scope}" for scope in missing)
        return [f"gh token lacks scopes: {', '.join(missing)}; run `gh auth refresh {flags}`"]
    if not any(scope in scopes for scope in PROJECT_READ_SCOPES):
        return ["gh token cannot read a project: `read:project` is enough for checks, "
                "`project` is needed to create fields — run `gh auth refresh -s project`"]
    return []


def check_disk(host: Host, path: str = ".") -> list[str]:
    free = host.disk_free_gb(path)
    if free >= MIN_FREE_GB:
        return []
    return [f"{free:.1f} GB free at {path}; the engine and its logs need {MIN_FREE_GB:.0f} GB"]


def _scopes(auth_status: str) -> set[str]:
    """Read `Token scopes: 'gist', 'repo', ...` out of gh's output, wherever it lands."""
    for line in auth_status.splitlines():
        if "Token scopes:" in line:
            listed = line.split("Token scopes:", 1)[1]
            return {part.strip().strip("'\"") for part in listed.split(",") if part.strip()}
    return set()


CHECKS = (
    ("platform", check_platform),
    ("supervisor", check_supervisor),
    ("python", check_python),
    ("git", check_git),
    ("gh", check_gh),
    ("disk", check_disk),
)


def run(host: Host) -> dict[str, list[str]]:
    """Return {check name: findings}. An empty list is a pass."""
    return {name: check(host) for name, check in CHECKS}


def failed(results: dict[str, list[str]]) -> int:
    return sum(len(findings) for findings in results.values())
