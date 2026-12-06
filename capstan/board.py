"""Board sync: one mirror issue per run, on the board, in the board's own words.

The requirement is observability, not a dashboard: what the loop is doing must be
visible where a person already looks. So every run capstan wakes gets one issue
carrying the `run` label, added to the project and moved between the loop's three
states — created when the run starts, closed when it ends.

Three properties keep the board honest:

- **A mirror, never an input.** Nothing here decides anything. Approvals stay with
  the run's own surface; closing a mirror decides nothing, and the body says so.
- **Idempotent by construction.** The state file remembers the issue per run and
  the state it was last published with, so a repeated tick edits nothing and never
  opens a second issue for the same run.
- **Only capstan's own runs.** The ledger of woken keys is the input, so the board
  cannot grow items for runs somebody else started.
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass

from . import github


class BoardError(RuntimeError):
    """The board cannot carry what the loop needs, and the fix is a person's."""


@dataclass(frozen=True)
class Board:
    project_id: str
    owner: str
    number: int
    repo: str
    label: str
    field_id: str
    options: dict[str, str]   # state role -> single-select option id


def board_from(found: dict, spec) -> Board:
    """Resolve the project's Status field and the loop's three options by name."""
    fields = {field.get("name"): field for field in found.get("fields") or []}
    field = fields.get(spec.field_name)
    if not field:
        raise BoardError(f"the project has no '{spec.field_name}' field; run `capstan tracker`")
    if field.get("type") != "single_select":
        raise BoardError(f"'{spec.field_name}' is {field.get('type')}, not a single-select; "
                         "capstan will not retype a live field")
    options = {option["name"]: option["id"] for option in field.get("options") or []}
    resolved = {}
    for role, name in spec.states.items():
        if name not in options:
            raise BoardError(f"'{spec.field_name}' has no option '{name}'; run `capstan tracker`")
        resolved[role] = options[name]
    return Board(project_id=found.get("id") or "", owner=spec.owner or "", number=spec.number or 0,
                 repo=spec.repo or "", label=spec.label, field_id=field.get("id") or "",
                 options=resolved)


TERMINAL = ("completed", "failed", "declined", "aborted")


def classify(run: dict) -> tuple[str, str]:
    """Engine state → (state role, one plain line). The board's vocabulary, not the engine's."""
    status = run.get("status")
    phase = next((item for item in run.get("phases") or [] if item.get("id") == run.get("phase")), {})
    label = phase.get("label") or run.get("phase") or ""
    if status == "waiting":
        return "in_progress", ("**Needs you** — the run is parked. Comment `/approve` or "
                               "`/decline` on this issue, or run `capstan gate`.")
    if status == "completed":
        return "done", "**Done** — the run completed."
    if status == "declined":
        return "done", "**Done** — declined at the approval gate; nothing further ran."
    if status in ("failed", "aborted"):
        why = " ".join(str(run.get("error") or status).split())[:200]
        return "done", f"**Stopped** — {why}"
    return "in_progress", f"**Working** — {label}." if label else "**Working**."


def mirror_title(record: dict) -> str:
    """The work, not the bookkeeping: a task id tells a person nothing."""
    subject = f"{record.get('repo', '')}#{record.get('number', '')} {record.get('title', '')}".strip()
    return f"[run] {subject or record.get('job', 'run')}"[:110]


def mirror_body(run: dict, record: dict, session: str) -> str:
    role, line = classify(run)
    started = time.strftime("%Y-%m-%d %H:%M", time.localtime((run.get("startedAt") or 0) / 1000))
    lines = [line, "",
             f"Run `#{record.get('taskId')}` · job `{record.get('job')}` · session `{session}`"
             f" · started {started}",
             "", "| phase | state | what it did |", "|---|---|---|"]
    for phase in run.get("phases") or []:
        summary = " ".join(str(phase.get("summary") or "").split())[:160]
        lines.append(f"| {phase.get('label') or phase.get('id')} | {phase.get('status')} | {summary} |")
    lines += ["", "---",
              "_Created and maintained by capstan. This issue is a mirror of a run: a"
              " comment decides, closing it decides nothing, and edits here are"
              " overwritten._"]
    return "\n".join(lines)


def sync(state: dict, *, engine, board: Board, commit: bool = False,
         log=lambda line: None) -> list[str]:
    """Bring the board up to the runs. Returns findings; an empty list is a clean sync.

    Without `commit` it says what it would do and writes nothing, and the state it
    returns is untouched — the same rule every other command follows.
    """
    runs = engine.runs()
    if runs is None:
        return [f"the engine at {engine.base} did not return its runs; the board was not touched"]

    findings: list[str] = []
    mirrors = state["mirrors"]
    for key, record in (state.get("woken") or {}).items():
        if not record.get("taskId"):
            continue  # a wake that never started has no run to mirror
        run = runs.get(str(record["taskId"]))
        if not run:
            log(f"    waiting: run #{record['taskId']} is not visible from the engine at "
                f"{engine.base}; if the engine was reinstalled, the ledger still remembers it "
                f"(clear [loop] state)")
            continue
        role, line = classify(run)
        signature = json.dumps([role, run.get("phase"), run.get("approval"), line])
        terminal = run.get("status") in TERMINAL
        mirror = mirrors.get(key)

        actions = []
        if mirror is None:
            actions.append("mirror")
        elif mirror.get("sig") != signature:
            actions.append("update")
        if terminal and not (mirror or {}).get("closed"):
            actions.append("close")

        if not commit:
            if actions:
                log(f"    would {' then '.join(actions)}: run #{record['taskId']} on "
                    f"{mirror_title(record)}")
            continue
        if not actions:
            continue

        try:
            if mirror is None:
                url = github.issue_create(board.repo, mirror_title(record),
                                          mirror_body(run, record, engine.session), board.label)
                mirror = {"number": int(url.rsplit("/", 1)[-1]), "url": url, "item": None,
                          "sig": signature, "closed": False}
                mirrors[key] = mirror
                mirror["item"] = github.item_add(board.owner, board.number, url)
                log(f"    mirrored: {url}")
            elif "update" in actions:
                github.issue_edit(board.repo, mirror["number"], mirror_body(run, record, engine.session))
                mirror["sig"] = signature
                log(f"    updated: mirror #{mirror['number']} → {role}")

            if mirror.get("item"):
                github.item_status(board.project_id, mirror["item"], board.field_id, board.options[role])

            if "close" in actions:
                # A closed issue that still reads Working is the board lying to the next reader.
                if mirror.get("item"):
                    github.item_status(board.project_id, mirror["item"], board.field_id,
                                       board.options["done"])
                github.issue_close(board.repo, mirror["number"])
                mirror["closed"] = True
                log(f"    closed: mirror #{mirror['number']} ({run.get('status')})")
        except github.GitHubError as error:
            findings.append(f"board sync stopped at run #{record['taskId']}: {error}")
            break
    return findings
