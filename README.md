# capstan

[![CLI](https://img.shields.io/badge/CLI-uv%20%7C%20pipx-2b5b84?style=flat-square&logo=python&logoColor=white)](https://github.com/zankkas/capstan#two-minute-quickstart)
[![Agent Skills](https://img.shields.io/badge/Agent%20Skills-npx%20skills%20add-black?style=flat-square&logo=anthropic)](https://github.com/zankkas/capstan#two-minute-quickstart)
[![Secrets](https://img.shields.io/badge/Secrets-Bitwarden%20%7C%20SOPS-175DDC?style=flat-square&logo=bitwarden&logoColor=white)](https://github.com/zankkas/capstan#secrets-isolation)
[![Tests](https://github.com/zankkas/capstan/actions/workflows/ci.yml/badge.svg)](https://github.com/zankkas/capstan/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue?style=flat-square)](LICENSE)

*Runner-agnostic safety and ops for AI coding agents: host preflight, isolated secrets, board schema checks, and a GitHub-native human gate.*

Capstan is a razor-lean safety and ops layer that wraps **any** agent runner —
Machinist, Claude Code, Codex, OpenCode, or a CI job. It does not execute agent
runs itself. It supplies the checks and the human decision around a runner you
already trust:

- **Preflight** fails closed on the host before a run starts.
- **Secrets isolation** keeps credentials behind SOPS + age, Bitwarden Secrets
  Manager, or an explicit plaintext env-file, and hands a runner only the named
  credential with `--exec`.
- **Board schema checks** verify — and dry-run first — the GitHub Project field,
  options, and `run` label that a tracker-driven workflow needs.
- **A GitHub-native human gate** reads `/approve` or `/decline` from the authorized
  owner and exits 0 only on an owner approval.
- **A composite GitHub Action** makes the gate or a secret scan one `uses:` step.

Zero dependencies, four commands, no daemon, no scheduler.

## The problem

Handing a repository to an autonomous coding agent breaks in the same four places
whether it runs on your laptop or in CI:

- It inherits your shell environment, so one command can read every API key on the machine.
- Credentials get copied into plaintext files or env blocks, with no read-back that says what is stored.
- It opens PRs, edits protected state, or ships changes without waiting for a human check — or the wrong commenter waves it through.
- The host or board is set up by guesswork: missing tools surface mid-run, a board field gets renamed, and a setup script writes outside the directory you meant.

Capstan supplies the boundary those four fail at and leaves execution to the runner
you choose.

## Two-minute quickstart

Three ways in — pick one:

**1. Agent Skill (guided Q&A).** Install the skill and hand over the repository:

```sh
npx skills add zankkas/capstan
```

Then tell your agent **"capstan, set me up"**. It asks a few plain-language
questions (workspace directory, runner, board, secrets backend), writes
`capstan.toml` at your workspace root, previews every change before `--commit`,
and verifies each step by reading it back. You edit no files.

**2. Zero-dependency CLI.** Run it without installing, or put it on your `PATH`:

```sh
uvx --from git+https://github.com/zankkas/capstan capstan preflight

uv tool install git+https://github.com/zankkas/capstan
# or: pipx install git+https://github.com/zankkas/capstan
```

**3. GitHub Action.** Add one step to a workflow:

```yaml
- uses: zankkas/capstan@v2
  with:
    mode: scan
```

The rest of this section is the 2-minute runnable path, run from your workspace
root:

```sh
# 1. Check the host. Fails closed: exit 0 when clean, 1 on findings.
capstan preflight

# 2. Put capstan.toml at the workspace root (start from examples/capstan.toml).

# 3. Create the secrets layer, then store one named secret.
#    The value comes from stdin or a no-echo prompt — never a flag or an argument.
capstan secrets --workspace . --init --commit
printf '%s' "$VALUE" | capstan secrets --workspace . --set OPENROUTER_API_KEY --commit

# 4. Run any runner with only the named credential, in a clean child env.
capstan secrets --workspace . --exec --keys OPENROUTER_API_KEY -- claude

# 5. Check the board; write the schema only when you mean it.
capstan tracker --config capstan.toml --create
capstan tracker --config capstan.toml --create --commit

# 6. Read the owner's decision on an issue (exit 0 only on owner /approve).
capstan gate --issue 42
```

Run from the workspace root with `capstan.toml` there, or pass `--workspace DIR`
or `--config DIR/capstan.toml` explicitly. `--init`, `--set`, and `--exec` always
need that explicit workspace or config root; `--scan` and a plain status read fall
back to the current directory. Without `--commit`, every mutating command prints a
plan and writes nothing.

## The four commands

| Command | What it does |
|---|---|
| `capstan preflight` | Fail-closed host checks: Python ≥ 3.11, git, `gh` (installed, authenticated, `repo` scope), and a secrets backend. |
| `capstan secrets` | Pluggable adapters, name + `sha256` digest reads, `--scan`, and `--exec` to launch a runner in a clean env. |
| `capstan tracker` | Dry-run-first GitHub Project schema check and `--create --commit`; preserves option IDs and order. |
| `capstan gate` | GitHub-native human gate over issue comments; exit 0 only on the owner's `/approve`. |

```text
capstan preflight [--json]
capstan secrets [--workspace DIR] [--config capstan.toml] [--init | --set NAME | --scan | --install | --exec --keys K1,K2] [--strict] [--commit] [--json] [-- CMD...]
capstan tracker [--owner LOGIN] [--number N] [--repo OWNER/NAME] [--config capstan.toml] [--create] [--commit] [--confirm TITLE] [--json]
capstan gate --issue N [--repo OWNER/NAME] [--owner LOGIN] [--config capstan.toml] [--json]
```

**Grammar.** `--commit` is the only thing that writes. It is valid only with
`tracker --create`, `secrets --init`, `secrets --set`, and `secrets --install`.
After `--commit`, the command re-reads the target and reports whether it matches.
Exit codes: `0` ok, `1` drift/findings, `2` usage.

## Secrets isolation

Autonomous runners execute shell commands, so a credential in an exported
environment variable or a plaintext workspace file is one `env` away from being
read. Capstan keeps credentials behind a pluggable adapter and injects them only by
name, into one child process, at the moment it runs:

- **SOPS + age (default, `provider = "sops-age"`).** Ciphertext lives in the
  workspace at `secrets.enc.yaml`, the age identity stays outside it at
  `~/.capstan/age.key` (`0600`), and `.sops.yaml` is written in the workspace. The
  encrypted file is committable.
- **Bitwarden Secrets Manager (`provider = "bitwarden"`).** Values stay in the
  vault; capstan fetches them through `bws` with a scoped machine-account token at
  `~/.capstan/bws.token` (`0600`). Optional `project_id` and `server_url` select the
  project or a self-hosted server.
- **Plaintext env-file (`provider = "env-file"` or `tier = 0`).** A `secrets.env`
  at `0600`, for constrained hosts. It is an explicit choice, and every check says
  so.

Reads and status print only secret names and `sha256:<12 hex>` digests — proof a
value is readable, with no way back to it. `--scan` fails on high-confidence secret
shapes in tracked files (`tests/` is allowlisted unless you pass `--strict`).
`--install [--commit]` installs `sops` + `age`, or prints the `bws` instructions for
the host.

### Handing a runner one credential: `secrets --exec`

`--exec` is how an operator gives a runner exactly the credential it needs:

```sh
capstan secrets --workspace . --exec --keys OPENROUTER_API_KEY -- claude
```

The child starts with a clean environment containing only `PATH`, `HOME`, `LANG`,
and exactly the secrets named by `--keys`, as environment variables of the same
name. Ambient shell variables and vault tokens (`BWS_ACCESS_TOKEN`,
`SOPS_AGE_KEY_FILE`) are never inherited. The child's working directory is the
workspace, the child's exit code is propagated, and a missing named secret fails
before the child starts. With `--keys` omitted, the child still gets a clean env
with zero secrets. `--json` is not valid with `--exec` because the child owns
stdout. Because the child can write, `--exec` requires an explicit workspace:
`--workspace DIR` or a resolved `capstan.toml` root, never a guessed current
directory. The child's `PATH` is constructed rather than inherited — package-manager
dirs, `~/.local/bin`, then system dirs — so a runner installed elsewhere must be
named by absolute path after `--`.

`--exec` is environment isolation, not an OS sandbox: the child runs as your user
with your user's filesystem access. For untrusted code, use a container or VM.

## The human gate

The gate is GitHub comments plus one command — no daemon, no HTTP service, nothing
to keep alive.

An authorized owner decides by posting a comment line that starts with `/approve`
or `/decline`, followed by a space or the end of the line (case-insensitive;
trailing text is allowed):

```text
/approve
```

`capstan gate --issue N` reads the issue's comments through `gh` and reports the
latest decision:

- **Only the authorized owner's decision counts.** The owner defaults to the
  repository owner (the part before `/` in `owner/name`); `--owner LOGIN` names a
  different login, and `--repo owner/name` defaults to `[tracker] repo` in
  `capstan.toml`.
- **The latest owner decision wins.** An unauthorized comment never overrides an
  owner decision; an unauthorized decision with no owner decision is reported as
  `unauthorized`.
- **Exit `0` only when the latest owner decision is `/approve`.** Exit `1` for
  pending, declined, unauthorized, or a GitHub read error. Exit `2` for usage
  errors.
- **`capstan gate` only reads.** It never posts a comment or approves anything.

Human output looks like:

```text
capstan gate — owner/repo#42 — approved by @owner (https://github.com/owner/repo/issues/42#issuecomment-...)
capstan gate — owner/repo#42 — declined by @owner (https://github.com/owner/repo/issues/42#issuecomment-...)
capstan gate — owner/repo#42 — pending: no /approve or /decline from @owner yet
capstan gate — owner/repo#42 — unauthorized: latest /approve by @stranger; only @owner may decide
```

With `--json`, the keys are `issue`, `repo`, `owner`, `status`
(`approved|declined|pending|unauthorized|error`), `decision` (`approve|decline|`
empty), `author` (login or `null`), `url` (comment URL or `null`), `decided_at`
(ISO timestamp or `null`), plus `error` only on `error` status. `--json` still
prints JSON on error and exits `1`.

**An agent must never post `/approve` (or `/decline`) for the human.** The gate
exists so a person decides; approving on their behalf removes the only guarantee
it makes. Wire the gate's exit code, or the action below, into whatever step could
publish or merge.

## Use in GitHub Actions

The repository root is a composite action (`action.yml`), so the same checks run
with `uses: zankkas/capstan@v2`. It calls `python3 -m capstan.cli` directly — zero
extra dependencies and no Node rewrite.

Inputs: `mode` (`gate` | `scan`, default `gate`), `issue` (required for `gate`),
`repo`, `owner`, `path` (repo path to scan for `scan`, default `.`), `strict`
(`true`/`false`, default `false`). Outputs: `status` and `decision`.

| Mode | Runs | `status` | `decision` | Step exits 0 only when |
|---|---|---|---|---|
| `gate` | `capstan gate --issue N` | `approved` / `declined` / `pending` / `unauthorized` / `error` | `approve` / `decline` / empty | the latest owner decision is `/approve` |
| `scan` | `capstan secrets --scan` | `clean` / `findings` / `error` | empty | the scan has no findings |

### Gate a run on the owner's decision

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
    if: startsWith(github.event.comment.body, '/approve') || startsWith(github.event.comment.body, '/decline')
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

The action authenticates `gh` with the workflow token, so the calling workflow
needs `permissions: issues: read` to read the issue comments (and `contents: read`
for `actions/checkout`). `issue` is required for `mode: gate`; `scan` mode does not
need it. The step fails the job unless the owner's latest decision is `/approve`.
If you want pending and declined to be soft failures so a later step can branch on
`outputs.status`, set `continue-on-error: true` on the action step and read
`steps.gate.outputs.status`.

### Scan tracked files for secret shapes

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
      - name: Report scan status
        if: always()
        run: echo "status=${{ steps.scan.outputs.status }}"
```

## Pair it with any runner

Capstan does not execute agent runs, own a scheduler, or install a runtime. It
supplies the safety boundary around the runner you already use. `--exec` works with
any executable you name after `--`:

| Runner | How capstan pairs with it |
|---|---|
| **Machinist** | Keep stock Machinist as the runner and its workflow gates as the execution path; capstan stays the safety boundary around it — host preflight, board schema check, and named-secret `--exec`. |
| **Claude Code** | Launch it through `secrets --exec` so it receives only the named credential: `capstan secrets --workspace . --exec --keys OPENROUTER_API_KEY -- claude`. |
| **Codex** | Same `--exec` boundary with the credential names Codex needs; the human decision stays a GitHub issue comment read by `gate`. |
| **OpenCode** | Same `--exec` boundary with the credential names OpenCode needs; the board check keeps tracker-driven handoffs honest. |
| **CI** | Use the composite action for scan and gate, and `secrets --exec` for the job step that needs one credential. |

## Design rules

- **Dry run first.** `--commit` is the only thing that writes; the four write paths
  are `tracker --create`, `secrets --init`, `secrets --set`, and `secrets --install`.
  Every committed write re-reads its target and says whether it now matches.
- **Fail closed.** Missing host tools, a missing board field, an unknown config
  table, or a missing named secret exits non-zero with the fix in the message.
- **Never destructive.** Existing Project option IDs and order are preserved; a
  wrong-type field is reported as a manual step, never retyped. A populated board
  needs `--confirm "<title>"` before its schema is touched. A live board is mapped
  with `[tracker.states]`, never renamed.
- **No leaked credentials.** `gh` manages its own auth. Reads print `sha256`
  digests, never values; `--exec` passes only named secrets into a clean child env.
- **Workspace guard.** `capstan.toml` lives at the workspace root, and the workspace
  is that config's directory. `--workspace DIR` wins when given; the commands that
  write or launch a child that can (`--init`, `--set`, `--exec`) refuse when neither
  an explicit workspace nor a config root exists, and only pure reads (`--scan`,
  plain status) fall back to the current directory. Any write path that would
  escape the workspace is refused with a usage error.
- **Clean scanner allowlist.** `capstan secrets --scan` and `.gitleaks.toml` share
  the same low-noise `tests/` allowlist, bypassed with `--strict`.
- **A finding is not noise.** Commands that report findings exit non-zero on
  purpose; the fix belongs in the message.

## Honest caveats

- **`--exec` is environment isolation, not a sandbox.** The child runs as your user,
  with your user's filesystem access and the workspace as its working directory. Use
  a container or VM for untrusted code. `env-file` (`tier = 0`) stores secrets in
  plaintext at `0600`; it is an explicit fallback, not the default.
- **The gate is only as strong as the owner check and the wiring.** The authorized
  login is compared to the comment author GitHub reports through `gh`; `capstan
  gate` only reads and never approves. A runner that does not read the gate's exit
  code is not gated by it — wire the exit code or the action into whatever step
  could publish or merge.
- **The board check writes only what it says.** `tracker --create --commit` needs
  the `project` scope; with only `read:project` it names the fix
  (`gh auth refresh -s project`) and changes nothing.
- **No scheduler or run supervision.** capstan has no daemon, wake ledger, or
  background process; scheduling the runner and restarting it is yours.

## Go deeper

- **Commands, config schema, exit codes, JSON shapes, and verification commands:** [`docs/reference.md`](docs/reference.md)
- **Why the runtime was retired for a runner-agnostic layer (bake-off scorecard):** [`docs/ADR-0001-runner-agnostic-pivot.md`](docs/ADR-0001-runner-agnostic-pivot.md)
- **Slice ledger and verification notes:** [`ROADMAP.md`](ROADMAP.md)
- **Agent-facing setup map and skill:** [`SETUP.md`](SETUP.md), [`skills/capstan/SKILL.md`](skills/capstan/SKILL.md)
- **Sample config:** [`examples/capstan.toml`](examples/capstan.toml)
- **Contributing and local test runs:** [`CONTRIBUTING.md`](CONTRIBUTING.md)

## License

MIT. See [`LICENSE`](LICENSE).
