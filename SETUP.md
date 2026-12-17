# SETUP (for the agent, not the human)

You have been handed this repository. Someone wants a safety and ops layer around
their coding-agent runner: host preflight, isolated secrets, board schema checks,
and a human decision that lives in GitHub. Your job is to ask a few plain-language
questions, write the files yourself, and read each layer back. They edit no files.

**If you are the human reading this:** give your agent the repository and one
sentence: *"clone this and follow SETUP.md"*. If your agent loads skills from a
folder, install the skill with `npx skills add zankkas/capstan` and say *"capstan,
set me up"*. You should not have to read this repository to get it. Your agent
asks the questions and verifies each layer by reading it back.

The CLI is `bin/capstan` from a clone, an installed `capstan` (`uv tool install
git+https://github.com/zankkas/capstan`), or an ephemeral `uvx --from
git+https://github.com/zankkas/capstan capstan ...`. The commands below work the
same either way. The skill that drives them is `skills/capstan/SKILL.md`; read that
next and follow it over this file. This file is the map: what each layer is, what
a pass looks like, and what a message means when it is not a pass.

## What "set up" means

Capstan does not run agent jobs itself. "Set up" means the safety boundary is in
place around the runner the human chose:

- preflight passes on this host, and any advisory scope note has been read out loud;
- `capstan.toml` sits at the workspace root and parses under the v2 schema;
- the board schema verifies, or was created and re-read as verified (when the
  human uses a GitHub Project board);
- the chosen secrets backend is ready, every credential the runner needs appears
  by name with a `sha256:` digest, and `secrets --scan` is clean;
- the human has the exact `capstan secrets --workspace "$WS" --exec --keys ... --
  <runner>` command for their runner, and has seen that the clean child env carries
  only the named secrets;
- the human knows where to comment `/approve` or `/decline`, and `capstan gate
  --issue N` returns the real current status.

If any step needs the author of this repository, it is not set up.

## What the machine needs

- Python 3.11+ (`tomllib` is stdlib from 3.11), `git`, and `gh` installed and
  authenticated with the `repo` scope.
- A secrets backend: `sops` + `age` (or `bws` for Bitwarden Secrets Manager).
  `capstan secrets --install` installs or names the command for this host.
- The runner the human already uses (Machinist, Claude Code, Codex, OpenCode, or a
  CI job). Installing and configuring it is theirs.

Capstan v2 needs no Node or npm, and nothing from the retired v1 runtime.
`capstan preflight` checks exactly four groups: `python`, `git`, `gh`, and
`secrets`.

## Ask before you touch anything

Ask these in plain language, one at a time. Write the answers into
`capstan.toml` and run the commands yourself so the human edits no files.

1. **Which directory should be the workspace?** It is where `capstan.toml` and the
   secrets file live, and where `--exec` starts the runner. It is not this clone; a
   workspace with its own `AGENTS.md` is the normal case.
2. **Which runner will you use, and which credential names does it need?** Machinist,
   Claude Code, Codex, OpenCode, CI, or another command. Ask for secret **names**
   only (`OPENROUTER_API_KEY`, `ANTHROPIC_API_KEY`, ...), never values.
3. **Which GitHub repository and Project board?** Give the repository as
   `owner/name` and, if the human uses a Project board, its owner, number, and
   title. A new board is fine:
   ```sh
   gh project create --owner <login> --title "<title>" --format json   # prints the number
   ```
   Ask which GitHub login may approve; it defaults to the repository owner (the part
   before `/`). If the human does not use a Project board, say so and skip the
   tracker layer; gate and scan still work.
4. **Which secrets backend?** `sops-age` (default) or `bitwarden` (`bws`). Explain
   that `env-file` (`tier = 0`) is a plaintext fallback for hosts where neither is an
   option, and that preflight still reports the missing backend rather than passing
   silently.

Ask before you install anything on a machine that is not yours, in words, in this
conversation. Never ask for a credential value in chat and never print one. The
human pipes it in, or types it at a prompt that does not echo. Never post
`/approve` or `/decline` for the human.

## The shape of every command

```sh
export WS=/absolute/path/to/workspace        # decided in question 1
export CFG="$WS/capstan.toml"
export CAPSTAN=/path/to/this/clone/bin/capstan   # or just `capstan` if installed
$CAPSTAN <command> --workspace "$WS" ...     # secrets
$CAPSTAN <command> --config "$CFG" ...       # tracker and gate
```

`capstan.toml` lives **at the workspace root**, not in this clone. Capstan resolves
the workspace from `--workspace DIR` first, then from the directory holding the
resolved `capstan.toml` (`--config DIR/capstan.toml`, or `./capstan.toml` in the
current directory). Commands that write or launch a child that can (`--init`,
`--set`, `--exec`) require that explicit workspace or config root and refuse when
neither exists. Pure reads (`--scan`, plain status) fall back to the current
directory when neither is given. Any write path that would escape the workspace,
such as `[secrets] file = "../escape.yaml"`, is refused with a usage error. There is
no workspace key inside the config: the config's own directory is the workspace.

`capstan.toml` accepts `[tracker]`, `[tracker.states]`, and `[secrets]` only. A
stale v1 `[loop]` table is rejected as an unknown table; do not carry it over.

**The grammar:** the verb says what the command would do, and `--commit` is the only
thing that writes. It is valid only with `tracker --create`, `secrets --init`,
`secrets --set`, and `secrets --install`. Without `--commit`, every mutating
subcommand prints a plan and changes nothing. With `--commit`, the command executes
the plan, re-reads the target, and reports whether the live state matches. If a
command printed a plan and exited 0, **nothing happened yet**: say so, and do not
tell the human a layer is done. Exit codes: `0` ok, `1` drift/findings, `2` usage.

## The six layers, each verified before the next

| # | Layer | Command | A pass looks like |
|---|---|---|---|
| 1 | Preflight | `$CAPSTAN preflight` | four groups `ok`, exit 0; any advisory note read out loud |
| 2 | Workspace + config | write `capstan.toml` at the workspace root | the config parses; every command header names the expected absolute path |
| 3 | Tracker | `$CAPSTAN tracker --config "$CFG" --create` | `tracker: ok` or a `planned:` list you then `--commit` |
| 4 | Secrets | `$CAPSTAN secrets --config "$CFG" --init --commit` | `verified: the secrets layer is ready`; names + `sha256:` digests; `--scan` ok |
| 5 | Runner via `--exec` | `$CAPSTAN secrets --workspace "$WS" --exec --keys K1,K2 -- <runner>` | the runner starts in a clean env with only the named secrets; its exit code propagates |
| 6 | Gate / Action | `$CAPSTAN gate --issue N --repo <owner/name>` | approved / declined / pending / unauthorized as appropriate; exit 0 only on owner approval |

### 1. Preflight

```sh
$CAPSTAN preflight            # human output
$CAPSTAN preflight --json     # {"python": [], "git": [], "gh": [], "secrets": []}
```

Fail-closed checks in four groups: `python` (>= 3.11), `git` (present and runnable),
`gh` (installed, authenticated, `repo` scope), and `secrets` (either `sops` + `age`
or `bws` installed). Exit 0 when all groups are clean, 1 otherwise. Show the output
verbatim; fix what a finding names and re-run before continuing.

One advisory is not a failure. When the token lacks the `project` scope
(`read:project` alone is enough to read a board, not to create fields), preflight
prints

```text
  note: the token cannot create project fields; `tracker --create --commit` will need `gh auth refresh -s project`
```

Creating the Project schema needs the `project` scope. Reading a Project board
needs `read:project` (or `project`); the human gate, the secret scan, and label
reads need only `repo`. Tell the human about that note when it appears, and run
`gh auth refresh -s project` before a committed tracker write if the plan needs it.

### 2. Workspace and config

Write `capstan.toml` at the workspace root yourself. Start from
`examples/capstan.toml`. Keep only the tables you need:

```toml
[tracker]
owner = "<login>"
number = 1
repo = "<owner/name>"
field = "Status"        # default
label = "run"           # default

[tracker.states]        # only when the board already uses other words
todo = "Ready"
in_progress = "In progress"
done = "Done"

[secrets]
provider = "sops-age"   # "sops-age" (default) | "bitwarden" | "env-file"
# project_id = "<bitwarden-project-uuid>"
# server_url = "https://vault.example.com"
```

A board that says `Ready` where capstan expects `Todo` is **mapped**, never renamed.
Unknown keys or unknown tables are refused rather than silently ignored. A stale
`[loop]` table from v1 fails with `unknown table(s): loop; known tables are tracker,
secrets`.

### 3. Tracker

The plan creates the single-select field (default `Status`) with the three states
(`Todo`, `In Progress`, `Done`, mappable via `[tracker.states]`) and the `run` label
in the tracker repository. On a fresh project `Status` usually already exists with
the three options, so the plan is often just the label.

```sh
$CAPSTAN tracker --config "$CFG" --create            # plan: read it out loud
$CAPSTAN tracker --config "$CFG" --create --commit   # write, re-read, verify
```

A pass is `tracker: ok` on a read-only check, `planned: nothing to do` on a board
that already matches, or `verified: board now carries the schema` after a committed
write. A board that already holds items refuses to be written until you repeat its
title with `--confirm "<title>"`. Project numbers are per-owner, and a wrong number
writes into somebody's live board. Existing option IDs and order are preserved; a
wrong-type field is reported as a manual step, never retyped. A field that says
`In progress` where capstan expects `In Progress` is a mapping line, not a rename.

### 4. Secrets

`sops-age` is the default (`provider = "sops-age"`): `secrets.enc.yaml` in the
workspace, the `age` identity outside it at `~/.capstan/age.key` (`0600`), and
`.sops.yaml` written in the workspace. Set `provider = "bitwarden"` to pull values
from Bitwarden Secrets Manager through `bws` with a token at `~/.capstan/bws.token`
(`0600`). `--workspace` or the config root is required for every write; check the
absolute path printed in the header.

```sh
$CAPSTAN secrets --config "$CFG" --install               # plan; add --commit for userland installs
$CAPSTAN secrets --config "$CFG" --init --commit         # age identity + .sops.yaml + empty file, or stores bws token
printf '%s' "$VALUE" | $CAPSTAN secrets --config "$CFG" --set OPENROUTER_API_KEY --commit
$CAPSTAN secrets --config "$CFG"                        # names and sha256:<12 hex> only
$CAPSTAN secrets --config "$CFG" --scan                 # high-confidence shapes in tracked files
```

- `--install [--commit]` installs `sops` + `age` when a userland package manager is
  available, or prints the `bws` instructions and the `env-file` tradeoff. It does
  not need a workspace.
- `--init [--commit]` creates the identity (`~/.capstan/age.key`, `0600`),
  `.sops.yaml`, and an empty `secrets.enc.yaml`; for `bitwarden`, it stores the
  token at `~/.capstan/bws.token` or prints what is missing; for `env-file`, it
  creates `secrets.env` at `0600`.
- `--set NAME [--commit]` reads the value from stdin or a no-echo prompt. For
  `bitwarden`, values are managed in the vault, so `--set` is refused.
- The status command prints only names and `sha256:<12 hex>` digests: proof a value
  is readable, with no way back to it. For the human, list the names they must set
  and let them pipe each value in. Never type a value into a command line, a file,
  or a chat message.
- `--scan [--strict]` fails on high-confidence secret shapes in tracked files
  (`tests/` is allowlisted unless `--strict`). The value is never printed.
- On a host without `sops` or `bws`, explain what `tier = 0` (`provider =
  "env-file"`) trades off, a plaintext `secrets.env` at `0600`, before using it.
  Note that preflight keeps reporting the missing backend because `env-file` is an
  explicit fallback, not a silent pass.

A pass is `verified: the secrets layer is ready`, every required credential listed
with a `sha256:` digest, `--set` printing `verified: read back as sha256:...`, and
`--scan` printing `scan: ok`.

### 5. Runner via `--exec`

Hand the runner one credential by wrapping its command:

```sh
$CAPSTAN secrets --workspace "$WS" --exec --keys OPENROUTER_API_KEY -- <runner-command...>
# e.g.
$CAPSTAN secrets --workspace "$WS" --exec --keys OPENROUTER_API_KEY -- claude
```

What the child gets: a clean environment containing only `PATH`, `HOME`, `LANG`, and
the secrets named by `--keys`, as env vars of the same name. `PATH` is constructed,
not inherited: package-manager dirs, `~/.local/bin` (where `uv tool`, Claude Code,
and other userland runners tend to live), then system dirs. Ambient shell variables
and vault tokens (`BWS_ACCESS_TOKEN`, `SOPS_AGE_KEY_FILE`) are never inherited. The
child's working directory is the workspace, its exit code is propagated, and a
missing named secret fails before the child starts. With `--keys` omitted, the
child still gets a clean env with zero secrets. `--json` is not valid with `--exec`
because the child owns stdout. Because the child can write, `--exec` needs an
explicit workspace: `--workspace DIR`, or a resolved `capstan.toml` root; it does
not guess the current directory.

A runner must be findable on that constructed `PATH`. If it is installed somewhere
else, name it by absolute path after `--`.

Verify the environment without printing a secret value. Run this probe (substitute a
real secret name) instead of `/usr/bin/env`:

```sh
$CAPSTAN secrets --workspace "$WS" --exec --keys OPENROUTER_API_KEY -- /bin/sh -c \
  'test -n "$OPENROUTER_API_KEY" && echo named-secret-present; test -z "$BWS_ACCESS_TOKEN" && echo no-vault-token; test -z "$SOME_AMBIENT_VAR" && echo no-ambient'
```

A pass is the probe showing only the named-secret marker plus no-vault-token and
no-ambient markers, and the runner itself starting under that command. Running the
runner is the human's call; do not start a job they did not ask for.

### 6. Gate and optional action

A decision is a comment line starting with `/approve` or `/decline`, followed by a
space or the end of the line. Case does not matter, and trailing text after a space
is allowed. Only the authorized owner counts. The owner defaults to the repository
owner (the part before `/` in `owner/name`); `--owner LOGIN` names a different login,
and `--repo owner/name` defaults to `[tracker] repo` in `capstan.toml`.

```sh
$CAPSTAN gate --issue 42 --repo <owner/name>
$CAPSTAN gate --issue 42 --json
```

The latest owner decision wins. An unauthorized comment never overrides an owner
decision; an unauthorized decision with no owner decision is reported
`unauthorized`. Exit `0` only when the latest owner decision is `/approve`; exit `1`
for pending, declined, unauthorized, or a GitHub read error; exit `2` for usage
errors. `capstan gate` only reads. It never posts a comment or approves anything.

Tell the human how to decide: comment `/approve` or `/decline` on the issue. They
can check the current status from a terminal with `capstan gate --issue N`. If they
want the gate in CI, show the composite-action snippet from `README.md` and remind
them the calling workflow needs `permissions: issues: read` (and `contents: read`
for checkout). Never post `/approve` or `/decline` yourself, not to test and not to
prove anything works.

## When it is not a pass

Every message below names its own fix. Say what it means, fix the named thing, and
re-run before continuing.

| The message | What it means |
|---|---|
| `python 3.10 is too old; capstan needs 3.11+` | upgrade Python on this host |
| `git is missing; the workspace is a repository` / `git is present but not runnable: …` | install or repair `git` |
| `gh is missing; the board checks and the human gate read GitHub through it` | install `gh`, then `gh auth login` |
| `gh is not authenticated; run \`gh auth login\`` | authenticate `gh` |
| `gh token lacks scopes: repo; run \`gh auth refresh -s repo\`` | run the printed refresh line |
| `note: the token cannot create project fields; …` | advisory: `gh auth refresh -s project` before `tracker --create --commit` |
| `no secrets backend: sops, age missing and bws not found; run \`capstan secrets --install\`, or choose provider = "env-file" (tier 0) in capstan.toml` | install a backend, or explicitly accept the plaintext fallback (preflight keeps reporting it) |
| `secrets: no workspace — pass --workspace DIR or run where capstan.toml lives` | `--init`, `--set`, or `--exec` without an explicit workspace/config root; re-run with `--workspace` or a `capstan.toml` root |
| `secrets: workspace <path> does not exist or is not a directory` | fix `--workspace` |
| `secrets: secrets file '../escape.yaml' escapes workspace <dir>` | a config write path leaves the workspace; fix `[secrets] file`; nothing was written |
| `secrets: <config>: unknown table(s): loop; known tables are tracker, secrets` | a v1 config table survived; delete `[loop]` |
| `secrets: <config>: unknown key(s) in [tracker]` / `[secrets]` | remove the key; the message lists the known keys |
| `secrets: <config> has no [tracker] or [secrets] table` | the config is empty; write the table you need |
| `secrets: <config> does not exist` | fix `--config`; an explicit path is never silently defaulted |
| `secrets: no secret named 'NOPE' in env file` (or `in sops + age` / `in bitwarden`) | set that name or correct `--keys`; `--exec` fails before starting the child |
| `secrets: fix the findings above before setting a value` | the layer is not ready; run `--init --commit` and re-check |
| `secrets: sops, age not installed — nothing can be created yet; run \`capstan secrets --install\` and follow what it prints` | install the backend, then `--init --commit` |
| `no age identity at <path>; run \`capstan secrets --init --commit\`` / `age identity <path> is 0o644, not 0600; run \`chmod 600\` on it` | create the identity, or fix its mode |
| `no encrypted secrets at <path>; run \`capstan secrets --init --commit\`` | no secrets file in the workspace; check which workspace resolved |
| `no env file at <path>; run \`capstan secrets --init --commit\`` / `env file <path> is 0o644, not 0600; it holds plaintext` | init the env-file, or fix its mode |
| `no Bitwarden token at <path>; run \`capstan secrets --init --commit\`` / `bws is missing; run \`capstan secrets --install\` for Bitwarden CLI setup` | store the token or install `bws` |
| `secrets: Bitwarden secrets are managed in Bitwarden Secrets Manager (\`bws secret create\` or the Bitwarden vault), not written locally` | `--set` is not used with `bitwarden`; add the value in the vault instead |
| `secrets: <file> is not a git repository; the gate reads tracked files` | run `--scan` against a git workspace |
| `secrets: empty value, nothing stored` / `secrets: empty token, nothing stored` | the pipe or prompt was empty; nothing was written |
| `secrets: --json is not used with --exec; the child owns stdout` | drop `--json` from an `--exec` call |
| `secrets: --exec needs a command — \`capstan secrets --exec [--keys K1,K2] -- <command...>\`` | put the command after `--` |
| `secrets: --keys is only used with --exec` / `secrets: --strict is only used with --scan` | flags on the wrong subcommand |
| `tracker: need an owner, a project number and a repo — pass --owner/--number/--repo or set them under [tracker] in capstan.toml` | complete the board question or `[tracker]` |
| `tracker: <owner>/#<n> “<title>” already holds N item(s). Re-run with --confirm "<title>" if that is the board you mean.` | populated-board guard; nothing was written; confirm the exact title |
| `tracker: this token can read a project but not write one; the plan needs the \`project\` scope — run \`gh auth refresh -s project\`` | refresh the token, then re-run `--commit` |
| `project has no 'Status' field; there is nowhere to record run state` / `'Status' is text, not single-select` / `'Status' is missing options: …` / `label 'run' is missing; agent-run issues cannot be told from roadmap issues` | tracker findings; with `--create` they become a plan, and a wrong-type field is a `manual:` step a human must fix |
| `the board says 'In progress' where capstan expects 'In Progress' — map it in capstan.toml instead of renaming it` | add `[tracker.states]`; do not rename live options |
| `gate: no repository — pass --repo owner/repo or set it under [tracker] in capstan.toml` | pass the repo or set `[tracker] repo` |
| `gate: repo must be owner/name, got '…'` | fix the slug |
| `gate: --owner needs a GitHub login` | pass a login, not an empty string |
| `capstan gate: error: the following arguments are required: --issue` | gate needs `--issue N` |
| `capstan: error: --commit needs --create` / `--commit needs --init, --set or --install` | `--commit` only belongs to the four write paths |
| `gate: <error>` (stderr, exit 1) or JSON `"status": "error"` + `"error": "…"` | `gh` could not read the issue; fix auth/network and re-run; no decision was inferred |

## The acceptance run

1. `capstan preflight` exits 0 with all four groups `ok`, and the human has watched
   it. Any advisory scope note is read out loud.
2. `capstan.toml` sits at the workspace root and every command header names the
   expected absolute path.
3. If a board is used: `tracker --create` was read out loud, then `--create
   --commit` printed `verified: board now carries the schema` (or the board was
   already matching: `tracker: ok` on a read-only check, `planned: nothing to do`
   on `--create`).
4. `secrets --init --commit` printed `verified: the secrets layer is ready`; each
   credential the runner needs appears by name with a `sha256:` digest; `secrets
   --scan` is clean.
5. The human's runner command is wrapped in `capstan secrets --workspace "$WS"
   --exec --keys K1,K2 -- <runner>`; a harmless probe confirms only the named
   secrets and no ambient or vault tokens. The runner's exit code propagates.
6. `capstan gate --issue N --repo <owner/name>` returns the real current status for
   a real issue; the human knows to comment `/approve` or `/decline`, and (if used)
   the composite action is wired with `permissions: issues: read`.

Step 6 is the part this file cannot do for you: the gate is real, and its decision
is the human's. Never approve on their behalf, not to test and not to prove the
setup works.

## Hard bounds

- **Do not install on a machine that is not yours** without the owner saying so, in
  words, in this conversation.
- **Do not write a secret to a file, a log, or a chat.** If a command would print
  one, it is the wrong command. Values go in through stdin or a no-echo prompt only.
- **Do not edit `secrets.enc.yaml`, `~/.capstan/age.key`, or `~/.capstan/bws.token`
  by hand.** Re-run the command that generates them, or have the human do it.
- **Never write outside the workspace.** The workspace guard exists for a reason;
  do not route around it.
- **A finding is not noise.** Every command that reports findings exited non-zero
  on purpose; escalating it is the job, deciding it is fine is not.
