"""The board vocabulary: what the sync writes into, and what the board calls it.

The loop needs three states and one label. It does not need the board to agree to
capstan's words. A board that already speaks its own language — `Ready` where
capstan says `todo`, `Doing` where it says `in progress` — declares the mapping
in `capstan.toml` instead of being renamed.

Renaming a live board is a migration with data in it. Declaring a mapping is a
line in a file. That asymmetry is the whole reason this module exists.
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
DEFAULT_LABEL_DESCRIPTION = "Mirror of an agent run; not a roadmap issue."

DEFAULT_STATES = {"todo": "Todo", "in_progress": "In Progress", "done": "Done"}

STATE_COLORS = {"todo": "GRAY", "in_progress": "BLUE", "done": "GREEN"}
STATE_DESCRIPTIONS = {
    "todo": "Not started; clear enough to pick up.",
    "in_progress": "Someone is executing the work.",
    "done": "The acceptance conditions are verified.",
}

TRACKER_KEYS = ("owner", "number", "repo", "field", "label", "states")
SECRETS_KEYS = ("provider", "tier", "file", "key", "token_file", "project_id", "server_url")
LOOP_KEYS = ("workspace", "repos", "schedule", "budget", "judge", "job",
             "engine", "session", "model", "judge_url", "judge_model", "state",
             "recipes")
KNOWN_TABLES = ("tracker", "secrets", "loop")

DEFAULT_LOOP_STATE = "~/.capstan/loop"
DEFAULT_SECRETS_TIER = 1
DEFAULT_SECRETS_PROVIDER = "sops-age"
DEFAULT_SECRETS_FILE = "secrets.enc.yaml"
DEFAULT_KEY_FILE = "~/.capstan/age.key"
DEFAULT_BWS_TOKEN_FILE = "~/.capstan/bws.token"

SECRETS_PROVIDERS = ("sops-age", "env-file", "bitwarden")
JUDGES = ("rules", "model", "external")
PROVIDERS = ("openrouter", "opencode-go", "faux")


class SchemaError(ValueError):
    """The mapping file says something the installer cannot honour."""


@dataclass(frozen=True)
class LoopConfig:
    """What the glue may touch, how often, and at what cost.

    `schedule` is stored, not obeyed here: slice 6's supervisor renders it into a
    launchd plist or a systemd timer, and `loop --tick` is one pass of that clock.
    """

    workspace: str = "."
    state: str = DEFAULT_LOOP_STATE
    repos: tuple[str, ...] = ()
    schedule: str = "every 15 minutes"
    budget: float = 0.05
    judge: str = "rules"
    job: str = "release-check"
    engine: str = "http://127.0.0.1:4780"
    session: str = "capstan"
    model: str | None = None
    judge_url: str | None = None
    judge_model: str = "openrouter/z-ai/glm-5.3-flash"
    recipes: bool = False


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
    loop: LoopConfig = dc_field(default_factory=LoopConfig)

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


def resolve_workspace(spec: Schema, config_path: str | Path | None = None) -> Path:
    """Resolve `[loop] workspace` relative to the config file when relative."""
    raw = Path(spec.loop.workspace).expanduser()
    if raw.is_absolute():
        return raw.resolve()
    if config_path is not None:
        base = Path(config_path).expanduser().resolve().parent
    elif Path(CONFIG_NAME).exists():
        base = Path(CONFIG_NAME).resolve().parent
    else:
        base = Path.cwd()
    return (base / raw).resolve()


def parse(data: dict, source: str = CONFIG_NAME) -> Schema:
    if not any(table in data for table in KNOWN_TABLES):
        raise SchemaError(f"{source} has no [tracker], [secrets] or [loop] table")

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
    loop = _loop(data.get("loop"), source)

    return Schema(field_name=field_name, label=label, states=states,
                  owner=owner, number=number, repo=repo,
                  secrets_tier=tier, secrets_file=secrets_file, key_file=key_file,
                  secrets_provider=secrets_provider, bws_token_file=bws_token_file,
                  bws_project_id=bws_project_id, bws_server_url=bws_server_url,
                  loop=loop)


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
            f"the loop knows {', '.join(STATE_ROLES)}"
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


def _loop(raw: dict | None, source: str) -> LoopConfig:
    """The glue's parameters: where it looks, how often, and what it may spend."""
    if raw is None:
        return LoopConfig()
    if not isinstance(raw, dict):
        raise SchemaError(f"{source}: [loop] must be a table")

    unknown = [key for key in raw if key not in LOOP_KEYS]
    if unknown:
        raise SchemaError(
            f"{source}: unknown key(s) in [loop]: {', '.join(sorted(unknown))}; "
            f"known keys are {', '.join(LOOP_KEYS)}"
        )

    workspace = _text(raw, "workspace", LoopConfig.workspace, source)
    state = _text(raw, "state", LoopConfig.state, source)
    schedule = _text(raw, "schedule", LoopConfig.schedule, source)
    job = _text(raw, "job", LoopConfig.job, source)
    engine = _text(raw, "engine", LoopConfig.engine, source)
    session = _text(raw, "session", LoopConfig.session, source)
    if not engine.startswith(("http://", "https://")):
        raise SchemaError(f"{source}: engine must be a URL, got {engine!r}")

    repos = raw.get("repos")
    if repos is None:
        repos = ()
    elif not isinstance(repos, list) or not repos:
        raise SchemaError(f"{source}: repos must be a non-empty list of owner/name strings")
    else:
        for repo in repos:
            if not isinstance(repo, str) or repo.count("/") != 1 or "" in repo.split("/"):
                raise SchemaError(f"{source}: every repo must be owner/name, got {repo!r}")
        repos = tuple(repos)

    budget = raw.get("budget", LoopConfig.budget)
    if isinstance(budget, bool) or not isinstance(budget, (int, float)) or budget < 0:
        raise SchemaError(f"{source}: budget must be a number of US dollars, got {budget!r}")

    judge = raw.get("judge", LoopConfig.judge)
    if judge not in JUDGES:
        raise SchemaError(f"{source}: judge must be one of {', '.join(JUDGES)}, got {judge!r}")

    judge_url = raw.get("judge_url")
    if judge == "external" and not judge_url:
        raise SchemaError(f"{source}: judge = \"external\" needs a judge_url to POST to")
    if judge != "external" and judge_url is not None:
        raise SchemaError(f"{source}: judge_url is only used when judge = \"external\"")
    if judge_url is not None and (not isinstance(judge_url, str) or not judge_url.strip()):
        raise SchemaError(f"{source}: judge_url must be a URL, got {judge_url!r}")

    judge_model = _text(raw, "judge_model", LoopConfig.judge_model, source)

    model = raw.get("model")
    if model is not None:
        provider, _, model_id = str(model).partition("/")
        if provider not in PROVIDERS:
            raise SchemaError(f"{source}: model must be provider/model, and {provider!r} is not a "
                              "provider capstan knows (openrouter, opencode-go, faux)")
        if not model_id.strip():
            raise SchemaError(f"{source}: model {model!r} names no model after the provider")

    recipes = raw.get("recipes", False)
    if not isinstance(recipes, bool):
        raise SchemaError(f"{source}: recipes must be true or false, got {recipes!r}")

    return LoopConfig(workspace=workspace, state=state, repos=repos, schedule=schedule,
                      budget=float(budget), judge=judge, job=job, engine=engine.rstrip("/"),
                      session=session, model=str(model).strip() if model else None,
                      judge_url=judge_url, judge_model=judge_model, recipes=recipes)
