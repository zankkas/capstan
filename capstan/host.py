"""The host the checks run against, and the one place that touches the machine."""
from __future__ import annotations

import platform
import shutil
import subprocess
import sys


def which(binary: str) -> str | None:
    """The one place a binary lookup happens; every layer asks this, not shutil."""
    return shutil.which(binary)


class RealHost:
    def __init__(self) -> None:
        self.platform = "darwin" if sys.platform == "darwin" else "linux" if sys.platform.startswith("linux") else sys.platform
        self.python = (sys.version_info.major, sys.version_info.minor)

    def has(self, command: str) -> bool:
        return shutil.which(command) is not None

    def run(self, command: list[str]) -> tuple[int, str]:
        completed = subprocess.run(command, capture_output=True, text=True, check=False)
        return completed.returncode, completed.stdout + completed.stderr

    def disk_free_gb(self, path: str) -> float:
        return shutil.disk_usage(path).free / 1_000_000_000
