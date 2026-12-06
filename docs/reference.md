# Capstan Reference

Technical architecture, CLI grammar, configuration schema, and security
boundaries. For the quick overview and agent-led setup, start with
[`README.md`](../README.md) or [`SETUP.md`](../SETUP.md).

## CLI commands

```
bin/capstan preflight
bin/capstan tracker [--config capstan.toml] [--create [--commit]]
bin/capstan secrets [--init | --set NAME | --scan | --install] [--commit]
bin/capstan engine [--install [--commit] | --suite]
bin/capstan loop [--tick | --sync] [--commit]
bin/capstan gate [--approve N | --decline N] [--commit]
bin/capstan supervisor [--install | --remove] [--commit]
bin/capstan stop [--config capstan.toml]
```

**One grammar, everywhere: the verb says what the command would do, and
`--commit` is the only thing that writes.** Without `--commit`, every mutating
subcommand prints a plan and changes nothing. With `--commit`, it executes the
plan, re-reads the target, and reports whether the live state matches. Running
`tracker --create --commit` on a board that already matches prints
`nothing to do` and writes nothing.

`preflight` checks whether the host can run the loop: platform, process
supervisor (`launchd` on macOS, `systemd --user` on Linux), Python 3.11+,
Node 22.19+ / `npm`, `git`, `gh` authentication and scopes, and free disk space.

## Tracker schema & custom board labels

`tracker` checks whether the target GitHub Project has a single-select `Status`
field carrying the loop's three states (`Todo`, `In Progress`, `Done`) and a
`run` label on the tracker repository to keep mirror issues separate from roadmap
issues.

A board that uses different words (`Ready`, `In progress`, `Done`) declares a
mapping in `capstan.toml` instead of renaming columns:

```toml
[tracker]
owner = "<owner>"
number = 1
repo = "<owner/repo>"

[tracker.states]
todo = "Ready"
in_progress = "In progress"
done = "Done"
```

See [`examples/capstan.toml`](../examples/capstan.toml). Adding missing options
preserves existing option IDs because `updateProjectV2Field` replaces the option
list rather than appending.

## Pluggable secrets isolation

Secrets sit behind `capstan.secrets.Adapter` (`name`, `readiness()`, `values()`),
with named factories registered via `register_adapter(name, factory)`:

- **`sops-age` (default, `provider = "sops-age"`):** Ciphertext lives in the
  workspace (`secrets.enc.yaml`) while the `age` private key stays outside it
  at `~/.capstan/age.key` (`0600`).
- **`bitwarden` (`provider = "bitwarden"`):** Reads secrets on demand from
  Bitwarden Secrets Manager (`bws`) using a scoped machine-account token stored
  outside the workspace at `~/.capstan/bws.token` (`0600`), with optional
  `project_id` and self-hosted `server_url`.
- **`env-file` (`provider = "env-file"` or `tier = 0`):** Plaintext
  `secrets.env` at `0600` for constrained hosts (flagged honestly on every check).

```toml
[secrets]
provider = "bitwarden"          # "sops-age" (default) | "bitwarden" | "env-file"
token_file = "~/.capstan/bws.token"
# project_id = "<bitwarden-project-uuid>"
```

```sh
bin/capstan secrets --init --commit   # creates age identity or stores 0600 bws token
printf '%s' "$VALUE" | bin/capstan secrets --set OPENROUTER_API_KEY --commit
bin/capstan secrets                   # prints secret names + sha256:<12 hex> only
bin/capstan secrets --scan            # fails on secret-shaped strings in tracked files
bin/capstan secrets --install         # previews sops/age or bws install
```

**Child-process isolation:** `Secrets.exec(argv, {"ENV_NAME": "secret_name"})`
constructs the child's environment from an explicit `PATH`, `HOME`, `LANG`, and
only the named secret keys. The engine never inherits the parent shell
environment or vault access tokens (`BWS_ACCESS_TOKEN`), preventing arbitrary
shell commands from reading unrelated credentials.

## Pinned engine & six-patch series

Capstan installs **Pi Durable** at a pinned upstream commit and applies the
six logical patches in [`engine/series/`](../engine/series/), verifying the
exact resulting tree hash (`f5255227c740924eb8acac771f7f7dd7f7e148fd`):

```sh
bin/capstan engine --install --commit  # clone pinned base, apply patches, npm install
bin/capstan engine                     # verify installed tree hash matches pin
bin/capstan engine --suite             # type check + 78 engine tests with faux provider
```

- `~/.capstan/engine` is the installed runtime checkout; `engine/series/` in this
  repo is the audited patch set that builds it.
- `--install` refuses to overwrite an existing checkout, and `capstan engine`
  refuses to trust a modified tree.
- Mechanical jobs (`workspace-snapshot`, `release-check`, `change-watch`) load by
  default; `[loop] recipes = true` (or `DPI_RECIPES=1`) enables optional
  workflow recipes such as `sop1-proof-of-fix`.
- See [`engine/SERIES.md`](../engine/SERIES.md) for the patch-by-patch breakdown.

## Loop mechanics (Watch, Judge, Wake, Sync)

```sh
bin/capstan loop                    # read-only wiring check
bin/capstan loop --tick             # one dry-run pass (what would wake)
bin/capstan loop --tick --commit    # watch, judge, wake, mirror
bin/capstan loop --sync --commit    # sync board state & pending gate decisions
```

- **Watch:** Inspects open issues, open PRs, and recent CI failures across
  allowlisted `[loop] repos`. Candidates are deduplicated by stable keys
  (issue `updatedAt`, PR head SHA so comments do not re-trigger, CI run ID).
- **Judge:** Configured via `[loop] judge`:
  - `rules` (default, free): deterministic filter checking allowlist, issue
    citation, touched paths / rollback notes, and budget. Never wakes mirror issues.
  - `model`: single bounded rubric call using `OPENROUTER_API_KEY`, checked
    against `[loop] budget` before dispatch.
  - `external`: HTTP POST to `judge_url` for a custom judgment service.
  Judgment errors fail closed (escalate, do not wake) and verdicts are cached by key.
- **Wake:** Writes the run key to the ledger before waking the engine so crashes
  never double-fire. Parked gate runs do not count against concurrency limits,
  and touching `~/.capstan/loop/KILL` blocks every wake immediately.
- **Mirror sync:** Opens one `run`-labeled mirror issue per woken run on the
  tracker repo, moves it across the project columns, and closes it when done.

```toml
[loop]
workspace = "."
repos = ["<owner/repo>"]
schedule = "every 15 minutes"
budget = 0.05
judge = "rules"                 # rules | model | external
job = "release-check"           # or "sop1-proof-of-fix" with recipes = true
recipes = false                 # sets DPI_RECIPES=1 when true
engine = "http://127.0.0.1:4780"
session = "capstan"
```

## Human approval gate

Irreversible actions park the engine run in `waiting` and move its mirror issue
to **Needs you**. Approve or decline from GitHub or the CLI:

```sh
# In a comment on the mirror issue (board owner's GitHub login only):
/approve
/decline

# Or from the terminal:
bin/capstan gate
bin/capstan gate --approve 12 --commit
bin/capstan gate --decline 12 --commit
```

Only comments authored by the configured board owner are accepted, and each
decision comment URL is recorded once so repeated ticks never replay a decision.

## Supervisor & kill switch

```sh
bin/capstan supervisor                    # check unit status
bin/capstan supervisor --install          # preview service/plist files
bin/capstan supervisor --install --commit # write, load, and create session
bin/capstan supervisor --remove --commit  # stop loop and remove units
bin/capstan stop                          # emergency kill switch (no --commit)
```

- **macOS (`launchd`):** Installs `io.capstan.tick` and `io.capstan.engine` with
  explicit `PATH`, `LANG`, and `SOPS_AGE_KEY_FILE`. Note: `launchd` user agents
  only run while a GUI session is logged in; use Linux for unattended 24/7 hosts.
- **Linux (`systemd --user`):** Installs `capstan-engine.service`,
  `capstan-tick.service`, and `capstan-tick.timer` (`loginctl enable-linger`).
- **Logs:** `~/.capstan/logs/tick.log` on macOS;
  `journalctl --user -u capstan-tick.service` on Linux.
- **`capstan stop`:** Unloads scheduler units, stops only the engine belonging to
  capstan's configured directory (never another engine on the host), disables
  Linux units across reboots, and waits until the engine port is closed before
  reporting success.

## Design rules

- **Read-only first.** Every mutating path previews without `--commit`.
- **Fail closed.** Missing board fields or invalid schemas stop immediately.
- **Never destructive.** Existing Project option IDs are preserved; mismatched
  field types are reported rather than overwritten.
- **No leaked credentials.** `gh` manages its own auth; runtime secrets are
  injected per child call by name.
- **Clean scanner allowlist.** `bin/capstan secrets --scan` and `.gitleaks.toml`
  share the same low-noise `tests/` allowlist (bypassed via `--strict`).

## Verification

```sh
python3 -m unittest discover -s tests      # 239 offline unit tests
bin/capstan engine --suite                 # 78 TypeScript engine tests (faux provider)
bin/capstan secrets --scan                 # secret-shape scan across tracked files
```

Live acceptance and verification history are tracked in [`ROADMAP.md`](../ROADMAP.md)
and [`LICENSE`](../LICENSE).
