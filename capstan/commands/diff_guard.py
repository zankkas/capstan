"""`capstan diff-guard` — deterministic pre-merge conflict and risk classifier.

Two independent questions, both local and free:

1. Does `HEAD` conflict with `--base`? `git merge-tree --write-tree` answers
   without touching the working tree or requiring a checkout of the base.
2. Does the branch diff touch a risky path, add a dependency, or change CI
   permissions? Those signals require an authorized owner's `/approve` when a
   high risk is found; a merge conflict is never cleared by approval.

`--issue N` reads the existing GitHub-native gate so an owner `/approve` clears
a non-conflicting high-risk diff cleanly.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import tomllib
from pathlib import Path, PurePosixPath

from .. import gitops, schema, workspace

OK, DRIFT, USAGE = 0, 1, 2


class GuardUsageError(ValueError):
    """A guard command was given incomplete or invalid coordinates."""


def _requirement_name(entry: str) -> str:
    """The package name of a requirement spec (`requests>=2` -> `requests`)."""
    text = entry.strip()
    if not text:
        return ""
    if text.startswith("-"):
        return text
    return re.split(r"[<>=!~;\[@\s]", text, maxsplit=1)[0].strip().lower()


def _toml_names(items) -> set[str]:
    names: set[str] = set()
    if isinstance(items, list):
        for item in items:
            if isinstance(item, str) and item.strip():
                name = _requirement_name(item)
                if name:
                    names.add(name)
    elif isinstance(items, dict):
        for key in items:
            if isinstance(key, str) and key.strip():
                names.add(key.strip().lower())
    return names


def _pyproject_dependencies(text: str) -> set[str] | None:
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError:
        return None
    names: set[str] = set()
    project = data.get("project")
    if isinstance(project, dict):
        names |= _toml_names(project.get("dependencies"))
        optional = project.get("optional-dependencies")
        if isinstance(optional, dict):
            for group in optional.values():
                names |= _toml_names(group)
    build = data.get("build-system")
    if isinstance(build, dict):
        names |= _toml_names(build.get("requires"))
    tool = data.get("tool")
    poetry = tool.get("poetry") if isinstance(tool, dict) else None
    if isinstance(poetry, dict):
        for key in ("dependencies", "dev-dependencies"):
            section = poetry.get(key)
            if isinstance(section, dict):
                names |= {k.lower() for k in section if k.lower() != "python"}
        groups = poetry.get("group")
        if isinstance(groups, dict):
            for group in groups.values():
                if isinstance(group, dict):
                    section = group.get("dependencies")
                    if isinstance(section, dict):
                        names |= {k.lower() for k in section}
    return names


def _package_json_dependencies(text: str) -> set[str] | None:
    try:
        data = json.loads(text)
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    names: set[str] = set()
    for key in ("dependencies", "devDependencies", "peerDependencies", "optionalDependencies"):
        section = data.get(key)
        if isinstance(section, dict):
            names |= {str(name) for name in section}
    return names


def _cargo_dependencies(text: str) -> set[str] | None:
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError:
        return None
    names: set[str] = set()
    for key in ("dependencies", "dev-dependencies", "build-dependencies"):
        section = data.get(key)
        if isinstance(section, dict):
            names |= {str(name) for name in section}
    workspace_section = data.get("workspace")
    if isinstance(workspace_section, dict):
        section = workspace_section.get("dependencies")
        if isinstance(section, dict):
            names |= {str(name) for name in section}
    targets = data.get("target")
    if isinstance(targets, dict):
        for target in targets.values():
            if not isinstance(target, dict):
                continue
            for key in ("dependencies", "dev-dependencies", "build-dependencies"):
                section = target.get(key)
                if isinstance(section, dict):
                    names |= {str(name) for name in section}
    return names


def _go_mod_dependencies(text: str) -> set[str]:
    names: set[str] = set()
    in_block = False
    for line in text.splitlines():
        code = line.split("//", 1)[0].strip()
        if not code:
            continue
        if in_block:
            if code == ")":
                in_block = False
                continue
            parts = code.split()
            if parts:
                names.add(parts[0])
            continue
        if code.startswith("require ("):
            in_block = True
            continue
        if code.startswith("require "):
            rest = code[len("require "):].strip()
            if rest.startswith("("):
                in_block = True
            elif rest:
                names.add(rest.split()[0])
    return names


def _dependency_specs(path: str, text: str | None) -> set[str] | None:
    """Dependency identities for a known file; None means fall back to added lines."""
    if text is None:
        return set()
    name = PurePosixPath(path).name
    if name.startswith("requirements") and name.endswith(".txt"):
        specs = set()
        for line in text.splitlines():
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            specs.add(_requirement_name(stripped))
        specs.discard("")
        return specs
    if name == "pyproject.toml":
        return _pyproject_dependencies(text)
    if name == "package.json":
        return _package_json_dependencies(text)
    if name == "Cargo.toml":
        return _cargo_dependencies(text)
    if name == "go.mod":
        return _go_mod_dependencies(text)
    return None


def _added_dependencies(
    workspace_path: Path, common: str, head: str, entry: dict
) -> list[tuple[str, str]]:
    path = entry["path"]
    old_text = gitops.text_at(workspace_path, common, path) if entry["status"] != "A" else None
    new_text = gitops.text_at(workspace_path, head, path) if entry["status"] != "D" else None
    old_specs = _dependency_specs(path, old_text)
    new_specs = _dependency_specs(path, new_text)
    if old_specs is not None and new_specs is not None:
        return [(path, name) for name in sorted(new_specs - old_specs)]

    # Unknown dependency file (or an unparseable one): every added entry is a signal.
    added: list[tuple[str, str]] = []
    for line in gitops.added_lines_for_path(workspace_path, common, head, path):
        stripped = line.strip()
        if stripped and not stripped.startswith("#"):
            added.append((path, stripped))
    return added


_PERMISSIONS = re.compile(r"^(\s*)permissions:\s*(.*)$")


def _permissions_entries(text: str | None) -> list[str]:
    if text is None:
        return []
    lines = text.splitlines()
    entries: list[str] = []
    index = 0
    while index < len(lines):
        match = _PERMISSIONS.match(lines[index])
        if not match:
            index += 1
            continue
        indent = len(match.group(1))
        rest = match.group(2).strip()
        if rest and not rest.startswith("#"):
            entries.append(f"{indent}:{rest}")
            index += 1
            continue
        block: list[str] = []
        cursor = index + 1
        while cursor < len(lines):
            line = lines[cursor]
            if not line.strip() or line.lstrip().startswith("#"):
                cursor += 1
                continue
            line_indent = len(line) - len(line.lstrip())
            if line_indent <= indent:
                break
            block.append(line.strip())
            cursor += 1
        entries.append(f"{indent}:{'|'.join(block)}")
        index = cursor
    return entries


def _is_workflow(path: str) -> bool:
    return path.startswith(".github/") and path.endswith((".yml", ".yaml"))


def _signal_text(signal: dict) -> str:
    if signal["kind"] == "risky_path":
        return f"risky path: {signal['file']} ({signal['detail']})"
    if signal["kind"] == "dependency_added":
        return f"added dependency: {signal['file']} ({signal['detail']})"
    if signal["kind"] == "ci_permissions":
        return f"CI permissions edit: {signal['file']}"
    return f"{signal['kind']}: {signal['file']} ({signal.get('detail', '')})"


def _gate_payload(
    spec: schema.Schema, issue: int, repo: str | None, owner: str | None
) -> dict:
    from .. import github
    from . import gate as gate_command

    chosen_repo = repo or spec.repo
    if not chosen_repo:
        raise GuardUsageError(
            "no repository — pass --repo owner/repo or set it under [tracker] in capstan.toml"
        )
    parts = gate_command._repo_parts(chosen_repo)
    if parts is None:
        raise GuardUsageError(f"repo must be owner/name, got {chosen_repo!r}")
    repo_owner, _ = parts
    login = (owner or repo_owner).strip().lstrip("@")
    if not login:
        raise GuardUsageError("--owner needs a GitHub login")
    try:
        comments = github.issue_comments(chosen_repo, issue)
    except github.GitHubError as error:
        outcome = gate_command.Outcome(gate_command.ERROR, None, None, None)
        return outcome.as_json(issue, chosen_repo, login, error=str(error))
    outcome = gate_command.evaluate(comments, login)
    return outcome.as_json(issue, chosen_repo, login)


def evaluate(
    spec: schema.Schema,
    workspace_path: Path,
    base: str,
    *,
    issue: int | None = None,
    repo: str | None = None,
    owner: str | None = None,
) -> dict:
    """Compute the diff-guard verdict without printing anything."""
    common, entries = gitops.changes(workspace_path, base)
    merge = gitops.merge_tree(workspace_path, base, "HEAD")

    signals: list[dict] = []
    for entry in entries:
        path = entry["path"]
        for pattern in gitops.matching_patterns(path, spec.risky_paths):
            signals.append({
                "kind": "risky_path",
                "file": path,
                "detail": f"matches '{pattern}'",
            })
        dependency_matches = gitops.matching_patterns(path, spec.dependency_files)
        if dependency_matches:
            for _, name in _added_dependencies(workspace_path, common, "HEAD", entry):
                signals.append({
                    "kind": "dependency_added",
                    "file": path,
                    "detail": name,
                })
        if _is_workflow(path):
            old_text = (
                gitops.text_at(workspace_path, common, path)
                if entry["status"] != "A" else None
            )
            new_text = (
                gitops.text_at(workspace_path, "HEAD", path)
                if entry["status"] != "D" else None
            )
            if _permissions_entries(old_text) != _permissions_entries(new_text):
                signals.append({
                    "kind": "ci_permissions",
                    "file": path,
                    "detail": "permissions block changed",
                })

    if merge.conflict:
        risk = "conflict"
    elif signals:
        risk = "high"
    else:
        risk = "low"

    gate_payload: dict | None = None
    if issue is not None:
        gate_payload = _gate_payload(spec, issue, repo, owner)
    cleared = bool(gate_payload and gate_payload.get("status") == "approved")

    if risk == "low":
        ok = True
    elif risk == "high":
        ok = cleared
    else:
        ok = False

    findings: list[str] = []
    requires_approve = risk in ("high", "conflict") and not cleared
    if not ok:
        if merge.conflict:
            if merge.conflicts:
                findings.extend(f"merge conflict: {path}" for path in merge.conflicts)
            else:
                findings.append("merge conflict detected")
        findings.extend(_signal_text(signal) for signal in signals)
        if risk == "high":
            if gate_payload is None:
                findings.append("requires owner /approve")
            else:
                findings.append(
                    f"requires owner /approve (gate status: {gate_payload.get('status')})"
                )
        elif risk == "conflict":
            if cleared:
                findings.append(
                    "owner /approve does not clear a merge conflict; resolve it first"
                )
            else:
                findings.append("requires owner /approve")

    result = {
        "base": base,
        "merge_base": common,
        "risk": risk,
        "ok": ok,
        "conflicts": list(merge.conflicts),
        "signals": signals,
        "cleared_by_approval": cleared,
        "requires_owner_approve": requires_approve,
        "findings": findings,
    }
    if gate_payload is not None:
        result["gate"] = gate_payload
    return result


def run(args: argparse.Namespace) -> int:
    try:
        resolved = workspace.resolve(args, command="diff-guard")
    except schema.SchemaError as error:
        print(f"diff-guard: {error}", file=sys.stderr)
        return USAGE
    if resolved is None:
        return USAGE
    spec, workspace_path = resolved
    try:
        result = evaluate(
            spec,
            workspace_path,
            args.base,
            issue=args.issue,
            repo=args.repo,
            owner=args.owner,
        )
    except (gitops.GitError, GuardUsageError) as error:
        print(f"diff-guard: {error}", file=sys.stderr)
        return USAGE

    if args.json:
        print(json.dumps(result, indent=1))
    else:
        print(f"capstan diff-guard — {result['risk']} risk against {args.base}")
        if result["conflicts"]:
            print(f"  conflicts: {len(result['conflicts'])}")
            for path in result["conflicts"]:
                print(f"    - {path}")
        if result["signals"]:
            print(f"  signals: {len(result['signals'])}")
            for signal in result["signals"]:
                print(f"    - {_signal_text(signal)}")
        if result["cleared_by_approval"] and result.get("gate"):
            gate = result["gate"]
            print(
                f"  cleared by @{gate.get('author') or 'owner'} /approve "
                f"({gate.get('url') or 'no comment URL'})"
            )
        if result["requires_owner_approve"]:
            print("  requires owner /approve")
        if result["ok"]:
            print("  diff-guard: ok")
        else:
            print(f"  diff-guard: {len(result['findings'])} finding(s)")
            for finding in result["findings"]:
                print(f"    - {finding}")
    return OK if result["ok"] else DRIFT
