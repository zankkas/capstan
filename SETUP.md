# SETUP (for the agent, not the human)

You have been handed this repository. Someone wants an agent loop that runs on
their own repositories, parks anything irreversible for their approval, and can be
stopped with one command.

**If you are the human reading this:** give your agent the repository and one
sentence: *"clone this and follow SETUP.md"*. If your agent loads skills from a
folder, add `skills/capstan/` to it and say *"capstan, set me up"*. They should not have to read this repository to get it.
You read it; they answer four questions and watch.

The installer is `bin/capstan`. The skill that drives it is
`skills/capstan/SKILL.md`; read that next, and follow it rather than this file.
This file is the map: what each layer is, what a pass looks like, and what the
messages mean when they are not a pass.

## What "installed" means

One job runs end to end on the human's own repository and parks for approval.
They approve it; it completes; the board says so. `capstan stop` then stops both
the schedule and the engine. If any step needs the author of this repository, it
is not installed.

## What the machine needs

macOS or Linux, and these binaries: `git`, `python3` 3.11+, `gh` authenticated,
`node` 22.19+ with `npm` (the engine's floor, from its `package.json`), and for
tier 1 `sops` with `age` and `age-keygen`. On Ubuntu 26.10 `age` is packaged and
`sops` is not: take the release binary from
`github.com/getsops/sops/releases` (`sops-<version>.linux.<arch>`) and install it
on `PATH`. `preflight` checks the host layers; the
rest announce themselves at theirs, with the command for this host. On Linux the
schedule needs a user systemd session: `systemctl --user`, and `loginctl
enable-linger` if nothing is logged in.

## Ask before you touch anything

Four answers, no more. Ask them in plain language, one at a time, and write them
into `capstan.toml` yourself so the human edits no files.

1. **Which directory should hold the workspace?** The engine's session runs
   there, the secrets file lives there, and `capstan.toml` lives there. It is not
   this checkout; a workspace with its own `AGENTS.md` is the normal case.
2. **Which repositories should the loop watch?** `owner/name`, one or more, and
   they must be the human's. The loop reads their issues, pull requests and CI
   status. It opens its mirror issues in the **tracker repository** (question 3),
   not in each watched one, so a wake cannot create an issue in somebody else's
   repo.
3. **Which board?** A Project number and its title. A new one is fine and has the
   three states capstan wants:

   ```sh
   gh project create --owner <login> --title "<title>" --format json   # prints the number
   ```

   A board with its own words declares a mapping instead of being renamed (below).
4. **Which model, and which provider?** `openrouter`, `opencode-go`, or `faux`.
   `faux/echo` is a deterministic local model: the right choice for proving the
   loop, useless for real work. The key is a name in the secrets layer, never a
   value in this conversation.

Never ask for a credential value in chat and never print one. The human pipes it
in, or types it at a prompt that does not echo.

## The shape of every command

```sh
export WS=/absolute/path/to/workspace        # decided in question 1
export CFG="$WS/capstan.toml"
bin/capstan <layer> --config "$CFG" ...      # run from the clone
```

`capstan.toml` lives **in the workspace**, not in this clone, because a unit has
no working directory: the engine and the tick are both told the absolute path.
Writing it into the clone and running from there is the single most common way to
get a silent default: the schema loads, the secrets layer is empty, and nothing
says so.

Nothing is written without `--commit`: the verb plans, `--commit` writes, and
every write reads its target back and says whether it now matches. `capstan stop`
takes no `--commit` flag (only optional `--config`, `--port`, or `--directory`).

## The eight layers, each verified before the next

| # | Layer | Command | A pass looks like |
|---|---|---|---|
| 1 | Preflight | `bin/capstan preflight` | six groups, each `ok`, exit 0 |
| 2 | Workspace | manual (below) | the workspace's own doctor prints `no drift found` |
| 3 | Tracker | `bin/capstan tracker --config "$CFG" --create` | `planned: nothing to do`, or a plan you then `--commit` |
| 4 | Secrets | `bin/capstan secrets --config "$CFG" --workspace "$WS" --init --commit` | `verified: the secrets layer is ready` |
| 5 | Engine | `bin/capstan engine --install --commit` | `verified: the engine is at the pinned tree` |
| 6 | Glue | `bin/capstan loop --config "$CFG" --tick` | the candidate it would wake, `dry run, nothing written` |
| 7 | Supervisor | `bin/capstan supervisor --config "$CFG" --install --commit` | `verified: the engine answers and the schedule is loaded` |
| 8 | Kill switch | `bin/capstan stop --config "$CFG"` | `stopped: no capstan units are loaded and nothing answers on the port` |

**1. Preflight.** Platform, supervisor, python 3.11+, git, `gh` authentication
and scopes, disk. It fails closed with the fix in the message. Two scope facts:
`repo` is required, `read:project` is enough to read a board, and creating a
board's schema needs `project` (`gh auth refresh -s project`).

**2. Workspace.** Capstan has no command for this layer, because it installs
someone else's workspace rather than owning one. If the workspace is a Plim
checkout, follow its `SETUP.md`: clone it, run its onboarding skill, then
`python3 scripts/doctor.py` until it prints `no drift found`. If it is a plain
directory, point `[loop] workspace` at it and move on; capstan depends only on the
directory existing and being where the agent should work. A workspace that is a
git repository gives the run its history (the gather phase reads it, and in a
plain directory it reports "not a git repository" and carries on.

**3. Tracker.** The plan creates the `Status` single-select and the `run` label
when they are missing. On a fresh project `Status` already exists with the three
states capstan wants, so the usual plan is one step: the label.

```sh
bin/capstan tracker --config "$CFG" --create            # plan
bin/capstan tracker --config "$CFG" --create --commit   # write, re-read, verify
```

A board that already holds items refuses to be written until you repeat its title
with `--confirm "<title>"` (project numbers are per-owner, and a wrong number
writes into somebody's live board. A board that says `Ready` where capstan says
`Todo` is mapped, not renamed:

```toml
[tracker]
owner = "<login>"
number = <n>
repo = "<owner/name>"      # labels and mirror issues live here

[tracker.states]
todo = "Ready"
in_progress = "In progress"
done = "Done"
```

**4. Secrets.** `sops + age` is the default (`provider = "sops-age"`), or set `provider = "bitwarden"` to pull secrets from Bitwarden Secrets Manager (`bws`). Pass `--workspace "$WS"`: the command writes the secrets file **where it runs**, and the loop reads it from the workspace. Check the absolute path printed in the header.

```sh
bin/capstan secrets --config "$CFG" --workspace "$WS" --install          # brew runs; apt/pacman or bws hints are printed
bin/capstan secrets --config "$CFG" --workspace "$WS" --init --commit    # creates 0600 age key + .sops.yaml, or 0600 bws token
printf '%s' "$VALUE" | bin/capstan secrets --config "$CFG" --workspace "$WS" --set DPI_TOKEN --commit
printf '%s' "$VALUE" | bin/capstan secrets --config "$CFG" --workspace "$WS" --set OPENROUTER_API_KEY --commit
bin/capstan secrets --config "$CFG" --workspace "$WS"                    # every name, and sha256 of each value
bin/capstan secrets --config "$CFG" --workspace "$WS" --scan             # high-confidence shapes in tracked files
```

`DPI_TOKEN` is the engine's own token and is required: the engine refuses to
start with a token shorter than 32 characters, so make it a long random string
rather than a word. `OPENROUTER_API_KEY` is the provider key
(`OPENCODE_API_KEY` for `opencode-go`); note that `judge = "model"` always reads
`OPENROUTER_API_KEY`. A read prints `sha256:<12 hex>` as proof the value is readable,
with no way back to it. For `sops-age`, the identity lives outside the workspace
at `~/.capstan/age.key` (`[secrets] key`) and `secrets.enc.yaml` can be committed;
for `bitwarden`, store your machine-account token at `~/.capstan/bws.token`
(`0600`) and manage secret values inside Bitwarden. Tier 0 (`tier = 0` or
`provider = "env-file"`) uses a plaintext `secrets.env` at `0600` when neither
`sops` nor `bws` is an option.

**5. Engine.** Pi Durable at a pinned commit, plus capstan's six-patch series.
Needs `node` and `npm`, and takes minutes.

```sh
bin/capstan engine --install --commit    # clone, pin, patch, install deps
bin/capstan engine --suite               # type check and tests, faux model, no network
bin/capstan engine                       # is this checkout the one capstan recognises?
```

**If you move the engine, move it in both places.** `engine` and `supervisor` both
take `--directory`, and the supervisor's units are only as good as the checkout it
was told about: run `supervisor --install` without `--directory` after installing
the engine somewhere else and the units will happily run the *default* checkout,
if one exists. The install prints the engine directory it is about to use; read
that line.

The check is a trust boundary: a checkout whose tree does not match the pinned
one is reported, not run. Two things that look like mistakes and are not: an
existing checkout is never overwritten, and `--directory` must not point at
`<clone>/engine` (that path is this repository's patch series, not a checkout).
The default is `~/.capstan/engine`, and a relative `--directory` is resolved to an
absolute path before anything runs.

**6. Glue.** The watcher, judge and wake.

```toml
[loop]
workspace = "/absolute/path/to/workspace"
state = "~/.capstan/loop"       # the ledger; the scheduler and your shell read this key
repos = ["<owner/name>"]
schedule = "every 15 minutes"   # stored; the supervisor renders it
budget = 0.05                   # the most one tick may spend deciding
judge = "rules"                 # rules | model | external
job = "release-check"           # the engine job a wake starts
engine = "http://127.0.0.1:4780"
session = "capstan"
model = "faux/echo"             # or openrouter/<model-id>; the supervisor needs it
```

```sh
bin/capstan loop --config "$CFG"                    # is it wired? reads only
bin/capstan loop --config "$CFG" --tick             # what is new (writes nothing)
bin/capstan loop --config "$CFG" --tick --commit    # judge, wake, mirror
bin/capstan loop --config "$CFG" --sync --commit    # catch the board up with the runs
```

A committed tick creates the loop's session if it is missing, so a wake works
before the supervisor exists. `loop` prints the ledger it is using: that one line
is how you find out that two commands disagree about it. `judge = "rules"` is the default and it is not a
rubber stamp: to wake, an issue must be at least 80 characters and carry
`## Files` and `## Rollback` sections, so the run knows what it touches and how to
undo it. An issue that does not is escalated, not woken. Every candidate carries a
key that cannot double-fire; an unreachable engine blocks the wake instead of
consuming the candidate, and a candidate blocked that way is tried again next
tick.

**The gate.** A wake is one thing; finishing it is another. When the run reaches
work that cannot be undone, the engine holds it and the mirror says **Needs you**.
The decision is made on that issue (comment `/approve` or `/decline`) or from
the terminal:

```sh
bin/capstan gate --config "$CFG"                     # what is parked, with its task number
bin/capstan gate --config "$CFG" --approve 12 --commit
```

The next `--tick` or `--sync` reads the newest decision comment and sends it to
the engine once. Only the board owner's comment counts.

**7. Supervisor.** launchd on macOS, systemd on Linux. It needs `[loop] model`
and an installed engine, and it refuses to install without either.

```sh
bin/capstan supervisor --config "$CFG" --install                # plan: the unit files and commands
bin/capstan supervisor --config "$CFG" --install --commit       # write, load, wait, create the session
bin/capstan supervisor --config "$CFG"                          # is each half running?
```

`--state-dir` (default `~/.capstan`) decides where the logs and the engine's data
go, and it is resolved to an absolute path. The **ledger is not there**: it is
`[loop] state`, read by the unit and by a hand-run `loop` alike. Two ledgers means
two wakes for one issue, which is the quietest way to burn a budget. A pass is not "the files exist": the
install waits for the engine to answer on its port, creates the loop's session,
and reads the port again afterwards. An engine that answered once and then died is
a failure with its own error attached, not a footnote. Then it fires on its own:
immediately on macOS (`RunAtLoad`), about two minutes later on Linux
(`OnActiveSec`), and once per `[loop] schedule` after that. Read where that host
already looks (`<state-dir>/logs/tick.log` on macOS, `journalctl --user -u
capstan-tick.service` on Linux) rather than assuming it ran.

**8. Kill switch.**

```sh
bin/capstan stop --config "$CFG"                 # no flag, by design
bin/capstan supervisor --config "$CFG" --remove --commit
```

`stop` unloads both units, stops an engine started by hand **at capstan's own
checkout**, and refuses to claim success until the port is closed. An engine
somewhere else on the host is not touched. On Linux it disables the units as well,
because a kill switch a reboot undoes is not one.

## When it is not a pass

| The message | What it means |
|---|---|
| `gh is missing` / `gh is not installed` | install it, then `gh auth login` |
| `gh token lacks scopes: repo` | run the `gh auth refresh` line it prints |
| `the token cannot create project fields` | `gh auth refresh -s project`; reading is unaffected |
| `already holds N item(s) … --confirm "<title>"` | say which board you mean; nothing was written |
| `'Status' is text, not single-select` | a human decides; capstan will not retype a live field |
| `sops is missing` / `no age identity` | `secrets --install`, then `--init --commit` |
| `Unable to locate package sops` | this distro does not package it; take the release binary |
| `no encrypted secrets at …` | the secrets were written somewhere else: pass `--workspace` |
| `the series and the pin disagree` | the checkout is not the pinned one; install into a clean directory |
| `the engine is not answering at …` | start it (`supervisor --install --commit`) before a committed tick |
| `the engine has no session` | set `[loop] model`; a committed tick then creates it |
| `Unknown model openrouter/…` | the engine validates against its catalogue (`GET /v1/device/models`); use one of those ids, or `faux/echo` |
| `DPI_TOKEN is missing or shorter than 32 characters` | the token is a word, not a key; `secrets --set` again |
| `the engine did not answer on port N` | read the line after it; it is the engine's last error |
| `port 4780 is still listening` | something else holds it (and a port that accepts a connection is not an engine; pick another port) |
| `engine unit` crash loop | the unit points at a directory that is not the pinned checkout |
| `FileNotFoundError: gh` in the tick log | the unit's `PATH` lacks `gh`; re-run the install from a shell where `gh` resolves |
| `ignored a /approve … from '<login>'` | the decision has to come from the board's owner; nothing was sent |
| two runs for one issue | the ledger is in two places: check `[loop] state` against the ledger line `loop` prints |
| `waiting: run #N is not visible from the engine` | the ledger remembers a run from a previous engine; give each install its own `[loop] state` |

## The acceptance run

1. Preflight passes, and the human has watched each layer print `ok`.
2. The engine is loaded and answers. `bin/capstan supervisor --config "$CFG"` has
   no findings.
3. On the human's repository, an issue exists that cites its own files and
   rollback. `loop --tick --commit` wakes it and opens a mirror issue carrying the
   `run` label, at In Progress.
4. The run reaches its approval gate: the mirror reads **Needs you**.
5. The human decides: `/approve` on the mirror, or `gate --approve <task> --commit`.
   The run completes.
6. `loop --sync --commit` moves the mirror to Done and closes it, and the next
   tick judges nothing.
7. `capstan stop` stops the schedule and the engine; `supervisor` then finds
   nothing running.

Steps 4 and 5 are the part this file cannot do for you: the gate is real, and its
decision is the human's. Never approve on their behalf, not to test and not to
prove the loop works.

## Hard bounds

- **Do not install on a machine that is not yours** without the owner saying so,
  in words, in this conversation.
- **Do not edit generated unit files by hand.** Re-run the install; the plan is
  the source.
- **Never write a secret to a file, a log or a chat.** If a command would print
  one, it is the wrong command.
