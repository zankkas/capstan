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

[Install](#install-in-two-clicks) · [What it stops](#what-capstan-stops) · [Guardrails](#the-four-guardrails) · [GitHub Actions](#use-in-github-actions) · [Reference](#go-deeper) · [Plim](https://github.com/zankkas/plim)

</div>

---

Capstan wraps whatever coding agent or pipeline runner you already use: Claude Code, Codex, OpenCode, Machinist, or GitHub Actions. It does not run agents itself. It puts deterministic checks and a human approval gate around the runner you already trust.

## Install in two clicks

<p>
  <a href="https://cursor.com/link/prompt?text=Install%20and%20run%20the%20Capstan%20skill%20from%20https%3A%2F%2Fgithub.com%2Fzankkas%2Fcapstan%20%E2%80%94%20capstan%2C%20set%20me%20up"><img src="https://img.shields.io/badge/Open%20in%20Cursor-2--Click%20Setup-18181B?style=for-the-badge&logo=cursor&logoColor=white" alt="Open in Cursor" /></a>
  <a href="https://claude.ai/new?q=Read%20https%3A%2F%2Fgithub.com%2Fzankkas%2Fcapstan%2Fblob%2Fmain%2Fskills%2Fcapstan%2FSKILL.md%20and%20help%20me%20set%20up%20Capstan%20on%20my%20workspace"><img src="https://img.shields.io/badge/Open%20in%20Claude-Start%20Setup-D97757?style=for-the-badge&logo=anthropic&logoColor=white" alt="Open in Claude" /></a>
  <a href="https://github.com/zankkas/capstan/releases/latest/download/capstan-skill.zip"><img src="https://img.shields.io/badge/Download%20Skill-.zip%20(Claude%20Desktop)-52525B?style=for-the-badge" alt="Download Skill .zip" /></a>
</p>

*For Claude.ai / Claude Desktop: download `capstan-skill.zip` and upload it under **Settings → Capabilities → Skills**. Then say **"capstan, set me up"**.*

<details>
<summary><strong>Or install via terminal or package manager (skills.sh, Claude Code, Codex, PyPI, Homebrew)</strong></summary>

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
- **CLI via PyPI or Homebrew:**
  ```sh
  uvx --from capstan-ops capstan preflight
  uv tool install capstan-ops
  # pipx install capstan-ops
  # brew install zankkas/tap/capstan
  ```

</details>

## What Capstan stops

- **Leaked keys:** Agents normally inherit your whole shell environment. Capstan hands a runner *only* the one named key that job needs.
- **Plaintext commits:** Secrets stay encrypted at rest, and `--scan` catches accidental key leaks before they land.
- **Unapproved ships:** Irreversible steps pause until the authorized repository owner comments `/approve` on GitHub.
- **Silent setup drift:** Missing tools or mismatched Project board columns fail closed before a run starts.

## The four guardrails

| Command | What it does |
|---|---|
| `capstan preflight` | Fail-closed host checks for Python, git, `gh`, and a secrets backend. |
| `capstan secrets` | Pluggable SOPS + age, Bitwarden (`bws`), or env-file storage, `--scan`, and `--exec`. |
| `capstan tracker` | Dry-run-first GitHub Project schema verification and `--create --commit`. |
| `capstan gate` | GitHub-native human gate over issue comments; exits 0 only on the owner's `/approve`. |

Nothing changes without `--commit`. Without it, every command prints a plan and stops.

<details>
<summary><strong>Full CLI walkthrough (step-by-step commands)</strong></summary>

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

</details>

<details>
<summary><strong>How secrets isolation &amp; the human gate work</strong></summary>

- **Secrets isolation:** `capstan secrets --workspace . --exec --keys OPENROUTER_API_KEY -- claude` launches the child process with a clean environment containing only `PATH`, `HOME`, `LANG`, and the exact keys you named. Ambient shell variables and vault tokens never enter the child process. (`--exec` provides environment isolation, not an OS sandbox; for untrusted code, run inside a container or VM.)
- **The human gate:** An authorized owner decides by commenting `/approve` or `/decline` on an issue. `capstan gate --issue N` reads the comments via `gh`, ignores unauthorized commenters, and exits `0` only when the latest owner decision is `/approve`. An agent must never post `/approve` or `/decline` on your behalf.

</details>

## Use in GitHub Actions

<details>
<summary><strong>Workflow YAML &amp; action outputs (<code>uses: zankkas/capstan@v2</code>)</strong></summary>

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

</details>

<details>
<summary><strong>Why v2 retired the agent runtime</strong></summary>

Capstan v1 shipped a local daemon and a six-patch fork of an agent runtime. A scored build-vs-buy bake-off proved that maintaining a forked runtime cost far more in patch tax and audit surface than pairing stock runners with standalone safety boundaries. See [`docs/ADR-0001-runner-agnostic-pivot.md`](docs/ADR-0001-runner-agnostic-pivot.md).

</details>

## Go deeper

- **Full CLI reference & schema:** [`docs/reference.md`](docs/reference.md)
- **Guided agent setup:** [`SETUP.md`](SETUP.md) and [`skills/capstan/SKILL.md`](skills/capstan/SKILL.md)
- **Sample configuration:** [`examples/capstan.toml`](examples/capstan.toml)
- **Roadmap & verification ledger:** [`ROADMAP.md`](ROADMAP.md)
- **Contributing & local tests:** [`CONTRIBUTING.md`](CONTRIBUTING.md)

## License

MIT. See [`LICENSE`](LICENSE).
