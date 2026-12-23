import random

import pytest

from ctm.metrics import commit_metrics, first_catches, interval, resampled_means
from ctm.replay import Bug

SECONDS = {"a": 1.0, "b": 2.0, "c": 5.0, "d": 2.0}  # 10 s


def bug(*catchers: str) -> Bug:
    return Bug("new", "m.py", frozenset(catchers))


def test_first_catches_give_end_and_length_of_the_first_catching_test() -> None:
    bugs = [bug("c"), bug("b", "c"), bug("a")]
    assert first_catches(["a", "b", "c", "d"], SECONDS, bugs) == [
        (8.0, 5.0),
        (3.0, 2.0),
        (1.0, 1.0),
    ]
    assert first_catches(["c", "d", "b", "a"], SECONDS, bugs)[1] == (5.0, 5.0)


def test_catch_rate_counts_tests_that_finished_in_the_budget() -> None:
    m = commit_metrics([(8.0, 5.0), (3.0, 2.0), (1.0, 1.0)], total=10.0, start=0.0)
    assert [m[f"catch_{b}"] for b in (5, 10, 20, 30, 50)] == pytest.approx(
        [0, 1 / 3, 1 / 3, 2 / 3, 2 / 3]
    )


def test_a_commit_is_missed_when_nothing_is_caught_in_the_budget() -> None:
    m = commit_metrics([(8.0, 5.0), (3.0, 2.0)], total=10.0, start=0.0)
    assert [m[f"missed_{b}"] for b in (5, 10, 20, 30, 50)] == [1, 1, 1, 0, 0]


def test_first_catch_is_a_share_of_the_run() -> None:
    assert commit_metrics([(8.0, 5.0), (3.0, 2.0)], total=10.0, start=0.0)["first"] == 0.3


def test_apfdc_by_hand() -> None:
    # Cost still to run from the catching test on, minus half of it: 10-8+2.5 and 10-3+1.
    m = commit_metrics([(8.0, 5.0), (3.0, 2.0)], total=10.0, start=0.0)
    assert m["apfdc"] == pytest.approx((4.5 + 8.0) / 2 / 10)


def test_start_up_delays_every_catch_and_makes_the_run_longer() -> None:
    m = commit_metrics([(3.0, 2.0)], total=10.0, start=10.0)
    assert (m["catch_50"], m["first"]) == (0, 0.65)
    assert m["apfdc"] == pytest.approx((20 - 13 + 1) / 20)


def test_a_resample_is_made_of_runs_of_neighbours() -> None:
    # With blocks as long as the series there is only one possible resample.
    values = [0.0, 1.0, 5.0, 2.0]
    assert resampled_means(values, block=4, seed="s", n=5) == pytest.approx([2.0] * 5)
    assert resampled_means(values, block=99, seed="s", n=5) == pytest.approx([2.0] * 5)
    # Blocks of 3 cut to 4 values: 3 in a row, running on from the end to the start, plus one.
    round_trip = [*values, *values]
    possible = {(sum(round_trip[i : i + 3]) + values[j]) / 4 for i in range(4) for j in range(4)}
    assert {round(x, 9) for x in resampled_means(values, 3, "s", 200)} == {
        round(x, 9) for x in possible
    }


def test_same_seed_same_interval() -> None:
    values = [random.Random(1).random() for _ in range(50)]
    first = resampled_means(values, 20, "a", 500)
    assert first == resampled_means(values, 20, "a", 500)
    assert first != resampled_means(values, 20, "b", 500)


def test_interval_takes_the_middle_95_percent() -> None:
    assert interval([float(i) for i in range(1001)]) == (25.0, 975.0)


def test_a_planted_difference_is_found_and_none_is_not() -> None:
    noise = random.Random(7)
    same = [noise.gauss(0, 0.1) for _ in range(150)]
    better = [x + 0.1 for x in same]
    low, high = interval(resampled_means(same, 20, "s", 2000))
    assert low < 0 < high
    low, high = interval(resampled_means(better, 20, "s", 2000))
    assert 0 < low < 0.1 < high


def test_commits_at_the_ends_are_drawn_as_often_as_the_others() -> None:
    values = [1.0] * 5 + [0.0] * 40 + [1.0] * 5
    for block in (10, 20, 40):
        means = resampled_means(values, block, "s", 4000)
        assert sum(means) / len(means) == pytest.approx(0.2, abs=0.01)
