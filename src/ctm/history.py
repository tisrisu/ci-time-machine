"""Read a repo's history: which lines each commit changed."""

import re
import subprocess
import time
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

_HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


@dataclass(frozen=True)
class Hunk:
    old_start: int
    old_count: int
    new_start: int
    new_count: int

    def kinds(self) -> dict[int, str]:
        """Added lines: the first `old_count` replace old lines (modified), the rest are new."""
        return {
            self.new_start + i: "modified" if i < self.old_count else "new"
            for i in range(self.new_count)
        }


def parse_hunks(diff: str) -> dict[str, list[Hunk]]:
    """Hunks of each changed .py file, keyed by its path after the change (`git diff -U0`)."""
    result: dict[str, list[Hunk]] = {}
    path: str | None = None
    body = 0  # lines of the current hunk still to come; their text may look like a header
    for line in diff.split("\n"):
        if body and not line.startswith("\\"):  # "\\ No newline at end of file" is not counted
            body -= 1
        elif line.startswith("+++ "):
            path = line[6:] if line.startswith("+++ b/") else None
            if path is not None and not path.endswith(".py"):
                path = None
        elif m := _HUNK.match(line):
            old_start, old_count, new_start, new_count = (
                int(g) if g is not None else 1 for g in m.groups()
            )
            hunk = Hunk(old_start, old_count, new_start, new_count)
            body = old_count + new_count
            if path is not None:
                result.setdefault(path, []).append(hunk)
    return result


def line_kinds(diff: str) -> dict[str, dict[int, str]]:
    """Map each changed .py file to {line after the change: "new" or "modified"}."""
    result: dict[str, dict[int, str]] = {}
    for path, hunks in parse_hunks(diff).items():
        kinds = {line: kind for h in hunks for line, kind in h.kinds().items()}
        if kinds:
            result[path] = kinds
    return result


def parse_diff(diff: str) -> dict[str, set[int]]:
    """Map each changed .py file to the line numbers it has after the change.

    Expects `git diff -U0` output. Deleted files and pure deletions add no lines.
    """
    return {path: set(kinds) for path, kinds in line_kinds(diff).items()}


def diff_text(repo: Path, commit: str, parent: str, source_dirs: tuple[str, ...]) -> str:
    return subprocess.run(
        ["git", "diff", "-U0", "--no-color", "--no-ext-diff", parent, commit, "--", *source_dirs],
        cwd=repo,
        capture_output=True,
        check=True,
    ).stdout.decode("utf-8", "replace")  # as text, a lone \r would become a line end


def check_hash(text: str) -> str:
    """A hash read from a dataset goes to git, which must not take it for an option."""
    if not re.fullmatch(r"[0-9a-f]{40}", text):
        raise ValueError(f"not a commit hash: {text[:60]!r}")
    return text


def diff_many(
    repo: Path,
    pairs: Sequence[tuple[str, str]],
    options: Sequence[str],
    paths: Sequence[str] = (),
) -> list[str]:
    """`git diff -M <options> <base> <commit>` for many (base, commit) pairs in one process.

    Starting git once per commit takes a minute for a few hundred commits on Windows.
    """
    out: list[str] = []
    todo = list(pairs)
    while todo:  # a commit names its diff in the output, so it can only be asked for once a run
        batch: dict[str, str] = {}
        later: list[tuple[str, str]] = []
        for base, sha in todo:
            if later or sha in batch:
                later.append((base, sha))
            else:
                batch[sha] = base
        text = subprocess.run(
            [
                "git",
                "diff-tree",
                "--stdin",
                "-r",
                "-M",
                "--no-color",
                "--no-ext-diff",
                *options,
                "--",
                *paths,
            ],
            cwd=repo,
            input="".join(f"{sha} {base}\n" for sha, base in batch.items()).encode(),
            capture_output=True,
            check=True,
        ).stdout.decode("utf-8", "replace")
        # Every line of a diff has a prefix, so a bare hash can only be a heading.
        _, *parts = re.split(r"^([0-9a-f]{40})\n", text, flags=re.MULTILINE)
        found = dict(zip(parts[::2], parts[1::2], strict=True))
        out += [found.get(sha, "") for sha in batch]
        todo = later
    return out


def changed_lines(
    repo: Path, commit: str, parent: str, source_dirs: tuple[str, ...] = ("src",)
) -> dict[str, dict[int, str]]:
    """Lines of .py files under `source_dirs` that `commit` added or changed since `parent`,
    each tagged "new" or "modified"."""
    return line_kinds(diff_text(repo, commit, parent, source_dirs))


@dataclass(frozen=True)
class Commit:
    sha: str
    parent: str
    time: datetime  # committer time: when the change landed on the branch
    position: int = 0  # index in the branch's full first-parent history, root = 0


class GitError(RuntimeError):
    pass


def git(repo: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", *args],
        cwd=repo,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if proc.returncode:
        raise GitError(f"git {' '.join(args)} failed ({proc.returncode}): {proc.stderr.strip()}")
    return proc.stdout


def first_parent_commits(repo: Path, ref: str, since: str | None = None) -> list[Commit]:
    """Commits on the first-parent line of `ref`, oldest first. Root commits are left out."""
    log = ("log", "--first-parent")
    lines = git(repo, *log, "--format=%H %P %cI", ref).splitlines()[::-1]
    recent = set(git(repo, *log, "--format=%H", f"--since={since}", ref).split()) if since else None
    commits: list[Commit] = []
    for position, line in enumerate(lines):
        parts = line.split()
        if len(parts) >= 3 and (recent is None or parts[0] in recent):
            commits.append(Commit(parts[0], parts[1], datetime.fromisoformat(parts[-1]), position))
    return commits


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
    # pytest looks for settings in the folders above a project that has none. Stop it here:
    # it used to find this repo's own pyproject.toml.
    path.parent.mkdir(parents=True, exist_ok=True)
    (path.parent / "pytest.ini").touch()
    if not path.exists():
        git(repo, "worktree", "add", "-q", "--detach", str(path), sha)
    for attempt in range(5):
        try:
            git(path, "checkout", "-q", "--force", "--detach", sha)
            break
        except GitError:
            # shortcut: on Windows a just-killed test run can hold files for a moment,
            # so checkout fails; retry with a pause. Fix the holder if this ever runs out.
            if attempt == 4:
                raise
            time.sleep(5)
    git(path, "clean", "-q", "-fdx")
    return path
