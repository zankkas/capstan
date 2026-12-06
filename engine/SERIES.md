# The engine series

Capstan installs [Pi Durable](https://github.com/disler/durable-pi) at a pinned
commit and applies the patch series below. The upstream tree is never forked: the
install is base + patches, so anyone can read every difference and an upstream
move is a rebase, not a merge.

| | |
|---|---|
| Upstream | `https://github.com/disler/durable-pi.git` |
| Base commit | `37165c619573dbaf425463038bbffecfe576beec` |
| Patches | 6 (`engine/series/*.patch`, applied in filename order) |
| Expected tree | `f5255227c740924eb8acac771f7f7dd7f7e148fd` |
| License | MIT (upstream); the patches are the same license |

## What the series adds

1. **SDK helpers, store retention, and lockfile cleanup** (`0001`): shared job retention and SDK job helpers.
2. **Tier-3 escalation gate** (`0002`): classifies destructive commands (`rm -rf`, `git reset --hard`, `git push --force`) so irreversible actions park for human approval, with configurable protected paths (`DEFAULT_PROTECTED_PATHS = ["_private/"]` plus per-device config).
3. **OpenCode-Go and device provider/role table** (`0003`): optional `opencode-go` provider and sidecar provider/role configuration table.
4. **Web search helper and domain filter** (`0004`): Brave / Firecrawl search primitives with explicit include/exclude domain filtering.
5. **Job engine core** (`0005`): per-call read-only subagent command guard, empty-turn retry, anti-collusion and E3/E4/E5 cost/identity/health gates, and configurable `DPI_GH_BOT` (defaults to `gh`).
6. **Optional workflow recipes** (`0006`): five example SOP jobs (proof-of-fix, triage, cross-agent review, research sweep, and merged-branch cleanup) in `apps/dpi-backend/src/recipes/`, registered only when `DPI_RECIPES=1` is set. Without `DPI_RECIPES=1`, the default engine registers only `workspace-snapshot`, `release-check`, and `change-watch`.

All patches are authored as `capstan <noreply@localhost>`.

## Verify by hand

```sh
git clone --filter=blob:none https://github.com/disler/durable-pi.git /tmp/dpi
cd /tmp/dpi && git checkout 37165c619573dbaf425463038bbffecfe576beec
git am --3way /path/to/capstan/engine/series/*.patch
test "$(git rev-parse 'HEAD^{tree}')" = f5255227c740924eb8acac771f7f7dd7f7e148fd
git status --short          # must be empty
```

`bin/capstan engine` performs the same verification, and refuses to run a
checkout whose tree it does not recognise.
