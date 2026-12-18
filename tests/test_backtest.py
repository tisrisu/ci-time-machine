import subprocess
from pathlib import Path

import pytest

from ctm.backtest import (
    CommitData,
    catch_curve,
    coverage_order,
    git_hunks,
    load,
    policy_random,
    remap_lines,
    run_backtest,
)
from ctm.coverage import IMPORT
from ctm.dataset import Row, merge, write_shard
from ctm.history import Hunk


def test_remap_insertion_shifts_later_lines() -> None:
    # Two lines inserted after old line 3: line 3 also covers them, later lines move down.
    assert remap_lines({1, 3, 4, 9}, [Hunk(3, 0, 4, 2)]) == {1, 3, 4, 5, 6, 11}
    assert remap_lines({1, 4}, [Hunk(3, 0, 4, 2)]) == {1, 6}


def test_remap_rewrite_maps_onto_new_lines() -> None:
    # Old lines 5-6 rewritten as one line: either maps onto new line 5, line 7 moves up.
    assert remap_lines({4, 6, 7}, [Hunk(5, 2, 5, 1)]) == {4, 5, 6}
    assert remap_lines({4, 7}, [Hunk(5, 2, 5, 1)]) == {4, 6}


def test_remap_deletion_and_several_hunks() -> None:
    hunks = [Hunk(2, 1, 1, 0), Hunk(10, 0, 10, 3)]  # delete line 2, add 3 after old 10
    assert remap_lines({1, 2, 3, 10, 11}, hunks) == {1, 2, 9, 10, 11, 12, 13}
    assert remap_lines({7}, []) == {7}


def commit(
    sha: str = "c",
    tests: dict[str, float] | None = None,
    killers: dict[str, set[str]] | None = None,
    kinds: dict[str, str] | None = None,
    changed: dict[str, set[int]] | None = None,
    coverage: dict[str, dict[str, set[int]]] | None = None,
    overhead: float = 0.0,
) -> CommitData:
    return CommitData(
        sha,
        0,
        overhead,
        tests if tests is not None else {"t1": 1.0, "t2": 1.0, "t3": 2.0},
        kinds if kinds is not None else {"m1": "new", "m2": "modified"},
        killers if killers is not None else {"m1": {"t3"}, "m2": {"t1", "t3"}},
        changed or {},
        coverage or {},
    )


def test_catch_curve_counts_time_and_overhead() -> None:
    c = commit(overhead=4.0)  # total 8 s: 4 overhead + 1 + 1 + 2
    curve = catch_curve(c, ["t1", "t2", "t3"], budgets=[0, 50, 60, 75, 100])
    assert curve[0] == {"new": 0, "modified": 0}
    assert curve[50] == {"new": 0, "modified": 0}  # overhead alone uses half
    assert curve[75] == {"new": 0, "modified": 1}  # t1 done at 5 s, 6 s budget
    assert curve[100] == {"new": 1, "modified": 1}


def test_uncaught_mutants_are_not_counted() -> None:
    c = commit(kinds={"m1": "new"})  # m2 not in the labelled set
    assert catch_curve(c, ["t1", "t3"], budgets=[100])[100] == {"new": 1, "modified": 0}


def test_coverage_order_uses_remapped_previous_coverage() -> None:
    prev = commit(
        "p",
        coverage={
            IMPORT: {"m.py": {1}},
            "t1": {"m.py": {2}},
            "t3": {"m.py": {5, 6}},
            "gone": {"m.py": {5}},
        },
    )
    c = commit("c", changed={"m.py": {6, 7}})
    # One line inserted at the top: old 5, 6 become 6, 7; old 2 becomes 3.
    hunks = {"m.py": [Hunk(0, 0, 1, 1)]}
    assert coverage_order(c, prev, hunks) == ["t3", "t1", "t2"]
    assert coverage_order(c, None, None) == ["t1", "t2", "t3"]
    # Mutants sit on changed lines, so a rewritten line must keep the tests that ran it.
    rewritten = commit("c", changed={"m.py": {5}})
    assert coverage_order(rewritten, prev, {"m.py": [Hunk(5, 2, 5, 1)]})[:2] == ["t3", "t1"]


def test_random_is_seeded_by_commit() -> None:
    c = commit(tests={f"t{i}": 1.0 for i in range(20)})
    assert policy_random(c, None, None) == policy_random(c, None, None)
    assert sorted(policy_random(c, None, None)) == sorted(c.tests)


def test_run_backtest_pools_and_splits() -> None:
    prev = commit("p", coverage={"t3": {"m.py": {1}}})
    c = commit("c", changed={"m.py": {1}})
    result = run_backtest([prev, c], hunks=lambda a, b: {}, budgets=[50, 100])
    assert result["all"]["all"][100] == 1.0
    assert result["coverage"]["new"][50] == pytest.approx(0.5)  # p in suite order, c: t3 first
    assert result["all"]["new"][50] == 0.0
    assert set(result) == {"all", "random", "coverage"}


def test_load_from_dataset(tmp_path: Path) -> None:
    def crow(sha: str, position: int, ok: bool) -> Row:
        return {
            "repo": "r", "sha": sha, "parent": "x", "position": position,
            "committed_at": "2024-01-01T00:00:00+00:00", "changed_files": 1,
            "changed_lines": 1, "python": "3.12", "strategy": "editable", "install_ok": True,
            "baseline_ok": ok, "tests": 2, "mutants": 2, "tree_clean": True,
            "baseline_seconds": 3.0, "overhead_seconds": 1.5,
        }  # fmt: skip

    def trow(sha: str, test: str, second: str) -> Row:
        return {
            "repo": "r", "sha": sha, "test_id": test, "outcome_1": "passed",
            "outcome_2": second, "flaky": second != "passed", "seconds": 0.5,
        }  # fmt: skip

    def mrow(sha: str, mid: str, kind: str, catchers: int) -> Row:
        return {
            "repo": "r", "sha": sha, "mutant_id": mid, "file": "m.py", "line": 4, "kind": kind,
            "operator": "compare", "before": "a", "after": "b", "status": "caught",
            "tests_run": 2, "catchers": catchers, "seconds": 1.0,
        }  # fmt: skip

    write_shard(
        tmp_path / "s" / "a",
        {
            "commits": [crow("a", 0, True)],
            "tests": [trow("a", "t::z", "passed"), trow("a", "t::y", "failed")],
            "mutants": [mrow("a", "m1", "new", 1), mrow("a", "m2", "modified", 0)],
            "kills": [{"repo": "r", "sha": "a", "mutant_id": "m1", "test_id": "t::z"}],
            "coverage": [
                {"repo": "r", "sha": "a", "test_id": "t::z", "file": "m.py", "lines": "3-4"},
                {"repo": "r", "sha": "a", "test_id": "t::z", "file": "n.py", "lines": "1"},
            ],
        },
    )
    write_shard(tmp_path / "s" / "b", {"commits": [crow("b", 1, False)]})
    write_shard(
        tmp_path / "s" / "c",
        {"commits": [crow("c", 2, True)], "mutants": [mrow("c", "m3", "new", 0)]},
    )
    repos = [{"repo": "r", "url": "u", "branch": "main", "config_hash": "h"}]
    merge([tmp_path / "s" / x for x in "abc"], repos, tmp_path / "v1", {})

    c, after = load(tmp_path / "v1")  # b has no clean baseline
    assert after.sha == "c"
    assert after.coverage == {}  # no commit after c reads it
    assert (c.sha, c.overhead) == ("a", 1.5)
    assert c.tests == {"t::z": 0.5}  # the flaky test is left out
    assert c.mutants == {"m1": "new"}  # m2 was caught by nothing
    assert c.killers == {"m1": {"t::z"}}
    assert c.changed == {"m.py": {4}}
    assert c.coverage == {"t::z": {"m.py": {3, 4}}}  # n.py: c did not change it


def test_git_hunks(tmp_path: Path) -> None:
    def git(*args: str) -> str:
        return subprocess.run(
            ["git", *args], cwd=tmp_path, check=True, capture_output=True, text=True
        ).stdout.strip()

    git("init", "-q")
    git("config", "user.email", "t@example.com")
    git("config", "user.name", "t")
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "m.py").write_text("a = 1\nb = 2\n")
    git("add", ".")
    git("commit", "-qm", "one")
    first = git("rev-parse", "HEAD")
    (tmp_path / "src" / "m.py").write_text("a = 1\nx = 0\nb = 2\n")
    git("commit", "-qam", "two")
    second = git("rev-parse", "HEAD")
    hunks = git_hunks(tmp_path, ("src",))
    assert hunks(commit(first), commit(second)) == {"src/m.py": [Hunk(1, 0, 2, 1)]}
