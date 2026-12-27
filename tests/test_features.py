import math

import pytest

from ctm.features import DEPLOYABLE, GROUPS, features
from ctm.replay import Catch, Change, Past

CORE, UTIL = "src/pkg/core.py", "src/pkg/util.py"
A, B, C, NEW = "tests.test_core::a", "tests.test_x::b", "tests.test_y::c", "tests.test_x::new"
PAST = Past(
    seconds={A: 3.0, B: 1.0, C: 2.0},
    coverage={A: {CORE: {5, 6, 7}, UTIL: {1}}, B: {CORE: {8, 90}}},
    catches=(
        Catch(50, CORE, {A: 0.5}),  # 50 commits ago: counts half
        Catch(90, "src/pkg/other.py", {B: 1.0}),
    ),
)
CHANGE = Change(
    "sha",
    100,
    (A, B, NEW, C),
    {CORE: {5, 6}, UTIL: {1, 2}},
    1,
    lambda: {"tests.test_core": 1, "tests.test_x": 2},
    lambda: {CORE: {4, 5, 6, 7, 8}},
)
NAN = math.nan


@pytest.mark.parametrize(
    ("name", "values"),
    [
        ("lines", [3, 0, 0, 0]),
        ("lines_share", [3 / 4, 0, 0, 0]),
        ("function_lines", [3, 1, 0, 0]),
        ("file_lines", [4, 2, 0, 0]),
        ("others_on_lines", [1 / 4] * 4),
        ("import_steps", [1, 2, 2, NAN]),
        ("name_match", [2, 0, 0, 0]),
        ("seconds", [3, 1, NAN, 2]),
        ("faster_tests", [2 / 3, 0, NAN, 1 / 3]),
        ("changed_lines", [4] * 4),
        ("new_share", [1 / 4] * 4),
        ("changed_files", [2] * 4),
        ("caught_here", [0.25, 0, 0, 0]),
        ("since_catch", [50, 10, NAN, NAN]),
    ],
)
def test_features_by_hand(name: str, values: list[float]) -> None:
    assert features(PAST, CHANGE)[name] == pytest.approx(values, nan_ok=True)


def test_every_feature_is_in_one_group() -> None:
    names = [n for group in GROUPS.values() for n in group]
    assert names == list(features(PAST, CHANGE))
    assert len(set(names)) == len(names)


def test_planted_bug_history_is_not_deployable() -> None:
    assert set(GROUPS) - set(DEPLOYABLE) == {"history"}


def test_a_commit_that_only_deletes_lines() -> None:
    change = Change("sha", 1, (A,), {}, 0, dict[str, int], dict[str, set[int]])
    found = features(Past({A: 1.0}, {}, ()), change)
    assert (found["lines_share"], found["new_share"]) == ([0.0], [0.0])
