"""`capstan secrets` — is the layer ready, and can a value be read back?

The command is a runner around `capstan.secrets`; the decisions live in that
module and the single rule here is that a write requires `--commit`.
"""
from __future__ import annotations

import argparse
import getpass
import json
import os
import re
import subprocess
import sys
from pathlib import Path

from .. import schema, secrets
from ..commands.output import findings as print_findings
from ..host import which

OK, DRIFT, USAGE = 0, 1, 2

PACKAGE_COMMANDS = (
    ("brew", ("brew", "install"), True),
    ("apt-get", ("sudo", "apt-get", "install", "-y"), False),
    ("pacman", ("sudo", "pacman", "-S", "--noconfirm"), False),
)


def install_command(missing: list[str]) -> tuple[list[str], bool] | None:
    """The command for this host, and whether capstan may run it.

    Only a userland installer is run. apt and pacman need root, and an installer
    that asks for a password on a scheduled host is a different class of promise.
    """
    for binary, argv, may_run in PACKAGE_COMMANDS:
        if which(binary):
            return [*argv, *missing], may_run
    return None


def run(args: argparse.Namespace) -> int:
    try:
        spec = schema.load(args.config)
    except schema.SchemaError as error:
        print(f"secrets: {error}", file=sys.stderr)
        return USAGE

    workspace = (
        Path(args.workspace).expanduser().resolve()
        if args.workspace
        else schema.resolve_workspace(spec, args.config)
    )
    provider = spec.provider_name
    if provider == secrets.PROVIDER_SOPS_AGE:
        target = (workspace / spec.secrets_file).resolve()
        if not target.is_relative_to(workspace.resolve()):
            print(f"secrets: secrets file {spec.secrets_file!r} escapes workspace {workspace}",
                  file=sys.stderr)
            return USAGE
    layer = secrets.build(spec, workspace)

    if args.scan:
        return _scan(workspace, args)
    if args.install:
        return _install(spec, args)

    findings = layer.adapter.readiness()
    if not args.json:
        # The absolute path, because the file is written where this command runs and
        # the loop reads it from the workspace: two places a stranger cannot tell apart.
        print(f"capstan secrets — {layer.name} · {layer.file}", flush=True)
        print_findings(findings, name="secrets")

    if args.init:
        return _init(layer, spec, workspace, args, findings)
    if args.set:
        return _set(layer, spec, workspace, args, findings)

    if not findings:
        names = layer.names()
        report = {name: f"sha256:{layer.digest(name)}" for name in names}
        if args.json:
            print(json.dumps({"adapter": layer.name, "secrets": report}, indent=1))
        elif names:
            print(f"  secrets: {len(names)} readable")
            for name, digest in report.items():
                print(f"    - {name}  {digest}")
        else:
            print("  secrets: none stored yet")
    elif args.json:
        print(json.dumps({"adapter": layer.name, "findings": findings}, indent=1))
    return DRIFT if findings else OK


def _scan(workspace: Path, args: argparse.Namespace) -> int:
    allow = () if args.strict else secrets.DEFAULT_ALLOW
    try:
        found = secrets.scan(workspace, allow)
    except secrets.SecretsError as error:
        print(f"secrets: {error}", file=sys.stderr)
        return USAGE
    if not args.json:
        print(f"capstan secrets --scan — {workspace}")
    if args.json:
        print(json.dumps({"scan": found}, indent=1))
        return DRIFT if found else OK
    if found:
        print(f"  scan: {len(found)} finding(s); values are never printed")
        for finding in found:
            print(f"    - {finding}")
        return DRIFT
    print("  scan: ok")
    return OK


def _install(spec, args: argparse.Namespace) -> int:
    if spec.provider_name == secrets.PROVIDER_BITWARDEN:
        if secrets.find_bws():
            print("  install: bws is already present")
            return OK
        if which("brew"):
            argv = ["brew", "install", "bitwarden/tap/bws"]
            if not args.commit:
                print("  planned: would run `" + " ".join(argv) + "` — dry run, nothing installed; add --commit")
                return OK
            print("  install: " + " ".join(argv))
            code = subprocess.run(argv, check=False).returncode
            return OK if code == 0 else DRIFT
        print("  install: install the Bitwarden Secrets Manager CLI (`bws`) from https://github.com/bitwarden/sdk-sm/releases and put it on PATH", file=sys.stderr)
        return DRIFT

    missing = [name for name in ("sops", "age") if not which(name)]
    if not missing:
        print("  install: sops and age are already present")
        return OK

    command = install_command(missing)
    if command is None:
        print(f"  install: no package manager capstan recognises; install {', '.join(missing)} "
              "with whatever this host uses", file=sys.stderr)
        return DRIFT

    argv, may_run = command
    if not may_run:
        print("  install: this host needs root — run it yourself:\n    " + " ".join(argv))
        return DRIFT
    if not args.commit:
        print("  planned: would run `" + " ".join(argv) + "` — dry run, nothing installed; add --commit")
        return OK
    print("  install: " + " ".join(argv))
    code = subprocess.run(argv, check=False).returncode
    return OK if code == 0 else DRIFT


def _write_private_file(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(content)
    os.chmod(temporary, 0o600)
    temporary.replace(path)


def _init(layer: secrets.Secrets, spec, workspace: Path, args: argparse.Namespace,
          findings: list[str]) -> int:
    provider = spec.provider_name
    if provider == secrets.PROVIDER_BITWARDEN:
        if not secrets.find_bws():
            print("secrets: bws not installed — run `capstan secrets --install` first", file=sys.stderr)
            return DRIFT
        token_file = Path(spec.bws_token_file).expanduser()
        steps = []
        if not token_file.exists() or not token_file.read_text(encoding="utf-8").strip():
            steps.append(f"store Bitwarden access token at {token_file} (0600)")
        if args.json:
            print(json.dumps({"plan": steps, "committed": bool(args.commit)}, indent=1))
        elif not steps:
            print("  planned: nothing to do")
        elif args.commit:
            print(f"  planned: {len(steps)} change(s)")
        else:
            print(f"  planned: {len(steps)} change(s) — dry run, nothing written; add --commit to apply")
            for index, step in enumerate(steps, start=1):
                print(f"    {index}. {step}")
            return OK
        if not args.commit:
            return OK
        if steps:
            if args.json and sys.stdin.isatty():
                print("secrets: --json needs the token on stdin", file=sys.stderr)
                return USAGE
            token = sys.stdin.read().strip() if not sys.stdin.isatty() else getpass.getpass("Bitwarden access token: ")
            if not token:
                print("secrets: empty token, nothing stored", file=sys.stderr)
                return USAGE
            _write_private_file(token_file, token + "\n")
            print(f"    stored: Bitwarden access token at {token_file} (0600)")
        final = layer.adapter.readiness()
        print("  verified: the secrets layer is ready" if not final else "  verified: still not ready")
        for finding in final:
            print(f"    - {finding}")
        return OK if not final else DRIFT

    tier_one = provider == secrets.PROVIDER_SOPS_AGE
    if tier_one:
        missing = secrets.missing_tools()
        if missing:
            print(f"secrets: {', '.join(missing)} not installed — nothing can be created yet; "
                  "run `capstan secrets --install` and follow what it prints", file=sys.stderr)
            return DRIFT

    key_file = Path(spec.key_file).expanduser()
    steps = []
    if tier_one and not key_file.exists():
        steps.append(f"create age identity at {key_file} (0600)")
    if tier_one:
        if not (workspace / secrets.SOPS_CONFIG).exists():
            steps.append(f"write {secrets.SOPS_CONFIG} for that identity")
        target = workspace / spec.secrets_file
        if not target.exists():
            steps.append(f"create empty {target.name}")
    else:
        target = workspace / "secrets.env"
        if not target.exists():
            steps.append(f"create {target.name} at 0600")

    if args.json:
        print(json.dumps({"plan": steps, "committed": bool(args.commit)}, indent=1))
    elif not steps:
        print("  planned: nothing to do")
    elif args.commit:
        print(f"  planned: {len(steps)} change(s)")
    else:
        print(f"  planned: {len(steps)} change(s) — dry run, nothing written; add --commit to apply")
        for index, step in enumerate(steps, start=1):
            print(f"    {index}. {step}")
        # A plan is not a failure. The findings above are the reason for the plan,
        # and `--commit` is where they get the chance to become a pass.
        return OK

    if not args.commit:
        return OK

    # The write path is one-way per artefact: create what is missing, never replace it.
    if tier_one:
        if not key_file.exists():
            recipient = secrets.create_identity(key_file)
            print(f"    created: age identity at {key_file} (0600)")
        else:
            recipient = secrets.recipient_of(key_file)

        config = workspace / secrets.SOPS_CONFIG
        target = (workspace / spec.secrets_file).resolve()
        rel_target = target.relative_to(workspace.resolve()).as_posix()
        if not config.exists():
            config.write_text(
                "# Written by capstan: which recipients may decrypt the secrets file.\n"
                "creation_rules:\n"
                f"  - path_regex: ^{re.escape(rel_target)}$\n"
                f"    age: {recipient}\n"
            )
            print(f"    created: {secrets.SOPS_CONFIG}")
        if not target.exists():
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(secrets.encrypt_text("{}", recipient, filename=rel_target))
            target.chmod(0o644)
            print(f"    created: {target.name} (encrypted, committable)")
    else:
        target = workspace / "secrets.env"
        if not target.exists():
            target.write_text("# plaintext at 0600 — tier 1 is sops + age\n")
            target.chmod(0o600)
            print(f"    created: {target.name} (plaintext, 0600)")

    final = layer.adapter.readiness()
    print("  verified: the secrets layer is ready" if not final
          else "  verified: still not ready")
    for finding in final:
        print(f"    - {finding}")
    return OK if not final else DRIFT


def _set(layer: secrets.Secrets, spec, workspace: Path, args: argparse.Namespace,
         findings: list[str]) -> int:
    if spec.provider_name == secrets.PROVIDER_BITWARDEN:
        print("secrets: Bitwarden secrets are managed in Bitwarden Secrets Manager (`bws secret create` or the Bitwarden vault), not written locally", file=sys.stderr)
        return USAGE
    if findings:
        print("secrets: fix the findings above before setting a value")
        return DRIFT

    if not args.commit:
        print(f"  planned: set '{args.set}' — dry run, nothing written; add --commit to store it")
        return OK

    if args.json and sys.stdin.isatty():
        print("secrets: --json needs the value on stdin", file=sys.stderr)
        return USAGE
    if any(bad in args.set for bad in ("=", "\n", "\r", "\x00")):
        print("secrets: secret name cannot contain '=', newlines, or null bytes", file=sys.stderr)
        return USAGE
    value = sys.stdin.read().strip() if not sys.stdin.isatty() else getpass.getpass(f"{args.set}: ")
    if not value:
        print("secrets: empty value, nothing stored", file=sys.stderr)
        return USAGE

    if spec.provider_name == secrets.PROVIDER_ENV_FILE:
        if any(bad in value for bad in ("\n", "\r", "\x00")):
            print("secrets: tier 0 secrets.env cannot store multiline values", file=sys.stderr)
            return USAGE
        target = workspace / "secrets.env"
        lines = [line for line in target.read_text().splitlines() if not line.startswith(f"{args.set}=")]
        lines.append(f"{args.set}={value}")
        temporary = target.with_suffix(".env.tmp")
        fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write("\n".join(lines) + "\n")
        os.chmod(temporary, 0o600)
        temporary.replace(target)
    else:
        key_file = Path(spec.key_file).expanduser()
        target = (workspace / spec.secrets_file).resolve()
        rel_target = target.relative_to(workspace.resolve()).as_posix()
        values = secrets.decrypt(target, key_file)
        values[args.set] = value
        recipient = secrets.recipient_of(key_file)
        ciphertext = secrets.encrypt_text(json.dumps(values), recipient,
                                          input_type="json", filename=rel_target)
        temporary = target.with_suffix(target.suffix + ".tmp")
        temporary.write_text(ciphertext)
        temporary.chmod(0o644)
        temporary.replace(target)

    digests = {name: f"sha256:{layer.digest(name)}" for name in layer.names()}
    if args.json:
        print(json.dumps({"set": args.set, "secrets": digests}, indent=1))
    else:
        print(f"    stored: {args.set}")
        print(f"  verified: read back as {digests.get(args.set, 'unreadable')}")
    return OK if args.set in layer.names() else DRIFT
