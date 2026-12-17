"""The host the checks run against, and the one place that touches the machine."""
from __future__ import annotations

import shutil
import subprocess
import sys


def which(binary: str) -> str | None:
    """The one place a binary lookup happens; every layer asks this, not shutil."""
    return shutil.which(binary)


class RealHost:
    def __init__(self) -> None:
        self.python = (sys.version_info.major, sys.version_info.minor)

    def has(self, command: str) -> bool:
        return shutil.which(command) is not None

    def run(self, command: list[str]) -> tuple[int, str]:
        completed = subprocess.run(command, capture_output=True, text=True, check=False)
        return completed.returncode, completed.stdout + completed.stderr
