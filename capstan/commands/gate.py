"""`capstan gate` — what is parked, and the decision, without leaving the terminal.

The engine owns the gate and the mirror issue carries the question; this command
is the third way to answer it, for the person who is already in a shell. A
decision is a write, so it needs `--commit` like every other write, and a run that
is not parked is refused rather than guessed at.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

from .. import loop, schema, secrets

OK, DRIFT, USAGE = 0, 1, 2


def run(args: argparse.Namespace) -> int:
    try:
        spec = schema.load(args.config)
    except schema.SchemaError as error:
        print(f"gate: {error}", file=sys.stderr)
        return USAGE

    if args.approve is not None and args.decline is not None:
        print("gate: --approve and --decline are different decisions", file=sys.stderr)
        return USAGE

    try:
        layer = secrets.build(spec, schema.resolve_workspace(spec, args.config))
        client = loop.Engine(spec.loop.engine, spec.loop.session, layer.get(loop.ENGINE_TOKEN))
    except secrets.SecretsError as error:
        print(f"gate: {error}", file=sys.stderr)
        return DRIFT

    runs = client.runs()
    if runs is None:
        print(f"gate: the engine at {spec.loop.engine} did not return its runs", file=sys.stderr)
        return DRIFT

    state = loop.load_state(args.state_dir or spec.loop.state)
    gates = loop.parked(state, runs)

    if args.approve is None and args.decline is None:
        return _list(gates, args)

    task = args.approve if args.approve is not None else args.decline
    approved = args.approve is not None
    gate = next((item for item in gates if item.task == task), None)
    if gate is None:
        print(f"gate: run #{task} is not parked; run `capstan gate` to see what is",
              file=sys.stderr)
        return DRIFT

    subject = f"run #{gate.task} ({gate.repo}#{gate.number} {gate.title})".strip()
    word = "approve" if approved else "decline"
    if not args.commit:
        print(f"  planned: {word} {subject} — dry run, nothing sent; add --commit to decide")
        return OK

    status, body = client.approval(gate.task, approved)
    if not 200 <= int(status) < 300:
        print(f"gate: the engine refused the decision on {subject}: {status} {body}",
              file=sys.stderr)
        return DRIFT

    state.setdefault("decided", {})[gate.key] = {
        "task": gate.task, "approved": approved, "marker": "cli", "at": datetime.now().timestamp()}
    loop.save_state(state, args.state_dir or spec.loop.state)
    if args.json:
        print(json.dumps({"decided": {**gate.as_json(), "approved": approved}}, indent=1))
    else:
        print(f"  {word}d: {subject}")
    return OK


def _list(gates: list[loop.Gate], args: argparse.Namespace) -> int:
    if args.json:
        print(json.dumps({"parked": [gate.as_json() for gate in gates]}, indent=1))
        return OK
    if not gates:
        print("capstan gate — nothing is parked")
        return OK
    print(f"capstan gate — {len(gates)} run(s) parked")
    for gate in gates:
        mirror = f"mirror #{gate.mirror}" if gate.mirror else "no mirror"
        print(f"    - run #{gate.task} {gate.repo}#{gate.number} {gate.title}"[:150])
        print(f"      decide: comment /approve or /decline on {mirror}, "
              f"or `capstan gate --approve {gate.task} --commit`")
    return OK
