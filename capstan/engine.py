"""The engine: Pi Durable at a pinned commit, plus capstan's series.

The rule that shapes everything here: capstan never forks the engine. It installs
upstream at a base commit and applies patches, so a stranger can read every
difference, and an upstream move is a rebase rather than a merge.

The second rule: a checkout whose tree capstan does not recognise is not trusted
to run. That is why the expected tree is a constant and not a suggestion.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

from .host import which

UPSTREAM = "https://github.com/disler/durable-pi.git"
BASE = "37165c619573dbaf425463038bbffecfe576beec"
EXPECTED_TREE = "f5255227c740924eb8acac771f7f7dd7f7e148fd"
PATCHES = 6
DEFAULT_DIR = "~/.capstan/engine"
APPS = ("dpi-sdk", "dpi-backend")

# `git am` commits every patch, so it needs a committer. A machine that has never
# committed has none, and git's complaint arrives attached to a patch that applied
# perfectly well. The committer here is what it is; authorship stays in the patches.
IDENTITY_NAME = "capstan installer"
IDENTITY_EMAIL = "capstan@localhost"


class EngineError(RuntimeError):
    pass


def series_dir() -> Path:
    """The patches ship in engine/series/ in a checkout, or capstan/_series in a wheel."""
    repo_series = Path(__file__).resolve().parent.parent / "engine" / "series"
    if repo_series.is_dir():
        return repo_series
    return Path(__file__).resolve().parent / "_series"


def checkout(directory: str | Path) -> Path:
    """One absolute path for every step, because a relative one is resolved twice.

    `git clone` resolves it against the parent and every later command against the
    process's cwd, so `--directory ../engine` cloned into one place and then looked
    in another. A unit file has no cwd either, so absolute is the only shape that
    survives both.
    """
    return Path(directory).expanduser().resolve()


def patches(directory: Path | None = None) -> list[Path]:
    found = sorted((directory or series_dir()).glob("*.patch"))
    if len(found) != PATCHES:
        raise EngineError(f"expected {PATCHES} patches in {directory or series_dir()}, found {len(found)}")
    return found


def _git(directory: Path, *args: str, timeout: int = 300) -> tuple[int, str]:
    completed = subprocess.run(["git", *args], cwd=directory, capture_output=True,
                               text=True, check=False, timeout=timeout)
    return completed.returncode, (completed.stdout + completed.stderr).strip()


def _run(directory: Path, argv: list[str], timeout: int | None = None) -> tuple[int, str]:
    completed = subprocess.run(argv, cwd=directory, capture_output=True, text=True,
                               check=False, timeout=timeout)
    return completed.returncode, (completed.stdout + completed.stderr).strip()


def _ensure_identity(path: Path, log=print) -> None:
    """Give the checkout a committer when the machine has none.

    Local to this checkout, so the person's own git configuration is not touched,
    and the tree hash the install verifies is unaffected: a commit's author and
    committer are not part of it.
    """
    code, output = _git(path, "config", "user.email")
    if code == 0 and output.strip():
        return
    _git(path, "config", "user.email", IDENTITY_EMAIL)
    _git(path, "config", "user.name", IDENTITY_NAME)
    log(f"    no git identity on this machine; commits here as {IDENTITY_NAME} <{IDENTITY_EMAIL}>")


def tree_of(directory: Path) -> str:
    code, output = _git(directory, "rev-parse", "HEAD^{tree}")
    if code != 0:
        raise EngineError(f"{directory} is not a git checkout: {output}")
    return output.strip()


def has_base(directory: Path) -> bool:
    code, _ = _git(directory, "merge-base", "--is-ancestor", BASE, "HEAD")
    return code == 0


def check(directory: str | Path) -> list[str]:
    """Every reason this checkout cannot be trusted, or an empty list."""
    path = checkout(directory)
    findings: list[str] = []

    if not (path / ".git").exists():
        return [f"no engine checkout at {path}; run `capstan engine --install --commit`"]
    try:
        if not has_base(path):
            findings.append(f"{path} does not descend from the pinned base {BASE[:12]}; "
                            "this is a different engine")
        tree = tree_of(path)
        if tree != EXPECTED_TREE:
            findings.append(f"{path} is at tree {tree[:12]}, expected {EXPECTED_TREE[:12]}; "
                            "the series is not applied exactly — reinstall rather than patch by hand")
    except EngineError as error:
        findings.append(str(error))

    for binary in ("node", "npm"):
        if not which(binary):
            findings.append(f"{binary} is missing; the engine runs on node")

    for app in APPS:
        if not (path / "apps" / app / "node_modules").is_dir():
            findings.append(f"dependencies are not installed for {app}; "
                            "run `capstan engine --install --commit`")

    if not (path / "apps" / "dpi-backend" / "tests").is_dir():
        findings.append(f"{path} does not look like Pi Durable; the test suite is missing")
    return findings


def install_plan(directory: str | Path) -> list[str]:
    """What an install would do. The reinstall case is a refusal, not a merge."""
    path = checkout(directory)
    if (path / ".git").exists():
        return [f"{path} already holds a checkout; capstan does not overwrite one — "
                f"move it aside to install again"]
    return [
        f"clone {UPSTREAM} into {path} (blobless)",
        f"check out the pinned base {BASE[:12]}",
        f"apply {PATCHES} patches from {series_dir().name}/",
        f"verify the tree is {EXPECTED_TREE[:12]}",
        "install dependencies for " + " and ".join(APPS),
    ]


def install(directory: str | Path, log=print) -> None:
    """Clone, pin, patch, verify, install. Stops at the first failure."""
    path = checkout(directory)
    if (path / ".git").exists():
        raise EngineError(f"{path} already holds a checkout; capstan will not overwrite one")
    path.parent.mkdir(parents=True, exist_ok=True)

    log(f"    cloning {UPSTREAM}")
    code, output = _run(path.parent, ["git", "clone", "--filter=blob:none", UPSTREAM, str(path)], timeout=900)
    if code != 0:
        raise EngineError(f"clone failed: {output.splitlines()[-1] if output else 'no output'}")

    code, output = _git(path, "checkout", "--detach", BASE)
    if code != 0:
        raise EngineError(f"could not check out the pinned base {BASE[:12]}: {output}")

    _ensure_identity(path, log)
    log(f"    applying {PATCHES} patches")
    for patch in patches():
        code, output = _git(path, "am", "--3way", "--keep-cr", str(patch), timeout=300)
        if code != 0:
            _git(path, "am", "--abort")
            raise EngineError(f"{patch.name} did not apply: {output.splitlines()[-1] if output else ''}")

    tree = tree_of(path)
    if tree != EXPECTED_TREE:
        raise EngineError(f"the tree after patching is {tree[:12]}, expected {EXPECTED_TREE[:12]}; "
                          "the series and the pin disagree")

    for app in APPS:
        log(f"    installing dependencies for {app}")
        code, output = _run(path / "apps" / app, ["npm", "install", "--no-audit", "--no-fund"], timeout=1800)
        if code != 0:
            raise EngineError(f"npm install failed in {app}: {output.splitlines()[-1] if output else ''}")


def serve_argv(directory: str | Path, port: int, data_dir: str | Path,
               start_dirs: str | Path) -> list[str]:
    """How the backend is started, by absolute path so the process needs no cwd.

    A supervisor has no working directory to lean on, and `tsx` resolves its
    imports from the entry file, so absolute arguments are the portable shape.
    """
    app = checkout(directory) / "apps" / "dpi-backend"
    tsx = app / "node_modules" / ".bin" / "tsx"
    if not tsx.exists():
        raise EngineError(f"dependencies are not installed for {app}; "
                          "run `capstan engine --install --commit`")
    return [str(tsx), str(app / "src" / "main.ts"),
            "--port", str(port),
            "--data-dir", str(Path(data_dir).expanduser()),
            "--start-dirs", str(Path(start_dirs).expanduser())]


def suite(directory: str | Path, log=print) -> list[str]:
    """The engine's own type check and tests. The faux provider means no network and no model.

    `tests/store.test.ts` is the crate the acceptance rests on: it queues a durable
    job, watches it reach `completed`, and parks a release-check for approval — all
    against the deterministic faux model.
    """
    path = checkout(directory) / "apps" / "dpi-backend"
    findings: list[str] = []
    for label, argv in (("type check", ["npm", "run", "check"]), ("unit tests", ["npm", "test"])):
        code, output = _run(path, argv, timeout=1800)
        if code == 0:
            log(f"    {label}: pass")
        else:
            log(f"    {label}: fail")
            findings.append(f"{label} failed: {_last_meaningful(output)}")
    return findings


def _last_meaningful(output: str, lines: int = 6) -> str:
    kept = [line for line in output.splitlines() if line.strip()]
    return " | ".join(kept[-lines:]) if kept else "no output"
