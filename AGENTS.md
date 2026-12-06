# Capstan

<!-- capstan:gateway — persistent install gateway. Keep this file thin. -->

*Install and check an agent loop.*

Capstan sets up an autonomous agent loop that runs on your repositories, parks
irreversible actions for human approval, and stops cleanly with one command.

## The setup ritual

When the human says **"capstan, set me up"** (or hands you this repository to
install):

1. Read `skills/capstan/SKILL.md` and follow it step by step (use `SETUP.md` as
   the command & error reference). Ask the four questions one at a time in plain
   language; the human edits no files.
2. Verify each layer by reading the machine back. If a command prints a plan
   without `--commit`, nothing happened yet — say so.
3. Never approve a parked run on the human's behalf, never ask for or echo a
   secret value, and never install onto a machine without explicit permission.

## If the human is exploring or contributing

- Read `README.md` for the overview and `docs/reference.md` for full CLI/architecture details.
- Read `CONTRIBUTING.md` before modifying capstan itself.
