"""The board vocabulary: what the tracker writes into, and what the board calls it.

The tracker checks three states and one label. It does not need the board to agree
to capstan's words. A board that already speaks its own language — `Ready` where
capstan says `todo`, `Doing` where it says `in progress` — declares the mapping
in `capstan.toml` instead of being renamed.

Renaming a live board is a migration with data in it. Declaring a mapping is a
line in a file. That asymmetry is the whole reason this module exists.

The file lives at the workspace root and has three tables: `[tracker]`,
`[secrets]` and `[check]`. Anything else is refused rather than silently
ignored — a stale `[loop]` table from capstan v1 must not look like configuration
that still works.
"""
from __future__ import annotations

import tomllib
from dataclasses import dataclass, field as dc_field
from pathlib import Path

CONFIG_NAME = "capstan.toml"

STATE_ROLES = ("todo", "in_progress", "done")

DEFAULT_FIELD = "Status"
DEFAULT_LABEL = "run"
DEFAULT_LABEL_COLOR = "EDEDED"
DEFAULT_LABEL_DESCRIPTION = "Marks an issue that tracks an agent run; not a roadmap item."

DEFAULT_STATES = {"todo": "Todo", "in_progress": "In Progress", "done": "Done"}

STATE_COLORS = {"todo": "GRAY", "in_progress": "BLUE", "done": "GREEN"}
STATE_DESCRIPTIONS = {
    "todo": "Not started; clear enough to pick up.",
    "in_progress": "Someone is executing the work.",
    "done": "The acceptance conditions are verified.",
}

TRACKER_KEYS = ("owner", "number", "repo", "field", "label", "states")
SECRETS_KEYS = ("provider", "tier", "file", "key", "token_file", "project_id", "server_url")
CHECK_KEYS = (
    "protected_paths",
    "max_changed_lines",
    "max_deleted_lines",
    "required_commands",
    "risky_paths",
    "dependency_files",
)
KNOWN_TABLES = ("tracker", "secrets", "check")

DEFAULT_RISKY_PATHS = (
    ".github/workflows/**",
    "**/auth/**",
    "**/*secret*",
    "capstan.toml",
)
DEFAULT_DEPENDENCY_FILES = (
    "pyproject.toml",
    "package.json",
    "requirements*.txt",
    "Cargo.toml",
    "go.mod",
)

DEFAULT_SECRETS_TIER = 1
DEFAULT_SECRETS_PROVIDER = "sops-age"
DEFAULT_SECRETS_FILE = "secrets.enc.yaml"
DEFAULT_KEY_FILE = "~/.capstan/age.key"
DEFAULT_BWS_TOKEN_FILE = "~/.capstan/bws.token"

SECRETS_PROVIDERS = ("sops-age", "env-file", "bitwarden")


class SchemaError(ValueError):
    """The mapping file says something the installer cannot honour."""


@dataclass(frozen=True)
class CheckConfig:
    """Deterministic pre-merge guardrail rules, all optional."""

    protected_paths: list[str] = dc_field(default_factory=list)
    max_changed_lines: int = 0
    max_deleted_lines: int = 0
    required_commands: list[str] = dc_field(default_factory=list)
    risky_paths: list[str] = dc_field(default_factory=lambda: list(DEFAULT_RISKY_PATHS))
    dependency_files: list[str] = dc_field(default_factory=lambda: list(DEFAULT_DEPENDENCY_FILES))


@dataclass(frozen=True)
class Schema:
    field_name: str = DEFAULT_FIELD
    label: str = DEFAULT_LABEL
    states: dict[str, str] = dc_field(default_factory=lambda: dict(DEFAULT_STATES))
    owner: str | None = None
    number: int | None = None
    repo: str | None = None
    secrets_tier: int = DEFAULT_SECRETS_TIER
    secrets_file: str = DEFAULT_SECRETS_FILE
    key_file: str = DEFAULT_KEY_FILE
    secrets_provider: str | None = None
    bws_token_file: str = DEFAULT_BWS_TOKEN_FILE
    bws_project_id: str | None = None
    bws_server_url: str | None = None
    check: CheckConfig = dc_field(default_factory=CheckConfig)

    # Flat aliases keep the [check] keys easy to read where a config is consumed.
    @property
    def protected_paths(self) -> list[str]:
        return self.check.protected_paths

    @property
    def max_changed_lines(self) -> int:
        return self.check.max_changed_lines

    @property
    def max_deleted_lines(self) -> int:
        return self.check.max_deleted_lines

    @property
    def required_commands(self) -> list[str]:
        return self.check.required_commands

    @property
    def risky_paths(self) -> list[str]:
        return self.check.risky_paths

    @property
    def dependency_files(self) -> list[str]:
        return self.check.dependency_files

    @property
    def provider_name(self) -> str:
        """Configured secrets provider, preserving backwards compatibility with tier-only configs."""
        if self.secrets_provider is not None:
            return self.secrets_provider
        return "env-file" if self.secrets_tier == 0 else DEFAULT_SECRETS_PROVIDER

    def option_names(self) -> list[str]:
        """The option names the board must carry, in role order."""
        return [self.states[role] for role in STATE_ROLES]

    def option(self, role: str) -> dict:
        """The create-field payload for one role."""
        return {
            "name": self.states[role],
            "color": STATE_COLORS[role],
            "description": STATE_DESCRIPTIONS[role],
        }


DEFAULT = Schema()


def load(path: str | Path | None = None) -> Schema:
    """Read a mapping file, or the default vocabulary when there is none.

    An explicit path must exist: silently falling back to defaults would apply
    the wrong vocabulary to a board that declared its own.
    """
    if path is not None:
        config = Path(path)
        if not config.exists():
            raise SchemaError(f"{config} does not exist")
        try:
            data = tomllib.loads(config.read_text())
        except tomllib.TOMLDecodeError as error:
            raise SchemaError(f"{config}: invalid TOML ({error})") from None
        return parse(data, source=str(config))

    config = Path(CONFIG_NAME)
    if config.exists():
        try:
            data = tomllib.loads(config.read_text())
        except tomllib.TOMLDecodeError as error:
            raise SchemaError(f"{config}: invalid TOML ({error})") from None
        return parse(data, source=str(config))
    return DEFAULT


def resolve_workspace(config_path: str | Path | None = None) -> Path | None:
    """The directory that owns the resolved config file.

    `capstan.toml` lives at the workspace root, so the workspace is the config's
    parent directory. None means no config file was found, and the caller must
    either have been given `--workspace` explicitly or refuse a write.
    """
    if config_path is not None:
        path = Path(config_path).expanduser()
        if not path.is_absolute():
            path = Path.cwd() / path
        path = path.resolve()
        return path.parent if path.exists() else None
    candidate = Path(CONFIG_NAME)
    return candidate.resolve().parent if candidate.exists() else None


def parse(data: dict, source: str = CONFIG_NAME) -> Schema:
    unknown_tables = [table for table in data if table not in KNOWN_TABLES]
    if unknown_tables:
        raise SchemaError(
            f"{source}: unknown table(s): {', '.join(sorted(unknown_tables))}; "
            f"known tables are {', '.join(KNOWN_TABLES)}"
        )
    if not any(table in data for table in KNOWN_TABLES):
        raise SchemaError(
            f"{source} has no [tracker] or [secrets] table and no [check] table"
        )

    tracker = data.get("tracker") or {}
    if not isinstance(tracker, dict):
        raise SchemaError(f"{source}: [tracker] must be a table")

    unknown = [key for key in tracker if key not in TRACKER_KEYS]
    if unknown:
        raise SchemaError(
            f"{source}: unknown key(s) in [tracker]: {', '.join(sorted(unknown))}; "
            f"known keys are {', '.join(TRACKER_KEYS)}"
        )

    field_name = _text(tracker, "field", DEFAULT_FIELD, source)
    label = _text(tracker, "label", DEFAULT_LABEL, source)
    repo = tracker.get("repo")
    if repo is not None:
        if not isinstance(repo, str) or repo.count("/") != 1 or "" in repo.split("/"):
            raise SchemaError(f"{source}: repo must be owner/name, got {repo!r}")
    number = tracker.get("number")
    if number is not None and not isinstance(number, int):
        raise SchemaError(f"{source}: number must be the project number as an integer, got {number!r}")
    owner = tracker.get("owner")
    if owner is not None and not isinstance(owner, str):
        raise SchemaError(f"{source}: owner must be a string, got {owner!r}")
    states = _states(tracker.get("states"), source)
    (secrets_provider, tier, secrets_file, key_file,
     bws_token_file, bws_project_id, bws_server_url) = _secrets(data.get("secrets"), source)
    check = _check(data.get("check"), source)

    return Schema(field_name=field_name, label=label, states=states,
                  owner=owner, number=number, repo=repo,
                  secrets_tier=tier, secrets_file=secrets_file, key_file=key_file,
                  secrets_provider=secrets_provider, bws_token_file=bws_token_file,
                  bws_project_id=bws_project_id, bws_server_url=bws_server_url,
                  check=check)


def _text(table: dict, key: str, default: str, source: str) -> str:
    value = table.get(key, default)
    if not isinstance(value, str) or not value.strip():
        raise SchemaError(f"{source}: {key} must be a non-empty string, got {value!r}")
    if any(bad in value for bad in ("\n", "\r", "\x00")):
        raise SchemaError(f"{source}: {key} must be a single line")
    return value.strip()


def _states(raw: dict | None, source: str) -> dict[str, str]:
    if raw is None:
        return dict(DEFAULT_STATES)
    if not isinstance(raw, dict):
        raise SchemaError(f"{source}: [tracker.states] must be a table")

    unknown = [role for role in raw if role not in STATE_ROLES]
    if unknown:
        raise SchemaError(
            f"{source}: unknown state role(s): {', '.join(sorted(unknown))}; "
            f"the tracker knows {', '.join(STATE_ROLES)}"
        )

    states = {}
    for role in STATE_ROLES:
        name = raw.get(role, DEFAULT_STATES[role])
        if not isinstance(name, str) or not name.strip():
            raise SchemaError(f"{source}: state '{role}' must name an option, got {name!r}")
        states[role] = name.strip()

    seen = {}
    for role, name in states.items():
        if name in seen:
            raise SchemaError(
                f"{source}: '{name}' is mapped to both {seen[name]} and {role}; "
                "two roles cannot share one option"
            )
        seen[name] = role
    return states


def _secrets(raw: dict | None, source: str) -> tuple[str, int, str, str, str, str | None, str | None]:
    if raw is None:
        return (DEFAULT_SECRETS_PROVIDER, DEFAULT_SECRETS_TIER, DEFAULT_SECRETS_FILE,
                DEFAULT_KEY_FILE, DEFAULT_BWS_TOKEN_FILE, None, None)
    if not isinstance(raw, dict):
        raise SchemaError(f"{source}: [secrets] must be a table")

    unknown = [key for key in raw if key not in SECRETS_KEYS]
    if unknown:
        raise SchemaError(
            f"{source}: unknown key(s) in [secrets]: {', '.join(sorted(unknown))}; "
            f"known keys are {', '.join(SECRETS_KEYS)}"
        )

    explicit_tier = "tier" in raw
    tier = raw.get("tier", DEFAULT_SECRETS_TIER)
    if isinstance(tier, bool) or tier not in (0, 1):
        raise SchemaError(
            f"{source}: tier {tier!r} is not shipped; 0 is env-file, 1 is sops-age, "
            "or set provider = \"bitwarden\" for Bitwarden Secrets Manager."
        )

    provider = raw.get("provider")
    if provider is not None:
        if not isinstance(provider, str) or provider not in SECRETS_PROVIDERS:
            raise SchemaError(
                f"{source}: provider must be one of {', '.join(SECRETS_PROVIDERS)}, got {provider!r}"
            )
        if explicit_tier:
            expected_tier = 0 if provider == "env-file" else 1
            if tier != expected_tier:
                raise SchemaError(
                    f"{source}: secrets provider {provider!r} conflicts with tier = {tier}"
                )
        elif provider == "env-file":
            tier = 0
    else:
        provider = "env-file" if tier == 0 else DEFAULT_SECRETS_PROVIDER

    secrets_file = _text(raw, "file", DEFAULT_SECRETS_FILE, source)
    key_file = _text(raw, "key", DEFAULT_KEY_FILE, source)
    token_file = _text(raw, "token_file", DEFAULT_BWS_TOKEN_FILE, source)

    project_id = raw.get("project_id")
    if project_id is not None:
        project_id = _text({"project_id": project_id}, "project_id", "", source)

    server_url = raw.get("server_url")
    if server_url is not None:
        server_url = _text({"server_url": server_url}, "server_url", "", source)
        if not server_url.startswith(("http://", "https://")):
            raise SchemaError(f"{source}: server_url must be a URL, got {server_url!r}")

    return provider, tier, secrets_file, key_file, token_file, project_id, server_url


def _check(raw: dict | None, source: str) -> CheckConfig:
    if raw is None:
        return CheckConfig()
    if not isinstance(raw, dict):
        raise SchemaError(f"{source}: [check] must be a table")
    unknown = [key for key in raw if key not in CHECK_KEYS]
    if unknown:
        raise SchemaError(
            f"{source}: unknown key(s) in [check]: {', '.join(sorted(unknown))}; "
            f"known keys are {', '.join(CHECK_KEYS)}"
        )
    return CheckConfig(
        protected_paths=_strings(raw, "protected_paths", [], source),
        max_changed_lines=_limit(raw, "max_changed_lines", source),
        max_deleted_lines=_limit(raw, "max_deleted_lines", source),
        required_commands=_strings(raw, "required_commands", [], source),
        risky_paths=_strings(raw, "risky_paths", list(DEFAULT_RISKY_PATHS), source),
        dependency_files=_strings(
            raw, "dependency_files", list(DEFAULT_DEPENDENCY_FILES), source
        ),
    )


def _strings(raw: dict, key: str, default: list[str], source: str) -> list[str]:
    value = raw.get(key, default)
    if not isinstance(value, list):
        raise SchemaError(f"{source}: {key} must be a list of non-empty strings, got {value!r}")
    cleaned: list[str] = []
    for item in value:
        if not isinstance(item, str) or not item.strip():
            raise SchemaError(f"{source}: {key} must be a list of non-empty strings")
        if any(bad in item for bad in ("\n", "\r", "\x00")):
            raise SchemaError(f"{source}: {key} must contain single-line strings")
        cleaned.append(item.strip())
    return cleaned


def _limit(raw: dict, key: str, source: str) -> int:
    value = raw.get(key, 0)
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise SchemaError(f"{source}: {key} must be a non-negative integer, got {value!r}")
    return value
