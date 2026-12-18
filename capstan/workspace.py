"""Resolve a guard command's workspace and config from its CLI arguments.

Read-only commands fall back to the current directory. A write destination
(`receipt --out`) requires `--workspace` or a resolved `capstan.toml`, the same
rule `secrets` uses for its writes.
"""
from __future__ import annotations

import sys
from pathlib import Path

from . import schema


def resolve(args, *, command: str, require_explicit: bool = False) -> tuple[schema.Schema, Path] | None:
    explicit = getattr(args, "workspace", None)
    config = getattr(args, "config", None)
    workspace: Path | None = None
    if explicit is not None:
        workspace = Path(explicit).expanduser().resolve()
        if not workspace.is_dir():
            print(
                f"{command}: workspace {workspace} does not exist or is not a directory",
                file=sys.stderr,
            )
            return None

    if config is not None:
        config_path = Path(config).expanduser()
        if not config_path.is_absolute():
            config_path = (Path.cwd() / config_path).resolve()
        spec = schema.load(config_path)
        if workspace is None:
            workspace = config_path.parent
        return spec, workspace

    if workspace is not None:
        # `--workspace` names the root, so its capstan.toml is the one that applies.
        config_path = workspace / schema.CONFIG_NAME
        spec = schema.load(config_path) if config_path.exists() else schema.DEFAULT
        return spec, workspace

    root = schema.resolve_workspace(None)
    if root is not None:
        return schema.load(None), root
    if require_explicit:
        print(
            f"{command}: no workspace — pass --workspace DIR or run where capstan.toml lives",
            file=sys.stderr,
        )
        return None
    return schema.DEFAULT, Path.cwd().resolve()
