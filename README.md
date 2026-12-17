<div align="center">

<img src="assets/capstan-mark.svg" alt="capstan mark" width="68" height="68" />

# capstan

**Preflight your host. Isolate your keys. Gate every ship.**

Runner-agnostic safety and ops for AI coding agents.
No daemon. No scheduler. Zero dependencies.

<p>
  <a href="https://github.com/zankkas/capstan/releases"><img src="https://img.shields.io/badge/release-v2.0.2-18181B?style=for-the-badge" alt="Release v2.0.2" /></a>
  <a href="https://github.com/zankkas/capstan/actions/workflows/ci.yml"><img src="https://img.shields.io/github/actions/workflow/status/zankkas/capstan/ci.yml?style=for-the-badge&label=CI" alt="CI" /></a>
  <a href="https://skills.sh/zankkas/capstan"><img src="https://skills.sh/b/zankkas/capstan" alt="skills.sh" height="28" /></a>
  <a href="https://pypi.org/project/capstan-ops/"><img src="https://img.shields.io/badge/PyPI-capstan--ops-3775A9?style=for-the-badge&logo=pypi&logoColor=white" alt="PyPI capstan-ops" /></a>
  <a href="https://github.com/zankkas/homebrew-tap"><img src="https://img.shields.io/badge/Homebrew-zankkas%2Ftap-FBB040?style=for-the-badge&logo=homebrew&logoColor=black" alt="Homebrew zankkas/tap" /></a>
  <a href="https://github.com/marketplace/actions/capstan-agent-guardrails"><img src="https://img.shields.io/badge/Action-v2-2088FF?style=for-the-badge&logo=githubactions&logoColor=white" alt="GitHub Action v2" /></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-52525B?style=for-the-badge" alt="License: MIT" /></a>
</p>

<p>
  <img src="https://img.shields.io/badge/dependencies-0-16A34A?style=flat-square" alt="0 dependencies" />
  <img src="https://img.shields.io/badge/writes-dry--run%20default-16A34A?style=flat-square" alt="dry-run default" />
  <img src="https://img.shields.io/badge/gate-human%20%2Fapprove-B91C1C?style=flat-square" alt="human /approve gate" />
  <img src="https://img.shields.io/badge/runners-Claude%20%7C%20Codex%20%7C%20Cursor%20%7C%20CI-27272A?style=flat-square" alt="Runners" />
</p>

<br />

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/capstan-hero-dark.png" />
  <img src="assets/capstan-hero-light.png" alt="Capstan four-stage safety pipeline: Preflight, Secrets --exec, Tracker, Human Gate" width="100%" />
</picture>

<br /><br />

[Install](#two-minute-quickstart) · [Agent Plugins](#agent-plugins) · [The problem](#the-problem) · [Commands](#the-four-commands) · [GitHub Actions](#use-in-github-actions) · [Reference](#go-deeper) · [Plim](https://github.com/zankkas/plim)

</div>

---

Capstan wraps whatever coding agent or pipeline runner you already use: Claude Code, Codex, OpenCode, Machinist, or GitHub Actions. It does not run agents itself. It puts deterministic checks and a human approval gate around the runner you already trust.

## The problem

Handing a repository to an autonomous agent usually breaks in four predictable ways:

- **One mistake exposes every key on your laptop.** Most agents inherit your whole environment, so a single shell command can see every API key you have.
- **Secrets end up copied into plain text.** Keys get pasted into config files, and nothing checks whether a secret was accidentally committed.
- **Nothing stops the agent before an irreversible step.** It can open pull requests, merge, or publish without waiting for a real person, or accept approval from the wrong commenter.
- **Setup breaks silently.** Missing tools, a renamed GitHub Project column, or a script running in the wrong folder only surface halfway through a run.

Capstan puts a guardrail at each of those four points:

- **Checks your machine first** (`preflight`): stops before a run if tools or credentials are missing.
- **Locks down your keys** (`secrets`): stores keys in SOPS + age or Bitwarden, scans for leaks, and hands an agent *only* the one key that job needs.
- **Previews board changes before touching anything** (`tracker`): verifies your GitHub Project columns and fields before automation connects, and previews any setup change before writing.
- **Pauses for your approval on GitHub** (`gate`): reads an issue for your `/approve` comment and refuses to proceed without it.

Zero dependencies, four commands, no daemon, no scheduler.

## Agent Plugins

Install the `capstan` skill directly into your coding agent:

- **Universal (`skills.sh` — Claude Code, Codex, Cursor, Antigravity, OpenCode, Copilot):**
  ```sh
  npx skills add zankkas/capstan
  ```
- **Claude Code (`.claude-plugin`):**
  ```sh
  /plugin marketplace add zankkas/capstan
  /plugin install capstan@capstan
  ```
- **OpenAI Codex (`.codex-plugin`):**
  ```sh
  codex plugin marketplace add zankkas/capstan
  codex plugin add capstan@capstan
  ```
  Or inside Codex: `$skill-installer https://github.com/zankkas/capstan/tree/main/skills/capstan`
- **Cursor (`.cursor-plugin`):**
  Open the setup prompt directly in Cursor: [https://cursor.com/link/prompt?text=Install%20and%20run%20the%20Capstan%20skill%20from%20https%3A%2F%2Fgithub.com%2Fzankkas%2Fcapstan%20%E2%80%94%20capstan%2C%20set%20me%20up](https://cursor.com/link/prompt?text=Install%20and%20run%20the%20Capstan%20skill%20from%20https%3A%2F%2Fgithub.com%2Fzankkas%2Fcapstan%20%E2%80%94%20capstan%2C%20set%20me%20up)

Then tell your agent **"capstan, set me up"**. It asks a few plain-language questions (workspace folder, runner, board, secrets backend), writes `capstan.toml` at your workspace root, previews every change before `--commit`, and verifies each step by reading it back.

## Two-minute quickstart

Three ways in. Pick one.

**1. Agent Skill (guided Q&A):**

```sh
npx skills add zankkas/capstan
```

**2. Zero-dependency CLI (PyPI or Homebrew):**

```sh
# Run without installing
uvx --from capstan-ops capstan preflight

# Or install on your PATH
uv tool install capstan-ops
# pipx install capstan-ops
# brew install zankkas/tap/capstan
```

**3. GitHub Action:**

```yaml
- uses: zankkas/capstan@v2
  with:
    mode: scan
```

Or run the full path yourself from your workspace root:

```sh
# 1. Check the host (exits 0 when clean, 1 on findings).
capstan preflight

# 2. Initialize your secrets layer and store one named secret.
capstan secrets --workspace . --init --commit
printf '%s' "$VALUE" | capstan secrets --workspace . --set OPENROUTER_API_KEY --commit

# 3. Run any agent or runner with only that named key in a clean environment.
capstan secrets --workspace . --exec --keys OPENROUTER_API_KEY -- claude

# 4. Preview GitHub Project board setup, then write only when you mean it.
capstan tracker --config capstan.toml --create
capstan tracker --config capstan.toml --create --commit

# 5. Check whether the authorized owner approved an issue (exits 0 only on /approve).
capstan gate --issue 42
```

Nothing changes without `--commit`. Without it, every command prints a plan and stops.

## The four commands

| Command | What it does |
|---|---|
| `capstan preflight` | Fail-closed host checks for Python, git, `gh`, and a secrets backend. |
| `capstan secrets` | Pluggable SOPS + age, Bitwarden (`bws`), or env-file storage, `--scan`, and `--exec`. |
| `capstan tracker` | Dry-run-first GitHub Project schema verification and `--create --commit`. |
| `capstan gate` | GitHub-native human gate over issue comments; exits 0 only on the owner's `/approve`. |

All flags, JSON schemas, `PATH` behavior, and `capstan.toml` options live in [`docs/reference.md`](docs/reference.md).

## Secrets isolation

Autonomous agents run shell commands, so a credential left in an exported environment variable is one `env` call away from being read. Capstan keeps secrets behind a pluggable backend (`sops-age` default, `bitwarden` via `bws`, or explicit `env-file`) and prints only names and `sha256` digests on read-back.

`capstan secrets --workspace . --exec --keys OPENROUTER_API_KEY -- claude` launches the child process with a clean environment containing only `PATH`, `HOME`, `LANG`, and the exact keys you named. Ambient shell variables and vault tokens never enter the child process.

`--exec` provides environment isolation, not an OS sandbox. For untrusted code, run inside a container or VM.

## The human gate

The gate is GitHub comments plus one command. No daemon, no HTTP service.

An authorized owner decides by commenting `/approve` or `/decline` on an issue. `capstan gate --issue N` reads the comments via `gh`, ignores unauthorized commenters, and exits `0` only when the latest owner decision is `/approve` (and `1` on pending, declined, unauthorized, or read errors).

An agent must never post `/approve` or `/decline` on your behalf. The gate exists so a person decides.

## Use in GitHub Actions

The repository root is a composite action (`action.yml`) that runs `python3 -m capstan.cli` directly with zero extra dependencies.

| Mode | Runs | `status` output | `decision` output | Step exits 0 only when |
|---|---|---|---|---|
| `gate` | `capstan gate --issue N` | `approved` / `declined` / `pending` / `unauthorized` / `error` | `approve` / `decline` / empty | the latest owner decision is `/approve` |
| `scan` | `capstan secrets --scan` | `clean` / `findings` / `error` | empty | the scan has no findings |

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
```

For `mode: scan`, pass `mode: scan` (and optionally `path` or `strict: "true"`).

## Why v2 retired the runtime

Capstan v1 shipped a local daemon and a six-patch fork of an agent runtime. A scored build-vs-buy bake-off proved that maintaining a forked runtime cost far more in patch tax and audit surface than pairing stock runners with standalone safety boundaries. See [`docs/ADR-0001-runner-agnostic-pivot.md`](docs/ADR-0001-runner-agnostic-pivot.md).

## Go deeper

- **Full CLI reference & schema:** [`docs/reference.md`](docs/reference.md)
- **Guided agent setup:** [`SETUP.md`](SETUP.md) and [`skills/capstan/SKILL.md`](skills/capstan/SKILL.md)
- **Sample configuration:** [`examples/capstan.toml`](examples/capstan.toml)
- **Roadmap & verification ledger:** [`ROADMAP.md`](ROADMAP.md)
- **Contributing & local tests:** [`CONTRIBUTING.md`](CONTRIBUTING.md)

## License

MIT. See [`LICENSE`](LICENSE).
