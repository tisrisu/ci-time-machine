import subprocess
from pathlib import Path

from ctm.history import changed_lines, parse_diff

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

    assert changed_lines(tmp_path, commit, parent) == {"src/pkg/a.py": {2, 4}}
    assert changed_lines(tmp_path, commit, parent, ("tests",)) == {"tests/test_a.py": {1}}
