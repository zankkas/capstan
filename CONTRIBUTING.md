# Contributing to Capstan

- `ROADMAP.md` tracks slices and verification evidence. A slice is done when its
  "Verified by" criterion is observed, not merely written; **done in-repo** does
  not claim a release or a live GitHub run.
- Run the offline suite with an isolated home before contributing:

```sh
HOME=$(mktemp -d) python3 -m unittest discover -s tests -v
# or:
uv run --no-project --with pytest pytest -q
python3 -m capstan.cli secrets --scan
```

- Keep `capstan.toml`, the shipped docs, tests, and examples free of personal
  paths, emails, and credentials. Config and examples must use only the v2 tables
  (`[tracker]`, `[tracker.states]`, `[secrets]`); the retired v1 `[loop]` table
  is rejected.
- Skill changes under `skills/capstan/` require a fresh reasoning pass of the
  eval cases and a new line in `skills/capstan/evals/RUNS.md`.
- Do not approve on a human's behalf, and do not add a command that posts
  `/approve` or `/decline`; the gate is read-only by design.
- A finding is not noise: commands that report findings exit non-zero on purpose.
  Keep new checks fail-closed and keep `--commit` the only write path.
