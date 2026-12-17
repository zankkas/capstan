# Capstan

<!-- capstan:gateway: persistent install gateway. Keep this file thin. -->

*Safety and ops for any coding-agent runner.*

Capstan is a runner-agnostic safety and ops layer: host preflight, isolated
secrets, GitHub Project schema checks, and a GitHub-native human gate. It does
not execute agent runs; pair it with the runner you choose (Machinist, Claude
Code, Codex, OpenCode, or CI).

## The setup ritual

When the human says **"capstan, set me up"** (or hands you this repository to
install):

1. Read `skills/capstan/SKILL.md` and follow it step by step (use `SETUP.md` as
   the command & error reference). Ask the questions one at a time in plain
   language; the human edits no files.
2. Verify each layer by reading the machine back. If a command prints a plan
   without `--commit`, nothing happened yet; say so.
3. Never approve a run or post `/approve` for the human, never ask for or echo a
   secret value, and never install onto a machine without explicit permission.

## If the human is exploring or contributing

- Read `README.md` for the overview and `docs/reference.md` for full CLI details.
- Read `docs/ADR-0001-runner-agnostic-pivot.md` for why capstan is runner-agnostic.
- Read `CONTRIBUTING.md` before modifying capstan itself.
