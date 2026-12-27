"""No policy may see the future or the commit's own results.

Every guard is run twice: on the real code, where it must pass, and on a replay with
exactly that leak planted, where it must fail. A guard that cannot fail proves nothing.
"""

import functools
import random
from collections.abc import Callable, Iterator
from dataclasses import replace

import pytest
from sample_history import ADD, CORE, MISC, SUB, UTIL, Rows, Sample, add_bug, add_coverage

from ctm.features import features
from ctm.history import diff_many, git
from ctm.policies import CANDIDATES, ORACLE, POLICIES, coverage_oracle
from ctm.replay import Catch, Step, _Tables, replay  # pyright: ignore[reportPrivateUsage]

Replayer = Callable[[Sample], list[Step]]
Orders = dict[str, dict[str, object]]  # sha -> policy -> tests, and the features


def honest(sample: Sample) -> list[Step]:
    name = f"d{len(list(sample.folder.iterdir()))}"
    return list(replay(sample.write(name), sample.cfg, sample.clone))


def orders(steps: list[Step]) -> Orders:
    return {
        s.change.sha: {
            **{name: policy(s.past, s.change) for name, policy in (POLICIES | CANDIDATES).items()},
            "features": repr(features(s.past, s.change)),  # as text, since nan != nan
        }
        for s in steps
    }


def add_noise(rows: Rows, *, seconds: bool = True, labels: bool = True) -> None:
    """Replace a commit's results by nonsense. Its tests and its number of bugs stay."""
    noise = random.Random(rows["commits"][0]["position"])
    tests = [t["test_id"] for t in rows["tests"]]
    if seconds:
        for test in rows["tests"]:
            test["seconds"] = noise.uniform(1, 100)
        rows["commits"][0]["overhead_seconds"] = 99.0
    if labels:
        for kill in rows["kills"]:
            kill["test_id"] = MISC
        rows["coverage"].clear()
        every = {(t, f): "1-20" for t in tests if t not in (ADD, SUB) for f in (CORE, UTIL)}
        add_coverage(rows, every)


# The guards


def guard_future(sample: Sample, run: Replayer) -> None:
    """Noise in all later commits changes no earlier order."""
    clean = orders(run(sample))
    for k in range(1, len(sample.shas) - 1):
        noisy = sample.copy(sample.folder)
        for rows in noisy.rows[k + 1 :]:
            add_noise(rows)
        found = orders(run(noisy))
        for sha in sample.shas[1 : k + 1]:
            assert found[sha] == clean[sha]


def guard_cut_off(sample: Sample, run: Replayer) -> None:
    """A dataset that ends at a commit gives the same order for that commit."""
    clean = orders(run(sample))
    for k in range(1, len(sample.shas)):
        cut = sample.copy(sample.folder)
        cut.shas, cut.rows = cut.shas[: k + 1], cut.rows[: k + 1]
        assert orders(run(cut))[sample.shas[k]] == clean[sample.shas[k]]


def guard_own_results(sample: Sample, run: Replayer) -> None:
    """Noise in a commit's own bugs, catches and coverage does not change its order."""
    clean = orders(run(sample))
    for k in range(1, len(sample.shas)):
        noisy = sample.copy(sample.folder)
        add_noise(noisy.rows[k], seconds=False)
        assert orders(run(noisy))[sample.shas[k]] == clean[sample.shas[k]]


def guard_own_seconds(sample: Sample, run: Replayer) -> None:
    """Noise in a commit's own test times does not change its order."""
    clean = orders(run(sample))
    for k in range(1, len(sample.shas)):
        noisy = sample.copy(sample.folder)
        add_noise(noisy.rows[k], labels=False)
        assert orders(run(noisy))[sample.shas[k]] == clean[sample.shas[k]]


def guard_commit_order(sample: Sample, run: Replayer) -> None:
    """Commits replay in branch order, whatever their dates say."""
    noisy = sample.copy(sample.folder)
    dates = [rows["commits"][0]["committed_at"] for rows in noisy.rows]
    for rows, date in zip(noisy.rows, reversed(dates), strict=True):
        rows["commits"][0]["committed_at"] = date
    steps = run(noisy)
    assert [s.change.sha for s in steps] == sample.shas[1:]
    for step in steps:
        assert all(c.position < step.change.position for c in step.past.catches)


# The planted leaks


def leak_future_catches(sample: Sample) -> list[Step]:
    steps = honest(sample)
    last = steps[-1].change.position
    all_catches = tuple(
        Catch(min(s.change.position, last), b.file, dict.fromkeys(b.catchers, 1.0))
        for s in steps
        for b in s.truth.bugs
    )
    return [replace(s, past=replace(s.past, catches=all_catches)) for s in steps]


def leak_own_catches(sample: Sample) -> list[Step]:
    def leak(s: Step) -> Step:
        own = [
            Catch(s.change.position, b.file, dict.fromkeys(b.catchers, 9.0)) for b in s.truth.bugs
        ]
        return replace(s, past=replace(s.past, catches=(*s.past.catches, *own)))

    return [leak(s) for s in honest(sample)]


def leak_own_coverage(sample: Sample) -> list[Step]:
    return [replace(s, past=replace(s.past, coverage=s.truth.coverage)) for s in honest(sample)]


def leak_own_seconds(sample: Sample) -> list[Step]:
    return [replace(s, past=replace(s.past, seconds=s.truth.seconds)) for s in honest(sample)]


def leak_by_date(sample: Sample) -> list[Step]:
    def commits(self: _Tables) -> list[tuple[str, str, int, float]]:
        return self.rows(  # pyright: ignore[reportReturnType]
            "SELECT sha, parent, position, overhead_seconds FROM commits ORDER BY committed_at"
        )

    def tests(self: _Tables) -> object:
        for sha, *_ in commits(self):
            rows = self.rows(f"SELECT test_id, seconds, true FROM tests WHERE sha = '{sha}'")
            yield sha, rows

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(_Tables, "commits", commits)
        patch.setattr(_Tables, "tests", tests)
        return honest(sample)


GUARDS = [
    (guard_future, leak_future_catches),
    (guard_cut_off, leak_future_catches),
    (guard_own_results, leak_own_catches),
    (guard_own_results, leak_own_coverage),
    (guard_own_seconds, leak_own_seconds),
    (guard_commit_order, leak_by_date),
]


@pytest.fixture(scope="module", autouse=True)
def git_answers_once() -> Iterator[None]:
    """The project never changes here, only its dataset, so ask git each question once."""
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr("ctm.replay.diff_many", functools.cache(diff_many))
        patch.setattr("ctm.imports.git", functools.cache(git))
        yield


@pytest.fixture
def busy(sample: Sample) -> Sample:
    """More bugs in one file, so that every kind of history has something to say."""
    add_bug(sample.rows[1], "x1", CORE, 9, "modified", [SUB, ADD])
    add_bug(sample.rows[2], "x2", CORE, 11, "modified", [ADD])
    return sample


@pytest.mark.parametrize("guard", dict.fromkeys(g for g, _ in GUARDS))
def test_the_real_replay_does_not_leak(
    busy: Sample, guard: Callable[[Sample, Replayer], None]
) -> None:
    guard(busy, honest)


@pytest.mark.parametrize(("guard", "leak"), GUARDS)
def test_the_guard_finds_its_planted_leak(
    busy: Sample, guard: Callable[[Sample, Replayer], None], leak: Replayer
) -> None:
    with pytest.raises(AssertionError):
        guard(busy, leak)


def test_only_the_oracle_reacts_to_the_commits_own_coverage(busy: Sample) -> None:
    def oracle(s: Step) -> list[str]:
        return coverage_oracle(s.past, s.change, s.truth.coverage)

    noisy = busy.copy(busy.folder)
    add_noise(noisy.rows[4], seconds=False)
    clean, changed = honest(busy)[-1], honest(noisy)[-1]
    assert oracle(clean) != oracle(changed)
    assert orders([clean]) == orders([changed])
    assert ORACLE not in POLICIES
