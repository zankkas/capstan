# Roadmap: the execution ledger

Overview lives in `README.md`; detailed CLI/architecture reference lives in
`docs/reference.md` and `engine/SERIES.md`. **This file owns order and progress.** One row is `next` at a time.

**The rule:** a slice is done when its "Verified by" column is observed in a
run, not merely when code exists.

| # | Slice | Goal | Verified by | Status |
|---|---|---|---|---|
| 1 | Checks | `preflight` and a read-only `tracker` check, failing closed | 14 tests; clean run on macOS | **done** 2026-11-28 |
| 2 | Tracker creation | `tracker --create` creates the missing field, options and `run` label; a mapping file lets an existing board keep its own vocabulary | dry-run changes nothing; `--commit` is idempotent on a second run; a mapped board passes unchanged | **done** 2026-11-28 (46 tests; mutations run live on a throwaway project, preserving existing option ids; populated-board guard verified) |
| 3 | Secrets | Pluggable secrets interface (`sops + age`, `bitwarden` via `bws`, `env-file`); read keys as `sha256` without printing values | a workspace decrypts or fetches secrets into child env only, never leaking vault tokens or plaintext | **done** 2026-12-06 (SOPS + age live read-back verified 2026-11-28; Bitwarden `bws` live smoke test + pluggable factory verified 2026-12-06; 239 tests) |
| 4 | Engine | Pi Durable at a pinned commit, clean 6-patch series, zero PII | engine self-check passes; 78 tests pass on faux provider (`DPI_RECIPES=1` optional); clean install from base | **done** 2026-12-06 (6 logical patches, tree `f5255227…`; type check and 78 engine tests pass with and without `DPI_RECIPES=1`) |
| 5 | Glue | watcher/judge/wake and board sync, parameterised on workspace, repos, schedule, budget | one wake end to end against stub; judge slot selectable (`rules`, `model`, `external`) | **done** 2026-11-28 (149 tests; live wake, mirror lifecycle, `/approve` gate, and `loop --sync --commit` verified) |
| 6 | Supervisor | launchd and systemd units with an explicit `PATH`; one kill switch | the schedule fires once unattended; one command stops both scheduler and engine | **done** 2026-11-28 (187 tests; verified live on macOS launchd and Linux systemd including `capstan stop`) |
| 7 | Entry | `SETUP.md`, `AGENTS.md`/`CLAUDE.md` gateway, `capstan` skill, real-model coding run, and stranger rung | real-model `SOP 1` proof-of-fix runs end-to-end; clean-room tests pass; stranger on a clean machine reaches one approved job | **blocked** (stranger rung open; 239 offline tests + real-model `SOP 1` verified 2026-12-06) |
| 8 | After v1 | `board --json` renderer; container image; optional messaging hook | not part of acceptance | todo |

## Verification evidence

1. **Clean macOS & Linux rungs (2026-11-28):** Verified preflight, tracker schema creation (`--confirm` guard), SOPS + age `sha256` read-back, engine install/suite, `loop --tick --commit`, `/approve` mirror closure, launchd (macOS) & systemd (Linux) unattended timers, and `capstan stop`.
2. **Cold reader & model judge (2026-11-28):** A fresh reader completed the setup path from the repo alone; `judge = "model"` (`openrouter/z-ai/glm-5.3-flash`) woke a probe issue for `$0.0001`.
3. **Real-model `SOP 1` proof-of-fix (2026-12-06):** Isolated engine on port `4791` with `DPI_RECIPES=1` and `openrouter/z-ai/glm-5.3-flash` ran `sop1-proof-of-fix` end-to-end against a private throwaway Python probe repo (`$0.0014`, 6,875 input / 560 output tokens):
   - `ingest` (`#1 on main@9ce0769`) → `reproduce` (`RED confirmed (exit 1)`) → `diagnose` (read-only boundary-bug RCA) → `fix` (1-line fix `n >= 1`, GREEN verified) → `approve` (parked `waiting` at human gate) → `publish` (opened draft PR #2 on `sop1/issue-1` after approval) → `capstan stop` closed port `4791`.
4. **Clean-room control-plane hardening & Bitwarden adapter (2026-12-06):** 239/239 offline tests pass with isolated `HOME`, `secrets --scan` clean, `engine/series/` rebuilt as 6 clean logical patches (`f5255227…`), and Bitwarden Secrets Manager (`bws`) shipped alongside SOPS + age and wheel packaging.

**Still open for v1 completion:** the external **stranger rung**: someone who did not build the kit cloning on their own machine and reaching one approved job using `SETUP.md` and `skills/capstan/SKILL.md`.

## Where a session starts

1. Read `ROADMAP.md` (this file) and the first non-`done` row.
2. Read `README.md`, `docs/reference.md`, and `CONTRIBUTING.md`.
3. Work. Flip the row when the "Verified by" criterion is observed, with evidence.
