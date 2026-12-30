"""Drawing uncaught bugs, and making sure that the whole suite misses them."""

import sys
from dataclasses import replace
from pathlib import Path

import pytest
from test_build import ADD, SMALL, make_repo

from ctm import gaps
from ctm.config import RepoConfig
from ctm.dataset import Row
from ctm.envs import Environment
from ctm.gaps import candidates, function_at, pick, plant, recheck, types_only
from ctm.history import git
from ctm.label import mutant_id

SOURCE = """\
from typing import overload

LIMIT = 3


@overload
def size(x: int = 1) -> int: ...
def size(x):
    return x + 1


class Box:
    def __init__(self, n: int = 2) -> None:
        self.n: int = n + 1

    def twice(self):
        def inner():
            return self.n * 2
        return inner()


if LIMIT:
    async def late(x): return x
"""


def line_of(text: str) -> int:
    return next(i for i, row in enumerate(SOURCE.splitlines(), 1) if text in row)


@pytest.mark.parametrize(
    ("text", "name"),
    [
        ("return x + 1", "size"),
        ("self.n: int", "Box.__init__"),
        ("self.n * 2", "Box.twice"),  # the outer one: a test cannot call `inner`
        ("async def late", "late"),
        ("LIMIT = 3", None),
        ("class Box", None),
        ("size(x: int = 1)", None),  # an overload is never run
    ],
)
def test_function_at(text: str, name: str | None) -> None:
    assert function_at(SOURCE, line_of(text)) == name


def bug(before: str, after: str, sha: str = "a" * 40, file: str = "m.py") -> Row:
    line = line_of(before)
    row = SOURCE.splitlines()[line - 1]
    changed = row.replace(before, after)
    return {
        "repo": "r",
        "sha": sha,
        "mutant_id": mutant_id("r", sha, file, line, "op", changed),
        "file": file,
        "line": line,
        "kind": "new",
        "operator": "op",
        "before": row,
        "after": changed,
    }


def test_plant_changes_one_line_and_checks_it() -> None:
    row = bug("x + 1", "x - 1")
    assert plant(SOURCE, row) == SOURCE.replace("x + 1", "x - 1")
    crlf = SOURCE.replace("\n", "\r\n")
    assert plant(crlf, row) == crlf.replace("x + 1", "x - 1")
    with pytest.raises(ValueError, match="another line"):
        plant(SOURCE.replace("x + 1", "x + 5"), row)


def test_types_only() -> None:
    assert types_only(SOURCE, SOURCE.replace("n: int = 2", "n: str = 2"))
    assert types_only(SOURCE, SOURCE.replace("self.n: int", "self.n: str"))
    assert not types_only(SOURCE, SOURCE.replace("n: int = 2", "n: int = 3"))


BUGS = [
    bug("x + 1", "x - 1"),
    bug("x + 1", "x + 2"),
    bug("x + 1", "x + 3", sha="b" * 40),  # the same function in another commit
    bug("n + 1", "n - 1"),
    bug("self.n * 2", "self.n * 3"),
    bug("LIMIT = 3", "LIMIT = 4"),
    bug("n: int = 2", "n: str = 2"),
]


def test_candidates_are_seeded_and_one_per_function() -> None:
    def names(rows: list[Row], seed: int) -> list[str]:
        return [
            f"{c['function']} {c['after']}"
            for c in candidates(rows, lambda sha, file: SOURCE, seed, skip=set())
        ]

    first = names(BUGS, 1)
    assert sorted(n.split()[0] for n in first) == ["Box.__init__", "Box.twice", "size"]
    assert names(BUGS[::-1], 1) == first  # the order of the table does not matter
    assert any(names(BUGS, seed) != first for seed in range(2, 12))


def test_candidates_skip_functions_already_tried() -> None:
    found = candidates(BUGS, lambda sha, file: SOURCE, 1, skip={("m.py", "size")})
    assert {c["function"] for c in found} == {"Box.__init__", "Box.twice"}


def test_pick_replaces_bugs_that_are_caught_after_all() -> None:
    drawn: list[Row] = [{"function": str(i)} for i in range(6)]
    checked: list[str] = []

    def check(row: Row) -> tuple[str, list[str]]:
        checked.append(row["function"])
        return ("caught", ["t"]) if row["function"] == "1" else ("survived", [])

    out = pick(iter(drawn), check, score=2, practice=1)
    assert [r["function"] for r in out["score"]] == ["0", "2"]
    assert [r["function"] for r in out["practice"]] == ["3"]
    assert out["left_out"] == [{"function": "1", "status": "caught", "caught_by": ["t"]}]
    assert checked == ["0", "1", "2", "3"]  # and stops when it has enough


def test_pick_says_when_there_are_too_few() -> None:
    with pytest.raises(ValueError, match="1 of 3"):
        pick(iter([{"function": "0"}]), lambda row: ("survived", []), score=2, practice=1)


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, RepoConfig]:
    make_repo(tmp_path / "proj")

    def ready(*args: object) -> Environment:
        return Environment(python_exe=Path(sys.executable), pythonpath="src")

    monkeypatch.setattr(gaps, "prepare", ready)
    return tmp_path / "proj", RepoConfig(name="tiny", url="u", source_dirs=("src",))


def tiny_bug(repo: Path, before: str, after: str) -> Row:
    file = "src/tiny/__init__.py"
    rows = (repo / file).read_text().splitlines()
    line = next(i for i, row in enumerate(rows, 1) if before in row)
    sha = git(repo, "rev-parse", "HEAD").strip()
    changed = rows[line - 1].replace(before, after)
    return {
        "repo": "tiny",
        "sha": sha,
        "mutant_id": mutant_id("tiny", sha, file, line, "op", changed),
        "file": file,
        "line": line,
        "kind": "new",
        "operator": "op",
        "before": rows[line - 1],
        "after": changed,
    }


def test_recheck_runs_the_whole_suite(project: tuple[Path, RepoConfig], tmp_path: Path) -> None:
    repo, cfg = project
    slot, stable = tmp_path / "slot", {ADD, SMALL}
    missed = tiny_bug(repo, "n < 100", "n < 101")
    assert recheck(repo, cfg, missed, stable, slot) == ("survived", [])
    caught = tiny_bug(repo, "a + b", "a - b")
    assert recheck(repo, cfg, caught, stable, slot) == ("caught", [ADD])
    assert recheck(repo, cfg, caught, {SMALL}, slot) == ("survived", [])  # ADD was flaky
    assert "a + b" in (slot / "tree" / "src/tiny/__init__.py").read_text()


def test_recheck_needs_a_clean_run(project: tuple[Path, RepoConfig], tmp_path: Path) -> None:
    repo, cfg = project
    row = tiny_bug(repo, "a + b", "a - b")
    nothing = replace(cfg, test_dirs=("nowhere",), deselect=("tests",))
    assert recheck(repo, nothing, row, {ADD}, tmp_path / "slot")[0] == "no clean run"


def test_recheck_refuses_a_row_that_does_not_fit(
    project: tuple[Path, RepoConfig], tmp_path: Path
) -> None:
    repo, cfg = project
    row = tiny_bug(repo, "a + b", "a - b")
    with pytest.raises(ValueError, match="does not match its id"):
        recheck(repo, cfg, {**row, "after": "    import os"}, {ADD}, tmp_path / "slot")
