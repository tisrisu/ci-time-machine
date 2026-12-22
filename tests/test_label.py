from collections.abc import Sequence
from pathlib import Path

import pytest

from ctm import label
from ctm.config import RepoConfig
from ctm.coverage import IMPORT
from ctm.label import (
    Cache,
    PlannedMutant,
    RestoreError,
    covering_test_files,
    label_mutants,
    mutant_id,
    mutant_timeout,
    plan_mutants,
    run_mutant,
)
from ctm.runner import SuiteRun, TestResult

CFG = RepoConfig(name="r", url="u")
SRC = "def f(a, b):\n    return a < b\n"


def make_tree(tmp_path: Path, text: str = SRC) -> Path:
    (tmp_path / "src").mkdir(parents=True, exist_ok=True)
    (tmp_path / "src" / "m.py").write_bytes(text.encode())
    return tmp_path


def suite(**outcomes: str) -> SuiteRun:
    return SuiteRun("ok", 1, 1.0, {k: TestResult(v, 0.1) for k, v in outcomes.items()})


def test_plan_mutants_tags_kind_and_ids(tmp_path: Path) -> None:
    tree = make_tree(tmp_path)
    kinds = {"src/m.py": {2: "new"}, "src/gone.py": {1: "new"}}
    planned = plan_mutants(tree, "r", "abc", kinds, 200)
    assert {(p.operator, p.kind, p.before, p.after) for p in planned} == {
        ("compare", "new", "    return a < b", "    return (a >= b)"),
        ("return-none", "new", "    return a < b", "    return None"),
    }
    assert len({p.mutant_id for p in planned}) == 2
    assert planned[0].mutant_id == mutant_id(
        "r", "abc", "src/m.py", 2, planned[0].operator, planned[0].after
    )


def test_plan_mutants_cap_is_seeded(tmp_path: Path) -> None:
    tree = make_tree(tmp_path, "".join(f"x{i} = {i} < {i + 1}\n" for i in range(10)))
    kinds = {"src/m.py": dict.fromkeys(range(1, 11), "new")}
    first = plan_mutants(tree, "r", "sha1", kinds, 5)
    assert len(first) == 5
    assert plan_mutants(tree, "r", "sha1", kinds, 5) == first
    assert plan_mutants(tree, "r", "sha2", kinds, 5) != first


def test_mutant_timeout() -> None:
    assert mutant_timeout(2.0) == 60
    assert mutant_timeout(40.0) == 120


def planned(tree: Path) -> PlannedMutant:
    [m] = [
        p
        for p in plan_mutants(tree, "r", "s", {"src/m.py": {2: "modified"}}, 200)
        if p.operator == "compare"
    ]
    return m


def test_run_mutant_caught_only_by_baseline_passers(tmp_path: Path) -> None:
    tree = make_tree(tmp_path)
    seen: list[str] = []

    def run(cfg: RepoConfig, select: Sequence[str]) -> SuiteRun:
        seen.append((tree / "src" / "m.py").read_text())
        assert cfg.timeout == 60
        return suite(a="failed", b="failed", c="passed")

    r = run_mutant(tree, CFG, planned(tree), {"a", "c"}, run, baseline_wall=1.0)
    assert seen == ["def f(a, b):\n    return (a >= b)\n"]  # the mutant was in place
    assert (r.status, r.catchers, r.tests_run) == ("caught", ["a"], 3)
    assert (tree / "src" / "m.py").read_text() == SRC


def test_run_mutant_survived_and_timeout(tmp_path: Path) -> None:
    tree = make_tree(tmp_path)
    m = planned(tree)
    r = run_mutant(tree, CFG, m, {"a"}, lambda c, s: suite(a="passed"), 1.0)
    assert (r.status, r.catchers) == ("survived", [])
    r = run_mutant(tree, CFG, m, {"a"}, lambda c, s: SuiteRun("timeout", None, 30.0), 1.0)
    assert (r.status, r.catchers) == ("timeout", [])


def test_restored_after_crash_mid_mutant(tmp_path: Path) -> None:
    tree = make_tree(tmp_path, "def f(a, b):\r\n    return a < b\r\n")  # bytes kept exactly
    before = (tree / "src" / "m.py").read_bytes()

    def crash(cfg: RepoConfig, select: Sequence[str]) -> SuiteRun:
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        run_mutant(tree, CFG, planned(tree), set(), crash, 1.0)
    assert (tree / "src" / "m.py").read_bytes() == before


def test_restore_failure_is_loud(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    tree = make_tree(tmp_path)
    m = planned(tree)
    digests = iter(["before", "after"])  # the restored file "hashes" differently

    def fake_sha256(data: bytes) -> str:
        return next(digests)

    monkeypatch.setattr(label, "_sha256", fake_sha256)
    with pytest.raises(RestoreError):
        run_mutant(tree, CFG, m, set(), lambda c, s: suite(), 1.0)


def test_selection(tmp_path: Path) -> None:
    tree = make_tree(tmp_path)
    m = planned(tree)
    calls: list[list[str]] = []

    def run(cfg: RepoConfig, select: Sequence[str]) -> SuiteRun:
        calls.append(list(select))
        return suite(a="failed")

    assert run_mutant(tree, CFG, m, {"a"}, run, 1.0, select=[]).status == "survived"
    assert calls == []  # nothing runs the line: no suite run at all
    assert run_mutant(tree, CFG, m, {"a"}, run, 1.0, select=["tests/test_m.py"]).status == "caught"
    assert calls == [["tests/test_m.py"]]


def test_a_run_without_tests_is_not_a_label(tmp_path: Path) -> None:
    tree = make_tree(tmp_path)
    # pytest writes an empty report when it is given a test file that does not exist.
    result = run_mutant(tree, CFG, planned(tree), {"a"}, lambda c, s: suite(), 1.0, ["gone.py"])
    assert result.status == "no-report"


def test_covering_test_files() -> None:
    cov = {
        IMPORT: {"src/m.py": {1}},
        "t.a::x": {"src/m.py": {2, 3}},
        "t.b::y": {"src/m.py": {3}},
    }
    files = {"t.a::x": "t/a.py", "t.b::y": "t/b.py"}
    assert covering_test_files(cov, files, "src/m.py", 1) is None  # import time: everything
    assert covering_test_files(cov, files, "src/m.py", 3) == ["t/a.py", "t/b.py"]
    assert covering_test_files(cov, files, "src/m.py", 9) == []


def test_cache_resume_skips_finished(tmp_path: Path) -> None:
    tree = make_tree(tmp_path / "tree")
    mutants = plan_mutants(tree, "r", "s", {"src/m.py": {2: "new"}}, 200)
    cache = Cache(tmp_path / "cache")
    runs: list[int] = []

    def run(cfg: RepoConfig, select: Sequence[str]) -> SuiteRun:
        runs.append(1)
        return suite(a="failed")

    first = label_mutants(tree, CFG, "s", mutants, {"a"}, run, 1.0, cache)
    assert len(runs) == len(mutants) == 2
    again = label_mutants(tree, CFG, "s", mutants, {"a"}, run, 1.0, cache)
    assert len(runs) == 2 and again == first
    assert not list((tmp_path / "cache").rglob("*.tmp"))
