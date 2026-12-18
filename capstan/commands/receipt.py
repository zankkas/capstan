"""`capstan receipt` — a deterministic, verifiable JSON audit receipt.

One artifact records what the checks saw for a commit: host preflight, the
secret scan, the invariant check, the diff guard, and (when `--issue` is given)
the owner gate decision. `sha256` is the digest of the canonical JSON payload
with the `sha256` field removed (`sort_keys=True`, compact separators,
`ensure_ascii=True`).

Writing with `--out` is workspace-guarded: the destination must resolve inside
the resolved workspace, and a workspace must be explicit or come from
`capstan.toml`.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

from .. import gitops, preflight, schema, secrets, workspace
from ..host import RealHost
from . import check as check_command
from . import diff_guard as diff_guard_command

OK, DRIFT, USAGE = 0, 1, 2
SCHEMA_VERSION = "1.0"


def canonical_json(payload: dict) -> str:
    """The exact canonical form the sha256 digest covers."""
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def digest(payload: dict) -> str:
    return hashlib.sha256(canonical_json(payload).encode("utf-8")).hexdigest()


def _generated_at() -> str:
    return (
        datetime.now(timezone.utc)
        .replace(microsecond=0)
        .isoformat()
        .replace("+00:00", "Z")
    )


def _preflight_result() -> dict:
    groups = preflight.run(RealHost())
    findings = [finding for group in groups.values() for finding in group]
    return {"ok": not findings, "groups": groups, "findings": findings}


def _secrets_scan_result(workspace_path: Path) -> dict:
    try:
        found = secrets.scan(workspace_path, secrets.DEFAULT_ALLOW)
    except secrets.SecretsError as error:
        return {"ok": False, "findings": [str(error)]}
    return {"ok": not found, "findings": found}


def evaluate(
    spec: schema.Schema,
    workspace_path: Path,
    base: str,
    *,
    issue: int | None = None,
    repo: str | None = None,
    owner: str | None = None,
) -> dict:
    """Build the signed receipt payload without writing anything."""
    commit_sha = gitops.resolve_ref(workspace_path, "HEAD")
    preflight_result = _preflight_result()
    scan_result = _secrets_scan_result(workspace_path)
    check_result = check_command.evaluate(spec, workspace_path, base)
    diff_result = diff_guard_command.evaluate(
        spec,
        workspace_path,
        base,
        issue=issue,
        repo=repo,
        owner=owner,
    )

    checks: dict = {
        "preflight": preflight_result,
        "secrets_scan": scan_result,
        "check": check_result,
        "diff_guard": diff_result,
    }
    if issue is not None and "gate" in diff_result:
        checks["gate"] = diff_result["gate"]

    payload = {
        "schema_version": SCHEMA_VERSION,
        "commit_sha": commit_sha,
        "generated_at": _generated_at(),
        "checks": checks,
    }
    payload["sha256"] = digest(payload)
    return payload


def _receipt_ok(payload: dict) -> bool:
    checks = payload.get("checks", {})
    for name in ("preflight", "secrets_scan", "check", "diff_guard"):
        result = checks.get(name)
        if not isinstance(result, dict) or not result.get("ok"):
            return False
    gate = checks.get("gate")
    if gate is not None and gate.get("status") != "approved":
        return False
    return True


def _write_out(workspace_path: Path, out: str, payload: dict) -> bool:
    target = Path(out).expanduser()
    if not target.is_absolute():
        target = workspace_path / target
    target = target.resolve()
    root = workspace_path.resolve()
    if not target.is_relative_to(root):
        print(
            f"receipt: --out {out!r} escapes workspace {root}",
            file=sys.stderr,
        )
        return False
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(payload, indent=1) + "\n", encoding="utf-8")
    except OSError as error:
        print(f"receipt: cannot write {target}: {error}", file=sys.stderr)
        return False
    return True


def run(args: argparse.Namespace) -> int:
    try:
        resolved = workspace.resolve(
            args,
            command="receipt",
            require_explicit=bool(args.out),
        )
    except schema.SchemaError as error:
        print(f"receipt: {error}", file=sys.stderr)
        return USAGE
    if resolved is None:
        return USAGE
    spec, workspace_path = resolved

    try:
        payload = evaluate(
            spec,
            workspace_path,
            args.base,
            issue=args.issue,
            repo=args.repo,
            owner=args.owner,
        )
    except (gitops.GitError, diff_guard_command.GuardUsageError) as error:
        print(f"receipt: {error}", file=sys.stderr)
        return USAGE

    if args.out:
        if not _write_out(workspace_path, args.out, payload):
            return USAGE
    else:
        print(json.dumps(payload, indent=1))
    return OK if _receipt_ok(payload) else DRIFT
