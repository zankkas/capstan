"""Preflight: can this machine run the toolkit at all, before anything is written?

Runner-agnostic on purpose: nothing here inspects a scheduler, a daemon, Node,
or any particular agent runtime. Every check is a pure function of a Host, so the whole
layer is testable without touching the machine it describes.
"""
from __future__ import annotations

from typing import Protocol

# Reading a board and writing it are different powers: `read:project` reads,
# `project` writes. The gate and the secret scan only need `repo`, so the project
# scopes are advised by the CLI rather than failed here.
REQUIRED_SCOPES = ("repo",)
MIN_PYTHON = (3, 11)  # the mapping file is TOML, and tomllib is stdlib from 3.11
SECRETS_SOPS_AGE = ("sops", "age")
SECRETS_BWS = "bws"


class Host(Protocol):
    python: tuple[int, int]

    def has(self, command: str) -> bool: ...
    def run(self, command: list[str]) -> tuple[int, str]: ...


def check_python(host: Host) -> list[str]:
    if host.python >= MIN_PYTHON:
        return []
    major, minor = host.python
    return [f"python {major}.{minor} is too old; capstan needs {MIN_PYTHON[0]}.{MIN_PYTHON[1]}+"]


def check_git(host: Host) -> list[str]:
    if not host.has("git"):
        return ["git is missing; the workspace is a repository"]
    code, output = host.run(["git", "--version"])
    if code != 0:
        return [f"git is present but not runnable: {output.strip()}"]
    return []


def check_gh(host: Host) -> list[str]:
    if not host.has("gh"):
        return ["gh is missing; the board checks and the human gate read GitHub through it"]
    code, output = host.run(["gh", "auth", "status"])
    if code != 0:
        return ["gh is not authenticated; run `gh auth login`"]
    scopes = _scopes(output)
    missing = [scope for scope in REQUIRED_SCOPES if scope not in scopes]
    if missing:
        flags = " ".join(f"-s {scope}" for scope in missing)
        return [f"gh token lacks scopes: {', '.join(missing)}; run `gh auth refresh {flags}`"]
    return []


def check_secrets(host: Host) -> list[str]:
    """At least one secrets backend must be usable: sops + age, or bws.

    `env-file` is a deliberate fallback rather than a default, so it does not make
    preflight pass silently; the finding names it as the explicit choice.
    """
    missing = [tool for tool in SECRETS_SOPS_AGE if not host.has(tool)]
    if not missing:
        return []
    if host.has(SECRETS_BWS):
        return []
    return [f"no secrets backend: {', '.join(missing)} missing and {SECRETS_BWS} not found; "
            "run `capstan secrets --install`, or choose provider = \"env-file\" (tier 0) in capstan.toml"]


def _scopes(auth_status: str) -> set[str]:
    """Read `Token scopes: 'gist', 'repo', ...` out of gh's output, wherever it lands."""
    for line in auth_status.splitlines():
        if "Token scopes:" in line:
            listed = line.split("Token scopes:", 1)[1]
            return {part.strip().strip("'\"") for part in listed.split(",") if part.strip()}
    return set()


CHECKS = (
    ("python", check_python),
    ("git", check_git),
    ("gh", check_gh),
    ("secrets", check_secrets),
)


def run(host: Host) -> dict[str, list[str]]:
    """Return {check name: findings}. An empty list is a pass."""
    return {name: check(host) for name, check in CHECKS}


def failed(results: dict[str, list[str]]) -> int:
    return sum(len(findings) for findings in results.values())
