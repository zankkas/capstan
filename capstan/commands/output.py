"""One way to print findings. Every command says the same thing the same way."""
from __future__ import annotations


def findings(items: list[str], name: str = "tracker") -> None:
    if not items:
        print(f"  {name}: ok")
        return
    print(f"  {name}: {len(items)} finding(s)")
    for finding in items:
        print(f"    - {finding}")
