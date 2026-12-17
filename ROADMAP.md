# Roadmap: v2 slices and verification

Overview lives in [`README.md`](README.md); detailed CLI/architecture reference
lives in [`docs/reference.md`](docs/reference.md) and the pivot rationale in
[`docs/ADR-0001-runner-agnostic-pivot.md`](docs/ADR-0001-runner-agnostic-pivot.md).
**This file owns order and progress.**

**The rule:** a slice is done when its "Verified by" criterion is observed, not
merely when code exists. **"Done in-repo"** means the code, docs, and offline tests
exist on this branch; it does not claim a published release or a live GitHub run.

The retired v1 runtime layer — the 6-patch `Pi Durable` fork, `engine`, `loop`,
`supervisor`, and the daemon-side `stop` path — is removed from the repository and
is not on this roadmap. capstan v2 is the runner-agnostic safety and ops layer only.

## Slices

| # | Slice | Goal | Verified by | Status |
|---|---|---|---|---|
| 1 | Preflight | Fail-closed host checks for the v2 surface: `python` (3.11+), `git`, `gh` (installed, authenticated, `repo` scope), and a secrets backend (`sops` + `age` or `bws`); advisory note when the token lacks the `project` scope. | offline unit tests for every group and the advisory note; `capstan preflight` reports four `ok` groups on the development host; `--json` shape matches the four groups. | **done in-repo** 2026-12-17 |
| 2 | Workspace guard and v2 config | `capstan.toml` at the workspace root with only `[tracker]`, `[tracker.states]`, `[secrets]`; `[loop]` rejected as an unknown table; workspace from `--workspace` or the config root; `--init`, `--set`, `--exec` require an explicit workspace/config root; writes escaping the workspace refused. | offline unit tests for schema parsing/rejection, workspace resolution, explicit-workspace refusal, escape refusal, and read-only cwd fallback; `examples/capstan.toml` parses under the v2 schema. | **done in-repo** 2026-12-17 |
| 3 | Secrets and `--exec` | Pluggable `sops-age`, `bitwarden` (`bws`), and `env-file` adapters; name + `sha256` digest read-back; `--init`/`--set`/`--scan`/`--install`; `--exec` launches any runner with a clean child env carrying only the named secrets. | offline unit tests for adapters, readiness findings, digest read-back, scan allowlist/`--strict`, `--exec` clean env (no ambient or vault tokens), workspace cwd, exit-code propagation, missing-secret failure before spawn, and refusal of `--json`/bad key names. | **done in-repo** 2026-12-17 |
| 4 | Tracker schema | Dry-run-first check and `--create --commit` for the single-select field, three states (mappable via `[tracker.states]`), and `run` label; populated-board `--confirm` guard; existing option IDs and order preserved; wrong-type field reported as a manual step, never retyped. | offline unit tests for plan/apply/verify, idempotent re-run, populated-board guard, option preservation, manual-step blocking, and `project` scope refusal; confirmed by code review that no live `--commit` path exists outside `--commit`. | **done in-repo** 2026-12-17 |
| 5 | Human gate | `capstan gate --issue N` reads issue comments for the latest `/approve` or `/decline` from the authorized owner; exit 0 only on an owner approval; pending/declined/unauthorized/error otherwise; `--json` shape; no daemon and no writes. | offline unit tests for decision parsing (line start, case, trailing text), latest decision ordering, unauthorized non-override, owner default and `--owner` override, exit codes, JSON fields, and read-error behavior; the command has no write path. | **done in-repo** 2026-12-17 |
| 6 | Composite GitHub Action | `action.yml` at the repo root: `gate` and `scan` modes, inputs `mode`/`issue`/`repo`/`owner`/`path`/`strict`, outputs `status`/`decision`, exit codes propagated, `GH_TOKEN` from the workflow token. | offline tests validate the action's structure (six inputs, two outputs, branding, composite step running `python3 -m capstan.cli` directly) and smoke-run both modes, including scan clean/findings/strict/path and gate approved/unauthorized/pending/missing-issue. | **done in-repo** 2026-12-17 |
| 7 | Docs, ADR, skill, evals | README, SETUP, this roadmap, reference, ADR-0001, the `capstan` skill, its eval cases, and `examples/capstan.toml` describe the v2 surface only; dual-entry onboarding; sanitized build-vs-buy bake-off ADR. | docs consistency grep shows only the intentional removed-v1 references; ADR privacy grep is clean; skill eval cases pass against the final `SKILL.md` (recorded in `skills/capstan/evals/RUNS.md`); `examples/capstan.toml` loads under the v2 schema. | **done in-repo** 2026-12-17 |

## Not claimed as done

- **v2 tag and publication on GitHub.** The docs describe the repository's v2
  surface (`uses: zankkas/capstan@v2`, version 2.0.1); no release, tag, or package
  publication is claimed by this roadmap.
- **Live end-to-end smoke against a real Project board and real issue comments.**
  The offline suite covers the logic with mocked `gh`. Before relying on a live
  write, run the checks against a throwaway repository/project and read the
  read-back (`tracker --create` then `--create --commit --confirm "<title>"`;
  `gate --issue N` on an issue with a test comment), then verify `secrets --exec`
  with the runner you chose.
- **Richer scan patterns.** `secrets --scan` intentionally checks high-confidence
  secret shapes only and allowlists `tests/` unless `--strict`. Broader detection
  is future work, not a shipped promise.
- **Additional secrets adapters.** The adapter registry (`register_adapter`) is
  the extension point; only `sops-age`, `bitwarden`, and `env-file` ship today.
- **Scheduling or run supervision.** By design capstan has none: choosing a
  runner, scheduling it, and restarting it remain the operator's job.

## Verification evidence

1. **Offline unit suite.** `uv run --no-project --with pytest pytest -q` (or
   `python3 -m unittest discover -s tests`) is green on the branch, covering
   preflight, schema/config (including rejection of the retired `[loop]` table),
   secrets adapters and `--exec` isolation, workspace guards, tracker
   planning/apply/preservation, gate evaluation and exit codes, and the composite
   action's structure plus both modes. No network or live credentials are used.
2. **Host preflight.** `python3 -m capstan.cli preflight` on the development host
   reports `python: ok`, `git: ok`, `gh: ok`, `secrets: ok` and exits `0`.
3. **Secret scan.** `python3 -m capstan.cli secrets --scan` on the repository
   prints `scan: ok`.
4. **Config.** `examples/capstan.toml` loads under the v2 schema; a config carrying
   a stale `[loop]` table is rejected with `unknown table(s): loop; known tables
   are tracker, secrets`.
5. **Docs and privacy.** The docs consistency grep leaves only intentional "removed
   in v1" references; the repository privacy grep returns zero hits; the ADR's
   privacy grep returns zero hits; the skill eval run is recorded in
   `skills/capstan/evals/RUNS.md`.

## Where a session starts

1. Read this file, then [`README.md`](README.md) and
   [`docs/reference.md`](docs/reference.md).
2. Read [`docs/ADR-0001-runner-agnostic-pivot.md`](docs/ADR-0001-runner-agnostic-pivot.md)
   for why the runtime was retired.
3. Read [`CONTRIBUTING.md`](CONTRIBUTING.md) before modifying capstan.
4. Work. Flip a row from planned to **done in-repo** only when its "Verified by"
   criterion has been observed, and record the evidence here.
