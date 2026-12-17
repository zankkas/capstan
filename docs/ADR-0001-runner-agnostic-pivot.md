# ADR-0001: Runner-Agnostic Pivot — Retiring the Pi Durable Fork

- **Status:** Accepted
- **Date:** 2026-12-17
- **Owner:** capstan maintainers
- **Supersedes:** the v1 runtime design (pinned Pi Durable install, 6-patch local fork, and daemon-side loop)

## Context

capstan v1 shipped a background coding-agent loop by owning the runtime. It
installed **Pi Durable** at a pinned commit, carried a six-patch local fork of that
runtime, and kept a daemon-side loop (`engine`, `loop`, `supervisor`, and a `stop`
command) that watched repositories, decided when to wake, and drove a run to a human
gate.

That design worked. It also carried real costs:

- **Patch tax.** Every upstream change to Pi Durable meant rebasing and re-verifying
  six local patches, rebuilding the pinned tree, and re-running the runtime's own
  suite. The patches carried security and control-plane boundaries: credentials,
  read-only guards, escalation gates, and workflow recipes. A fork that carries a
  safety boundary has to re-earn it on every rebase.
- **Audit surface.** A reviewer had to trust six applied patches, a daemon, and a
  second local state directory to say an unattended run was safe.
- **Local daemon.** Scheduling, the wake ledger, and approval polling lived on the
  operator's machine. Remote visibility reached only as far as the loop mirrored it,
  and reliability depended on one local process staying healthy.

To settle the question, we ran a scored build-vs-buy bake-off: the status quo (the
6-patch Pi Durable fork plus the local daemon around it) against a stock runner
setup using Machinist. It scored three dimensions: setup durability, remote
visibility, and execution/gate reliability.

## Decision

Retire the 6-patch Pi Durable fork, along with its engine, loop, supervisor, and
daemon-side `stop` path. Reshape capstan v2 as a thin, runner-agnostic safety and
ops layer:

- **Preflight:** fail-closed host checks for Python, git, `gh` (installed,
  authenticated, `repo` scope), and a secrets backend (`sops` + `age`, or `bws`).
- **Isolated secrets, including `--exec`:** SOPS + age, Bitwarden Secrets Manager, or
  a plaintext env-file. Reads show only names and `sha256` digests. `--exec` runs any
  runner or command in a clean child environment with only the named secrets, never
  ambient shell variables or vault tokens.
- **Tracker schema verification:** dry-run-first checks for the board field, its three
  states, and the `run` label. `--create --commit` writes the plan, and a populated
  board needs `--confirm`. Existing option IDs and order are preserved.
- **GitHub-native human gate:** `capstan gate --issue N` reads issue comments for the
  latest `/approve` or `/decline` from the authorized owner and exits 0 only on an
  owner approval. No daemon and no HTTP engine.
- **Composite GitHub Action:** one `uses: zankkas/capstan@v2` step for gate and secret
  scan modes, with the same exit codes as the CLI.

capstan no longer executes agent runs, owns a scheduler, or installs a runtime. The
operator picks the runner (Machinist, Claude Code, Codex, OpenCode, or CI), and
capstan supplies the safety boundary around it.

## Bake-off scorecard

Scores are weighted across the three dimensions below. The table records only the
overall weighted scores; the dimension evidence is qualitative.

| Dimension | The 6-patch Pi Durable fork (status quo) | Stock Machinist |
|---|---|---|
| Setup durability | A pinned runtime plus six local patches must be rebased and re-verified on every upstream change. Capstan also has to maintain the installed tree hash, and scheduler units and log locations are part of the install. | Stock runner with no local patch series to rebase or verify. Setup is the runner's own install plus repository configuration. Zero patch tax. |
| Remote visibility | Visibility depends on what the daemon-side loop mirrors onto the board. If the local process stops, the mirror can stop silently, so the GitHub view and the real state can diverge. | Runs and gates are visible where the work happens: GitHub issues, workflow runs, and comments. There is no separate local mirror to keep honest. |
| Execution/gate reliability | Approval polling and wake state live in a local daemon and state directory. A stopped process, a moved ledger, or a port still held can stall or double-fire a wake. | The human gate is a workflow gate in repository YAML: reviewable, versioned, and exercised by the same runner that runs the work. There is no bespoke daemon to keep alive. |
| **Overall (weighted)** | **3.1** | **4.6** |

Why the stock runner won:

- **Zero patch tax.** Stock Machinist carries no local patch series, so there is
  nothing to rebase, re-verify, or re-audit when upstream moves.
- **Native YAML gates.** The human gate is a workflow gate, not a custom daemon. A
  reviewer reads repository YAML instead of trusting an approval poller.
- **Over 5x cheaper automated audit runs, with a smaller review surface.** On the
  same automated security and hygiene audit job, the stock runner passed on the
  first pass at more than 5x lower model cost than the forked daemon setup. Human
  review shrank to one YAML gate configuration plus a stock runner instead of six
  patches and a local daemon.

The bake-off did not argue for dropping capstan's safety capabilities. It argued for
separating them from the runtime: preflight, credential isolation, board schema
checks, and an owner-only human gate stay. Execution becomes the runner's job.

## Consequences

- **Runner-agnostic pairing.** Operators pair capstan with Machinist, Claude Code,
  Codex, OpenCode, or CI. Capstan's commands and action stay the same whichever
  runner they wrap. `secrets --exec` hands a runner exactly the credentials it needs,
  and `gate` plus the composite action enforce the human decision.
- **The safety boundary stays in capstan.** Host preflight, credential isolation
  (`--exec`'s clean child environment), board schema verification, and the owner-only
  human gate remain capstan's responsibility and are tested as such.
- **capstan never owns execution.** No engine, no daemon, no scheduler, and no state
  directory coordinating wakes. If the runner stops, capstan is not the thing that has
  to be restarted to recover work.
- **Smaller audit surface.** The deliverable shrinks to a zero-dependency Python CLI
  (four commands: `preflight`, `secrets`, `tracker`, `gate`), an Agent Skill, and a
  composite GitHub Action. The retired fork's six patches, daemon units, and
  engine-side suite leave the repository.
- **Migration.** Existing v1 workspaces keep their `[tracker]`, `[tracker.states]`,
  and `[secrets]` configuration. `[loop]` is removed and rejected as an unknown
  table. Operators who relied on the daemon-side loop move scheduling and wake logic
  to the runner they choose (or a CI workflow), and use `capstan gate` or the action
  for the human decision.
- **Explicitly out of scope.** capstan v2 does not provide a scheduler, background
  process supervision, or a run ledger. Choosing a runner and scheduling it remains
  the operator's decision.
