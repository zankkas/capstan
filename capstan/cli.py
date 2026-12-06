"""capstan — the command line. Nothing here decides; the checks do."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import board as board_sync
from . import engine, github, loop, preflight, schema, secrets, supervisor, tracker
from .commands import gate as gate_command
from .commands import secrets as secrets_command
from .commands import supervisor as supervisor_command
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
        print("  note: the token cannot create project fields (read:project only); "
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


# --- engine ----------------------------------------------------------------


def cmd_engine(args: argparse.Namespace) -> int:
    # The header names the path that will be used, not the one that was typed:
    # a relative argument means two different directories in two steps.
    directory = engine.checkout(args.directory or engine.DEFAULT_DIR)

    if args.serve:
        # The unit's foreground process: the engine, holding one secret.
        return supervisor_command.engine_serve(args)

    if args.install:
        steps = engine.install_plan(directory)
        if args.json:
            print(json.dumps({"plan": steps, "committed": bool(args.commit)}, indent=1))
        elif not args.commit:
            print(f"capstan engine --install — {directory}")
            print(f"  planned: {len(steps)} step(s) — dry run, nothing written; add --commit to install")
            for index, step in enumerate(steps, start=1):
                print(f"    {index}. {step}")
            return OK
        if not args.commit:
            return OK
        print(f"capstan engine --install — {directory}", flush=True)
        try:
            engine.install(directory)
        except engine.EngineError as error:
            print(f"engine: {error}", file=sys.stderr)
            return DRIFT
        findings = engine.check(directory)
        print("  verified: the engine is at the pinned tree" if not findings
              else "  verified: installed, but the checkout does not pass its own check")
        for finding in findings:
            print(f"    - {finding}")
        return OK if not findings else DRIFT

    findings = engine.check(directory)
    if not args.json:
        print(f"capstan engine — {directory}")
        print_findings(findings, name="engine")

    if args.suite:
        if findings:
            if args.json:
                print(json.dumps({"engine": findings}, indent=1))
            print("engine: fix the findings above before running the suite", file=sys.stderr)
            return DRIFT
        if not args.json:
            print("  suite: engine type check and unit tests, faux provider, no network")
        findings += engine.suite(directory, log=(lambda line: None) if args.json else print)
        if not args.json:
            print_findings(findings, name="suite")

    if args.json:
        print(json.dumps({"engine": findings}, indent=1))
    return OK if not findings else DRIFT


# --- loop ------------------------------------------------------------------


def cmd_loop(args: argparse.Namespace) -> int:
    try:
        spec = schema.load(args.config)
    except schema.SchemaError as error:
        print(f"loop: {error}", file=sys.stderr)
        return USAGE

    config = spec.loop
    if not (args.tick or args.sync):
        return _loop_status(spec, config, args)

    # The board is the loop's only visibility, so a wake without one is a silent
    # wake. Fail closed here, before anything is spent or written.
    if not (spec.owner and spec.number and spec.repo):
        print("loop: the board is not named — set owner, number and repo under [tracker] "
              "in capstan.toml and run `capstan tracker --create --commit` first", file=sys.stderr)
        return USAGE
    try:
        board = board_sync.board_from(github.project(spec.owner, spec.number, spec.repo), spec)
    except (github.GitHubError, board_sync.BoardError) as error:
        print(f"loop: {error}", file=sys.stderr)
        return DRIFT

    state_dir = Path(args.state_dir or config.state).expanduser()
    state = loop.load_state(state_dir)
    workspace = schema.resolve_workspace(spec, args.config)
    layer = secrets.build(spec, workspace)

    if args.sync and not args.tick:
        return _loop_sync(args, config, state, state_dir, board, layer)
    return _loop_tick(args, spec, config, state, state_dir, board, layer, workspace)


def _loop_status(spec, config, args: argparse.Namespace) -> int:
    workspace = schema.resolve_workspace(spec, args.config)
    layer = secrets.build(spec, workspace)
    findings: list[str] = []
    try:
        engine_client = _engine(config, layer)
    except secrets.SecretsError as error:
        findings.append(str(error))
        engine_client = None
    if engine_client is not None:
        findings += loop.status(config, engine_client)

    state_dir = Path(args.state_dir or config.state).expanduser()
    if args.json:
        print(json.dumps({"loop": findings}, indent=1))
        return DRIFT if findings else OK
    print(f"capstan loop — {workspace} · {config.schedule} · judge {config.judge}")
    print(f"  repos: {', '.join(config.repos) if config.repos else 'none'}"
          f" · job {config.job} · engine {config.engine}/{config.session}")
    print(f"  ledger: {state_dir}")
    print_findings(findings, name="loop")
    return DRIFT if findings else OK


def _engine(config, layer) -> loop.Engine:
    """The engine handle. The token reaches this one object and nothing else."""
    return loop.Engine(config.engine, config.session, layer.get(loop.ENGINE_TOKEN))


def _key_lookup(config, layer):
    """The judge's key, read by name through the secrets layer at the moment of use."""
    if config.judge == "model":
        return lambda: layer.get(loop.JUDGE_KEY)
    if config.judge == "external":
        def optional():
            try:
                return layer.get(loop.JUDGE_KEY)
            except secrets.SecretsError:
                return None
        return optional
    return None


def _loop_tick(args: argparse.Namespace, spec, config, state: dict, state_dir: Path,
               board, layer, workspace: Path | None = None) -> int:
    try:
        discovered = loop.discover(config.repos)
    except github.GitHubError as error:
        print(f"loop: {error}", file=sys.stderr)
        return DRIFT
    candidates = loop.fresh(discovered, state)

    if not args.commit:
        if not args.json:
            print(f"capstan loop --tick — {len(candidates)} new candidate(s)")
            for candidate in candidates:
                print(f"    - {candidate.kind} {candidate.repo}#{candidate.number} {candidate.title}"[:160])
            print("  planned: judge, wake and sync — dry run, nothing written; add --commit")
        else:
            print(json.dumps({"candidates": [c.as_json() for c in candidates],
                              "committed": False}, indent=1))
        return OK

    judged, spent = loop.judge_candidates(candidates, config=config, state=state,
                                          mirror_label=spec.label,
                                          key_lookup=_key_lookup(config, layer))
    engine_client = _engine(config, layer)
    findings: list[str] = []
    if config.model:
        # The engine needs a session to wake into, and `[loop] model` is the only
        # install-time decision it takes. Creating it here means a tick works before
        # the supervisor exists, instead of failing on a session nobody made.
        note = loop.ensure_session(engine_client, cwd=str(workspace or Path(config.workspace)), model=config.model)
        if note and not note.startswith("created"):
            findings.append(note)
        elif note and not args.json:
            print(f"    {note}")
    woken: list[str] = []
    blocked: list[loop.Candidate] = []
    eligible = loop.eligible(judged, state)

    for position, candidate in enumerate(eligible):
        reason = ""
        if loop.killed(state_dir):
            reason = "the kill switch is present; nothing woken"
        else:
            live = engine_client.live_runs()
            if live is None:
                reason = f"the engine is not answering at {config.engine}; nothing woken"
            elif live >= loop.MAX_LIVE:
                reason = f"{live} run(s) already live (cap {loop.MAX_LIVE}); nothing woken"
        if reason:
            # Not woken, so not seen: the next tick must try again. A transient outage
            # that consumes a candidate forever is a silent lost wake.
            findings.append(reason)
            blocked = eligible[position:]
            break
        line = loop.wake(candidate, engine_client, job=config.job, state=state)
        woken.append(candidate.key)
        if "could not" in line:
            findings.append(line)
        if not args.json:
            print(f"    {line}")

    held = {candidate.key for candidate in blocked}
    loop.mark_seen(state, [candidate for candidate in candidates if candidate.key not in held])

    findings += loop.decide(state, engine=engine_client, owner=board.owner, repo=board.repo,
                            commit=True, log=(lambda line: None) if args.json else print)
    findings += board_sync.sync(state, engine=engine_client, board=board, commit=True,
                                log=(lambda line: None) if args.json else print)
    loop.save_state(state, state_dir)

    if args.json:
        print(json.dumps({
            "candidates": [c.as_json() for c in candidates],
            "verdicts": [{"key": c.key, "repo": c.repo, "number": c.number,
                          **v.as_json()} for c, v in judged],
            "spend_usd": round(spent, 6),
            "woken": woken,
            "findings": findings,
        }, indent=1))
    else:
        for candidate, verdict in judged:
            state_note = " (cached)" if verdict.cached else ""
            print(f"    {verdict.verdict:<8} {candidate.repo}#{candidate.number} — "
                  f"{'; '.join(verdict.reasons)}{state_note}")
        for finding in findings:
            print(f"  stopped: {finding}")
        print(f"  judged: {len(judged)} · spent ${spent:.4f} of ${config.budget:.2f}"
              f" · woke {len(woken)}")
    return DRIFT if findings else OK


def _loop_sync(args: argparse.Namespace, config, state: dict, state_dir: Path,
               board, layer) -> int:
    engine_client = _engine(config, layer)
    findings = loop.decide(state, engine=engine_client, owner=board.owner, repo=board.repo,
                           commit=args.commit, log=(lambda line: None) if args.json else print)
    findings += board_sync.sync(state, engine=engine_client, board=board,
                                commit=args.commit,
                                log=(lambda line: None) if args.json else print)
    if args.commit:
        loop.save_state(state, state_dir)
    if args.json:
        print(json.dumps({"sync": findings, "committed": bool(args.commit)}, indent=1))
    return DRIFT if findings else OK


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="capstan", description="Install and check an agent loop.")
    sub = parser.add_subparsers(dest="command", required=True)

    ready = sub.add_parser("preflight", help="can this machine run the loop?")
    ready.add_argument("--json", action="store_true")
    ready.set_defaults(func=cmd_preflight)

    board = sub.add_parser("tracker", help="does the board have the schema the loop needs?")
    board.add_argument("--owner", help="GitHub user or org that owns the project")
    board.add_argument("--number", type=int, help="project number")
    board.add_argument("--repo", help="owner/name of the repository the loop writes to (labels live there)")
    board.add_argument("--config", help=f"mapping file (default: ./{schema.CONFIG_NAME}, else capstan's own words)")
    board.add_argument("--create", action="store_true",
                       help="plan the missing field, options and label; nothing is written "
                            "until --commit")
    board.add_argument("--commit", action="store_true", help="with --create: write the plan, re-read, verify")
    board.add_argument("--confirm", metavar="TITLE",
                       help="the project's title; required by --commit when the board already holds items")
    board.add_argument("--json", action="store_true")
    board.set_defaults(func=cmd_tracker)

    vault = sub.add_parser("secrets", help="is the secrets layer ready, and can it be read?")
    vault.add_argument("--workspace", help="workspace directory (default: the current one)")
    vault.add_argument("--config", help=f"mapping file (default: ./{schema.CONFIG_NAME})")
    vault.add_argument("--init", action="store_true", help="plan the identity, the sops config and the file")
    vault.add_argument("--set", metavar="NAME", help="store one secret; the value comes from stdin or a prompt")
    vault.add_argument("--scan", action="store_true", help="fail on a secret-shaped string in tracked files")
    vault.add_argument("--install", action="store_true", help="install sops and age when a package manager is present")
    vault.add_argument("--strict", action="store_true", help="with --scan: do not skip tests/")
    vault.add_argument("--commit", action="store_true", help="actually write; without it everything is a plan")
    vault.add_argument("--json", action="store_true")
    vault.set_defaults(func=secrets_command.run)

    motor = sub.add_parser("engine", help="is the engine at the pinned commit, and does it pass its own suite?")
    motor.add_argument("--directory", help=f"engine checkout (default: {engine.DEFAULT_DIR})")
    motor.add_argument("--install", action="store_true", help="clone, pin, patch, install dependencies")
    motor.add_argument("--suite", action="store_true", help="run the engine's type check and tests (faux model)")
    motor.add_argument("--commit", action="store_true", help="actually install; without it --install is a plan")
    motor.add_argument("--serve", action="store_true",
                       help="run the backend in the foreground; this is what the unit starts")
    motor.add_argument("--port", type=int, help="with --serve: the port the backend listens on")
    motor.add_argument("--data-dir", help="with --serve: where the engine keeps its data")
    motor.add_argument("--start-dirs", help="with --serve: folders a session may be created in")
    motor.add_argument("--provider", choices=supervisor.PROVIDERS,
                       help="with --serve: which provider the engine talks to")
    motor.add_argument("--workspace", help="with --serve: where the secrets layer lives")
    motor.add_argument("--config", help=f"mapping file (default: ./{schema.CONFIG_NAME})")
    motor.add_argument("--json", action="store_true")
    motor.set_defaults(func=cmd_engine)

    glue = sub.add_parser("loop", help="what would the loop wake, and what did it wake?")
    glue.add_argument("--config", help=f"mapping file (default: ./{schema.CONFIG_NAME})")
    glue.add_argument("--tick", action="store_true", help="one pass: watch, judge, wake, sync the board")
    glue.add_argument("--sync", action="store_true", help="bring the board up to the runs that exist")
    glue.add_argument("--state-dir", help=f"where the ledger lives (default: {loop.DEFAULT_STATE_DIR})")
    glue.add_argument("--commit", action="store_true",
                      help="actually judge, wake and write; without it everything is a plan")
    glue.add_argument("--json", action="store_true")
    glue.set_defaults(func=cmd_loop)

    sup = sub.add_parser("supervisor", help="is the loop scheduled, and does the schedule fire?")
    sup.add_argument("--config", help=f"mapping file (default: ./{schema.CONFIG_NAME})")
    sup.add_argument("--install", action="store_true", help="write and load the units")
    sup.add_argument("--remove", action="store_true", help="stop the units and delete their files")
    sup.add_argument("--directory", help=f"engine checkout (default: {engine.DEFAULT_DIR})")
    sup.add_argument("--state-dir", help="where units write logs and engine data (default: ~/.capstan)")
    sup.add_argument("--commit", action="store_true", help="actually write and load; without it everything is a plan")
    sup.add_argument("--json", action="store_true")
    sup.set_defaults(func=supervisor_command.run)

    gate = sub.add_parser("gate", help="what is parked at an approval gate, and decide it")
    gate.add_argument("--config", help=f"mapping file (default: ./{schema.CONFIG_NAME})")
    gate.add_argument("--state-dir", help=f"where the ledger lives (default: {loop.DEFAULT_STATE_DIR})")
    gate.add_argument("--approve", type=int, metavar="TASK", help="approve this parked run")
    gate.add_argument("--decline", type=int, metavar="TASK", help="decline this parked run")
    gate.add_argument("--commit", action="store_true", help="actually send the decision")
    gate.add_argument("--json", action="store_true")
    gate.set_defaults(func=gate_command.run)

    halt = sub.add_parser("stop", help="the kill switch: stop the schedule and the engine")
    halt.add_argument("--config", help=f"mapping file (default: ./{schema.CONFIG_NAME})")
    halt.add_argument("--port", type=int, help="the engine port (default: read from [loop] engine)")
    halt.add_argument("--directory", help=f"engine checkout to stop (default: {engine.DEFAULT_DIR}); "
                                         "an engine outside it is not touched")
    halt.add_argument("--json", action="store_true")
    halt.set_defaults(func=supervisor_command.stop)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if getattr(args, "commit", False):
        # One rule everywhere: writing needs `--commit`, and `--commit` needs a reason.
        if args.command == "engine" and not args.install:
            parser.error("--commit needs --install")
        if args.command == "tracker" and not args.create:
            parser.error("--commit needs --create")
        if args.command == "secrets" and not (args.init or args.set or args.install):
            parser.error("--commit needs --init, --set or --install")
        if args.command == "loop" and not (args.tick or args.sync):
            parser.error("--commit needs --tick or --sync")
        if args.command == "supervisor" and not (args.install or args.remove):
            parser.error("--commit needs --install or --remove")
        if args.command == "gate" and args.approve is None and args.decline is None:
            parser.error("--commit needs --approve or --decline")
    try:
        return args.func(args)
    except secrets.SecretsError as error:
        print(f"secrets: {error}", file=sys.stderr)
        return DRIFT
    except engine.EngineError as error:
        print(f"engine: {error}", file=sys.stderr)
        return DRIFT


if __name__ == "__main__":
    raise SystemExit(main())
