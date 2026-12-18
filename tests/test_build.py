"""Golden test: a small project with known commits must give exactly these tables."""

import os
import subprocess
from pathlib import Path

import pytest

from ctm.build import build, config_hash
from ctm.config import RepoConfig
from ctm.dataset import read
from ctm.history import first_parent_commits

TESTS = """\
from tiny import add, is_small


def test_add():
    assert add(1, 2) == 3


def test_small():
    assert is_small(3)


def test_other():
    assert True
"""
V1 = "def add(a, b):\n    return a + b\n\n\ndef is_small(n):\n    return n < 10\n"
V2 = V1.replace("n < 10", "n < 100")
ADD, SMALL = "tests.test_tiny::test_add", "tests.test_tiny::test_small"


def git(repo: Path, *args: str, when: str = "2025-06-01T12:00:00+00:00") -> None:
    env = {**os.environ, "GIT_AUTHOR_DATE": when, "GIT_COMMITTER_DATE": when}
    subprocess.run(["git", *args], cwd=repo, env=env, check=True, capture_output=True)


def make_repo(repo: Path) -> None:
    (repo / "src" / "tiny").mkdir(parents=True)
    (repo / "tests").mkdir()
    (repo / "pyproject.toml").write_text(
        '[project]\nname = "tiny"\nversion = "0"\nrequires-python = ">=3.9"\n'
        '[build-system]\nrequires = ["setuptools>=61"]\nbuild-backend = "setuptools.build_meta"\n'
    )
    (repo / "src" / "tiny" / "__init__.py").write_text(V1)
    (repo / "tests" / "test_tiny.py").write_text(TESTS)
    git(repo, "init", "-q", "-b", "main")
    git(repo, "config", "user.email", "t@example.com")
    git(repo, "config", "user.name", "t")
    git(repo, "commit", "-q", "--allow-empty", "-m", "root")
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "add tiny", when="2025-06-02T12:00:00+00:00")
    (repo / "src" / "tiny" / "__init__.py").write_text(V2)
    git(repo, "commit", "-qam", "widen", when="2025-06-03T12:00:00+00:00")


@pytest.mark.network
def test_build_golden(tmp_path: Path) -> None:
    repo = tmp_path / "proj"
    make_repo(repo)
    cfg = RepoConfig(name="tiny", url=str(repo))
    commits = first_parent_commits(repo, "main")
    c1, c2 = (c.sha for c in commits)
    out, work = tmp_path / "out", tmp_path / "work"
    lines: list[str] = []
    manifest = build(repo, cfg, commits, out, work, 1, lines.append)
    data = out / "v1"

    commit_rows = read(data, "commits").to_pylist()
    assert [(r["sha"], r["position"], r["python"], r["strategy"]) for r in commit_rows] == [
        (c1, 1, "3.13", "editable"),  # position 0 is the root commit
        (c2, 2, "3.13", "editable"),
    ]
    assert all(r["install_ok"] and r["baseline_ok"] and r["tree_clean"] for r in commit_rows)
    assert [(r["tests"], r["changed_lines"], r["mutants"]) for r in commit_rows] == [
        (3, 6, 5),
        (3, 1, 3),
    ]

    mutants = {
        (r["sha"], r["line"], r["operator"]): (r["kind"], r["status"], r["catchers"])
        for r in read(data, "mutants").to_pylist()
    }
    assert mutants == {
        (c1, 2, "binop"): ("new", "caught", 1),
        (c1, 2, "return-none"): ("new", "caught", 1),
        (c1, 6, "compare"): ("new", "caught", 1),
        (c1, 6, "return-none"): ("new", "caught", 1),
        (c1, 6, "int-const"): ("new", "survived", 0),
        (c2, 6, "compare"): ("modified", "caught", 1),
        (c2, 6, "return-none"): ("modified", "caught", 1),
        (c2, 6, "int-const"): ("modified", "survived", 0),
    }
    by_id = {r["mutant_id"]: (r["sha"], r["line"]) for r in read(data, "mutants").to_pylist()}
    kills = sorted((*by_id[r["mutant_id"]], r["test_id"]) for r in read(data, "kills").to_pylist())
    assert kills == sorted([
        (c1, 2, ADD), (c1, 2, ADD), (c1, 6, SMALL), (c1, 6, SMALL),
        (c2, 6, SMALL), (c2, 6, SMALL),
    ])  # fmt: skip

    coverage = {
        (r["test_id"], r["file"]): r["lines"]
        for r in read(data, "coverage").to_pylist()
        if r["sha"] == c2
    }
    assert coverage == {
        ("", "src/tiny/__init__.py"): "1,5",  # def lines run at import
        (ADD, "src/tiny/__init__.py"): "2",
        (SMALL, "src/tiny/__init__.py"): "6",
    }
    tests = read(data, "tests").to_pylist()
    assert {
        (r["test_id"], r["outcome_1"], r["outcome_2"], r["flaky"]) for r in tests if r["sha"] == c1
    } == {
        (ADD, "passed", "passed", False),
        (SMALL, "passed", "passed", False),
        ("tests.test_tiny::test_other", "passed", "passed", False),
    }
    assert manifest["rows"] == {
        "repos": 1, "commits": 2, "tests": 6, "mutants": 8, "kills": 6, "coverage": 6
    }  # fmt: skip
    assert read(data, "repos").to_pylist()[0]["config_hash"] == config_hash(cfg)

    # Nothing left mutated in the source repo's own files either.
    assert (repo / "src" / "tiny" / "__init__.py").read_text() == V2

    # A second build finds every shard finished and gives the same files.
    again = build(repo, cfg, commits, out, work, 1, lines.append)
    assert lines[-1] == "tiny: 0 commits to build (2 already done)"
    assert again["sha256"] == manifest["sha256"]
