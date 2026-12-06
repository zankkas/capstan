# capstan

*Install and run a governed agent loop.*

**Start here:** `SETUP.md` is the install path, written for your agent. The skill
that drives it ships at `skills/capstan/SKILL.md`.

Capstan is the runtime control plane paired with [plim](https://github.com/zankkas/plim).
Plim holds the workspace rules; capstan obeys them on the machine: it checks host
prerequisites, configures the GitHub Project schema, isolates secrets, installs the
pinned engine (`Pi Durable`) with its six-patch safety series, runs the
watch/judge/wake/mirror loop, schedules it under launchd or systemd, and proves
the kill switch stops everything.

By default, the installed engine registers mechanical jobs (`workspace-snapshot`,
`release-check`, and `change-watch`). Setting `[loop] recipes = true` (or
`DPI_RECIPES=1`) also enables the optional workflow recipes, including
`sop1-proof-of-fix` (reproduce RED → diagnose read-only → fix → prove GREEN →
human approval gate → draft PR).

## What exists today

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

`preflight` answers whether this host can run the loop at all: platform, process
supervisor, python 3.11+, git, `gh` authentication and scopes, disk.

`tracker` answers whether the board has the schema the loop needs — a
single-select `Status` field carrying the loop's states, and the `run` label that
marks mirrors apart from roadmap issues. Without `--create` it only reads.

```
capstan tracker --create            # print the plan, write nothing
capstan tracker --create --commit   # write it, re-read, verify
```

**One grammar, everywhere: the verb says what the command would do, and
`--commit` is the only thing that writes.** `--create` and `--commit` used to be
`--apply` and `--commit`, and a tester read `--apply` as the write and `--commit`
as the confirmation — the exact opposite of what happens. The names now say what
they do, and no command writes without `--commit`.

`--commit` executes the plan, then reads the board again and says whether it now
matches — a write with no re-read is a claim, not a check. Running `--create` on
a board that already matches prints `nothing to do` and changes nothing, so it is
safe on every install and re-run.

## A board keeps its own words

A fresh GitHub Project already has `Todo` / `In Progress` / `Done`, so the default
vocabulary is the one capstan writes. A board that says something else — `Ready`,
`Backlog`, `Doing` — declares the mapping instead of being renamed:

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

See `examples/capstan.toml`. Renaming a live board is a migration with values in
it; mapping is a line in a file. When the board says `In progress` where capstan
expects `In Progress`, the check says so and points at the mapping rather than
asking for a rename.

## Secrets

Tier 1 is the default: ciphertext in the workspace, the age identity outside it.

```
capstan secrets --init --commit         # age identity, .sops.yaml, empty secrets.enc.yaml
printf '%s' "$VALUE" | capstan secrets --set OPENAI_KEY --commit
capstan secrets                         # every name, and sha256 of each value
capstan secrets --scan                  # fail on a secret-shaped string in tracked files
```

`--init` creates `~/.capstan/age.key` at 0600, so the ciphertext can be committed
and backed up without the key. Reads print `sha256:<12 hex>` — proof that a value
is readable, with no way back to the value.

**A secret leaves the layer by name, into one child, or not at all.**
`Secrets.exec(argv, {"ENV_NAME": "secret_name"})` builds the child's environment
from a written-out `PATH` plus exactly the secrets it names. Nothing inherits the
parent's environment, because the loop's own agent has a shell and `env` would
otherwise print every credential. Rejected for the same reason: `sops exec-env`,
and any rendered temp file.

Tier 0 is `[secrets] tier = 0` — a plaintext env file at 0600, for a host where
that is the honest answer. The check says so rather than pretending otherwise.

`sops` and `age` are detected, never installed silently: `--install --commit`
runs `brew install` when brew is present (previewed without `--commit`), and
prints the apt/pacman command otherwise.

## The engine

Pi Durable, pinned and patched — never forked. `engine/series/` carries the
upstream base commit, six clean logical patches, and the tree hash they must
produce (`f5255227c740924eb8acac771f7f7dd7f7e148fd`).

```
bin/capstan engine --install --commit    # clone at the pinned base, apply the series, install deps
bin/capstan engine                       # is this checkout the one capstan recognises?
bin/capstan engine --suite               # type check + unit tests, faux provider, no network
```

`~/.capstan/engine` is the patched upstream checkout. `engine/series/` in this
repository is the patch set that produces it — two different things that share a
word.

The check is a trust boundary: a checkout whose tree does not match the pinned
one is reported, not run. `--install` refuses to overwrite an existing checkout.

The suite is the acceptance, not a smoke test. It runs the engine with
`DPI_PROVIDER=faux` — a deterministic, free model — and verifies the Tier-3
escalation gate, read-only subagent guard, durable checkpoints, and a job that
queues, completes, and parks for approval (`78` tests passing). See
`engine/SERIES.md` for the six-patch breakdown.

## The loop

```
capstan loop                    # is it wired? reads only
capstan loop --tick             # one pass, dry run: what is new
capstan loop --tick --commit    # watch, judge, wake, mirror
capstan loop --sync --commit    # catch the board up with the runs
```

`--tick` is one pass of the clock. `[loop] schedule` is stored, not obeyed here:
the supervisor renders it, and that is the next slice.

**Watch.** Open issues, open pull requests and failing CI, on the repos in the
allowlist. Each candidate carries a key that cannot double-fire: an issue is keyed
on its `updatedAt`, a pull request on its head commit — a review bumps
`updatedAt`, and keying on that would review the same code every tick — and a CI
failure on its run id, only within three days and only on a branch someone is
working.

**Judge.** `[loop] judge` picks the slot, and there is no plugin registry behind
it:

- `rules` (default, free) — deterministic: the repo is in the allowlist, the work
  cites its issue, the body names the files it touches and defines a rollback, and
  the tick can afford to think. A run mirror is never woken.
- `model` — one call, one fixed rubric, and a cost ceiling checked **before** the
  call is made.
- `external` — one JSON POST to `judge_url`, so a private judgment layer attaches
  without changing the runner.

A judge that errors escalates. Nothing wakes on a failed judgement, and a verdict
is cached by key, so a repeated tick costs nothing.

**Wake.** One job, once. The key is written to the ledger before the call, so a
crash cannot double-fire; a run parked at a human gate does not count against the
concurrency cap; and a file at `~/.capstan/loop/KILL` stops every wake.

**Board sync.** One mirror issue per woken run, carrying the `run` label, added to
the project and moved between the loop's three states, then closed when the run
ends. The mirror is a renderer, never an input: closing it decides nothing, and
the body says so. The dashboard is not here — `board --json` is post-v1, and the
install does not need it.

```toml
[loop]
workspace = "."
repos = ["<owner/repo>"]
schedule = "every 15 minutes"   # stored for the supervisor
budget = 0.05                   # the most one tick may spend deciding
judge = "rules"                 # rules | model | external
job = "release-check"           # or "sop1-proof-of-fix" with recipes = true
recipes = false                 # set true to enable optional SOP recipes (DPI_RECIPES=1)
engine = "http://127.0.0.1:4780"
session = "capstan"
```

The engine's token (`DPI_TOKEN`) and provider/judge keys are read by name through
the secrets layer, and each reaches one call. `judge = "model"` always reads
`OPENROUTER_API_KEY`; `judge = "external"` also needs `judge_url`.

## The gate

Irreversible work parks. The engine holds the run at `waiting`, the mirror reads
**Needs you**, and the decision is made where the person already is:

```
# in GitHub, on the mirror issue
/approve
/decline

# or from a terminal
capstan gate                          # what is parked, and its task number
capstan gate --approve 12 --commit
capstan gate --decline 12 --commit
```

`loop --tick` and `loop --sync` read the newest decision comment on each parked
run's mirror and send it to the engine once: the comment's URL is the marker, so
a tick cannot apply the same decision twice. Only the board owner's comment
counts. Anybody can comment on a public issue, and a gate a stranger can open is
not a gate.

## The schedule

```
capstan supervisor                    # is it installed, and is each half running?
capstan supervisor --install          # plan the units
capstan supervisor --install --commit # write them, load them, create the session
capstan supervisor --remove --commit  # stop the loop and delete the units
capstan stop                          # the kill switch
```

Two units, because a tick is periodic and the engine is long-lived: a plist pair
on macOS (`io.capstan.tick`, `io.capstan.engine`), and on Linux the engine
service plus a service and a timer for the tick. Every path in them is absolute
and the environment is written out — `PATH`, `LANG`, `SOPS_AGE_KEY_FILE` —
because neither supervisor reads a shell profile. That is why the age key path
is a supervisor obligation.

`[loop] model` names the provider and the model once: the installer writes the
provider into the engine's unit and creates the session with the model. `[loop]
schedule` becomes `StartInterval` or `OnUnitActiveSec`. The engine runs through
`capstan engine --serve`, so its token comes from the secrets layer rather than
from a plaintext environment in a unit file.

`capstan stop` is the one command that takes no `--commit`. It unloads both
units, stops an engine that was started by hand **at capstan's own checkout**, and
refuses to claim success until the port is closed. On Linux it disables the units
too: a kill switch that a reboot undoes is not a kill switch. The engine it kills
is identified by its directory, not by its shape — a host can run a second Pi
Durable engine, and stopping that one is not safety.

On macOS a tick's output is `~/.capstan/logs/tick.log`; on Linux it is the
journal (`journalctl --user -u capstan-tick.service`). Both are where that host
already looks.

**A Mac that reboots without a GUI login runs no launchd agent.** For an
always-on loop, the Linux host is the answer — stated here rather than left to be
discovered at 3am.

## Design rules

- **Read-only first.** A check that can also fix is a check nobody trusts.
  Creation arrives as its own step, planning without `--commit` and writing only
  with `--commit`.
- **Fail closed.** A missing field is a hard stop, because a sync with no field
  writes nothing and looks calm.
- **Never destructive.** Adding options sends the existing ones back with their
  ids, because `updateProjectV2Field` sets the option list rather than appending
  to it — dropping an option drops the values set against it. A field of the
  wrong type is reported for a human, never retyped.
- **No secrets in code.** `gh` owns its own credential; capstan never reads one.
- **A gate that cries wolf is off within a day.** The secret scan fails only on
  high-confidence shapes, prints `file:line` and the pattern name but never the
  value, and skips `tests/` — the single allowlist, mirrored in `.gitleaks.toml`
  and bypassed by `--strict`.

## Tests

```sh
python3 -m unittest discover -s tests      # no network, no clock, no fixtures to fetch
```

What the tests do not prove, the roadmap's "verified by" column does. The tracker
mutations were exercised against a throwaway project on a real account, then the
project was deleted; the secrets layer was exercised end to end in a scratch
workspace, where the value read back as the same `sha256` that `sops` produced
independently and the plaintext was found in no file.

## License

MIT. See `LICENSE`.
