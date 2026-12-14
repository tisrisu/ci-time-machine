"""Read a repo's history: which lines each commit changed."""

import re
import subprocess
from pathlib import Path

_HUNK = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")


def parse_diff(diff: str) -> dict[str, set[int]]:
    """Map each changed .py file to the line numbers it has after the change.

    Expects `git diff -U0` output. Deleted files and pure deletions add no lines.
    """
    result: dict[str, set[int]] = {}
    path: str | None = None
    for line in diff.splitlines():
        if line.startswith("+++ "):
            path = line[6:] if line.startswith("+++ b/") else None
            if path is not None and not path.endswith(".py"):
                path = None
        elif path is not None and (m := _HUNK.match(line)):
            start, count = int(m.group(1)), int(m.group(2) or 1)
            result.setdefault(path, set()).update(range(start, start + count))
    return {p: lines for p, lines in result.items() if lines}


def changed_lines(
    repo: Path, commit: str, parent: str, source_dirs: tuple[str, ...] = ("src",)
) -> dict[str, set[int]]:
    """Lines of .py files under `source_dirs` that `commit` added or changed since `parent`."""
    diff = subprocess.run(
        ["git", "diff", "-U0", "--no-color", "--no-ext-diff", parent, commit, "--", *source_dirs],
        cwd=repo,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=True,
    ).stdout
    return parse_diff(diff)
