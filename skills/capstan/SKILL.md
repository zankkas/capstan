---
name: capstan
description: >
  Set up capstan v2's runner-agnostic safety and ops layer around any coding
  agent runner: host preflight, workspace capstan.toml, GitHub Project schema
  check, isolated secrets, clean-env runner launch via `secrets --exec`, and a
  GitHub-native human gate. Use when asked "capstan, set me up" or when handed
  the capstan repository.
---

# Capstan

**Why:** the human wants a safety and ops layer around the runner they already
use — host preflight, isolated secrets, a board that matches its schema, and a
human decision that lives in GitHub — without capstan owning execution. They
answer a few plain-language questions and watch; you write every file and read
the machine back at each step.

Capstan v2 is runner-agnostic. It wraps any runner (Machinist, Claude Code, Codex,
OpenCode, CI, or another command); it does not execute agent runs itself and has
no daemon or scheduler. There are four commands: `preflight`, `secrets`,
`tracker`, and `gate`.

## The grammar, before anything else

`capstan <command> --verb` plans. `--commit` is the only thing that writes, and it
is valid only with `tracker --create`, `secrets --init`, `secrets --set`, and
`secrets --install`. After `--commit`, the command re-reads the target and reports
whether it matches. Exit codes: `0` ok, `1` drift/findings, `2` usage. If a
command printed a plan and exited 0, **nothing happened yet**: say so, and never
report a layer as done until its `--commit` (or read-only check) passes and you
have read the result back.

**Workspace guard.** `capstan.toml` lives at the workspace root, and the workspace
is `--workspace DIR` if given, else the directory holding the resolved config
file. `secrets --init`, `--set`, and `--exec` write, or launch a child that can,
so they **require** one of those two and refuse when neither exists:

```text
secrets: no workspace — pass --workspace DIR or run where capstan.toml lives
```

They never guess the current directory. `secrets --scan` and a plain status read
may fall back to the current directory. Any write path that escapes the workspace
(for example `[secrets] file = "../escape.yaml"`, refused as
`secrets: secrets file '../escape.yaml' escapes workspace <workspace>`) is a
hard refusal, not an obstacle to route around.

## Ask the human first (one question at a time)

Ask in plain language; the human edits no files.

1. **Which directory is the workspace?** It is where `capstan.toml` and the
   secrets file live, and where `--exec` starts the runner. It is not this clone.
2. **Which runner will you use, and which credential names does it need?** Ask
   for names only (`OPENROUTER_API_KEY`, `ANTHROPIC_API_KEY`, ...), never values.
3. **Which GitHub repository and Project board?** Get `owner/name`, and if they
   use a Project board its owner, number, and exact title. Ask which GitHub login
   may approve; it defaults to the repository owner (the part before `/`). If they
   do not use a board, say so and skip the tracker layer.
4. **Which secrets backend?** `sops-age` (default), `bitwarden` (`bws`), or
   `env-file` only when the host is constrained and the human accepts a plaintext
   file at `0600`. Explain that `env-file` does not make preflight pass silently:
   it keeps reporting the missing backend.

Never ask for a credential value in chat and never echo one. Never post
`/approve` or `/decline` for the human. Ask before installing anything on a
machine that is not theirs.

## Steps

1. **Look before you write.** Check what exists at the workspace (`capstan.toml`,
   an existing secrets file, `.sops.yaml`, any other tool's setup). Re-enter what
   exists; do not overwrite it. Ask before installing on a machine that is not the
   human's.

2. **Preflight.** Run `capstan preflight` and show its output verbatim. It checks
   exactly four groups: `python` (≥ 3.11), `git`, `gh` (installed, authenticated,
   `repo` scope), and `secrets` (`sops` + `age` or `bws`). Fix what a finding names
   and re-run; do not continue past a finding you decided was harmless. A
   non-failing note means the token lacks the `project` scope (`read:project` reads
   a board but cannot create fields): tell the human, and before a committed
   tracker write have them run `gh auth refresh -s project`. On a host with no
   `sops`/`age`/`bws`, do not silently choose `env-file`: explain the tradeoff and
   note that preflight keeps reporting the missing backend.

3. **Workspace and `capstan.toml`.** Write `capstan.toml` at the workspace root
   from the answers. Use only `[tracker]`, `[tracker.states]`, and `[secrets]`;
   never write a `[loop]` table (the retired v1 table is rejected as an unknown
   table). A board with its own wording gets a `[tracker.states]` mapping, never a
   rename. Use the shape in `examples/capstan.toml` / `SETUP.md`.

4. **Board schema (`tracker`).** If the human uses a Project board, first run
   `capstan tracker --config <workspace>/capstan.toml --create` to print the plan,
   and read it out loud. A committed write is a separate step:

   ```sh
   capstan tracker --config <workspace>/capstan.toml --create --commit
   ```

   - A board that already matches prints `planned: nothing to do`; a committed
     write reads the board back and prints `verified: board now carries the schema`
     (or fails with `still does not match`).
   - **A board that already holds items refuses to be written unless its exact
     title is repeated with `--confirm "<title>"`.** Pause, ask the human to
     confirm which board it is, quote the exact title from the refusal, and only
     then pass `--confirm`. Never guess the title.
   - **Never rename a live board's options** to match capstan's words. Map the
     board's exact wording (including case) under `[tracker.states]`. Existing
     option IDs and order are preserved; new options are appended.
   - A wrong-type field is reported as a `manual:` step; a human fixes it. Capstan
     never retypes a field that holds values.
   - If the token lacks `project`, the write is refused with the refresh command;
     have the human run `gh auth refresh -s project` and re-run `--commit`.

5. **Secrets.** Record the chosen provider under `[secrets]`.

   ```sh
   capstan secrets --config <workspace>/capstan.toml --install            # plan
   capstan secrets --config <workspace>/capstan.toml --install --commit   # userland install, if planned
   capstan secrets --config <workspace>/capstan.toml --init --commit      # expect: verified: the secrets layer is ready
   printf '%s' "$VALUE" | capstan secrets --config <workspace>/capstan.toml --set NAME --commit
   capstan secrets --config <workspace>/capstan.toml                      # names + sha256:<12 hex> digests
   capstan secrets --config <workspace>/capstan.toml --scan               # expect: scan: ok
   ```

   - **Store each credential by name, one at a time.** The human pipes the value
     in (`printf '%s' "$VALUE" | ... --set NAME --commit`) or types it at the
     no-echo prompt; ask only for names. **Never ask for a value in chat, never
     echo one, never pass one as a flag, never write one into a file or log.**
   - Without `--commit`, `--set NAME` prints only a plan (`planned: set 'NAME' —
     dry run, nothing written; add --commit to store it`). After `--commit`,
     expect `stored: NAME` and `verified: read back as sha256:<12 hex>`.
   - Status prints names and `sha256` digests only; if the layer has findings it
     prints them and exits 1. Fix `--init --commit` first, not `--set`.
   - `--scan` fails on high-confidence secret shapes in tracked files (`tests/`
     allowlisted unless `--strict`); it never prints a matched value.
   - `bitwarden`: values live in Bitwarden Secrets Manager; `--set` is refused.
     `--init --commit` stores the token at `~/.capstan/bws.token` (`0600`) or
     names the missing step; confirm the required keys exist in the vault.
   - **Workspace guard:** if `--init`, `--set`, or `--exec` is run without
     `--workspace` or a resolved config root, it refuses with
     `secrets: no workspace — pass --workspace DIR or run where capstan.toml
     lives` (exit 2). Do not invent a workspace or treat the current directory as
     one: pass `--workspace DIR` or `--config <workspace>/capstan.toml`.
   - Never hand-edit `secrets.enc.yaml`, `~/.capstan/age.key`, or
     `~/.capstan/bws.token`; re-run the command that generates them.

6. **Run any runner through `secrets --exec`.** Prepare the exact command for the
   human's runner:

   ```sh
   capstan secrets --workspace <workspace> --exec --keys K1,K2 -- <runner-command>
   # e.g.   -- claude      or      -- /opt/tools/my-runner
   ```

   - The child starts with a clean environment containing only `PATH` (constructed:
     package-manager dirs, `~/.local/bin`, then system dirs — not the shell's
     `PATH`), `HOME`, `LANG`, and exactly the secrets named by `--keys`, as
     environment variables of the same name. Ambient shell variables and vault
     tokens (`BWS_ACCESS_TOKEN`, `SOPS_AGE_KEY_FILE`) are never inherited.
   - The child's working directory is the workspace; its exit code is propagated.
     A missing named secret fails before the child starts; with `--keys` omitted
     the child still gets a clean env with zero secrets. `--json` is not valid with
     `--exec`. `--exec` requires `--workspace` or a resolved config root.
   - **Never export the secrets into the shell, never tell the human to
     `source secrets.env`, and never pass ambient variables or vault tokens into
     the runner.** `--exec` is the boundary; use it for anything the runner needs.
   - A runner installed outside that constructed `PATH` must be named by absolute
     path after `--`.
   - Verify the boundary without printing a value — never run `/usr/bin/env` or
     `echo "$NAME"` under `--exec`:

     ```sh
     capstan secrets --workspace <workspace> --exec --keys NAME -- /bin/sh -c \
       'test -n "$NAME" && echo named-secret-present; test -z "$BWS_ACCESS_TOKEN" && echo no-vault-token; test -z "$SOME_AMBIENT" && echo no-ambient'
     ```

   - `--exec` isolates the environment, not the filesystem: the child runs as the
     same user with the user's filesystem access. For untrusted code, say so and
     suggest a container or VM. Running the runner itself is the human's call.

7. **Human gate and optional action.** The human decides by posting a comment line
   that starts with `/approve` or `/decline` (case-insensitive; trailing text
   after a space is allowed) on the issue. Only the authorized owner's decision
   counts — the repository owner by default, or the login passed as `--owner`.

   ```sh
   capstan gate --issue N --repo <owner/name>        # or --config <workspace>/capstan.toml
   capstan gate --issue N --repo <owner/name> --json
   ```

   - Exit `0` only when the owner's latest `/approve` is the latest owner
     decision. Pending, declined, unauthorized, and GitHub read errors exit `1`;
     usage errors exit `2`.
   - With `--json`, report `status` (`approved|declined|pending|unauthorized|error`),
     `decision` (`approve|decline|` empty), `author`, `url`, and `decided_at`
     as the command returns them.
   - An unauthorized commenter's `/approve` **does not decide** and **never
     overrides the owner's decision**. If the only decision comments are from
     someone other than the owner, the status is `unauthorized` and the exit code
     is `1` — never report that as approved. The latest owner decision wins.
   - `capstan gate` only reads; it never posts a comment and never approves. If
     the human wants the gate in CI, show the `uses: zankkas/capstan@v2` snippet
     from `README.md` (`mode: gate` or `mode: scan`) and remind them the calling
     workflow needs `permissions: issues: read` (and `contents: read` for
     checkout). The action exits 0 only on approved (`gate`) or clean (`scan`).
   - **Tell the human how to decide; never decide for them.**

8. **Report.** State which layers were verified by their own read-back, give the
   exact runner command and the gate command, and name any layer that remains
   unverified. Report the state that exists, not the state intended.

## Non-negotiables

- **Never approve for the human.** Do not post `/approve` or `/decline` on their
  behalf, not to test and not to finish a demo. `capstan gate` is read-only; the
  decision belongs to the human.
- **Never ask for or echo a secret value.** Names only in chat; values enter via
  stdin or a no-echo prompt; never a flag, never a log line, never a chat message.
  Verify with `sha256` digests and `--scan`, never by printing the value.
- **Never write outside the workspace.** `capstan.toml`, the secrets file, and
  anything else you create live at the workspace root. A workspace-guard refusal
  is final. Do not edit generated secrets files or keys by hand.
- **Never install on a machine that is not the human's** without explicit
  permission in this conversation.
- **A finding is not noise.** Every command that reports findings exited non-zero
  on purpose; escalate it, do not wave it through.
- **Do not add a write path.** `--commit` is the only thing that writes; never
  hand-edit a target a committed command manages.

## Completion criterion

Setup is complete when all of these are true and verified by reading back:

- `capstan preflight` exits 0, with any advisory note read out loud;
- `capstan.toml` sits at the workspace root and uses only `[tracker]`,
  `[tracker.states]`, and `[secrets]`;
- the board check passes, or `--create --commit` was re-read as `verified: board
  now carries the schema` (when a board is used);
- the secrets layer is ready (`verified: the secrets layer is ready`), every
  required credential appears by name with a `sha256:` digest, and `--scan` is
  clean;
- the exact `capstan secrets --workspace <workspace> --exec --keys ... -- <runner>`
  command is handed over with the clean-env contract explained;
- the human knows to comment `/approve` or `/decline` and how to run
  `capstan gate --issue N --repo <owner/name>`.

If any step fails or remains unverified, the setup is not finished; say which
step and why.
