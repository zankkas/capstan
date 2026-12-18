"""`capstan check` — fail-closed engineering invariants for the current diff.

The rules are declared in the workspace's `capstan.toml` under `[check]`:
protected paths that can never be touched, ceilings on changed and deleted
lines, and required commands that must exit zero. The comparison is the
committed diff from the merge base with `--base` to `HEAD`.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

from .. import gitops, schema, workspace

OK, DRIFT, USAGE = 0, 1, 2


def _run_required(workspace_path: Path, command: str) -> dict:
    try:
        completed = subprocess.run(
            command,
            shell=True,
            cwd=workspace_path,
            capture_output=True,
            text=True,
            check=False,
        )
        code = completed.returncode
    except OSError:
        code = 127
    return {"command": command, "exit_code": code, "ok": code == 0}


def evaluate(spec: schema.Schema, workspace_path: Path, base: str) -> dict:
    """Compute the check verdict without printing anything."""
    common, entries = gitops.changes(workspace_path, base)
    findings: list[str] = []

    protected = spec.protected_paths
    protected_hits: list[dict] = []
    if protected:
        for entry in entries:
            matched = gitops.matching_patterns(entry["path"], protected)
            if matched:
                protected_hits.append({"path": entry["path"], "patterns": matched})
                patterns = ", ".join(repr(pattern) for pattern in matched)
                findings.append(
                    f"protected path touched: {entry['path']} (matches {patterns})"
                )

    added = sum(entry["added_lines"] for entry in entries)
    deleted = sum(entry["deleted_lines"] for entry in entries)
    changed = added + deleted
    if spec.max_changed_lines and changed > spec.max_changed_lines:
        findings.append(
            f"changed lines {changed} exceed max_changed_lines {spec.max_changed_lines}"
        )
    if spec.max_deleted_lines and deleted > spec.max_deleted_lines:
        findings.append(
            f"deleted lines {deleted} exceed max_deleted_lines {spec.max_deleted_lines}"
        )

    commands: list[dict] = []
    for command in spec.required_commands:
        outcome = _run_required(workspace_path, command)
        commands.append(outcome)
        if not outcome["ok"]:
            findings.append(
                f"required command failed (exit {outcome['exit_code']}): {command}"
            )

    return {
        "base": base,
        "merge_base": common,
        "ok": not findings,
        "changed_lines": changed,
        "added_lines": added,
        "deleted_lines": deleted,
        "files": entries,
        "protected": protected_hits,
        "commands": commands,
        "findings": findings,
    }


def run(args: argparse.Namespace) -> int:
    try:
        resolved = workspace.resolve(args, command="check")
    except schema.SchemaError as error:
        print(f"check: {error}", file=sys.stderr)
        return USAGE
    if resolved is None:
        return USAGE
    spec, workspace_path = resolved
    try:
        result = evaluate(spec, workspace_path, args.base)
    except gitops.GitError as error:
        print(f"check: {error}", file=sys.stderr)
        return USAGE

    if args.json:
        print(json.dumps(result, indent=1))
    else:
        print(
            f"capstan check — {result['base']} — "
            f"{result['changed_lines']} changed line(s), {result['deleted_lines']} deleted"
        )
        if result["findings"]:
            print(f"  check: {len(result['findings'])} finding(s)")
            for finding in result["findings"]:
                print(f"    - {finding}")
        else:
            print("  check: ok")
    return OK if result["ok"] else DRIFT
