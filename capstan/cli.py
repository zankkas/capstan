"""capstan — the command line. Nothing here decides; the checks do."""
from __future__ import annotations

import argparse
import json
import sys

from . import github, preflight, schema, secrets, tracker
from .commands import check as check_command
from .commands import diff_guard as diff_guard_command
from .commands import gate as gate_command
from .commands import receipt as receipt_command
from .commands import secrets as secrets_command
from .commands.output import findings as print_findings
from .host import RealHost

OK, DRIFT, USAGE = 0, 1, 2


def _report(findings: list[str], as_json: bool, name: str = "tracker") -> int:
    if as_json:
        print(json.dumps({name: findings}, indent=1))
    elif findings:
        print(f"  {name}: {len(findings)} finding(s)")
        for finding in findings:
            print(f"    - {finding}")
    else:
        print(f"  {name}: ok")
    return DRIFT if findings else OK


def cmd_preflight(args: argparse.Namespace) -> int:
    results = preflight.run(RealHost())
    findings = [finding for group in results.values() for finding in group]
    if not args.json:
        print("capstan preflight")
        for name, group in results.items():
            if not group:
                print(f"  {name}: ok")
                continue
            print(f"  {name}: {len(group)} finding(s)")
            for finding in group:
                print(f"    - {finding}")
        _advise(results)
        return DRIFT if findings else OK
    print(json.dumps(results, indent=1))
    return DRIFT if findings else OK


def _advise(results: dict) -> None:
    """A pass with limits is not the same as an unconditional pass.

    Nothing is advised on top of a failed `gh` check: the finding already names the
    fix, and asking a token that is not there about its scopes is how a check dies.
    """
    if results.get("gh"):
        return
    if not github.has_scope("project"):
        print("  note: the token cannot create project fields; "
              "`tracker --create --commit` will need `gh auth refresh -s project`")


def cmd_tracker(args: argparse.Namespace) -> int:
    try:
        spec = schema.load(args.config)
    except schema.SchemaError as error:
        print(f"tracker: {error}", file=sys.stderr)
        return USAGE

    owner = args.owner or spec.owner
    number = args.number or spec.number
    repo = args.repo or spec.repo
    if not (owner and number and repo):
        print("tracker: need an owner, a project number and a repo — "
              "pass --owner/--number/--repo or set them under [tracker] in capstan.toml",
              file=sys.stderr)
        return USAGE

    try:
        found = github.project(owner, number, repo)
    except github.GitHubError as error:
        print(f"tracker: {error}", file=sys.stderr)
        return DRIFT

    findings = tracker.check_project(found, spec)

    if not args.create:
        if not args.json:
            print(f"capstan tracker — {owner}/#{number} “{found['title']}”")
        return _report(findings, args.json)

    steps = tracker.plan(found, spec)
    pending, blocked = tracker.writable(steps), tracker.manual(steps)
    applied: list[str] = []

    if not args.json:
        print(f"capstan tracker — {owner}/#{number} “{found['title']}”")
        print_findings(findings)
        _print_plan(pending, blocked, committing=args.commit)

    # A populated board is somebody's live data. Writing the schema is only safe when the
    # person has said which board it is, out loud, in the command.
    title = found.get("title", "")
    if args.commit and pending and found.get("items", 0) > 0 and args.confirm != title:
        print(f"tracker: {owner}/#{number} “{title}” already holds {found['items']} item(s). "
              f"Re-run with --confirm \"{title}\" if that is the board you mean.", file=sys.stderr)
        return DRIFT

    if args.commit and pending and not github.has_scope("project"):
        print("tracker: this token can read a project but not write one; the plan needs the "
              "`project` scope — run `gh auth refresh -s project`", file=sys.stderr)
        return DRIFT

    if args.commit and pending:
        for step in pending:
            try:
                github.execute(found, step, repo)
            except github.GitHubError as error:
                print(f"tracker: {step.detail} failed: {error}", file=sys.stderr)
                return DRIFT
            applied.append(step.detail)
            if not args.json:
                print(f"    changed: {step.detail}")
        try:
            found = github.project(owner, number, repo)
        except github.GitHubError as error:
            print(f"tracker: written, but the re-read failed: {error}", file=sys.stderr)
            return DRIFT
        findings = tracker.check_project(found, spec)
        blocked = tracker.manual(tracker.plan(found, spec))
        if not args.json:
            _print_verification(findings, blocked)

    if args.json:
        print(json.dumps({
            "tracker": findings,
            "plan": [{"action": step.action, "target": step.target, "detail": step.detail}
                     for step in steps],
            "applied": applied,
        }, indent=1))

    if blocked:
        return DRIFT
    if args.commit:
        return DRIFT if findings else OK
    return OK


def _print_plan(pending: list, blocked: list, committing: bool) -> None:
    for step in blocked:
        print(f"    manual: {step.detail}")
    if not pending:
        print("  planned: nothing to do")
        return
    if committing:
        print(f"  planned: {len(pending)} change(s)")
    else:
        print(f"  planned: {len(pending)} change(s) — dry run, nothing written; add --commit to write them")
    for index, step in enumerate(pending, start=1):
        print(f"    {index}. {step.detail}")


def _print_verification(findings: list[str], blocked: list) -> None:
    if not findings and not blocked:
        print("  verified: board now carries the schema")
        return
    print("  verified: board still does not match the schema")
    for finding in findings:
        print(f"    - {finding}")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="capstan",
        description="Runner-agnostic safety and ops checks for AI coding agents: preflight, "
                    "isolated secrets, tracker schema verification, a GitHub-native human gate, "
                    "and deterministic pre-merge guardrails.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    ready = sub.add_parser("preflight", help="can this host run capstan, and is a secrets backend ready?")
    ready.add_argument("--json", action="store_true")
    ready.set_defaults(func=cmd_preflight)

    board = sub.add_parser("tracker", help="does the board have the schema agent runs need?")
    board.add_argument("--owner", help="GitHub user or org that owns the project")
    board.add_argument("--number", type=int, help="project number")
    board.add_argument("--repo", help="owner/name of the repository the board tracks")
    board.add_argument("--config", help=f"mapping file (default: ./{schema.CONFIG_NAME}, else capstan's own words)")
    board.add_argument("--create", action="store_true",
                       help="plan the missing field, options and label; nothing is written "
                            "until --commit")
    board.add_argument("--commit", action="store_true", help="with --create: write the plan, re-read, verify")
    board.add_argument("--confirm", metavar="TITLE",
                       help="the project's title; required by --commit when the board already holds items")
    board.add_argument("--json", action="store_true")
    board.set_defaults(func=cmd_tracker)

    vault = sub.add_parser("secrets", help="is the secrets layer ready, and can it hand a runner one credential?")
    vault.add_argument("--workspace", help="workspace directory (default: the capstan.toml root, else the current one)")
    vault.add_argument("--config", help=f"mapping file (default: ./{schema.CONFIG_NAME})")
    actions = vault.add_mutually_exclusive_group()
    actions.add_argument("--init", action="store_true", help="plan the identity, the sops config and the file")
    actions.add_argument("--set", metavar="NAME", help="store one secret; the value comes from stdin or a prompt")
    actions.add_argument("--scan", action="store_true", help="fail on a secret-shaped string in tracked files")
    actions.add_argument("--install", action="store_true", help="install sops and age when a package manager is present")
    actions.add_argument("--exec", action="store_true",
                         help="run a command in a clean child env with only the --keys secrets")
    vault.add_argument("--keys", metavar="K1,K2",
                       help="with --exec: comma-separated secret names to inject as env vars of the same name")
    vault.add_argument("--strict", action="store_true", help="with --scan: do not skip tests/")
    vault.add_argument("--commit", action="store_true", help="actually write; without it everything is a plan")
    vault.add_argument("--json", action="store_true")
    vault.add_argument("exec_command", nargs=argparse.REMAINDER, metavar="CMD",
                       help="with --exec: the command to run, after --")
    vault.set_defaults(func=secrets_command.run)

    gate = sub.add_parser("gate", help="did the authorized owner approve this issue? (GitHub-native, no daemon)")
    gate.add_argument("--issue", type=int, required=True, help="issue number carrying the /approve or /decline comment")
    gate.add_argument("--repo", help="owner/name of the repository (default: [tracker] repo in capstan.toml)")
    gate.add_argument("--owner", help="GitHub login allowed to decide (default: the repository owner)")
    gate.add_argument("--config", help=f"mapping file (default: ./{schema.CONFIG_NAME})")
    gate.add_argument("--json", action="store_true")
    gate.set_defaults(func=gate_command.run)

    invariants = sub.add_parser(
        "check", help="fail-closed engineering invariants for the current diff ([check] rules)"
    )
    invariants.add_argument(
        "--workspace",
        help="workspace directory (default: the capstan.toml root, else the current one)",
    )
    invariants.add_argument("--config", help=f"mapping file (default: ./{schema.CONFIG_NAME})")
    invariants.add_argument(
        "--base", default="origin/main",
        help="base ref to compare against (default: origin/main)",
    )
    invariants.add_argument("--json", action="store_true")
    invariants.set_defaults(func=check_command.run)

    guard = sub.add_parser(
        "diff-guard",
        help="pre-merge conflict detection and supply-chain/risk classification",
    )
    guard.add_argument(
        "--workspace",
        help="workspace directory (default: the capstan.toml root, else the current one)",
    )
    guard.add_argument("--config", help=f"mapping file (default: ./{schema.CONFIG_NAME})")
    guard.add_argument(
        "--base", default="origin/main",
        help="base ref to compare against (default: origin/main)",
    )
    guard.add_argument(
        "--issue", type=int,
        help="read the owner gate decision for this issue; /approve clears a non-conflicting high risk",
    )
    guard.add_argument("--repo", help="owner/name of the repository (default: [tracker] repo)")
    guard.add_argument("--owner", help="GitHub login allowed to decide (default: the repository owner)")
    guard.add_argument("--json", action="store_true")
    guard.set_defaults(func=diff_guard_command.run)

    audit = sub.add_parser(
        "receipt", help="emit a deterministic JSON audit receipt for the current commit"
    )
    audit.add_argument(
        "--workspace",
        help="workspace directory (default: the capstan.toml root, else the current one)",
    )
    audit.add_argument("--config", help=f"mapping file (default: ./{schema.CONFIG_NAME})")
    audit.add_argument(
        "--base", default="origin/main",
        help="base ref to compare against (default: origin/main)",
    )
    audit.add_argument(
        "--issue", type=int,
        help="include the owner gate decision for this issue in checks.gate",
    )
    audit.add_argument("--repo", help="owner/name of the repository (default: [tracker] repo)")
    audit.add_argument("--owner", help="GitHub login allowed to decide (default: the repository owner)")
    audit.add_argument(
        "--out", metavar="PATH",
        help="write the receipt to PATH inside the workspace instead of stdout",
    )
    audit.add_argument("--json", action="store_true", help="emit JSON (receipt is always JSON)")
    audit.set_defaults(func=receipt_command.run)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if getattr(args, "commit", False):
        # One rule everywhere: writing needs `--commit`, and `--commit` needs a reason.
        if args.command == "tracker" and not args.create:
            parser.error("--commit needs --create")
        if args.command == "secrets" and not (args.init or args.set or args.install):
            parser.error("--commit needs --init, --set or --install")
    try:
        return args.func(args)
    except secrets.SecretsError as error:
        print(f"secrets: {error}", file=sys.stderr)
        return DRIFT


if __name__ == "__main__":
    raise SystemExit(main())
