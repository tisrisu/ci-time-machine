import subprocess
from pathlib import Path

import pytest

from ctm.history import (
    GitError,
    Hunk,
    changed_lines,
    diff_many,
    diff_text,
    first_parent_commits,
    line_kinds,
    parse_diff,
    parse_hunks,
    sample_evenly,
    worktree,
)
from ctm.history import git as ctm_git

DIFF = """\
diff --git a/src/pkg/core.py b/src/pkg/core.py
index 1111111..2222222 100644
--- a/src/pkg/core.py
+++ b/src/pkg/core.py
@@ -3 +3 @@ def f():
-    return 1
+    return 2
@@ -10,0 +11,2 @@ def g():
+    x = 1
+    y = 2
@@ -20,3 +21,0 @@ def h():
-    a
-    b
-    c
diff --git a/src/pkg/data.txt b/src/pkg/data.txt
--- a/src/pkg/data.txt
+++ b/src/pkg/data.txt
@@ -1 +1 @@
-a
+b
diff --git a/src/pkg/old.py b/src/pkg/old.py
deleted file mode 100644
--- a/src/pkg/old.py
+++ /dev/null
@@ -1,2 +0,0 @@
-x = 1
-y = 2
diff --git a/src/pkg/only_del.py b/src/pkg/only_del.py
--- a/src/pkg/only_del.py
+++ b/src/pkg/only_del.py
@@ -4,2 +3,0 @@
-p
-q
"""


def test_parse_diff() -> None:
    assert parse_diff(DIFF) == {"src/pkg/core.py": {3, 11, 12}}


def test_line_kinds() -> None:
    assert line_kinds(DIFF) == {"src/pkg/core.py": {3: "modified", 11: "new", 12: "new"}}


def test_hunk_kinds_mixed() -> None:
    # Two old lines replaced by three: two modified, one new.
    assert Hunk(5, 2, 5, 3).kinds() == {5: "modified", 6: "modified", 7: "new"}
    assert Hunk(5, 3, 5, 1).kinds() == {5: "modified"}
    assert Hunk(4, 0, 5, 2).kinds() == {5: "new", 6: "new"}


def test_parse_empty() -> None:
    assert parse_diff("") == {}


def git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=repo, check=True, capture_output=True, text=True
    ).stdout.strip()


def test_changed_lines_real_git(tmp_path: Path) -> None:
    git(tmp_path, "init", "-q")
    git(tmp_path, "config", "user.email", "t@example.com")
    git(tmp_path, "config", "user.name", "t")
    src = tmp_path / "src" / "pkg"
    src.mkdir(parents=True)
    (src / "a.py").write_text("x = 1\ny = 2\nz = 3\n")
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_a.py").write_text("t = 1\n")
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-qm", "one")
    parent = git(tmp_path, "rev-parse", "HEAD")
    (src / "a.py").write_text("x = 1\ny = 20\nz = 3\nw = 4\n")
    (tmp_path / "tests" / "test_a.py").write_text("t = 2\n")
    git(tmp_path, "commit", "-qam", "two")
    commit = git(tmp_path, "rev-parse", "HEAD")

    assert changed_lines(tmp_path, commit, parent) == {"src/pkg/a.py": {2: "modified", 4: "new"}}
    assert changed_lines(tmp_path, commit, parent, ("tests",)) == {
        "tests/test_a.py": {1: "modified"}
    }


def test_sample_evenly() -> None:
    items = list(range(10))
    assert sample_evenly(items, 4) == [0, 3, 6, 9]
    assert sample_evenly(items, 20) == items
    assert sample_evenly(items, 1) == [9]
    assert sample_evenly(items, 0) == []


def test_first_parent_commits_and_worktree(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    git(repo, "config", "user.email", "t@example.com")
    git(repo, "config", "user.name", "t")
    for i in range(3):
        (repo / "f.txt").write_text(str(i))
        git(repo, "add", ".")
        git(repo, "commit", "-qm", f"c{i}")
    git(repo, "switch", "-qc", "side")
    (repo / "g.txt").write_text("side")
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "side")
    git(repo, "switch", "-q", "main")
    git(repo, "merge", "-q", "--no-ff", "-m", "merge", "side")

    commits = first_parent_commits(repo, "main")
    shas = git(repo, "log", "--first-parent", "--format=%H", "main").split()
    assert [c.sha for c in commits] == shas[::-1][1:]  # oldest first, root left out
    assert commits[-1].parent == shas[1]
    assert first_parent_commits(repo, "main", since="2090-01-01") == []

    tree = worktree(repo, tmp_path / "wt", commits[0].sha)
    assert (tree / "f.txt").read_text() == "1"
    (tree / "junk.txt").write_text("x")
    worktree(repo, tmp_path / "wt", commits[-1].sha)
    assert not (tree / "junk.txt").exists() and (tree / "g.txt").exists()


def test_git_error_carries_stderr(tmp_path: Path) -> None:
    with pytest.raises(GitError, match="not a git repository"):
        ctm_git(tmp_path, "rev-parse", "HEAD")


def test_changed_text_that_looks_like_a_diff_is_not_one(tmp_path: Path) -> None:
    def git(*args: str) -> str:
        who = ["-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "core.autocrlf=false"]
        cmd = ["git", *who, *args]
        return subprocess.run(cmd, cwd=tmp_path, check=True, capture_output=True, text=True).stdout

    file = tmp_path / "a.py"
    git("init", "-q")
    shas: list[str] = []
    for top, end in (("x = 1", "y = 1"), ("++ b/no.py\n\f@@ -0,0 +1,900 @@\rz", "y = 2")):
        file.write_bytes(f"{top}\n\n\n{end}".encode())
        git("add", "-A")
        git("commit", "-qm", "c")
        shas.append(git("rev-parse", "HEAD").strip())
    want = {"a.py": [Hunk(1, 1, 1, 2), Hunk(4, 1, 5, 1)]}
    assert parse_hunks(diff_text(tmp_path, shas[1], shas[0], ())) == want
    assert parse_hunks(diff_many(tmp_path, [(shas[0], shas[1])], ("-p", "-U0"))[0]) == want
