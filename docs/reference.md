# Capstan Reference

Complete reference for the capstan v2 CLI, configuration schema, workspace guard,
secrets isolation, tracker checks, human gate, composite action, and verification
commands. For the overview and quickstart, start with
[`README.md`](../README.md); for the agent-facing setup map, see
[`SETUP.md`](../SETUP.md); for why the runtime was retired, see
[`ADR-0001`](ADR-0001-runner-agnostic-pivot.md).

capstan v2 is a runner-agnostic safety and ops layer: it does not execute agent
runs, own a scheduler, or install a runner. It has seven commands and zero
third-party Python dependencies.

## CLI surface and grammar

```text
capstan preflight [--json]
capstan secrets [--workspace DIR] [--config capstan.toml] [--init | --set NAME | --scan | --install | --exec --keys K1,K2] [--strict] [--commit] [--json] [-- CMD...]
capstan tracker [--owner LOGIN] [--number N] [--repo OWNER/NAME] [--config capstan.toml] [--create] [--commit] [--confirm TITLE] [--json]
capstan gate --issue N [--repo OWNER/NAME] [--owner LOGIN] [--config capstan.toml] [--json]
capstan check [--workspace DIR] [--config capstan.toml] [--base REF] [--json]
capstan diff-guard [--workspace DIR] [--config capstan.toml] [--base REF] [--issue N] [--repo OWNER/NAME] [--owner LOGIN] [--json]
capstan receipt [--workspace DIR] [--config capstan.toml] [--base REF] [--issue N] [--repo OWNER/NAME] [--owner LOGIN] [--out PATH] [--json]
```

Only these seven commands exist. `--help` works on every command and subcommand.

**Dry-run grammar.** `--commit` is the only thing that writes. Without it, every
mutating subcommand prints a plan and changes nothing. `--commit` is valid only
with:

- `tracker --create`
- `secrets --init`
- `secrets --set`
- `secrets --install`

Any other `--commit` is an argparse usage error (exit `2`):

```text
capstan: error: --commit needs --create
capstan: error: --commit needs --init, --set or --install
```

With `--commit`, the command executes the plan, re-reads the target, and reports
whether the live state matches. Running a committed write on a target that already
matches does nothing and says so.

**Exit codes.** `0` ok; `1` drift, findings, conflict/high-risk diff, pending/declined/
unauthorized gate, or a GitHub read error; `2` usage error (bad flags, bad config,
missing workspace, malformed repo, missing required arguments, refused writes, or
an unresolvable git base).

**JSON.** `--json` is accepted by `preflight`, `secrets`, `tracker`, `gate`, `check`,
`diff-guard`, and `receipt`. `--json` is not valid with `secrets --exec` (the child
owns stdout). Shapes are listed per command below. `receipt` always prints JSON;
`--json` is accepted there as a compatibility no-op.

## preflight

```sh
capstan preflight [--json]
```

Fail-closed host checks in exactly four groups:

| Group | Passes when | Finding when not |
|---|---|---|
| `python` | Python ≥ 3.11 | `python 3.10 is too old; capstan needs 3.11+` |
| `git` | `git` on `PATH` and `git --version` exits 0 | `git is missing; the workspace is a repository` or `git is present but not runnable: <output>` |
| `gh` | `gh` present, `gh auth status` exits 0, token scopes include `repo` | `gh is missing; the board checks and the human gate read GitHub through it`, `gh is not authenticated; run \`gh auth login\``, or `gh token lacks scopes: repo; run \`gh auth refresh -s repo\`` |
| `secrets` | `sops` + `age` are installed, or `bws` is installed | `no secrets backend: <missing tools> missing and bws not found; run \`capstan secrets --install\`, or choose provider = "env-file" (tier 0) in capstan.toml` |

There are no platform, scheduler, daemon, Node, or disk checks.

Human output:

```text
capstan preflight
  python: ok
  git: ok
  gh: ok
  secrets: ok
```

`--json` prints the groups as arrays of findings:

```json
{
 "python": [],
 "git": [],
 "gh": [],
 "secrets": []
}
```

Exit `0` when all four groups are clean, `1` otherwise.

**Advisory scope note.** When `gh` is clean but the token lacks the `project`
scope (even if `read:project` is also missing), human output includes a
non-failing note:

```text
  note: the token cannot create project fields; `tracker --create --commit` will need `gh auth refresh -s project`
```

The human gate, the secret scan, and label reads need only `repo`. Reading a
Project board needs `read:project` (or `project`); `read:project` alone cannot
write, so `tracker --create --commit` needs the `project` scope. Nothing is
advised when `gh` itself has a finding.

## secrets

```sh
capstan secrets [--workspace DIR] [--config capstan.toml] \
  [--init | --set NAME | --scan | --install | --exec --keys K1,K2] \
  [--strict] [--commit] [--json] [-- CMD...]
```

The action flags (`--init`, `--set NAME`, `--scan`, `--install`, `--exec`) are
mutually exclusive; with none, the command prints the current names and digests.
`--install` runs regardless of workspace. Everything else resolves a workspace
first.

### Workspace resolution and guard

Order of resolution:

1. `--workspace DIR` — must exist and be a directory, else
   `secrets: workspace <path> does not exist or is not a directory` (exit `2`).
   It is resolved to an absolute path.
2. The root of the resolved config file: the directory of `--config <path>` (which
   must exist), else of `./capstan.toml` when present. This root is the workspace.
3. The current directory — only for pure reads (`--scan`, plain status). If no
   config file was resolved, there is no config root.

**Explicit-workspace rule.** `--init`, `--set`, and `--exec` write, or launch a
child that can, so they require resolution step 1 or 2. If neither exists:

```text
secrets: no workspace — pass --workspace DIR or run where capstan.toml lives
```

and exit `2`, nothing written. `--scan` and a plain status read fall back to the
current directory. `--install` needs no workspace.

**Escape guard.** For `sops-age`, the configured `[secrets] file` must resolve
inside the workspace; for example `file = "../escape.yaml"` is refused before
anything is read or written:

```text
secrets: secrets file '../escape.yaml' escapes workspace <workspace>
```

exit `2`. `env-file` is fixed to `secrets.env` inside the workspace. `bitwarden`
writes no workspace file (its token lives at `token_file`).

There is no workspace key in `capstan.toml`: the config's own directory is the
workspace.

### Status and read-back

With no action flag, the command prints a header naming the adapter and the actual
file it reads, then either the readiness findings or every secret by name with a
digest:

```text
capstan secrets — sops + age · /abs/workspace/secrets.enc.yaml
  secrets: 1 readable
    - OPENROUTER_API_KEY  sha256:1a2b3c4d5e6f
```

The digest is `sha256:` followed by the first 12 hex characters of the SHA-256 of
the UTF-8 value. It is proof a value is readable, with no way back to the value;
values are never printed. If no names are stored: `secrets: none stored yet`.
If the layer is not ready, findings are printed (foundation messages under
[Adapters](#adapters)) and the exit code is `1`. The header and findings still
appear before `--init`/`--set` run.

JSON:

```json
{"adapter": "sops + age", "secrets": {"OPENROUTER_API_KEY": "sha256:1a2b3c4d5e6f"}}
```

or, when the layer has findings, `{"adapter": "<name>", "findings": ["..."]}`.
Adapter names are `sops + age`, `env file`, and `bitwarden`.

### `--init`

```sh
capstan secrets --workspace . --init            # plan only
capstan secrets --workspace . --init --commit   # create, then verify
```

Creates what is missing; never replaces an existing artefact.

- **`sops-age`:** if `sops`, `age`, or `age-keygen` is missing →
  `secrets: <tools> not installed — nothing can be created yet; run \`capstan secrets --install\` and follow what it prints` (exit `1`). Otherwise the plan may include: create the age identity at `[secrets] key` (default `~/.capstan/age.key`, `0600`), write `.sops.yaml` in the workspace, create an empty encrypted `secrets.enc.yaml` at `[secrets] file`. On commit: an existing identity or config or secrets file is left alone; `.sops.yaml` gets a `creation_rules` entry for the target path with the identity's public recipient; the empty encrypted file starts as `{}` and is mode `0644` (committable).
- **`env-file`:** creates `secrets.env` at `0600` (`# plaintext at 0600 — tier 1 is sops + age` + newline) when missing.
- **`bitwarden`:** if `bws` is missing →
  `secrets: bws not installed — run \`capstan secrets --install\` first` (exit `1`). If the token file is missing or empty, the plan is `store Bitwarden access token at <token_file> (0600)`; `--commit` reads the token from stdin or a no-echo prompt (`Bitwarden access token: `), rejects an empty token (`secrets: empty token, nothing stored`, exit `2`), and writes it at `0600` + newline. With `--json` and a TTY, `secrets: --json needs the token on stdin` (exit `2`).

Dry run: `planned: N change(s) — dry run, nothing written; add --commit to apply`
with a numbered list, exit `0`; or `planned: nothing to do` when nothing is
missing. On commit: each artefact prints `created: ...`, then the layer is re-read
and prints `verified: the secrets layer is ready` (or `verified: still not ready`
plus findings, exit `1`).

`--json` prints the plan object:

```json
{"plan": ["create secrets.env at 0600"], "committed": false}
```

A committed `--init` then prints its `created:` / `verified:` lines after the JSON
object.

### `--set NAME`

```sh
printf '%s' "$VALUE" | capstan secrets --config capstan.toml --set OPENROUTER_API_KEY --commit
```

Stores one named secret. The value is read from stdin when piped, or from a
no-echo prompt (`<NAME>: `) when stdin is a TTY; it is never taken from a flag or
printed.

- With `provider = "bitwarden"`:
  `secrets: Bitwarden secrets are managed in Bitwarden Secrets Manager (\`bws secret create\` or the Bitwarden vault), not written locally` (exit `2`). Values are managed in the vault.
- If the layer already has readiness findings:
  `secrets: fix the findings above before setting a value` (exit `1`).
- Without `--commit`: `planned: set '<NAME>' — dry run, nothing written; add --commit to store it` (exit `0`).
- Names cannot contain `=`, newlines, or null bytes:
  `secrets: secret name cannot contain '=', newlines, or null bytes` (exit `2`).
- An empty value: `secrets: empty value, nothing stored` (exit `2`).
- `--json` with a TTY: `secrets: --json needs the value on stdin` (exit `2`).
- `env-file` cannot store multiline values:
  `secrets: tier 0 secrets.env cannot store multiline values` (exit `2`).
- `sops-age` decrypts the current values, sets the name, re-encrypts, and replaces the file atomically. `env-file` replaces only that `NAME=` line atomically at `0600`.

Success prints:

```text
    stored: OPENROUTER_API_KEY
  verified: read back as sha256:1a2b3c4d5e6f
```

and exits `0` if the name is readable afterwards. JSON:

```json
{"set": "OPENROUTER_API_KEY", "secrets": {"OPENROUTER_API_KEY": "sha256:1a2b3c4d5e6f"}}
```

### `--scan`

```sh
capstan secrets --workspace . --scan            # tests/ allowlisted
capstan secrets --workspace . --scan --strict   # scan tests/ too
```

Reads the workspace's tracked files with `git ls-files -z`. If the workspace is
not a git repository:

```text
secrets: <workspace> is not a git repository; the gate reads tracked files
```

(exit `2`). Files larger than 2,000,000 bytes are skipped. The `tests/` prefix is
allowlisted unless `--strict` is passed (`.gitleaks.toml` carries the same
allowlist). A finding is `file:line looks like a <label>`; the matched value is
never printed. High-confidence shapes only:

- GitHub token (`ghp_`, `gho_`, `ghu_`, `ghs_`, `ghr_`)
- GitHub fine-grained token (`github_pat_`)
- AWS access key (`AKIA...`)
- private key block (`-----BEGIN ... PRIVATE KEY-----`)
- age identity (`AGE-SECRET-KEY-1...`)
- Slack token (`xoxb-`, `xoxp-`, `xoxa-`, `xoxr-`, `xoxs-`)
- OpenAI / OpenRouter key (`sk-...`, `sk-proj-...`, `sk-svcacct-...`, `sk-or-v1-...`)
- Anthropic key (`sk-ant-...`)
- Stripe live key (`sk_live_...`)
- Bitwarden secret (`0.<uuid>.<secret>`)

Output:

```text
capstan secrets --scan — /abs/workspace
  scan: ok
```

or

```text
capstan secrets --scan — /abs/workspace
  scan: 1 finding(s); values are never printed
    - notes/leak.txt:3 looks like a github token
```

Exit `0` when clean, `1` on findings. JSON: `{"scan": ["notes/leak.txt:3 looks like a github token"]}`,
with the same exit codes.

### `--install`

```sh
capstan secrets --config capstan.toml --install           # plan / already present
capstan secrets --config capstan.toml --install --commit  # run a userland installer
```

Needs no workspace. Provider is read from `capstan.toml` (default `sops-age`).

- **`sops-age`:** if `sops` and `age` are both present: `install: sops and age are already present` (exit `0`). Otherwise the missing tools are installed through the first package manager found:
  - `brew` → `brew install <missing>`; runs on `--commit` (dry run prints `planned: would run \`brew install ...\` — dry run, nothing installed; add --commit`).
  - `apt-get` → prints `install: this host needs root — run it yourself:\n    sudo apt-get install -y <missing>` and exits `1` (never runs `sudo`).
  - `pacman` → prints `install: this host needs root — run it yourself:\n    sudo pacman -S --noconfirm <missing>` and exits `1`.
  - none → `install: no package manager capstan recognises; install <missing> with whatever this host uses, or choose provider = "env-file" (tier 0) in capstan.toml` (exit `1`).
- **`bitwarden`:** if `bws` is present: `install: bws is already present` (exit `0`). Else with `brew` → `brew install bitwarden/tap/bws` (dry run / `--commit` as above); without `brew` → prints `install: install the Bitwarden Secrets Manager CLI (\`bws\`) from https://github.com/bitwarden/sdk-sm/releases and put it on PATH` and exits `1`.

A `--commit` install exits `0` only when the installer exits `0`; otherwise `1`.
`--json` does not change `--install` output.

### `--exec`: handing a runner one credential

```sh
capstan secrets --workspace . --exec --keys OPENROUTER_API_KEY -- claude
capstan secrets --workspace . --exec -- /path/to/runner              # zero secrets, still clean
```

`--exec` runs any command with a clean environment and propagates its exit code.

**Workspace.** `--exec` requires `--workspace DIR` or a resolved `capstan.toml`
root; it does not fall back to the current directory. The child's working
directory is that workspace. A child can write, so a guessed directory is not
good enough.

**Environment contract.** The child receives only:

- `PATH` — constructed, not inherited: `~/.local/bin` (where `uv tool`, Claude Code, and other userland runners tend to live) is inserted between the package-manager and system dirs. On macOS: `/opt/homebrew/bin:<HOME>/.local/bin:/usr/local/bin:/usr/bin:/bin`; elsewhere: `/usr/local/bin:<HOME>/.local/bin:/usr/bin:/bin`. A runner installed outside that path must be named by absolute path after `--`;
- `HOME` — the current user's home directory;
- `LANG` — the caller's `LANG`, or `en_US.UTF-8` if unset;
- exactly the secrets named by `--keys`, as environment variables of the same name.

Nothing else is inherited. Ambient shell variables are absent, and vault tokens
(`BWS_ACCESS_TOKEN`, `SOPS_AGE_KEY_FILE`) are never passed into the child. (A
shell the child starts may add its own `PWD`, `SHLVL`, and `_`; the exec
environment passed to the child contains only the items above.)

**Keys.** `--keys K1,K2` is a comma-separated list of secret names, injected under
the same env-var names. Each must match `[A-Za-z_][A-Za-z0-9_]*`; anything else is
`secrets: '<name>' is not a valid environment variable name` (exit `2`). Duplicates
are collapsed. With `--keys` omitted, the child still gets a clean env with zero
secrets.

**Before spawn.** When keys are named, adapter readiness is checked first; any
finding prints the findings and exits `1` without starting the child. Then each
named secret is read; a missing one fails before the child starts:

```text
secrets: no secret named 'MISSING_KEY' in sops + age
```

(adapter name as in status; exit `1`).

**Child behavior.** Stdio is inherited (the child writes to the terminal or the
job log; stdout is not parsed). The child's exit code is propagated; a process
terminated by a signal returns `1`. There is no timeout.

**Flags.** `--json` is refused: `secrets: --json is not used with --exec; the child owns stdout` (exit `2`).
`--keys` without `--exec`: `secrets: --keys is only used with --exec` (exit `2`).
No command after `--`:
`secrets: --exec needs a command — \`capstan secrets --exec [--keys K1,K2] -- <command...>\``
(exit `2`).

**Not a sandbox.** `--exec` isolates the environment, not the filesystem: the child
runs as the same user, with that user's filesystem access, in the workspace. Use a
container or VM for untrusted code.

### Adapters

Selected by `[secrets] provider` (default `sops-age`; `tier = 0` selects
`env-file`). All three sit behind the same adapter interface and are registered by
provider name (`register_adapter`), so additional backends can plug in.

| Provider | Files and credentials | Readiness findings |
|---|---|---|
| `sops-age` (default) | Ciphertext at `<workspace>/<secrets file>` (default `secrets.enc.yaml`); `age` identity at `[secrets] key` (default `~/.capstan/age.key`, `0600`); `.sops.yaml` in the workspace for the creation rule. | `<tool> is missing; \`capstan secrets --install\` names the command for this host`; `no age identity at <path>; run \`capstan secrets --init --commit\``; `age identity <path> is 0o644, not 0600; run \`chmod 600\` on it`; `no encrypted secrets at <path>; run \`capstan secrets --init --commit\`` |
| `bitwarden` | Values stay in Bitwarden Secrets Manager; fetched through `bws` using a machine-account token at `[secrets] token_file` (default `~/.capstan/bws.token`, `0600`). Optional `project_id` and `server_url`. | `bws is missing; run \`capstan secrets --install\` for Bitwarden CLI setup`; `no Bitwarden token at <path>; run \`capstan secrets --init --commit\``; `Bitwarden token <path> is 0o644, not 0600; run \`chmod 600\` on it`; `Bitwarden token file <path> is empty` |
| `env-file` (`tier = 0`) | Plaintext `secrets.env` at `<workspace>/secrets.env`, mode `0600`. An explicit fallback, flagged honestly on every check. | `no env file at <path>; run \`capstan secrets --init --commit\``; `env file <path> is 0o644, not 0600; it holds plaintext` |

`bws` and `sops`/`age-keygen` lookups check `PATH` (with a few standard user bin
locations for `bws`). A `bws` failure is reported as
`bws could not list secrets: <first stderr line>` (with the token redacted), and a
`bws` timeout after 30 seconds as `bws secret list timed out after 30s`; both exit
`1`. `bws` output must be valid JSON in the expected list shape. Proxy variables
for the `bws` call are passed through for network access; they are not passed to
`--exec` children.

### Secrets errors summary

| Message | Exit |
|---|---|
| `secrets: <config>: unknown table(s): loop; known tables are tracker, secrets` | 2 |
| `secrets: <path> does not exist` (explicit `--config`) | 2 |
| `secrets: no workspace — pass --workspace DIR or run where capstan.toml lives` | 2 |
| `secrets: workspace <path> does not exist or is not a directory` | 2 |
| `secrets: secrets file '<file>' escapes workspace <workspace>` | 2 |
| `secrets: --json is not used with --exec; the child owns stdout` | 2 |
| `secrets: --keys is only used with --exec` / `secrets: --strict is only used with --scan` | 2 |
| `secrets: --exec needs a command — …` | 2 |
| `secrets: '<name>' is not a valid environment variable name` | 2 |
| `secrets: no secret named '<name>' in <adapter>` | 1 |
| `secrets: fix the findings above before setting a value` | 1 |
| `secrets: empty value, nothing stored` / `secrets: empty token, nothing stored` | 2 |
| `secrets: <name> not installed — nothing can be created yet; run \`capstan secrets --install\` and follow what it prints` | 1 |
| `secrets: bws not installed — run \`capstan secrets --install\` first` | 1 |
| `<workspace> is not a git repository; the gate reads tracked files` (prefixed `secrets:`) | 2 |

## tracker

```sh
capstan tracker [--owner LOGIN] [--number N] [--repo OWNER/NAME] \
  [--config capstan.toml] [--create] [--commit] [--confirm TITLE] [--json]
```

Verifies and, with `--create --commit`, creates the GitHub Project schema agent
runs need: a single-select field (default `Status`) carrying the three states
(`Todo`, `In Progress`, `Done`, mappable via `[tracker.states]`), and the `run`
label (default) in the tracker repository. Owner, number, and repo come from
`--owner`, `--number`, `--repo`, else `[tracker]` in the config. Missing any of
the three:

```text
tracker: need an owner, a project number and a repo — pass --owner/--number/--repo or set them under [tracker] in capstan.toml
```

exit `2`. A config error is `tracker: <error>` on stderr, exit `2`. A `gh` read
error is `tracker: <error>` on stderr, exit `1`.

**Read-only check (no `--create`).** Reads the project and the tracker repo's
labels and prints:

```text
capstan tracker — owner/#1 “Work”
  tracker: ok
```

or `tracker: N finding(s)` with a bullet per finding, exit `1`. JSON:
`{"tracker": ["..."]}`.

Findings:

- `project has no '<field>' field; there is nowhere to record run state`
- `'<field>' is <type>, not single-select`
- `'<field>' is missing options: <names>`
- `the board says '<found>' where capstan expects '<wanted>' — map it in capstan.toml instead of renaming it` (a case-insensitive near match; a mapping hint, not a rename)
- `label '<label>' is missing; agent-run issues cannot be told from roadmap issues`

**`--create` plan (dry run).** Prints the same check output, then the plan. A
clean board that needs no changes prints `planned: nothing to do` and exits `0`. A
board with changes prints:

```text
  planned: 2 change(s) — dry run, nothing written; add --commit to write them
    1. create field 'Status' with options: Todo, In Progress, Done
    2. create label 'run'
```

Writable steps:

- `create_field` — create the single-select field with three options in role order (`Todo`, `In Progress`, `Done` by default; colors `GRAY`, `BLUE`, `GREEN`; fixed descriptions).
- `add_options` — add only the missing options to an existing single-select field.
- `create_label` — create the label in the tracker repo (`run` by default; color `EDEDED` and a short description).

A wrong-type field (for example `Status` is `text`) is a `manual:` step:

```text
    manual: 'Status' is text, not single-select — capstan will not retype a field that holds values; rename it or make a new one
```

A manual step blocks the run (exit `1`) but does not prevent writable steps: other
planned changes (such as the label) are still applied on `--commit`. Capstan never
retypes a live field.

**Option preservation.** Updating a field replaces its whole option list, so the
plan sends every existing option back with its `id`, `name`, `color`, and
`description`, appending missing options in role order. Existing option IDs and
order are preserved, so values already set on the board survive. Renaming live
options is never done; a differently-worded board is mapped with
`[tracker.states]`.

**`--commit` guards.** With pending changes and `--commit`:

1. If the board holds items (`totalCount > 0`) and `--confirm` does not equal the
   project title exactly, nothing is written:

   ```text
   tracker: <owner>/#<number> “<title>” already holds N item(s). Re-run with --confirm "<title>" if that is the board you mean.
   ```

   exit `1`. An empty board needs no `--confirm`.
2. If the token lacks the `project` scope, nothing is written:

   ```text
   tracker: this token can read a project but not write one; the plan needs the `project` scope — run `gh auth refresh -s project`
   ```

   exit `1`.

**Apply and verify.** Each writable step prints `changed: <detail>`; a failed step
is `tracker: <detail> failed: <error>` (exit `1`). After writing, the project is
re-read and the check runs again:

- clean: `verified: board now carries the schema`, exit `0`;
- still mismatched: `verified: board still does not match the schema` plus findings, exit `1`.

When the plan is already empty, `--create --commit` prints `planned: nothing to
do`, writes nothing, and exits `0` (unless a manual step blocks it).

JSON with `--create`:

```json
{
 "tracker": [],
 "plan": [{"action": "create_label", "target": "run", "detail": "create label 'run'"}],
 "applied": ["create label 'run'"]
}
```

`tracker` is the findings list as re-read (empty when clean), `plan` is every
planned step (`action`, `target`, `detail`), and `applied` lists the details that
were written.

## gate

```sh
capstan gate --issue N [--repo OWNER/NAME] [--owner LOGIN] [--config capstan.toml] [--json]
```

A GitHub-native human gate. It only reads: `capstan gate` never posts a comment
and never approves anything.

**Coordinates.**

- `--issue N` is required (`gate` has no other mode); missing it is an argparse
  usage error, exit `2`.
- `repo`: `--repo owner/name`, else `[tracker] repo` from the config. Missing:
  `gate: no repository — pass --repo owner/repo or set it under [tracker] in capstan.toml`
  (exit `2`). Malformed: `gate: repo must be owner/name, got '<repo>'` (exit `2`).
- `owner`: `--owner LOGIN`, else the repository owner (the part before `/`).
  A leading `@` is stripped. Empty: `gate: --owner needs a GitHub login` (exit `2`).
- Config errors: `gate: <error>` on stderr, exit `2`.

**Decision syntax.** A comment's decision is the first line matching
`^\s*/(approve|decline)(?:\s|$)` — case-insensitive. So `/approve` and
`/decline` must start the line (leading spaces allowed), and are valid only when
followed by whitespace or the end of the line; trailing text after a space is
allowed (`/approve ship it`), while `/approved` and `/approve-me` are not
decisions. A comment with multiple matching lines uses the first match, in line
order.

**Which decision counts.** Comments are ordered oldest first by `createdAt` (with
`gh` order breaking ties). The decision is the latest decision comment authored by
the authorized `owner` (login comparison is case-insensitive). If there are
decision comments but none from the owner, the latest decision by anyone is
reported as `unauthorized`; an unauthorized comment never overrides an owner
decision. With no decision comments at all, the status is `pending`.

**Exit codes.** `0` only when the latest owner decision is `/approve`. `1` for
pending, declined, unauthorized, or a GitHub read error. `2` for usage errors.

**Human output** (exact format):

```text
capstan gate — owner/repo#42 — approved by @owner (https://github.com/owner/repo/issues/42#issuecomment-...)
capstan gate — owner/repo#42 — declined by @owner (https://github.com/owner/repo/issues/42#issuecomment-...)
capstan gate — owner/repo#42 — pending: no /approve or /decline from @owner yet
capstan gate — owner/repo#42 — unauthorized: latest /approve by @stranger; only @owner may decide
```

If a comment has no URL, the parenthesized part is `(no comment URL)`; a missing
author in an unauthorized outcome is printed as `@unknown`.

**JSON shape.** Keys are always present in this order:

| Key | Type | Value |
|---|---|---|
| `issue` | integer | the issue number |
| `repo` | string | `owner/name` |
| `owner` | string | the authorized login (no leading `@`) |
| `status` | string | `approved`, `declined`, `pending`, `unauthorized`, or `error` |
| `decision` | string | `approve` or `decline`; empty string when pending or error |
| `author` | string or null | author login of the deciding comment (owner or unauthorized); null when pending/error |
| `url` | string or null | URL of that comment; null when pending/error |
| `decided_at` | string or null | the comment's ISO `createdAt`; null when pending/error |
| `error` | string | present only on `error` status |

For `unauthorized`, `decision`/`author`/`url`/`decided_at` come from the latest
unauthorized decision comment. On a GitHub read error, `--json` still prints the
JSON object (with `"status": "error"`, `"decision": ""`, and `"error": "<message>"`)
and exits `1`; without `--json`, `gate: <error>` is printed to stderr and it exits
`1`.

**Read path.** `gh issue view <issue> --repo <repo> --json comments`. Read errors
include `gh is not installed; install it, then run \`gh auth login\``.

**Agent rule.** An agent must never post `/approve` or `/decline` for the human.
The gate exists so a person decides; the command only reads. Wire its exit code
(or the composite action below) into whatever step could publish or merge.

## check

```sh
capstan check [--workspace DIR] [--config capstan.toml] [--base REF] [--json]
```

Fail-closed engineering invariants for the committed diff from the merge base with
`--base` (default `origin/main`) to `HEAD`. It is deterministic and local: git reads
plus the rules declared under `[check]`.

**Coordinates and workspace.**

- `--base` defaults to `origin/main` and must resolve to a commit; otherwise exit `2`.
- `--workspace` wins; otherwise the resolved `capstan.toml` parent; otherwise the
  current directory. With `--workspace` and no `--config`,
  `<workspace>/capstan.toml` is loaded when present, else defaults apply.
- `--config PATH` loads an explicit file (missing or invalid is exit `2`).
- Diff scope is `git diff <merge-base> HEAD`: committed changes only; uncommitted and
  untracked files are not part of the gate.

**Rules evaluated** (all declared under `[check]`; findings accumulate):

| Rule | Finding when |
|---|---|
| `protected_paths` | any touched path matches a pattern: `protected path touched: <path> (matches '<pattern>')` |
| `max_changed_lines` | total `added + deleted` lines exceed the non-zero ceiling: `changed lines <n> exceed max_changed_lines <max>` |
| `max_deleted_lines` | deleted lines exceed the non-zero ceiling: `deleted lines <n> exceed max_deleted_lines <max>` |
| `required_commands` | a command exits non-zero (run with `sh -c` in the workspace): `required command failed (exit <code>): <command>` |

`required_commands` are evaluated in config order in the workspace root. `0` disables
a size ceiling. A config without `[check]` has no protected paths, no ceilings, and no
required commands, so it passes any otherwise valid diff.

**Path matching.** Patterns are repo-relative, case-sensitive globs: `*` and `?` stay
within a path segment, `**` spans directories, `**/` matches zero or more leading
directories, a trailing `/` means the directory's contents, and a pattern with no `/`
matches a basename at any depth (`capstan.toml`, `requirements*.txt`).

**Exit codes.** `0` no findings; `1` one or more findings; `2` bad config, unresolvable
`--base`, bad workspace, or git error.

**Human output** starts with
`capstan check — <base> — <n> changed line(s), <m> deleted`, then findings or
`check: ok`. **JSON shape** (`--json`):

| Key | Type | Meaning |
|---|---|---|
| `base` | string | the base ref compared |
| `merge_base` | string | merge-base commit ID |
| `ok` | bool | true only when `findings` is empty |
| `changed_lines` | integer | total added + deleted lines |
| `added_lines` | integer | total added lines |
| `deleted_lines` | integer | total deleted lines |
| `files` | array | `{path, status, added_lines, deleted_lines, changed_lines}` |
| `protected` | array | `{path, patterns}` for protected-path hits |
| `commands` | array | `{command, exit_code, ok}` in config order |
| `findings` | array of strings | exact human-readable findings |

## diff-guard

```sh
capstan diff-guard [--workspace DIR] [--config capstan.toml] [--base REF] [--issue N] [--repo OWNER/NAME] [--owner LOGIN] [--json]
```

Zero-cost pre-merge conflict detection and supply-chain/risk classification against
`--base` (default `origin/main`). It never pushes, checks out another branch, or calls
an LLM.

**Conflict detection.** It runs `git merge-tree --write-tree <base> HEAD` in the
workspace. Exit `0` is mergeable, exit `1` is a conflict, and conflicted paths are
extracted from merge-tree output. On git versions without `--write-tree`, it falls back
to the legacy three-argument `git merge-tree <merge-base> <base> HEAD` and scans its
conflict markers. The working tree is never touched.

**Risk signals** are inspected over `merge-base(base, HEAD)..HEAD`:

| Kind | Trigger |
|---|---|
| `risky_path` | a touched path matches a `[check] risky_paths` pattern (default: `.github/workflows/**`, `**/auth/**`, `**/*secret*`, `capstan.toml`) |
| `dependency_added` | a dependency entry is added in a path matching `[check] dependency_files` (default: `pyproject.toml`, `package.json`, `requirements*.txt`, `Cargo.toml`, `go.mod`) |
| `ci_permissions` | a `permissions:` block changes in a `.github/**/*.yml` or `.yaml` file (inline or nested, including job-level blocks) |

`dependency_files` use built-in manifest parsers:
`requirements*.txt` package names, `pyproject.toml` (`project.dependencies`,
`project.optional-dependencies`, `build-system.requires`, Poetry dependencies and
groups), `package.json` (`dependencies`, `devDependencies`, `peerDependencies`,
`optionalDependencies`), `Cargo.toml` (dependency sections, workspace and target
dependencies), and `go.mod` `require` entries. A version-only bump of an existing
dependency name is not an addition. Unknown dependency files, and known manifests that
cannot be parsed, fall back to flagging added non-empty, non-comment lines.

**Classification and exit.** Signals are reported with exact files; conflicts outrank
signals.

| `risk` | Condition | Exit |
|---|---|---|
| `low` | no conflict and no signals | `0` |
| `high` | at least one signal, no conflict; without clearance: `1`; an owner `/approve` via `--issue` clears it: `0` |
| `conflict` | `merge-tree` reports a conflict; owner `/approve` never clears it | `1` |

With `--issue N`, `--repo` defaults to `[tracker] repo` and `--owner` to the repository
owner; the gate read is the same one `capstan gate` performs. A missing or malformed
repo is exit `2`. A GitHub read error is recorded as gate status `error` and a high
risk remains failing. On low risk, `--issue` records the gate result but does not
change the zero exit. Human output reports each triggering file/signal and states
`requires owner /approve` when a high risk is not cleared or a conflict is present.

**JSON shape** (`--json`):

| Key | Type | Meaning |
|---|---|---|
| `base` | string | the base ref compared |
| `merge_base` | string | merge-base commit ID |
| `risk` | string | `low`, `high`, or `conflict` |
| `ok` | bool | true for `low`, or cleared non-conflicting `high`; false for unapproved high and all conflicts |
| `conflicts` | array of strings | conflicted paths (empty when clean) |
| `signals` | array | `{kind, file, detail}` |
| `cleared_by_approval` | bool | owner `/approve` found for `--issue` |
| `requires_owner_approve` | bool | high/conflict without clearance |
| `findings` | array of strings | exact failure findings; empty when `ok` is true |
| `gate` | object | present only with `--issue`: the gate JSON object (see `gate`), including `status`, `decision`, `author`, `url`, `decided_at`, and `error` on a read failure |

## receipt

```sh
capstan receipt [--workspace DIR] [--config capstan.toml] [--base REF] [--issue N] [--repo OWNER/NAME] [--owner LOGIN] [--out PATH] [--json]
```

Emits one deterministic, structured JSON audit receipt for the current `HEAD`. It runs
the same four checks (`preflight`, `secrets --scan` with the default `tests/` allowlist,
`check`, `diff-guard`) and optionally records the owner gate decision.

**Shape.**

```json
{
 "schema_version": "1.0",
 "commit_sha": "<git rev-parse HEAD>",
 "generated_at": "2026-12-18T09:00:00Z",
 "checks": {
  "preflight": {"ok": true, "groups": {"python": [], "git": [], "gh": [], "secrets": []}, "findings": []},
  "secrets_scan": {"ok": true, "findings": []},
  "check": {"ok": true, "base": "origin/main", "findings": [], "...": "same shape as capstan check --json"},
  "diff_guard": {"ok": true, "risk": "low", "findings": [], "...": "same shape as capstan diff-guard --json"}
 },
 "sha256": "<64 lowercase hex>"
}
```

`checks.gate` is present only when `--issue N` is passed and repeats the gate JSON
object (`status`, `decision`, `author`, `url`, `decided_at`, and `error` on a read
failure). `generated_at` is UTC ISO 8601 to the second (`YYYY-MM-DDTHH:MM:SSZ`).

**Digest.** `sha256` is the SHA-256 of the UTF-8 canonical JSON of the payload with
the `sha256` member removed:
`json.dumps(payload_without_sha256, sort_keys=True, separators=(",", ":"), ensure_ascii=True)`.
Key order and whitespace in the printed receipt do not change the digest.

**Output and workspace guard.** Without `--out`, the pretty-printed JSON goes to
stdout (and `--json` is a no-op). With `--out PATH`, the receipt is written to `PATH`
and stdout stays empty. Relative `--out` paths resolve against the workspace. The
destination must resolve inside the workspace (symlinks are resolved first), and a
workspace must be explicit (`--workspace`) or come from `capstan.toml`; an escaping
path or unresolved workspace is exit `2` and nothing is written.

**Exit codes.** `0` all recorded checks pass (and a recorded gate is `approved`); `1`
any recorded check fails or an included gate is not approved (the receipt is still
printed or written); `2` usage/config/git error (no receipt).

## Configuration: `capstan.toml`

### Location and parsing

`capstan.toml` lives at the workspace root. Loading order:

1. `--config <path>` — must exist, else `<path> does not exist`; invalid TOML is
   `<path>: invalid TOML (<error>)`; both are usage errors (exit `2` for the
   command that loads config).
2. `./capstan.toml` in the current directory, when present.
3. Built-in defaults when no config file exists (the workspace is then unknown
   unless `--workspace` is given).

For `check`, `diff-guard`, and `receipt`, a supplied `--workspace` is treated as
the config root: with no `--config`, `<workspace>/capstan.toml` is loaded when
present (instead of the current directory's file). `secrets` keeps its original
resolution.

A config file that exists must contain at least one known table:

```text
<source> has no [tracker] or [secrets] table and no [check] table
```

Only three top-level tables are known. Anything else — including the retired v1
`[loop]` table — is refused rather than ignored:

```text
<source>: unknown table(s): loop; known tables are tracker, secrets, check
```

`[tracker.states]` is a nested table inside `[tracker]`, not a top-level table.
Unknown keys in a known table are also refused, listing the known keys (see
[`examples/capstan.toml`](../examples/capstan.toml) for a complete valid file):

```text
<source>: unknown key(s) in [tracker]: <keys>; known keys are owner, number, repo, field, label, states
<source>: unknown key(s) in [secrets]: <keys>; known keys are provider, tier, file, key, token_file, project_id, server_url
<source>: unknown key(s) in [check]: <keys>; known keys are protected_paths, max_changed_lines, max_deleted_lines, required_commands, risky_paths, dependency_files
```

### `[tracker]`

| Key | Type | Default | Meaning |
|---|---|---|---|
| `owner` | string | none | GitHub user or org that owns the Project |
| `number` | integer | none | Project number (per owner) |
| `repo` | string `owner/name` | none | Repository that holds the `run` label (and the default repo for `gate`) |
| `field` | non-empty single-line string | `Status` | Single-select field carrying the three states |
| `label` | non-empty single-line string | `run` | Label marking a tracker issue apart from roadmap issues |
| `states` | table | defaults | `[tracker.states]` mapping |

Validation: `repo` must have exactly one `/` with both parts non-empty; `number`
must be an integer; `owner` must be a string; `field`/`label` must be non-empty,
single-line strings. `--owner`, `--number`, `--repo` override the config values.

### `[tracker.states]`

| Role | Default | Meaning |
|---|---|---|
| `todo` | `Todo` | not started |
| `in_progress` | `In Progress` | being worked on |
| `done` | `Done` | acceptance conditions verified |

Each value is the board's exact option wording, including case; it is written back
verbatim. Omitted roles keep their defaults. Unknown roles are refused:
`unknown state role(s): <roles>; the tracker knows todo, in_progress, done`.
Each option must be non-empty and single-line. Two roles cannot share one option:
`'<name>' is mapped to both <roleA> and <roleB>; two roles cannot share one option`.

```toml
[tracker]
owner = "acme"
number = 7
repo = "acme/widgets"

[tracker.states]
todo = "Backlog"
in_progress = "In progress"
done = "Shipped"
```

### `[secrets]`

| Key | Type | Default | Meaning |
|---|---|---|---|
| `provider` | `sops-age`, `env-file`, or `bitwarden` | `sops-age` (or `env-file` when `tier = 0`) | adapter to use |
| `tier` | `0` or `1` (integer, not bool) | `1` | legacy shorthand: `0` = `env-file`, `1` = `sops-age` |
| `file` | string | `secrets.enc.yaml` | workspace-relative ciphertext file (`sops-age`) |
| `key` | string | `~/.capstan/age.key` | age identity (`sops-age`) |
| `token_file` | string | `~/.capstan/bws.token` | Bitwarden machine-account token (`bitwarden`) |
| `project_id` | non-empty string | none | Bitwarden Secrets Manager project UUID |
| `server_url` | `http://` or `https://` URL | none | self-hosted Bitwarden server |

`provider` and `tier` may both be set only when they agree (`env-file` with `0`;
`sops-age` or `bitwarden` with `1`), otherwise:
`secrets provider '<provider>' conflicts with tier = <n>`. An unknown provider:
`provider must be one of sops-age, env-file, bitwarden, got '<value>'`. A bad
tier: `tier <value> is not shipped; 0 is env-file, 1 is sops-age, or set provider = "bitwarden" for Bitwarden Secrets Manager.`
A bad `server_url`: `server_url must be a URL, got '<value>'`. `~` is expanded for
`key` and `token_file`; `file` is workspace-relative and is not expanded (a
`~/...` value is joined under the workspace). The `sops-age` secrets file must
stay inside the workspace; `key` and `token_file` are not workspace-relative.

### `[check]`

Optional pre-merge guardrail rules for `check`, `diff-guard`, and `receipt`. The
table may stand alone or be omitted; without it the defaults below apply.

| Key | Type | Default | Meaning |
|---|---|---|---|
| `protected_paths` | array of strings | `[]` | paths `check` must never see touched |
| `max_changed_lines` | non-negative integer | `0` (off) | ceiling on total added + deleted lines |
| `max_deleted_lines` | non-negative integer | `0` (off) | ceiling on deleted lines |
| `required_commands` | array of strings | `[]` | commands `check` runs with `sh -c` in the workspace |
| `risky_paths` | array of strings | `.github/workflows/**`, `**/auth/**`, `**/*secret*`, `capstan.toml` | paths that make `diff-guard` high risk when touched |
| `dependency_files` | array of strings | `pyproject.toml`, `package.json`, `requirements*.txt`, `Cargo.toml`, `go.mod` | manifests whose added dependency entries make `diff-guard` high risk |

Validation: `[check]` must be a table; unknown keys are refused; every list entry
must be a non-empty single-line string; limits must be non-negative integers
(booleans are rejected). `[check]` alone is a valid config file.

```toml
[check]
protected_paths = ["secrets/**", "capstan.toml"]
max_changed_lines = 200
max_deleted_lines = 50
required_commands = ["python3 -m unittest"]
risky_paths = [".github/workflows/**", "**/auth/**", "**/*secret*", "capstan.toml"]
dependency_files = ["pyproject.toml", "package.json", "requirements*.txt", "Cargo.toml", "go.mod"]
```

### Complete example

```toml
# At the workspace root: <workspace>/capstan.toml
[tracker]
owner = "<owner>"
number = 1
repo = "<owner/repo>"
field = "Status"
label = "run"

[tracker.states]
todo = "Ready"
in_progress = "In progress"
done = "Done"

[secrets]
provider = "sops-age"
file = "secrets.enc.yaml"
key = "~/.capstan/age.key"

[check]
protected_paths = ["secrets/**", "capstan.toml"]
max_changed_lines = 200
max_deleted_lines = 50
required_commands = ["python3 -m unittest"]
```

For Bitwarden, use `provider = "bitwarden"` and optionally `project_id` /
`server_url`; for the plaintext fallback, use `provider = "env-file"` (or
`tier = 0`). The `[check]` table is optional; omit it to keep the defaults.

## Composite GitHub Action

`action.yml` at the repository root is a composite action (`runs.using:
composite`, `branding: icon: "shield", color: "blue"`) that runs
`python3 -m capstan.cli` directly. It has no extra dependencies and no Node
wrapper; it uses the workflow's Python 3 and its own bundled `capstan/` package.

```yaml
- uses: zankkas/capstan@v2
  with:
    mode: scan
```

### Inputs

| Input | Required | Default | Meaning |
|---|---|---|---|
| `mode` | yes (default `gate`) | `gate` | `gate`, `scan`, `check`, or `diff-guard` |
| `issue` | no (required for `mode: gate`) | empty | issue number whose comments hold the decision |
| `repo` | no | empty; effective default `${{ github.repository }}` | repository `owner/name` for `gate` and `diff-guard --issue` |
| `owner` | no | empty; effective default is the repository owner | login whose `/approve` or `/decline` counts |
| `path` | no | `.` | repository path to scan for `mode: scan`, or workspace path for `mode: check` and `mode: diff-guard` |
| `strict` | no | `false` | `true` also scans `tests/` for `mode: scan` |
| `base` | no | `origin/${{ github.base_ref || 'main' }}` | base ref for `mode: check` and `mode: diff-guard` |

For `mode: gate`, the action calls
`python3 -m capstan.cli gate --json [--issue N] [--repo R] [--owner O]`. It sets
`--repo` from `repo` or `github.repository`, and passes `--issue`/`--owner` when
non-empty. For `mode: scan`, it calls
`python3 -m capstan.cli secrets --scan --json --workspace <path> [--strict]`.
For `mode: check`, it calls
`python3 -m capstan.cli check --json --workspace <path> --base <base>`. For
`mode: diff-guard`, it calls
`python3 -m capstan.cli diff-guard --json --workspace <path> --base <base>`, and
passes `--issue`/`--repo`/`--owner` when `issue` is non-empty. When the `base`
input is empty, the script resolves `origin/${github.base_ref:-main}`. An unknown
`mode` prints `capstan action: unknown mode '<mode>' (expected gate, scan, check
or diff-guard)`, sets `status=error`, `decision=`, and exits `2`.

### Outputs

| Output | `gate` | `scan` / `check` | `diff-guard` |
|---|---|---|---|
| `status` | `approved` \| `declined` \| `pending` \| `unauthorized` \| `error` | `clean` \| `findings` \| `error` | `low` \| `high` \| `conflict` \| `error` |
| `decision` | `approve` \| `decline` \| empty | empty | owner `approve` \| `decline` when the `issue` input is set, else empty |

The step exits with the CLI exit code: for `gate`, `0` only on approved; for
`scan` and `check`, `0` only on clean; for `diff-guard`, `0` on `low` or a
non-conflicting `high` cleared by owner `/approve`. The outputs are set even when
the CLI exits non-zero, so a later `if: always()` step can read them; the outputs
are written to `GITHUB_OUTPUT` as `status=<value>` and `decision=<value>`. For
`scan`, the JSON `scan` list is mapped to `clean` (empty list) or `findings`
(non-empty); for `check`, `findings` maps the same way; for `diff-guard`, `risk`
becomes `status` and the gate decision (when present) becomes `decision`. A
missing or unparseable JSON payload becomes `status=error`.

### Authentication and permissions

For `gate`, the action sets `GH_TOKEN: ${{ github.token }}` for its step and `gh`
reads the issue comments with it. The calling workflow needs:

```yaml
permissions:
  contents: read     # for actions/checkout
  issues: read       # for mode: gate to read issue comments
```

`mode: scan` only needs `contents: read` plus `actions/checkout@v4` so the
workspace's tracked files are present; so do `mode: check` and `mode: diff-guard`
without `issue` (use `fetch-depth: 0` when the base ref is not otherwise fetched).
`mode: diff-guard` with an `issue` reads issue comments and also needs
`issues: read`. `mode: gate` does not require a checkout:
the action supplies `--repo` (from the `repo` input or `github.repository`), and
`--owner` when the `owner` input is set; with `owner` empty the CLI defaults to
the repository owner. A `capstan.toml` in the working directory is still loaded
when the command runs, so a config error surfaces as `status=error`; `[tracker]`
values there do not override the action's `--repo`.

### Example: gate on the owner's decision

```yaml
name: human-gate
on:
  issue_comment:
    types: [created]
permissions:
  contents: read
  issues: read
jobs:
  gate:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - id: gate
        uses: zankkas/capstan@v2
        with:
          mode: gate
          issue: ${{ github.event.issue.number }}
          repo: ${{ github.repository }}
          owner: ${{ github.repository_owner }}
      - name: Show the decision
        if: always()
        run: echo "status=${{ steps.gate.outputs.status }} decision=${{ steps.gate.outputs.decision }}"
```

The action step fails the job unless the owner's latest decision is `/approve`.
To branch on pending/declined instead of failing, set
`continue-on-error: true` on the action step and read
`steps.gate.outputs.status` in a later step. To react only to decision comments,
guard the job with an `if:` on the comment body (for example
`startsWith(github.event.comment.body, '/approve') || startsWith(github.event.comment.body, '/decline')`).

### Example: scan tracked files

```yaml
name: secret-scan
on: [push, pull_request]
permissions:
  contents: read
jobs:
  scan:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - id: scan
        uses: zankkas/capstan@v2
        with:
          mode: scan
          path: .
          strict: "false"
      - name: Show scan status
        if: always()
        run: echo "status=${{ steps.scan.outputs.status }}"
```

### Example: pre-merge guardrails

```yaml
name: pre-merge-guardrails
on: [pull_request]
permissions:
  contents: read
jobs:
  guard:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
        with:
          fetch-depth: 0   # base ref and history for merge-base / merge-tree
      - id: check
        uses: zankkas/capstan@v2
        with:
          mode: check
      - id: guard
        uses: zankkas/capstan@v2
        with:
          mode: diff-guard
```

Both steps inherit the base input default `origin/${{ github.base_ref || 'main' }}`.
To let an owner `/approve` clear a non-conflicting high risk, add `issues: read` and
pass `issue: ${{ github.event.pull_request.number }}` to the `diff-guard` step; a
merge conflict still fails.

## Design rules

- **Dry run first.** `--commit` is the only thing that writes repository/board state;
  the four write paths are `tracker --create`, `secrets --init`, `secrets --set`, and
  `secrets --install`. Every committed write re-reads its target and reports whether
  it matches. `receipt --out` writes only its own audit artifact inside the workspace.
- **Fail closed.** Missing host tools, a missing board field, an unknown config
  table or key, a malformed repo, or a missing named secret exits non-zero with the
  fix in the message.
- **Never destructive.** Existing Project option IDs and order are preserved; a
  wrong-type field is a manual step, never retyped; a populated board needs
  `--confirm "<title>"`; a live board's wording is mapped with `[tracker.states]`,
  never renamed.
- **No leaked credentials.** `gh` owns its own auth. Reads print names and
  `sha256:<12 hex>` digests, never values. `--exec` passes only named secrets into a
  clean child env; `--scan` never prints a matched value.
- **Explicit workspace for writes and `--exec`.** `--init`, `--set`, and `--exec`
  need `--workspace DIR` or a resolved config root; `receipt --out` follows the same
  rule; only pure reads (`--scan`, plain status) fall back to the current directory.
  Any write path escaping the workspace is refused with a usage error.
- **Guardrails are local and deterministic.** `check`, `diff-guard`, and `receipt` use
  only git, the filesystem, and (with `--issue`) the existing `gh` gate read; no model
  calls, network pushes, or worktree mutations.
- **Clean scanner allowlist.** `capstan secrets --scan` and `.gitleaks.toml` share
  the same low-noise `tests/` allowlist, bypassed with `--strict`.
- **A finding is not noise.** Commands that report findings exit non-zero on
  purpose.
- **No runtime ownership.** capstan has no daemon, scheduler, wake ledger, or
  background process; it supplies the safety boundary around the runner you choose.

## Verification

The offline suite needs no network and no live credentials; CI runs it with an
isolated `HOME`:

```sh
uv run --no-project --with pytest pytest -q
# or:
python3 -m unittest discover -s tests
# or, with an isolated home:
HOME=$(mktemp -d) python3 -m unittest discover -s tests -v
```

Additional checks:

```sh
python3 -m capstan.cli secrets --scan          # repo secret-shape scan
python3 -m capstan.cli preflight               # live host preflight
python3 -m capstan.cli --help                  # the seven commands
bin/capstan --help                             # clone entry point (same CLI)
```

`bin/capstan` inserts the clone on `sys.path` and calls `capstan.cli.main`; an
installed CLI (`uv tool install` / `pipx install`) and `python3 -m capstan.cli`
are the same code.

## See also

- [`README.md`](../README.md) — overview, quickstart, pairing table, caveats.
- [`SETUP.md`](../SETUP.md) — agent-facing setup map and error table.
- [`ADR-0001`](ADR-0001-runner-agnostic-pivot.md) — the runner-agnostic pivot and
  bake-off scorecard.
- [`ROADMAP.md`](../ROADMAP.md) — slices and verification notes.
- [`skills/capstan/SKILL.md`](../skills/capstan/SKILL.md) — the agent skill.
- [`CONTRIBUTING.md`](../CONTRIBUTING.md) — local test runs and hygiene.
