<div align="center">

<img src="assets/capstan-mark.svg" alt="capstan mark" width="68" height="68" />

# capstan

**Let your AI agent work. Keep your passwords, your files, and the final say.**

Capstan is the safety net around the AI agent you already use. Walk away from your desk knowing your passwords stay out of reach, risky changes wait for your approval, and nothing ships without a record of who said yes.

<p>
  <a href="https://github.com/zankkas/capstan/releases"><img src="https://img.shields.io/github/v/release/zankkas/capstan?style=for-the-badge&label=Release&color=18181B" alt="Latest release" /></a>
  <a href="https://github.com/zankkas/capstan/actions/workflows/ci.yml"><img src="https://img.shields.io/github/actions/workflow/status/zankkas/capstan/ci.yml?style=for-the-badge&label=Tests" alt="Automated tests" /></a>
  <a href="https://pypi.org/project/capstan-ops/"><img src="https://img.shields.io/badge/PyPI-capstan--ops-3775A9?style=for-the-badge&logo=pypi&logoColor=white" alt="PyPI capstan-ops" /></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-52525B?style=for-the-badge" alt="License: MIT" /></a>
</p>

<br />

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/capstan-hero-dark.png" />
  <img src="assets/capstan-hero-light.png" alt="Capstan: a safety net around your AI agent" width="100%" />
</picture>

<br /><br />

[The problem](#the-problem) · [How it works](#how-it-works) · [The one rule](#the-one-rule) · [Start](#start) · [Built to stay honest](#built-to-stay-honest) · [Plim](https://github.com/zankkas/plim)

</div>

---

Capstan does not run your work or ask you to switch tools. When you run AI agents every day, the risk is not that the model is dumb; it is that one careless step can leak a password, overwrite someone else's work, or edit files it should never touch.

It is opinionated on purpose: every change is a preview first, fixed rules do the checking, and the final yes belongs to a person.

## The problem

An AI agent often has more access than a job needs, and plenty of confidence. Running more agents at once multiplies the risk:

- It starts with every password and API key on your machine, not just the one this job needs.
- A password or key slips into a shared file, and you only notice after it is already out.
- It edits or deletes a file you marked off limits.
- Your task board stops matching what the agent is about to change, so work lands in the wrong place or stalls.
- Two changes overwrite each other's work, or an agent quietly adds a tool or widens its own access.
- It marks its own work as done, leaving no record of what was checked or who approved it.

None of these are model problems. They are missing-boundary problems.

## How it works

1. **Check the machine.** Capstan confirms the tools a job needs are installed and signed in before the agent starts.
2. **Hand over one key.** A key is a pass that lets your agent call an outside tool. Each job gets only the one it needs.
3. **Check the board.** Capstan checks your GitHub task board and previews any change before writing to it.
4. **Guard the change.** Capstan flags overwrites, off-limit files, oversized edits, new tools, and wider access. Anything risky waits for you.
5. **Wait for your yes.** You approve or decline on the issue, and Capstan saves a receipt of what was checked.

## The one rule

Nothing changes until you say so, and nobody approves on your behalf.

- **Preview first.** Every change is shown as a plan before it happens, and nothing is written without your confirmation.
- **The person in charge decides.** Only the project owner (or someone you name) can approve a change by replying `/approve` or `/decline` on the issue. An agent cannot approve for you, and an approval never clears a change that overwrites someone else's work.

## Start

<p>
  <a href="https://cursor.com/link/prompt?text=Install%20and%20run%20the%20Capstan%20skill%20from%20https%3A%2F%2Fgithub.com%2Fzankkas%2Fcapstan%20-%20capstan%2C%20set%20me%20up"><img src="https://img.shields.io/badge/Open%20in%20Cursor-2--Click%20Setup-18181B?style=for-the-badge&logo=cursor&logoColor=white" alt="Open in Cursor" /></a>
  <a href="https://claude.ai/new?q=Read%20https%3A%2F%2Fgithub.com%2Fzankkas%2Fcapstan%2Fblob%2Fmain%2Fskills%2Fcapstan%2FSKILL.md%20and%20help%20me%20set%20up%20Capstan%20on%20my%20workspace"><img src="https://img.shields.io/badge/Open%20in%20Claude-Start%20Setup-D97757?style=for-the-badge&logo=anthropic&logoColor=white" alt="Open in Claude" /></a>
  <a href="https://github.com/zankkas/capstan/releases/latest/download/capstan-skill.zip"><img src="https://img.shields.io/badge/Download%20Skill-.zip%20(Claude%20Desktop)-52525B?style=for-the-badge" alt="Download Skill .zip" /></a>
</p>

*For Claude.ai or Claude Desktop: download `capstan-skill.zip`, upload it under **Settings → Capabilities → Skills**, then say **"capstan, set me up"**.*

Using **OpenCode**, **DeepSeek Harness**, or **Hermes Agent**? Install each in one command in [Go deeper](#go-deeper).

Setup takes two minutes: it asks one plain-language question at a time, writes your settings, and runs a quick readiness check so your machine is ready for its first guarded job.

## Fits the tools you already use

Capstan sits outside your agent: it works on your machine, your files, and GitHub, not inside the agent. So the same checks work with Claude Code, Cursor, Antigravity, OpenCode, DeepSeek Harness, Hermes Agent, Machinist, or any other agent you run.

## Built to stay honest

Every check is a fixed rule, not another AI guessing whether a change is safe, and 247 automated tests guard the tool itself. When something cannot be confirmed, the job stops instead of guessing.

## Pairs with Plim

[Plim](https://github.com/zankkas/plim) gives your AI workspace written rules, lasting decision memory, and one live view of what matters today. They work independently or together; Plim's contract workflow runs Capstan's scan on every update.

## Tested daily on

If you want a concrete starting point, here is the stack I run it with every day, and the builders whose work makes it possible:

- **Live tracker:** [GitHub Issues](https://github.com/features/issues) and [GitHub Projects](https://github.com/features/issues), used as a daily command center for knowledge work.
- **Agents and harnesses:** [Claude Code](https://docs.anthropic.com/en/docs/claude-code), [Cursor](https://cursor.com), [Google Antigravity](https://antigravity.google), [OpenCode](https://opencode.ai), [DeepSeek Harness](https://github.com/deepseek-ai/deepseek-harness), [Hermes Agent](https://github.com/NousResearch/hermes-agent) (Nous Research), and [Pi](https://github.com/earendil-works/pi) (Mario Zechner).
- **Routing, execution, and secrets:** [Magpie](https://usemagpie.ai) for model routing and shared instructions, [Machinist](https://github.com/owainlewis/machinist) (Owain Lewis) for structured job runs, [Bitwarden Secrets Manager](https://bitwarden.com/products/secrets-manager/) for credentials, and [Capstan](https://github.com/zankkas/capstan) for machine-level guardrails.
- **Standing on the shoulders of:** Andrej Karpathy's [LLM Wiki](https://gist.github.com/karpathy/442a6bf555914893e9891c11519de94f) pattern, Michael Nygard's [Architecture Decision Records](https://adr.github.io), plain Markdown, and Git worktrees.

## Go deeper

Start at [docs/reference.md](docs/reference.md) for the full command and settings reference, or [SETUP.md](SETUP.md) for guided setup.

- **Why Capstan is runner-agnostic:** [ADR-0001](docs/ADR-0001-runner-agnostic-pivot.md)
- **Roadmap, tests, and verification:** [ROADMAP.md](ROADMAP.md) and [CONTRIBUTING.md](CONTRIBUTING.md)
- **Sample settings:** [examples/capstan.toml](examples/capstan.toml)

<details>
<summary><strong>For engineers: commands, terminal install, and GitHub Actions</strong></summary>

### Commands

| What it gives you | Command |
|---|---|
| A readiness check before a job starts | `capstan preflight` |
| One key per job, a leak check, and a clean launch | `capstan secrets` |
| A task-board check that previews before it writes | `capstan tracker` |
| A person-only approval gate on your issues | `capstan gate` |
| Your rules for off-limit files, change size, and required checks | `capstan check` |
| A check for overwrites, new tools, and wider access before changes land | `capstan diff-guard` |
| A verifiable receipt of what was checked and who approved it | `capstan receipt` |

### Terminal install

The setup skill can go into several agents at once. Pick them in the prompt, or repeat `-a`:

```sh
npx skills add zankkas/capstan

# or name the agents yourself
npx skills add zankkas/capstan -a claude-code -a cursor -a antigravity -a opencode

# DeepSeek Harness reads .agents/skills/
npx skills add zankkas/capstan -a universal

# Hermes Agent reads ~/.hermes/skills/
npx skills add zankkas/capstan -a hermes-agent -g

# the CLI
uv tool install capstan-ops
brew install zankkas/tap/capstan
```

Claude Code plugin commands are in [SETUP.md](SETUP.md).

### Use in GitHub Actions

The repository root is a composite GitHub Action. Each mode sets a `status` output and fails the job when its condition is not met.

| Mode | What it checks |
|---|---|
| `gate` | the owner's `/approve` on an issue |
| `scan` | tracked files for secret-shaped strings |
| `check` | the off-limit files, size limits, and required checks in `capstan.toml` |
| `diff-guard` | overwriting changes and risky edits before they land |

```yaml
- uses: zankkas/capstan@v2
  with:
    mode: gate
    issue: ${{ github.event.issue.number }}
```

```yaml
- uses: zankkas/capstan@v2
  with:
    mode: scan
    path: .
```

Full workflow examples, inputs, and outputs are in [docs/reference.md](docs/reference.md).

</details>

## License

MIT. See [LICENSE](LICENSE).
