"""Secrets: one interface, adapters behind it, and plaintext that never lands on disk.

Runners are launched by scripts and CI jobs that cannot ask a human to unlock a
keychain — a VPS has none, and a machine that rebooted without a GUI login has a
locked one — which is why the age identity is a 0600 file outside the workspace.

The second constraint is the runtime: any agent capstan launches has a shell. An
exported environment is therefore readable by typing `env`, and on Linux from
`/proc/<pid>/environ`. Secrets leave this module by name, into one child, or not
at all. `Secrets.exec()` is the boundary that enforces it.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass, field as dc_field
from pathlib import Path
from typing import Any, Callable, Protocol

from .host import which

DEFAULT_KEY_FILE = "~/.capstan/age.key"
DEFAULT_BWS_TOKEN_FILE = "~/.capstan/bws.token"
DEFAULT_SOPS_FILE = "secrets.enc.yaml"
SOPS_CONFIG = ".sops.yaml"

# A scheduled child gets this by default when PATH is not explicitly passed.
# A child launched by a scheduler reads no shell profile, so PATH is written
# per platform (a Linux child has no Homebrew prefix).
MACOS_PATH = "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"
LINUX_PATH = "/usr/local/bin:/usr/bin:/bin"


def child_path(platform: str | None = None) -> str:
    """The PATH a child gets, written out rather than inherited.

    `~/.local/bin` is where `uv tool`, Claude Code, and other userland runners tend
    to live, so it is included even though the ambient PATH is not.
    """
    local = str(Path.home() / ".local" / "bin")
    base = MACOS_PATH if (platform or sys.platform) == "darwin" else LINUX_PATH
    head, _, tail = base.partition(":")
    return f"{head}:{local}:{tail}"

TIER_ENV_FILE, TIER_SOPS_AGE = 0, 1
PROVIDER_ENV_FILE = "env-file"
PROVIDER_SOPS_AGE = "sops-age"
PROVIDER_BITWARDEN = "bitwarden"

TOOLS = ("sops", "age", "age-keygen")
NETWORK_PASSTHROUGH_ENV = (
    "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY",
    "http_proxy", "https_proxy", "all_proxy", "no_proxy",
    "SSL_CERT_FILE", "REQUESTS_CA_BUNDLE",
)


def _bws_candidates() -> tuple[Path, ...]:
    return (
        Path.home() / ".local" / "bin" / "bws",
        Path("/opt/homebrew/bin/bws"),
        Path("/usr/local/bin/bws"),
    )


def find_bws() -> str | None:
    """Resolve `bws` on PATH first, then in common user/system bin locations."""
    found = which("bws")
    if found:
        return found
    for candidate in _bws_candidates():
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate)
    return None


def missing_tools() -> list[str]:
    """Binaries the tier-1 layer cannot work without. Checked before, not during."""
    return [tool for tool in TOOLS if not which(tool)]


class SecretsError(RuntimeError):
    """The layer cannot do what was asked, and saying so is the whole job."""


class Adapter(Protocol):
    name: str
    file: Path  # the artefact this adapter reads, so a command can name it

    def readiness(self) -> list[str]:
        """Findings that stop this adapter from working. Empty means usable."""

    def values(self) -> dict[str, str]:
        """Every secret in memory. Never write the result anywhere."""


@dataclass
class Secrets:
    """The interface every command and runner talks to, whichever adapter is underneath."""

    adapter: Adapter
    _cache: dict[str, str] | None = dc_field(default=None, repr=False)

    @property
    def name(self) -> str:
        return self.adapter.name

    @property
    def file(self) -> Path:
        """The file this layer actually reads. Tier 0 and tier 1 do not share a name,
        and a command that prints the configured one describes a file nobody has."""
        return self.adapter.file

    def _all(self) -> dict[str, str]:
        if self._cache is None:
            self._cache = self.adapter.values()
        return self._cache

    def names(self) -> list[str]:
        return sorted(self._all())

    def get(self, name: str) -> str:
        try:
            return self._all()[name]
        except KeyError:
            raise SecretsError(f"no secret named '{name}' in {self.name}") from None

    def digest(self, name: str) -> str:
        """Proof that a value is readable, with no way to read the value from it."""
        return hashlib.sha256(self.get(name).encode()).hexdigest()[:12]

    def exec(self, argv: list[str], env: dict[str, str] | None = None,
             timeout: float | None = None, extra: dict[str, str] | None = None,
             capture: bool = True, cwd: str | Path | None = None) -> subprocess.CompletedProcess:
        """Run a child with a minimal environment plus exactly the named secrets.

        env maps the child's variable name to the secret's name — `{"OPENAI_API_KEY":
        "openai"}` — so a child receives one credential it was given, not every
        credential the vault owns. `extra` carries ordinary, non-secret settings
        (a provider name, a port); secrets are applied last and win, so a caller's
        extra can never shadow a credential. `capture=False` gives the child this
        process's stdio, which is what a runner launched from a terminal needs.
        `cwd` is the workspace the child runs in; it does not widen the environment.
        """
        child = {"PATH": child_path(), "HOME": str(Path.home()),
                 "LANG": os.environ.get("LANG", "en_US.UTF-8")}
        for name, value in (extra or {}).items():
            child[name] = value
        for variable, secret in (env or {}).items():
            child[variable] = self.get(secret)
        return subprocess.run(argv, capture_output=capture, text=True, env=child,
                              cwd=cwd, timeout=timeout, check=False)


@dataclass(frozen=True)
class SopsAge:
    """Tier 1, the default: ciphertext in the workspace, identity at 0600 outside it."""

    file: Path
    key_file: Path
    name: str = "sops + age"

    def readiness(self) -> list[str]:
        findings = []
        for binary in missing_tools():
            findings.append(f"{binary} is missing; `capstan secrets --install` names the command "
                            f"for this host")
        if not self.key_file.exists():
            findings.append(f"no age identity at {self.key_file}; run `capstan secrets --init --commit`")
        else:
            mode = oct(self.key_file.stat().st_mode & 0o777)
            if mode != "0o600":
                findings.append(f"age identity {self.key_file} is {mode}, not 0600; run `chmod 600` on it")
        if not self.file.exists():
            findings.append(f"no encrypted secrets at {self.file}; run `capstan secrets --init --commit`")
        return findings

    def values(self) -> dict[str, str]:
        return decrypt(self.file, self.key_file)


@dataclass(frozen=True)
class EnvFile:
    """Tier 0: plaintext at 0600. Supported, never the default, and says why it hurts."""

    file: Path
    name: str = "env file"

    def readiness(self) -> list[str]:
        findings = []
        if not self.file.exists():
            findings.append(f"no env file at {self.file}; run `capstan secrets --init --commit`")
        else:
            mode = oct(self.file.stat().st_mode & 0o777)
            if mode != "0o600":
                findings.append(f"env file {self.file} is {mode}, not 0600; it holds plaintext")
        return findings

    def values(self) -> dict[str, str]:
        found = {}
        for number, line in enumerate(self.file.read_text().splitlines(), start=1):
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            if "=" not in line:
                raise SecretsError(f"{self.file}:{number} is not KEY=VALUE")
            key, value = line.split("=", 1)
            found[key.strip()] = _unquote(value.strip())
        return found


def _unquote(value: str) -> str:
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        return value[1:-1]
    return value


@dataclass(frozen=True)
class Bitwarden:
    """Bitwarden Secrets Manager (`bws`): secrets stay in the vault, token at 0600 outside the repo."""

    token_file: Path
    project_id: str | None = None
    server_url: str | None = None
    name: str = "bitwarden"

    @property
    def file(self) -> Path:
        return self.token_file

    def _read_token(self) -> str:
        if not self.token_file.exists():
            raise SecretsError(
                f"no Bitwarden access token at {self.token_file}; run `capstan secrets --init --commit`"
            )
        mode = oct(self.token_file.stat().st_mode & 0o777)
        if mode != "0o600":
            raise SecretsError(
                f"Bitwarden token {self.token_file} is {mode}, not 0600; run `chmod 600` on it"
            )
        token = self.token_file.read_text(encoding="utf-8").strip()
        if not token:
            raise SecretsError(f"Bitwarden token file {self.token_file} is empty")
        return token

    def readiness(self) -> list[str]:
        findings = []
        if not find_bws():
            findings.append("bws is missing; run `capstan secrets --install` for Bitwarden CLI setup")
        if not self.token_file.exists():
            findings.append(
                f"no Bitwarden token at {self.token_file}; run `capstan secrets --init --commit`"
            )
        else:
            mode = oct(self.token_file.stat().st_mode & 0o777)
            if mode != "0o600":
                findings.append(
                    f"Bitwarden token {self.token_file} is {mode}, not 0600; run `chmod 600` on it"
                )
            elif not self.token_file.read_text(encoding="utf-8").strip():
                findings.append(f"Bitwarden token file {self.token_file} is empty")
        return findings

    def values(self) -> dict[str, str]:
        bws_bin = find_bws()
        if not bws_bin:
            raise SecretsError("bws is not installed; run `capstan secrets --install`")
        token = self._read_token()
        argv = [bws_bin, "secret", "list", "--output", "json", "--color", "no"]
        if self.server_url:
            argv += ["--server-url", self.server_url]
        if self.project_id:
            argv.append(self.project_id)
        environment = {
            "PATH": os.environ.get("PATH", child_path()),
            "HOME": str(Path.home()),
            "BWS_ACCESS_TOKEN": token,
        }
        for key in NETWORK_PASSTHROUGH_ENV:
            val = os.environ.get(key)
            if val:
                environment[key] = val
        try:
            completed = subprocess.run(
                argv, capture_output=True, text=True, env=environment,
                timeout=30, check=False,
            )
        except subprocess.TimeoutExpired:
            raise SecretsError("bws secret list timed out after 30s") from None
        if completed.returncode != 0:
            detail = _first_line(completed.stderr).replace(token, "[redacted]")
            raise SecretsError(f"bws could not list secrets: {detail}")
        try:
            payload = json.loads(completed.stdout or "[]")
        except json.JSONDecodeError as exc:
            raise SecretsError(f"bws returned invalid JSON: {exc.msg}") from None
        if not isinstance(payload, list):
            raise SecretsError("bws returned unexpected secret list format")
        found: dict[str, str] = {}
        for item in payload:
            if isinstance(item, dict) and "key" in item and "value" in item:
                found[str(item["key"])] = str(item["value"])
        return found


AdapterFactory = Callable[[Any, Path], Adapter]
ADAPTER_FACTORIES: dict[str, AdapterFactory] = {}


def register_adapter(name: str, factory: AdapterFactory) -> None:
    """Register a pluggable secrets adapter factory by provider name."""
    ADAPTER_FACTORIES[name] = factory


def _build_env_file(_spec, workspace: Path) -> Adapter:
    return EnvFile(file=workspace / "secrets.env")


def _build_sops_age(spec, workspace: Path) -> Adapter:
    return SopsAge(file=workspace / spec.secrets_file,
                   key_file=Path(spec.key_file).expanduser())


def _build_bitwarden(spec, _workspace: Path) -> Adapter:
    return Bitwarden(
        token_file=Path(spec.bws_token_file).expanduser(),
        project_id=getattr(spec, "bws_project_id", None),
        server_url=getattr(spec, "bws_server_url", None),
    )


register_adapter(PROVIDER_ENV_FILE, _build_env_file)
register_adapter(PROVIDER_SOPS_AGE, _build_sops_age)
register_adapter(PROVIDER_BITWARDEN, _build_bitwarden)


def build(spec, workspace: Path) -> Secrets:
    """Pick the adapter the configuration asked for."""
    provider = getattr(spec, "provider_name", None)
    if provider is None:
        provider = PROVIDER_ENV_FILE if getattr(spec, "secrets_tier", TIER_SOPS_AGE) == TIER_ENV_FILE else PROVIDER_SOPS_AGE
    factory = ADAPTER_FACTORIES.get(provider)
    if factory is None:
        raise SecretsError(f"unknown secrets provider {provider!r}")
    return Secrets(factory(spec, workspace))


# --- the sops/age mechanics -------------------------------------------------


def _require(tool: str) -> None:
    if not which(tool):
        raise SecretsError(f"{tool} is not installed; run `capstan secrets --install` "
                           f"(it names the command for this host)")


def decrypt(file: Path, key_file: Path) -> dict[str, str]:
    """Decrypt to memory as JSON. Nothing here may be logged or written."""
    _require("sops")
    if not file.exists():
        raise SecretsError(f"no encrypted secrets at {file}")
    environment = {**os.environ, "SOPS_AGE_KEY_FILE": str(key_file)}
    completed = subprocess.run(["sops", "decrypt", "--output-type", "json", str(file)],
                               capture_output=True, text=True, env=environment, check=False)
    if completed.returncode != 0:
        raise SecretsError(f"sops could not decrypt {file}: {_first_line(completed.stderr)}")
    import json
    data = json.loads(completed.stdout or "{}")
    return {key: str(value) for key, value in data.items()}


def encrypt_text(text: str, recipient: str | None = None, input_type: str = "yaml",
                 filename: str | None = None) -> str:
    """Encrypt through a pipe, so plaintext exists in memory and in a pipe buffer — nowhere else.

    `filename` is what makes the workspace's rules apply. sops matches
    `creation_rules` against the *input* path, and the input here is /dev/stdin,
    so the caller names the file it will become and sops treats it as that file.
    """
    _require("sops")
    argv = ["sops", "encrypt"]
    if recipient:
        argv += ["--age", recipient]
    if filename:
        argv += ["--filename-override", filename]
    argv += ["--input-type", input_type, "--output-type", "yaml", "/dev/stdin"]
    completed = subprocess.run(argv, input=text, capture_output=True, text=True, check=False)
    if completed.returncode != 0:
        raise SecretsError(f"sops could not encrypt: {_first_line(completed.stderr)}")
    return completed.stdout


def create_identity(key_file: Path) -> str:
    """Make an age identity at 0600 and return its public recipient."""
    _require("age-keygen")
    key_file.parent.mkdir(parents=True, exist_ok=True)
    if key_file.exists():
        raise SecretsError(f"an age identity already exists at {key_file}; refusing to replace it")
    completed = subprocess.run(["age-keygen", "-o", str(key_file)],
                               capture_output=True, text=True, check=False)
    if completed.returncode != 0:
        raise SecretsError(f"age-keygen failed: {_first_line(completed.stderr)}")
    key_file.chmod(0o600)
    return recipient_of(key_file)


def recipient_of(key_file: Path) -> str:
    """The public half of an age identity. Public by construction, so printing it is safe."""
    _require("age-keygen")
    completed = subprocess.run(["age-keygen", "-y", str(key_file)],
                               capture_output=True, text=True, check=False)
    if completed.returncode != 0:
        raise SecretsError(f"could not read the recipient from {key_file}: {_first_line(completed.stderr)}")
    recipient = completed.stdout.strip()
    if not recipient.startswith("age1"):
        raise SecretsError(f"{key_file} does not hold an age identity")
    return recipient


def _first_line(text: str) -> str:
    for line in (text or "").splitlines():
        if line.strip():
            return line.strip()
    return "no output"


# --- the workspace gate -----------------------------------------------------

# High-confidence shapes only. A keyword scan would fire on this workspace's own
# prose, and a gate that cries wolf is a gate somebody switches off.
PATTERNS = (
    ("github token", re.compile(r"gh[pousr]_[A-Za-z0-9]{36,}")),
    ("github fine-grained token", re.compile(r"github_pat_[A-Za-z0-9_]{50,}")),
    ("aws access key", re.compile(r"AKIA[0-9A-Z]{16}")),
    ("private key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("age identity", re.compile(r"AGE-SECRET-KEY-1[0-9A-Z]{50,}")),
    ("slack token", re.compile(r"xox[baprs]-[0-9A-Za-z-]{10,}")),
    ("openai or openrouter key", re.compile(r"sk-(?:(?:proj|svcacct)-[A-Za-z0-9_-]{32,}|or-v1-[A-Za-z0-9]{32,}|[A-Za-z0-9]{32,})")),
    ("anthropic key", re.compile(r"sk-ant-[A-Za-z0-9\-_]{20,}")),
    ("stripe live key", re.compile(r"sk_live_[0-9A-Za-z]{20,}")),
    ("bitwarden secret", re.compile(r"0\.[0-9a-f-]{20,}\.[A-Za-z0-9+/=]{20,}")),
)

# The one exception, and it is stated rather than discovered: test fixtures need
# values shaped like secrets, so `tests/` is skipped unless --strict is passed.
DEFAULT_ALLOW = ("tests/",)

MAX_BYTES = 2_000_000


def tracked_files(workspace: Path) -> list[str]:
    completed = subprocess.run(["git", "ls-files", "-z"], cwd=workspace,
                               capture_output=True, text=True, check=False)
    if completed.returncode != 0:
        raise SecretsError(f"{workspace} is not a git repository; the gate reads tracked files")
    return [name for name in completed.stdout.split("\0") if name]


def scan(workspace: Path, allow: tuple[str, ...] = DEFAULT_ALLOW) -> list[str]:
    """Findings are file:line and a pattern name. The value never leaves the match."""
    findings = []
    for name in tracked_files(workspace):
        if any(name.startswith(prefix) for prefix in allow):
            continue
        path = workspace / name
        try:
            if path.stat().st_size > MAX_BYTES:
                continue
            text = path.read_text(errors="ignore")
        except (OSError, ValueError):
            continue
        for number, line in enumerate(text.splitlines(), start=1):
            for label, pattern in PATTERNS:
                if pattern.search(line):
                    findings.append(f"{name}:{number} looks like a {label}")
    return findings
