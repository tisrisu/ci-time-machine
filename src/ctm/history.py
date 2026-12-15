"""Read a repo's history: which lines each commit changed."""

import re
import subprocess
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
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


@dataclass(frozen=True)
class Commit:
    sha: str
    parent: str
    time: datetime  # committer time: when the change landed on the branch


def git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args],
        cwd=repo,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=True,
    ).stdout


def first_parent_commits(repo: Path, ref: str, since: str | None = None) -> list[Commit]:
    """Commits on the first-parent line of `ref`, oldest first. Root commits are left out."""
    args = ["log", "--first-parent", "--format=%H %P %cI", ref]
    if since:
        args.append(f"--since={since}")
    commits: list[Commit] = []
    for line in git(repo, *args).splitlines():
        parts = line.split()
        if len(parts) >= 3:
            commits.append(Commit(parts[0], parts[1], datetime.fromisoformat(parts[-1])))
    return commits[::-1]


def sample_evenly[T](items: Sequence[T], n: int) -> list[T]:
    """`n` items spread evenly from first to last, keeping order."""
    if n >= len(items):
        return list(items)
    if n <= 1:
        return list(items[-1:]) if n == 1 else []
    return [items[round(i * (len(items) - 1) / (n - 1))] for i in range(n)]


def ensure_clone(url: str, dest: Path) -> Path:
    """Clone `url` into `dest` once (blobs fetched on demand), then keep it fetched."""
    if (dest / ".git").exists():
        git(dest, "fetch", "-q", "--prune", "origin")
    else:
        dest.parent.mkdir(parents=True, exist_ok=True)
        git(dest.parent, "clone", "-q", "--filter=blob:none", "--no-checkout", url, dest.name)
    return dest


def worktree(repo: Path, path: Path, sha: str) -> Path:
    """A detached, clean work tree of `repo` at `sha`."""
    path = path.resolve()  # git resolves relative paths against `repo`, not our cwd
    if not path.exists():
        git(repo, "worktree", "add", "-q", "--detach", str(path), sha)
    git(path, "checkout", "-q", "--force", "--detach", sha)
    git(path, "clean", "-q", "-fdx")
    return path
