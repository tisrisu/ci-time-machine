"""Scores for one ordering of one commit's tests, and intervals over many commits."""

import itertools
import random
from collections.abc import Iterable, Mapping, Sequence

from ctm.replay import Bug

BUDGETS = (5, 10, 20, 30, 50)  # % of the time
RESAMPLES = 2_000
BLOCK = 20  # neighbouring commits are alike, so they are resampled together


def first_catches(
    order: Iterable[str], seconds: Mapping[str, float], bugs: Sequence[Bug]
) -> list[tuple[float, float]]:
    """Per bug: when its first catching test ends, and how long that test takes."""
    ends: dict[str, float] = {}
    now = 0.0
    for test in order:
        now += seconds[test]
        ends[test] = now
    out: list[tuple[float, float]] = []
    for bug in bugs:
        first = min(bug.catchers, key=lambda t: (ends[t], t))
        out.append((ends[first], seconds[first]))
    return out


def commit_metrics(
    catches: Sequence[tuple[float, float]], total: float, start: float
) -> dict[str, float]:
    """All metrics of one commit. `start` is time before the first test; `total` excludes it."""
    run = start + total
    ends = [start + end for end, _ in catches]
    out: dict[str, float] = {}
    for budget in BUDGETS:
        limit = run * budget / 100 + 1e-9  # adding up seconds leaves rounding errors
        out[f"catch_{budget}"] = sum(end <= limit for end in ends) / len(ends)
        out[f"missed_{budget}"] = float(min(ends) > limit)
    # APFD-c: a bug earns the time from its first catching test on, less half of that test.
    earned = [run - end + length / 2 for end, (_, length) in zip(ends, catches, strict=True)]
    out["apfdc"] = sum(earned) / len(earned) / run
    out["first"] = min(ends) / run
    return out


def resampled_means(
    values: Sequence[float], block: int, seed: str, n: int = RESAMPLES
) -> list[float]:
    """Means of `n` circular block resamples.

    Blocks run on from the last commit to the first. If they stopped at the ends, the first
    and last commits would be drawn too rarely and the interval would be off centre. A block
    is at most a quarter of the series: longer ones make a few commits look like certainty.

    The same seed and length pick the same blocks, so two policies' means can be compared
    resample by resample.
    """
    size = len(values)
    block = max(1, min(block, size // 4))
    sums = [0.0, *itertools.accumulate([*values, *values])]
    full, rest = divmod(size, block)
    rng = random.Random(f"{seed} {size} {block}")
    means: list[float] = []
    for _ in range(n):
        total = 0.0
        for _ in range(full):
            i = rng.randrange(size)
            total += sums[i + block] - sums[i]
        if rest:
            i = rng.randrange(size)
            total += sums[i + rest] - sums[i]
        means.append(total / size)
    return means


def interval(means: Iterable[float]) -> tuple[float, float]:
    """The middle 95%."""
    ordered = sorted(means)
    last = len(ordered) - 1
    return ordered[round(0.025 * last)], ordered[round(0.975 * last)]
