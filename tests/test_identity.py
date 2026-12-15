import subprocess
from pathlib import Path

from ctm.identity import module_name, remap_ids, renamed_files


def git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=repo, check=True, capture_output=True, text=True
    ).stdout.strip()


def test_module_name() -> None:
    assert module_name("tests/sub/test_a.py") == "tests.sub.test_a"


def test_remap_ids() -> None:
    renames = {"tests/test_a.py": "tests/unit/test_a.py"}
    ids = [
        "tests.test_a::test_x[1-2]",
        "tests.test_a.TestK::test_y",
        "tests.test_ab::test_z",  # different module sharing a prefix
        "tests.test_b::test_w",
    ]
    assert remap_ids(ids, renames) == {
        "tests.test_a::test_x[1-2]": "tests.unit.test_a::test_x[1-2]",
        "tests.test_a.TestK::test_y": "tests.unit.test_a.TestK::test_y",
        "tests.test_ab::test_z": "tests.test_ab::test_z",
        "tests.test_b::test_w": "tests.test_b::test_w",
    }


def test_renamed_files_real_git(tmp_path: Path) -> None:
    git(tmp_path, "init", "-q")
    git(tmp_path, "config", "user.email", "t@example.com")
    git(tmp_path, "config", "user.name", "t")
    (tmp_path / "tests").mkdir()
    body = "".join(f"def test_{i}():\n    assert {i} == {i}\n" for i in range(20))
    (tmp_path / "tests" / "test_a.py").write_text(body)
    (tmp_path / "notes.txt").write_text("a\n")
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-qm", "one")
    parent = git(tmp_path, "rev-parse", "HEAD")
    (tmp_path / "tests" / "unit").mkdir()
    git(tmp_path, "mv", "tests/test_a.py", "tests/unit/test_a.py")
    git(tmp_path, "mv", "notes.txt", "notes.md")
    git(tmp_path, "commit", "-qm", "move")
    commit = git(tmp_path, "rev-parse", "HEAD")

    assert renamed_files(tmp_path, parent, commit) == {"tests/test_a.py": "tests/unit/test_a.py"}
