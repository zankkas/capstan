---
name: capstan
description: >
  Install and verify the capstan agent loop: preflight, board schema, secrets,
  pinned engine, watcher/judge/wake glue, schedule, and kill switch. Use when
  asked "capstan, set me up" or handing over the capstan repo.
---

# Capstan

**Why:** the human wants a loop that runs on their own repositories, asks before
anything irreversible, and can be stopped. They should answer four questions and
watch. Every layer in this skill is verified by reading the machine back. A plan
printed is not a pass, and this skill never reports one.

## The grammar, before anything else

`bin/capstan <command> --verb` plans. `--commit` writes. There is no other way to
write, and `capstan stop` deliberately has no flag. If a command printed a plan
and exited 0, **nothing happened yet**: say so, and do not tell the human a layer
is done.

## Steps

1. **Look before you install.** `bin/capstan supervisor`, `bin/capstan engine`,
   `ls ~/.capstan`. An existing install is re-entered, not overwritten: report what
   exists, and ask before installing a second copy. Never reuse an old
   `~/.capstan` on a fresh machine, since sharing old state proves nothing.
2. **Preflight.** `bin/capstan preflight`. Show its output verbatim. If a group
   reports findings, fix what the message names (usually `gh auth refresh`) and
   re-run. Do not continue on a finding you decided was harmless.
3. **Ask the four questions, one at a time, in plain language:**
   - **Workspace directory:** where the engine session, `capstan.toml`, and
     secrets live (not this clone).
   - **Repositories to watch:** `owner/name` repositories owned by the human
     (mirror issues open in the tracker repo, never in someone else's repo).
   - **Board:** GitHub Project number and title (or create a fresh one with
     `gh project create`).
   - **Provider and model:** `openrouter`, `opencode-go`, or `faux/echo` for an
     offline smoke pass.
   Write `capstan.toml` yourself at the **workspace root**, not in this clone.
   Every command then takes `--config <workspace>/capstan.toml`. Never ask for a
   credential value in chat, and never echo one.
4. **Workspace.** If it is a Plim checkout, follow its `SETUP.md` and run its
   doctor until it prints `no drift found`. Otherwise confirm the directory exists
   and is where the agent should work.
5. **Tracker.** `tracker --create` first (mirror issues and the `run` label live
   in the tracker repo, not in each watched one), read the plan out loud, then
   `tracker --create --commit` and check it prints `verified: board now carries
   the schema`. A populated board needs `--confirm "<title>"`; if the board's
   words differ from capstan's, add `[tracker.states]` to `capstan.toml` rather
   than renaming anything.
6. **Secrets.** Ask whether the human wants local `sops-age` (default) or `bitwarden` (`bws`) and record `[secrets]` in `capstan.toml`. Run this layer with `--config <workspace>/capstan.toml` or pass `--workspace <workspace>`: check the absolute path printed in the header. Run `secrets --install --commit` (or follow the printed command), then `secrets --init --commit`. For `sops-age`, ask the human to pipe `DPI_TOKEN` and the provider key in (`printf '%s' "$VALUE" | bin/capstan secrets --config "$CFG" --set NAME --commit`); for `bitwarden`, confirm keys exist in their Bitwarden vault. Verify `secrets` prints `sha256:…` per secret, `DPI_TOKEN` is at least 32 characters, and `secrets --scan` passes. On a host without `sops` or `bws`, explain what `tier = 0` (`env-file`) trades off before using it.
7. **Engine.** `engine --install --commit`, then `engine --suite`. If you install it
   anywhere but `~/.capstan/engine`, pass the same `--directory` to
   `supervisor --install`: it defaults to the standard checkout, and a valid
   checkout in the wrong place will run in your units without complaining. This takes
   minutes and needs `node` and `npm`. Do not point `--directory` inside a
   checkout of this repository: its `engine/` is the patch series, not an engine.
   A pass is `verified: the engine is at the pinned tree` plus a green suite.
8. **Glue.** Write `[loop]`, then `loop` (status), then `loop --tick` and read the
   candidates it names. A dry tick that writes no state file is the proof that a
   committed one is the only thing that acts. Wake only when the human has a real
   issue that names its files and rollback, or says they want the probe.
8b. **The ledger.** `[loop] state` is the wake ledger, and the unit and your own
   `loop` calls must read the same file or one issue wakes twice. `loop` prints
   the path it is using; if you ever see two runs for one issue, that line is the
   first thing to compare.

9. **The gate.** Tell the human both ways to answer a parked run, once it exists:
   comment `/approve` or `/decline` on the mirror issue, or `bin/capstan gate`
   and `bin/capstan gate --approve <task> --commit`. A tick applies it once, and
   only from the board owner. Never write that comment yourself.
10. **Supervisor.** `supervisor --install --commit`. It needs `[loop] model`, and
    it refuses to install around a missing engine. A pass is a created session,
    `verified: the engine answers and the schedule is loaded`, and one fire on its
    own; read the tick log rather than assuming. If the install names the
    engine's last error, it failed: fix that, do not re-run and hope. On macOS,
    tell the human that a Mac which reboots without a GUI login runs no agent.
11. **Kill switch.** `bin/capstan stop --config "$CFG"`, and read its verdict. If
    it reports a port still listening, something else holds it: name it, do not
    kill it.
12. **Report.** Which layers verified, what the loop watches, where the tick log
    is, and the one command that stops it. Report the state that exists, not the
    state intended.

## Non-negotiables

- **Do not approve a run for the human**, not to test and not to finish the demo.
  The gate exists so a person decides; approving on their behalf removes the only
  guarantee the product makes.
- **Do not install on a machine you were not given.** A server or a laptop belongs
  to someone; ask them first, in words.
- **Do not edit unit files, `secrets.enc.yaml`, or `~/.capstan/age.key` by hand.**
  Re-run the command that generates them.
- **A finding is not noise.** Every command that reports findings exited non-zero
  on purpose; escalating it is the job, deciding it is fine is not.

## Completion criterion

All eight layers verified by their own read-back, one wake mirrored on the board,
and `capstan stop` proven. If any step fails or remains unverified, the install is
not finished and the report says which step and why.
