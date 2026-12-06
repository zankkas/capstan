# capstan

*Run coding agents in the background with isolated secrets, a human gate, and a one-command kill switch.*

[![Install CLI](https://img.shields.io/badge/CLI-uv%20%7C%20pipx-2b5b84?style=flat-square&logo=python&logoColor=white)](https://github.com/zankkas/capstan#fast-path-hand-it-to-your-agent)
[![Agent Skills](https://img.shields.io/badge/Agent%20Skills-Claude%20%7C%20Cursor%20%7C%20Codex-black?style=flat-square&logo=anthropic)](https://github.com/zankkas/capstan#fast-path-hand-it-to-your-agent)
[![Secrets](https://img.shields.io/badge/Secrets-Bitwarden%20%7C%20SOPS-175DDC?style=flat-square&logo=bitwarden&logoColor=white)](https://github.com/zankkas/capstan#pluggable-secrets-covert-injection)
[![Tests](https://github.com/zankkas/capstan/actions/workflows/ci.yml/badge.svg)](https://github.com/zankkas/capstan/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue?style=flat-square)](LICENSE)

Capstan is the runtime partner to [plim](https://github.com/zankkas/plim). Plim
gives an agent workspace rules; capstan gives it a supervised background loop on
your GitHub repositories that keeps credentials covert, pauses before anything
irreversible, and stops cleanly with one command.

## The problem

Running an AI coding agent unattended without a control plane breaks in the
same four ways:

- It inherits your whole shell environment, so one shell command can read every API key on the machine.
- It picks up work with no budget cap or repo allowlist, burning tokens or touching the wrong project.
- It opens PRs, edits protected state, or ships changes without waiting for a human check.
- It leaves background timers or processes behind that keep firing after you meant to stop them.

Capstan wraps the loop in explicit boundaries so unattended work stays safe and
reversible.

## Fast path: hand it to your agent

Paste this link into your agent:

**https://github.com/zankkas/capstan/blob/main/SETUP.md** ([same file here](SETUP.md))

It clones the repo, loads [`skills/capstan/SKILL.md`](skills/capstan/SKILL.md),
asks four plain-language questions (workspace folder, repos to watch, GitHub
Project board, and model), and walks you through every check. You can also:

- **Install the skill** into your coding agent directly:

  ```sh
  npx skills add zankkas/capstan
  ```

- **Install the CLI onto your `PATH`:**

  ```sh
  uv tool install git+https://github.com/zankkas/capstan.git
  # or: pipx install git+https://github.com/zankkas/capstan.git
  ```

- **Or clone and start in-folder:** say **"capstan, set me up"**; the gateway
  ([`AGENTS.md`](AGENTS.md)) loads the skill automatically.

Nothing is written to your machine or GitHub board unless `--commit` is passed,
so the agent previews every plan first. Setup is only complete when one test job
runs through the human gate and `capstan stop` confirms the port is closed.

## Pluggable secrets, covert injection

Autonomous agents run shell commands, so credentials left in environment
variables or plaintext workspace files can be read at any moment. Capstan isolates
secrets behind a pluggable `Adapter` interface:

- **SOPS + age (default):** Encrypted secrets live in the repo (`secrets.enc.yaml`)
  while the `age` private key stays outside it at `0600` (`~/.capstan/age.key`).
- **Bitwarden Secrets Manager (`bws`):** Fetch keys straight from your Bitwarden
  vault at runtime using a scoped machine-account token stored at `0600` outside
  the workspace (`~/.capstan/bws.token`).
- **Extensible by design:** New vault backends (1Password, Vault, Infisical,
  cloud secret managers) plug in via `secrets.register_adapter()`.

Whichever backend you pick, `Secrets.exec()` constructs a clean child environment
carrying only `PATH`, `HOME`, `LANG`, and the exact secret names that child
asked for. Your vault token (`BWS_ACCESS_TOKEN`) and unrelated shell variables
never enter the agent process.

## How a run works

1. **Watch and filter.** On a schedule (`launchd` or `systemd`), capstan checks
   only the repositories in your allowlist and decides what deserves attention
   using free deterministic rules (or a budget-capped model judge).
2. **Work inside bounds.** It wakes a pinned engine checkout (`Pi Durable` with
   six audited safety patches) and injects only the named secrets that run
   needs. By default it runs mechanical checks; enabling `recipes = true` adds
   workflow jobs like `sop1-proof-of-fix` (reproduce the failing test, diagnose
   read-only, apply a fix, and prove green).
3. **Pause for you.** Before anything irreversible (such as opening a PR or
   publishing a change), the run parks in **Needs you**. Approve or decline by
   commenting `/approve` or `/decline` on the tracking issue (board owner only),
   or in a terminal with `capstan gate`.
4. **Stop on command.** `capstan stop` unloads the scheduler, shuts down
   capstan's own engine process, and refuses to report success until the port is
   closed.

## What you get

| Piece | What it does |
|---|---|
| [`SETUP.md`](SETUP.md) & [`skills/capstan/`](skills/capstan/SKILL.md) | Agent-driven onboarding: 4 questions, dry-run previews, end-to-end verification |
| `bin/capstan` | Control-plane CLI (`preflight`, `tracker`, `secrets`, `engine`, `loop`, `gate`, `supervisor`, `stop`) |
| [`engine/series/`](engine/SERIES.md) | Six clean patches applied over pinned `Pi Durable` (verified tree hash, read-only guard, escalation gates, recipes) |
| [`examples/capstan.toml`](examples/capstan.toml) | Annotated sample config covering board mapping, loop settings, and secrets providers |
| [`docs/reference.md`](docs/reference.md) | Full CLI flags, pluggable secrets architecture, loop mechanics, and scheduler details |
| [`pyproject.toml`](pyproject.toml) | Wheel packaging (`uv tool install` / `pipx install`) including bundled `engine/series/` |
| `tests/` | `239` offline control-plane unit tests (no network or live credentials required) |

## Why believe it

- **Read-only by default.** Every setup and sync command plans first and writes
  only with `--commit`, then re-reads live state to confirm the change landed.
- **Covert secret isolation.** Credentials live in `sops + age` or Bitwarden
  Secrets Manager, reads print `sha256` digests instead of values, and child
  processes never inherit ambient env or vault tokens.
- **Tested end-to-end.** `239` Python unit tests cover CLI, schema, SOPS/age and
  Bitwarden secrets, board sync, and supervisors; `bin/capstan engine --suite`
  runs `78` engine tests offline; and a live `sop1-proof-of-fix` run
  (`openrouter/z-ai/glm-5.3-flash`) reproduced a failure, verified the fix green,
  parked for `/approve`, and opened a draft PR before stopping cleanly.

**Honest caveats.** On macOS, `launchd` user agents only run while a GUI user
session is logged in. If a Mac reboots unattended, use a Linux host with
`systemd --user` for always-on runs.

## Help test v1 on a fresh machine

Everything passes on my own macOS and Linux setups (`239` offline tests and
`78` engine tests). The one remaining milestone before v1 is complete is an
**external cold start**: someone who did not build capstan running it on their
own machine ([`ROADMAP.md`](ROADMAP.md)).

If you want to kick the tires, paste [`SETUP.md`](SETUP.md) into your coding
agent, run one test job through the `/approve` gate and `capstan stop`, and open
an issue telling me what worked or where anything felt unclear. Hardware and OS
reports (macOS or Linux) help shape v1 directly; see
[`CONTRIBUTING.md`](CONTRIBUTING.md).

## Go deeper

- **Commands, schema & security model:** [`docs/reference.md`](docs/reference.md)
- **Patch series breakdown:** [`engine/SERIES.md`](engine/SERIES.md)
- **Milestone ledger & verification evidence:** [`ROADMAP.md`](ROADMAP.md)
- **Contributing & local test runs:** [`CONTRIBUTING.md`](CONTRIBUTING.md)

## License

MIT. See [`LICENSE`](LICENSE).
