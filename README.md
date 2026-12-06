# capstan

*Run coding agents in the background — safely, with a human gate and a kill switch.*

Capstan is the runtime partner to [plim](https://github.com/zankkas/plim). Plim
gives an agent workspace rules; capstan gives it a supervised background loop on
your GitHub repositories that keeps secrets isolated, pauses before anything
irreversible, and stops cleanly with one command.

## The problem

Running an AI coding agent unattended without a control plane breaks in the
same four ways:

- It inherits your whole shell environment, so one shell command can leak every API key on the machine.
- It picks up work with no budget cap or repo allowlist, burning tokens or touching the wrong project.
- It opens PRs, edits protected state, or ships changes without waiting for a human check.
- It leaves background timers or processes behind that keep firing after you meant to stop them.

Capstan wraps the loop in explicit boundaries so unattended work stays boring and
reversible.

## Fast path: hand it to your agent

Paste this link into your agent:

**https://github.com/zankkas/capstan/blob/main/SETUP.md** ([same file here](SETUP.md))

It clones the repo, loads [`skills/capstan/SKILL.md`](skills/capstan/SKILL.md),
asks four plain-language questions (workspace folder, repos to watch, GitHub
Project board, and model), and walks you through every check. You can also
clone the repo and say **"capstan, set me up"** — the gateway
([`AGENTS.md`](AGENTS.md)) loads the skill automatically.

Nothing is written to your machine or GitHub board unless `--commit` is passed,
so the agent previews every plan first. Setup is only complete when one test job
runs through the human gate and `capstan stop` confirms the port is closed.

## How a run works

1. **Watch and filter.** On a schedule (`launchd` or `systemd`), capstan checks
   only the repositories in your allowlist and decides what deserves attention
   using free deterministic rules (or a budget-capped model judge).
2. **Work inside bounds.** It wakes a pinned engine checkout (`Pi Durable` + six
   audited safety patches) with only the exact secret names that run needs —
   never your shell environment. By default it runs mechanical checks; enabling
   `recipes = true` adds workflow jobs like `sop1-proof-of-fix` (reproduce the
   failing test → diagnose read-only → apply fix → prove green).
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
| [`examples/capstan.toml`](examples/capstan.toml) | Annotated sample config including custom board state mapping |
| [`docs/reference.md`](docs/reference.md) | Full CLI flags, SOPS/age secret model, loop mechanics, and scheduler details |
| `tests/` | `228` offline control-plane unit tests (no network or live credentials required) |

## Why believe it

- **Read-only by default.** Every setup and sync command plans first and writes
  only with `--commit`, then re-reads live state to confirm the change landed.
- **Secrets stay out of agent shells.** Tier 1 (`sops` + `age`) keeps encrypted
  secrets in the workspace and decrypts only named keys per child process — never
  into `env` or temporary files.
- **Tested end-to-end.** `228` Python unit tests cover CLI, schema, secrets,
  board sync, and supervisors; `bin/capstan engine --suite` runs `78` engine
  tests offline; and a live `sop1-proof-of-fix` run (`openrouter/z-ai/glm-5.3-flash`)
  reproduced a failure, verified the fix green, parked for `/approve`, and opened
  a draft PR before stopping cleanly.

**Honest caveats.** On macOS, `launchd` user agents only run while a GUI user
session is logged in — if a Mac reboots unattended, use a Linux host with
`systemd --user` for always-on runs.

## Help test v1 on a fresh machine

Everything passes on my own macOS and Linux setups (`228` offline tests and
`78` engine tests). The one remaining milestone before v1 is complete is an
**external cold start** — someone who did not build capstan running it on their
own machine (`ROADMAP.md`).

If you want to kick the tires, paste [`SETUP.md`](SETUP.md) into your coding
agent, run one test job through the `/approve` gate and `capstan stop`, and open
an issue telling me what worked or where anything felt unclear. Hardware and OS
reports (macOS or Linux) help shape v1 directly — see [`ROADMAP.md`](ROADMAP.md)
and [`CONTRIBUTING.md`](CONTRIBUTING.md).

## Go deeper

- **Commands, schema & security model:** [`docs/reference.md`](docs/reference.md)
- **Patch series breakdown:** [`engine/SERIES.md`](engine/SERIES.md)
- **Milestone ledger & verification evidence:** [`ROADMAP.md`](ROADMAP.md)
- **Contributing & local test runs:** [`CONTRIBUTING.md`](CONTRIBUTING.md)

## License

MIT. See [`LICENSE`](LICENSE).
