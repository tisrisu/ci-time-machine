import itertools

import pytest
from sample_history import ADD, CORE, MISC, NEW, OLD_TWICE, SUB, TWICE, UTIL, Sample, add_bug

from ctm.history import Hunk, diff_many, diff_text
from ctm.identity import parse_renames, renamed_files
from ctm.replay import ZERO_SECONDS, Step, changed_functions, remap_lines, replay


def steps(sample: Sample) -> list[Step]:
    return list(replay(sample.write(), sample.cfg, sample.clone))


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


def test_only_commits_with_a_caught_bug_are_replayed(sample: Sample) -> None:
    # Nothing was planted in the first commit.
    assert [s.change.sha for s in steps(sample)] == sample.shas[1:]


def test_change_holds_the_diff_and_the_test_list(sample: Sample) -> None:
    _, second, third, _ = steps(sample)
    assert second.change.lines == {CORE: {1, 2, 11}}
    assert second.change.tests == tuple(sorted([ADD, SUB, MISC, OLD_TWICE]))
    assert third.change.lines == {UTIL: {5}}


def test_past_coverage_follows_moved_lines(sample: Sample) -> None:
    second = steps(sample)[1]
    # SUB ran line 9 before two lines were added on top; ADD ran line 5.
    assert second.past.coverage[SUB] == {CORE: {11}}
    assert second.past.coverage[ADD] == {CORE: {7}}


def test_past_follows_a_renamed_test_file(sample: Sample) -> None:
    third = steps(sample)[2]
    assert third.past.seconds == {ADD: 1.0, SUB: 2.0, MISC: 0.5, TWICE: 0.5}
    assert third.past.coverage == {TWICE: {UTIL: {5}}}  # core.py did not change


def test_past_catches_hold_earlier_commits_only(sample: Sample) -> None:
    done = steps(sample)
    assert [[c.position for c in s.past.catches] for s in done] == [[], [1], [1, 2], [1, 2, 3]]
    assert done[-1].past.catches[-1].shares == {TWICE: 1.0}
    assert NEW not in done[-1].past.seconds


def test_catches_are_shares_of_the_files_caught_bugs(sample: Sample) -> None:
    add_bug(sample.rows[1], "m1b", CORE, 9, "modified", [SUB, ADD])
    [catch] = steps(sample)[1].past.catches
    assert (catch.file, catch.shares) == (CORE, {SUB: 1.0, ADD: 0.5})


def test_catches_follow_a_renamed_test_file(sample: Sample) -> None:
    sample.rows[1]["kills"][0]["test_id"] = OLD_TWICE
    assert steps(sample)[2].past.catches[0].shares == {TWICE: 1.0}


def test_truth_holds_what_the_score_needs(sample: Sample) -> None:
    truth = steps(sample)[-1].truth
    assert truth.overhead == 2.0
    assert truth.seconds[NEW] == 0.25
    assert [(b.kind, sorted(b.catchers)) for b in truth.bugs] == [
        ("modified", [ADD, TWICE]),
        ("new", [NEW]),
    ]
    assert truth.coverage[ADD] == {CORE: {7}}


def test_a_time_of_zero_is_not_free(sample: Sample) -> None:
    sample.rows[4]["tests"][0]["seconds"] = 0.0
    assert steps(sample)[-1].truth.seconds[ADD] == ZERO_SECONDS > 0


def test_a_test_that_did_not_pass_twice_is_known_but_not_offered(sample: Sample) -> None:
    sample.rows[3]["tests"][2]["outcome_2"] = "failed"
    *_, third, last = steps(sample)
    assert MISC not in third.change.tests
    assert MISC in last.change.tests and MISC in last.past.seconds  # so it is not a new test


def test_first_commit_has_an_empty_past(sample: Sample) -> None:
    add_bug(sample.rows[0], "m0", CORE, 5, "new", [ADD])
    first = steps(sample)[0]
    assert first.change.sha == sample.shas[0]
    assert (first.past.seconds, first.past.coverage, first.past.catches) == ({}, {}, ())
    assert set(first.change.lines) == {CORE, UTIL}


def test_a_commit_without_clean_baseline_is_left_out(sample: Sample) -> None:
    sample.rows[2]["commits"][0]["baseline_ok"] = False
    first, second, _ = steps(sample)
    assert [first.change.sha, second.change.sha] == [sample.shas[1], sample.shas[3]]
    # The change is then everything since the last commit the dataset knows.
    assert set(second.change.lines) == {CORE, UTIL}


def test_import_distances_come_from_the_commits_own_tree(sample: Sample) -> None:
    *_, third, last = steps(sample)
    assert third.change.import_distances() == {"tests.test_tools": 1}  # only util.py changed
    assert last.change.import_distances() == {"tests.test_core": 1, "tests.test_tools": 2}


def test_many_diffs_at_once_equal_single_ones(sample: Sample) -> None:
    shas = sample.shas
    pairs = [*itertools.pairwise(shas), (shas[0], shas[4]), (shas[2], shas[2])]
    dirs = sample.cfg.source_dirs
    diffs = diff_many(sample.clone, pairs, ["-p", "-U0"], dirs)
    assert diffs == [diff_text(sample.clone, sha, base, dirs) for base, sha in pairs]
    names = diff_many(sample.clone, pairs, ["--name-status"])
    renames = [renamed_files(sample.clone, base, sha) for base, sha in pairs]
    assert [parse_renames(text) for text in names] == renames
    assert {"tests/test_util.py": "tests/test_tools.py"} in renames


@pytest.mark.parametrize("field", ["sha", "parent"])
@pytest.mark.parametrize("bad", ["--output=stolen.txt", "a" * 40 + "\n@@ -0,0 +1,9 @@"])
def test_a_commit_hash_from_the_dataset_is_checked(sample: Sample, field: str, bad: str) -> None:
    sample.rows[2]["commits"][0][field] = bad
    with pytest.raises(ValueError, match="not a commit hash"):
        next(replay(sample.write(), sample.cfg, sample.clone))


def test_changed_functions_hold_every_line_of_the_innermost_function() -> None:
    source = (
        "import os\n"  # 1
        "@cache\n"  # 2
        "def outer(\n"  # 3
        "    a,\n"  # 4
        "):\n"  # 5
        "    def inner():\n"  # 6
        "        return 1\n"  # 7
        "    return inner\n"  # 8
        "class C:\n"  # 9
        "    x = 1\n"  # 10
        "    async def f(self):\n"  # 11
        "        return 2\n"  # 12
    )
    outer = set(range(2, 9))
    assert changed_functions(source, {7}) == {6, 7}
    assert changed_functions(source, {8}) == outer
    assert changed_functions(source, {4}) == outer  # a changed signature
    assert changed_functions(source, {2}) == outer  # a changed decorator
    assert changed_functions(source, {7, 12}) == {6, 7, 11, 12}
    assert changed_functions(source, {1, 10}) == set()  # not in any function
    assert changed_functions("def broken(:\n", {1}) == set()


def test_changed_functions_come_from_the_commits_own_tree(sample: Sample) -> None:
    done = steps(sample)
    assert done[0].change.functions() == {CORE: {8, 9}}
    # The third commit put two lines on top, and changed those as well.
    assert done[1].change.functions() == {CORE: {10, 11}}


def test_new_lines_are_counted(sample: Sample) -> None:
    assert [s.change.new_lines for s in steps(sample)][:2] == [0, 2]


def test_the_first_three_tenths_are_for_tuning(sample: Sample) -> None:
    assert [s.tuning for s in steps(sample)] == [True, False, False, False]
