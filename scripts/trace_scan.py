"""Fail if tracked files or commit messages name coding assistants or their tooling.

Run from the repo root: `python scripts/trace_scan.py`. Words are stored rot13-encoded
so this file does not match itself.
"""

import codecs
import re
import subprocess
import sys
from pathlib import Path

_ENCODED = ["pynhqr", "naguebcvp", "ntragvp", "fhcrecbjref", "pb-nhguberq-ol", "pbcvybg", "pungtcg"]
PATTERN = re.compile("|".join(codecs.decode(w, "rot13") for w in _ENCODED), re.IGNORECASE)


def _git(root: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=root, capture_output=True, text=True, encoding="utf-8", check=True
    ).stdout


def scan_text(name: str, text: str) -> list[str]:
    return [
        f"{name}:{n}: {line.strip()[:120]}"
        for n, line in enumerate(text.splitlines(), 1)
        if PATTERN.search(line)
    ]


def scan_repo(root: Path) -> list[str]:
    hits: list[str] = []
    for rel in _git(root, "ls-files", "-z").split("\0"):
        if not rel:
            continue
        data = (root / rel).read_bytes() if (root / rel).is_file() else b""
        if b"\0" in data[:8192]:
            continue  # binary
        hits += scan_text(rel, data.decode("utf-8", "replace"))
    if _git(root, "rev-list", "--all", "--max-count=1").strip():
        hits += scan_text("commit messages", _git(root, "log", "--all", "--format=%H %B"))
    return hits


def main() -> int:
    hits = scan_repo(Path.cwd())
    for hit in hits:
        print(hit)
    print(f"trace scan: {len(hits)} hit(s)")
    return 1 if hits else 0


if __name__ == "__main__":
    sys.exit(main())
