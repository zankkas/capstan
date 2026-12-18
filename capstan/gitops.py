"""Read-only git plumbing for the pre-merge guardrails.

Everything here is deterministic and local: git commands run in the workspace,
never against a network remote. A failure is a GitError, which the commands turn
into a usage/config exit rather than a traceback.
"""
from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path


class GitError(RuntimeError):
    """A git read failed; the message names what was attempted."""


@dataclass(frozen=True)
class MergeTreeResult:
    conflict: bool
    conflicts: list[str] = field(default_factory=list)
    raw: str = ""
    fallback: bool = False


def run_git(workspace: Path, args: list[str]) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(
            ["git", *args],
            cwd=workspace,
            capture_output=True,
            text=True,
            check=False,
        )
    except FileNotFoundError:
        raise GitError("git is not installed; the workspace is a repository") from None


def _git(workspace: Path, args: list[str], what: str) -> str:
    completed = run_git(workspace, args)
    if completed.returncode != 0:
        detail = completed.stderr.strip() or completed.stdout.strip() or f"exit {completed.returncode}"
        raise GitError(f"{what}: {detail}")
    return completed.stdout


def resolve_ref(workspace: Path, ref: str) -> str:
    """The commit id a ref names, or a GitError that repeats the ref."""
    if not ref or not ref.strip():
        raise GitError("base ref is empty")
    if ref.startswith("-"):
        raise GitError(f"base ref {ref!r} is not a valid ref")
    out = run_git(workspace, ["rev-parse", "--verify", f"{ref}^{{commit}}"])
    if out.returncode != 0:
        raise GitError(f"base ref {ref!r} cannot be resolved to a commit")
    return out.stdout.strip()


def merge_base(workspace: Path, base: str, head: str = "HEAD") -> str:
    resolve_ref(workspace, base)
    resolve_ref(workspace, head)
    out = run_git(workspace, ["merge-base", base, head])
    if out.returncode != 0 or not out.stdout.strip():
        raise GitError(f"no merge base between {base!r} and {head!r}")
    return out.stdout.strip()


def _parse_name_status(raw: str) -> list[tuple[str, str]]:
    """Parse `git diff --name-status --no-renames -z` into (status, path)."""
    tokens = raw.split("\0")
    entries: list[tuple[str, str]] = []
    index = 0
    while index + 1 < len(tokens):
        status = tokens[index].strip()
        path = tokens[index + 1]
        if status:
            entries.append((status, path))
        index += 2
    return entries


def _parse_numstat(raw: str) -> dict[str, tuple[int, int]]:
    """Parse `git diff --numstat --no-renames -z`; binary files count as zero lines."""
    counts: dict[str, tuple[int, int]] = {}
    for record in raw.split("\0"):
        if not record:
            continue
        fields = record.split("\t", 2)
        if len(fields) != 3:
            continue
        added, deleted, path = fields
        added_count = int(added) if added.isdigit() else 0
        deleted_count = int(deleted) if deleted.isdigit() else 0
        counts[path] = (added_count, deleted_count)
    return counts


def changes(workspace: Path, base: str, head: str = "HEAD") -> tuple[str, list[dict]]:
    """Return (merge_base, changed-file entries) for base...head (committed diff)."""
    common = merge_base(workspace, base, head)
    statuses = _parse_name_status(
        _git(
            workspace,
            ["diff", "--name-status", "--no-renames", "-z", common, head],
            f"cannot diff {base}..{head}",
        )
    )
    counts = _parse_numstat(
        _git(
            workspace,
            ["diff", "--numstat", "--no-renames", "-z", common, head],
            f"cannot read diff stats for {base}..{head}",
        )
    )
    seen: set[str] = set()
    entries: list[dict] = []
    for status, path in statuses:
        added, deleted = counts.get(path, (0, 0))
        entries.append({
            "path": path,
            "status": status,
            "added_lines": added,
            "deleted_lines": deleted,
            "changed_lines": added + deleted,
        })
        seen.add(path)
    for path in sorted(set(counts) - seen):
        added, deleted = counts[path]
        entries.append({
            "path": path,
            "status": "?",
            "added_lines": added,
            "deleted_lines": deleted,
            "changed_lines": added + deleted,
        })
    entries.sort(key=lambda entry: entry["path"])
    return common, entries


def text_at(workspace: Path, rev: str, path: str) -> str | None:
    """The committed text of one path at rev, or None when it did not exist."""
    completed = run_git(workspace, ["show", f"{rev}:{path}"])
    if completed.returncode != 0:
        return None
    return completed.stdout


def added_lines_for_path(workspace: Path, base: str, head: str, path: str) -> list[str]:
    """Added lines for one path in base...head, from a zero-context diff."""
    diff = run_git(
        workspace,
        ["diff", "--no-renames", "--unified=0", base, head, "--", path],
    )
    if diff.returncode != 0:
        return []
    added: list[str] = []
    for line in diff.stdout.splitlines():
        if line.startswith("+++") or not line.startswith("+"):
            continue
        added.append(line[1:])
    return added


# --- glob matching ---------------------------------------------------------


def _glob_regex(pattern: str) -> re.Pattern[str]:
    """Compile a gitignore-style path glob (supports `**`, `*`, `?`, `[...]`)."""
    chars = list(pattern)
    out: list[str] = ["^"]
    index = 0
    while index < len(chars):
        char = chars[index]
        if char == "*":
            if index + 1 < len(chars) and chars[index + 1] == "*":
                if index + 2 < len(chars) and chars[index + 2] == "/":
                    out.append("(?:.*/)?")
                    index += 3
                    continue
                out.append(".*")
                index += 2
                continue
            out.append("[^/]*")
            index += 1
            continue
        if char == "?":
            out.append("[^/]")
            index += 1
            continue
        if char == "[":
            end = index + 1
            if end < len(chars) and chars[end] in ("!", "^"):
                end += 1
            if end < len(chars) and chars[end] == "]":
                end += 1
            while end < len(chars) and chars[end] != "]":
                end += 1
            if end >= len(chars):
                out.append(re.escape(char))
                index += 1
                continue
            body = "".join(chars[index + 1:end])
            if body.startswith("!"):
                body = "^" + body[1:]
            out.append(f"[{body}]")
            index = end + 1
            continue
        out.append(re.escape(char))
        index += 1
    out.append("$")
    return re.compile("".join(out))


def matches(path: str, pattern: str) -> bool:
    """Does a repo-relative POSIX path match a guard pattern?

    A pattern with no `/` matches a basename at any depth (`capstan.toml`,
    `requirements*.txt`) unless it starts with `/`. A trailing `/` means the
    directory's contents; any pattern containing `/` is anchored at the repo root.
    """
    normalized = path.replace("\\", "/")
    while normalized.startswith("./"):
        normalized = normalized[2:]
    rule = pattern.strip().replace("\\", "/")
    while rule.startswith("./"):
        rule = rule[2:]
    anchored = False
    if rule.startswith("/"):
        anchored = True
        rule = rule[1:]
    if not rule:
        return False
    if rule.endswith("/"):
        rule += "**"
    if "/" not in rule and not anchored:
        target = normalized.rsplit("/", 1)[-1]
        return _glob_regex(rule).match(target) is not None
    return _glob_regex(rule).match(normalized) is not None


def matching_patterns(path: str, patterns: list[str]) -> list[str]:
    return [pattern for pattern in patterns if matches(path, pattern)]


# --- merge conflict detection ---------------------------------------------


def _merge_tree_conflicts(output: str) -> list[str]:
    """Extract conflicted paths from `git merge-tree --write-tree` output."""
    lines = output.splitlines()
    conflicts: list[str] = []
    for line in lines[1:]:
        if not line.strip():
            break
        if "\t" in line:
            conflicts.append(line.rsplit("\t", 1)[1].strip())
        elif line.strip():
            conflicts.append(line.strip())
    if conflicts:
        return sorted(dict.fromkeys(conflicts))
    for line in lines:
        found = re.match(r"^CONFLICT \([^)]*\):.*?(?:Merge conflict in | in )(.+?)\s*$", line)
        if found:
            conflicts.append(found.group(1).strip())
    return sorted(dict.fromkeys(conflicts))


def _legacy_merge_tree_conflicts(output: str) -> tuple[bool, list[str]]:
    """Detect conflicts from the pre-2.38 `git merge-tree <base> <branch> <branch>` form."""
    conflict = any(marker in output for marker in ("<<<<<<<", "changed in both", "CONFLICT"))
    conflicts: list[str] = []
    in_changed = False
    for line in output.splitlines():
        if line.strip() == "changed in both":
            in_changed = True
            continue
        found = re.match(r"^\s+(?:base|our|their)\s+[0-9a-f]+\s+\S+\s+(.+)$", line)
        if in_changed and found:
            conflicts.append(found.group(1).strip())
            continue
        if in_changed and line and not line.startswith(" "):
            in_changed = False
        message = re.match(r"^CONFLICT \([^)]*\):.*? in (.+?)\s*$", line)
        if message:
            conflicts.append(message.group(1).strip())
    return conflict, sorted(dict.fromkeys(conflicts))


def _unsupported(completed: subprocess.CompletedProcess[str]) -> bool:
    message = (completed.stderr + completed.stdout).lower()
    return any(
        phrase in message
        for phrase in ("unknown option", "unrecognized", "usage:", "not a git command")
    )


def merge_tree(workspace: Path, base: str, head: str = "HEAD") -> MergeTreeResult:
    """Run `git merge-tree --write-tree` and fall back cleanly on older git."""
    resolve_ref(workspace, base)
    resolve_ref(workspace, head)
    primary = run_git(workspace, ["merge-tree", "--write-tree", base, head])
    if primary.returncode in (0, 1):
        if (
            primary.returncode == 1
            and not primary.stdout.strip()
            and primary.stderr.strip()
        ):
            raise GitError(f"git merge-tree failed: {primary.stderr.strip()}")
        conflict = primary.returncode == 1
        if not conflict:
            conflicts: list[str] = []
        else:
            conflicts = _merge_tree_conflicts(primary.stdout)
        return MergeTreeResult(conflict, conflicts, primary.stdout, False)
    if not _unsupported(primary):
        detail = primary.stderr.strip() or primary.stdout.strip() or f"exit {primary.returncode}"
        raise GitError(f"git merge-tree failed: {detail}")

    common = merge_base(workspace, base, head)
    legacy = run_git(workspace, ["merge-tree", common, base, head])
    if legacy.returncode != 0 and not legacy.stdout.strip():
        detail = legacy.stderr.strip() or f"exit {legacy.returncode}"
        raise GitError(f"git merge-tree (legacy) failed: {detail}")
    conflict, conflicts = _legacy_merge_tree_conflicts(legacy.stdout)
    return MergeTreeResult(conflict, conflicts, legacy.stdout, True)
