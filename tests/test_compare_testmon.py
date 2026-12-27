import subprocess
from pathlib import Path

import pytest
from compare_testmon import (
    check_on_branch,
    chosen_by_coverage,
    compare,
    runnable,
    summary_table,
    why_unusable,
    without_secrets,
)

from ctm.history import GitError
from ctm.replay import Bug, Change, Past, Step, Truth
from ctm.runner import SuiteRun, TestResult

A, B, C, NEW = "tests.test_a::a", "tests.test_a::b", "tests.test_c::c", "tests.test_new::n"
PAST = Past(
    seconds={A: 1.0, B: 1.0, C: 2.0},
    coverage={A: {"src/m.py": {1, 2}}, B: {"src/m.py": {9}}, C: {"src/other.py": {1}}},
    catches=(),
)
CHANGE = Change(
    "f" * 40, 7, (A, B, C, NEW), {"src/m.py": {2}}, 0, dict[str, int], dict[str, set[int]]
)
TRUTH = Truth(
    seconds={A: 1.0, B: 1.0, C: 2.0, NEW: 4.0},
    overhead=1.0,
    bugs=(
        Bug("new", "src/m.py", frozenset({A, B})),
        Bug("new", "src/m.py", frozenset({B})),
        Bug("new", "src/m.py", frozenset({NEW})),
    ),
    coverage={},
)


def test_coverage_chooses_new_tests_and_those_that_ran_a_changed_line() -> None:
    assert chosen_by_coverage(PAST, CHANGE) == {A, NEW}


def test_compare_by_hand() -> None:
    # testmon also reports a test that the dataset does not offer; it is ignored.
    row = compare({A, B, "tests.test_x::windows_only"}, PAST, CHANGE, TRUTH, {"tests/test_a.py"})
    assert (row["testmon"], row["coverage"], row["both"]) == (2, 2, 1)
    assert row["jaccard"] == pytest.approx(1 / 3)
    assert row["testmon_time"] == pytest.approx(2 / 8)
    assert row["coverage_time"] == pytest.approx(5 / 8)
    assert row["testmon_caught"] == pytest.approx(2 / 3)
    assert row["coverage_caught"] == pytest.approx(2 / 3)
    # B is chosen by testmon alone, and its own file changed.
    assert (row["only_testmon"], row["only_testmon_in_changed_test_files"]) == (1, 1)


def test_two_empty_choices_agree() -> None:
    change = Change("f" * 40, 7, (B, C), {}, 0, dict[str, int], dict[str, set[int]])
    truth = Truth({B: 1.0, C: 2.0}, 1.0, (Bug("new", "x.py", frozenset({B})),), {})
    row = compare(set(), PAST, change, truth, set())
    assert row["jaccard"] == 1.0
    assert row["testmon_caught"] == 0.0


def test_summary_counts_commits_that_did_not_run() -> None:
    good = compare({A}, PAST, CHANGE, TRUTH, set()) | {"repo": "p", "error": None}
    table = summary_table([good, {"repo": "p", "error": "recording failed"}])
    assert "| p | 1 of 2 | 50% | 25% | 50% |" in table


def suite(exit_code: int, *tests: str, outcome: str = "passed") -> SuiteRun:
    return SuiteRun("ok", exit_code, 1.0, {t: TestResult(outcome, 0.1) for t in tests})


def test_a_run_that_stopped_early_is_not_an_empty_choice() -> None:
    # With parallel workers, ids that differ between processes stop pytest before any test.
    assert "error" in (why_unusable(suite(1, "::gw1", outcome="error")) or "")
    assert why_unusable(suite(0, A, B)) is None
    assert why_unusable(suite(1, A, outcome="failed")) is None
    assert why_unusable(suite(5)) is None  # nothing to run is a valid choice
    assert "exit code 4" in (why_unusable(suite(4)) or "")
    assert why_unusable(SuiteRun("timeout", None, 1.0)) is not None


def test_a_recording_must_hold_nearly_all_known_tests() -> None:
    known = [f"t::{i}" for i in range(100)]
    assert why_unusable(suite(0, *known[:95]), known) is None
    assert "80 of 100" in (why_unusable(suite(0, *known[:80]), known) or "")


def test_tests_that_this_machine_skips_do_not_count() -> None:
    # The dataset was built on Linux; some of its tests never run on Windows.
    step = runnable(Step(PAST, CHANGE, TRUTH, tuning=True), {A})
    assert step.change.tests == (B, C, NEW)
    assert set(step.truth.seconds) == {B, C, NEW}
    assert [bug.catchers for bug in step.truth.bugs] == [{B}, {B}, {NEW}]
    # A bug that only skipped tests catch says nothing about either choice.
    assert [bug.catchers for bug in runnable(step, {B}).truth.bugs] == [{NEW}]
    assert runnable(step, {B, NEW}).truth.bugs == ()


def test_skipped_tests_are_not_part_of_a_choice() -> None:
    step = runnable(Step(PAST, CHANGE, TRUTH, tuning=True), {A})
    row = compare({A, B}, step.past, step.change, step.truth, set())
    assert (row["tests"], row["testmon"], row["coverage"]) == (3, 1, 1)
    assert row["testmon_time"] == pytest.approx(1 / 7)


def test_only_commits_of_the_project_are_run(tmp_path: Path) -> None:
    # GitHub also hands out commits that exist only in a fork, and running one runs its code.
    def git(*args: str) -> str:
        who = ["-c", "user.name=t", "-c", "user.email=t@example.com"]
        cmd = ["git", *who, *args]
        return subprocess.run(cmd, cwd=tmp_path, check=True, capture_output=True, text=True).stdout

    git("init", "-q", "-b", "main")
    git("commit", "-q", "--allow-empty", "-m", "ours")
    ours = git("rev-parse", "HEAD").strip()
    git("update-ref", "refs/remotes/origin/main", ours)
    git("commit", "-q", "--allow-empty", "-m", "theirs")
    theirs = git("rev-parse", "HEAD").strip()

    check_on_branch(tmp_path, "main", ours)
    with pytest.raises(GitError):
        check_on_branch(tmp_path, "main", theirs)


def test_secrets_are_not_handed_to_the_tests() -> None:
    env = {"PATH": "x", "HF_TOKEN": "s", "aws_secret_access_key": "s", "DB_PASSWORD": "s"}
    assert without_secrets(env) == {"PATH": "x"}
