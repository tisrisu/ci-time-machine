"""Test orderings. Each policy sees earlier commits and the change, never the commit's results.

Except for the two plain orders, every policy puts tests that are new since the previous
commit first, then the tests it has a reason for (best reason first, quicker test first
when equal), then the rest in the usual order.
"""

import random
import re
from collections import Counter
from collections.abc import Callable, Mapping
from pathlib import PurePosixPath

from ctm.replay import Bug, Change, Lines, Past, Truth

HALF_LIFE = 50  # commits after which a past catch counts half; picked before any result

Policy = Callable[[Past, Change], list[str]]


def _ranked(past: Past, change: Change, scores: Mapping[str, float]) -> list[str]:
    new = [t for t in change.tests if t not in past.seconds]
    known = [t for t in change.tests if t in past.seconds]
    hits = [t for t in known if scores.get(t, 0.0) > 0]
    hits.sort(key=lambda t: (-scores[t], past.seconds[t], t))
    return new + hits + [t for t in known if scores.get(t, 0.0) <= 0]


def suite_order(past: Past, change: Change) -> list[str]:
    return list(change.tests)


def random_order(past: Past, change: Change) -> list[str]:
    order = list(change.tests)
    random.Random(change.sha).shuffle(order)
    return order


def fastest_first(past: Past, change: Change) -> list[str]:
    return sorted(change.tests, key=lambda t: (past.seconds.get(t, -1.0), t))


def _module_word(file: str) -> str:
    path = PurePosixPath(file)
    name = path.parent.name if path.stem == "__init__" else path.stem
    return name.strip("_").lower()


def name_scores(change: Change) -> dict[str, float]:
    """The changed module's own test file first, then tests with its name in theirs.

    Among equals, the test that shares more folders with the changed file wins.
    """
    files = [
        (
            word,
            re.compile(rf"(?<![a-z0-9]){re.escape(word)}(?![a-z0-9])"),
            set(file.split("/")[:-1]),
        )
        for file in change.lines
        if (word := _module_word(file))
    ]
    scores: dict[str, float] = {}
    for test in change.tests:
        name = test.partition("[")[0]
        parts = name.partition("::")[0].split(".")
        for word, pattern, folders in files:
            if f"test_{word}" in parts or f"{word}_test" in parts:
                level = 2
            elif pattern.search(name.lower()):
                level = 1
            else:
                continue
            score = level + len(folders.intersection(parts)) / 100
            scores[test] = max(score, scores.get(test, 0.0))
    return scores


def name_match(past: Past, change: Change) -> list[str]:
    return _ranked(past, change, name_scores(change))


def import_steps(change: Change) -> dict[str, int]:
    """Import steps from each test's file to the nearest changed one, if there is a way."""
    steps = change.import_distances()
    found: dict[str, int] = {}
    for test in change.tests:
        module = test.partition("::")[0]
        while module and module not in steps:  # drop class names
            module = module.rpartition(".")[0]
        if module:
            found[test] = steps[module]
    return found


def import_graph(past: Past, change: Change) -> list[str]:
    """Tests whose file imports a changed file, fewest import steps first."""
    return _ranked(past, change, {t: 1 / (1 + n) for t, n in import_steps(change).items()})


def history_scores(past: Past, change: Change) -> dict[str, float]:
    """Tests that caught bugs in the changed files before; recent catches count more."""
    scores: dict[str, float] = {}
    for catch in past.catches:
        if catch.file in change.lines:
            weight = 0.5 ** ((change.position - catch.position) / HALF_LIFE)
            for test, share in catch.shares.items():
                scores[test] = scores.get(test, 0.0) + weight * share
    return scores


def history(past: Past, change: Change) -> list[str]:
    return _ranked(past, change, history_scores(past, change))


def touching(ran: Lines, wanted: Mapping[str, set[int]]) -> dict[str, int]:
    """How many of the wanted lines each test ran."""
    return {
        test: sum(len(lines & wanted.get(file, set())) for file, lines in by_file.items())
        for test, by_file in ran.items()
    }


def coverage(past: Past, change: Change) -> list[str]:
    """Tests that ran the changed lines on the previous commit, most lines first."""
    return _ranked(past, change, touching(past.coverage, change.lines))


def coverage_steps(past: Past, change: Change) -> tuple[dict[str, int], ...]:
    """Lines each test ran of the changed lines, of the changed functions, of the changed files."""
    return (
        touching(past.coverage, change.lines),
        touching(past.coverage, change.functions()),
        {t: sum(map(len, by_file.values())) for t, by_file in past.coverage.items()},
    )


def affected(past: Past, change: Change) -> list[str]:
    """Tests that ran a changed line, then a changed function, then a changed file, then the rest.

    Within a step most lines per second first; the rest by speed. The rule was picked on the
    first 30% of the commits and must not change before it is scored on the others.
    """
    steps = coverage_steps(past, change)

    def key(test: str) -> tuple[int, float, float, str]:
        seconds = past.seconds[test]
        for number, ran in enumerate(steps):
            if lines := ran.get(test):
                return number, -lines / seconds, seconds, test
        return len(steps), 0.0, seconds, test

    new = [t for t in change.tests if t not in past.seconds]
    return new + sorted((t for t in change.tests if t in past.seconds), key=key)


def coverage_oracle(past: Past, change: Change, own_coverage: Lines) -> list[str]:
    """Not usable in practice: `coverage`, but with what the commit's own run covered."""
    return _ranked(past, change, touching(own_coverage, change.lines))


def answers_known(truth: Truth) -> list[str]:
    """Not usable in practice: always the test that catches most open bugs per second."""
    left: list[Bug] = list(truth.bugs)
    order: dict[str, None] = {}
    while left:
        counts: Counter[str] = Counter(t for bug in left for t in bug.catchers)
        best = max(counts, key=lambda t: (counts[t] / truth.seconds[t], t))
        order[best] = None
        left = [bug for bug in left if best not in bug.catchers]
    return list(order | dict.fromkeys(truth.seconds))


POLICIES: dict[str, Policy] = {
    "all": suite_order,
    "random": random_order,
    "fastest-first": fastest_first,
    "name-match": name_match,
    "import-graph": import_graph,
    "history": history,
    "coverage": coverage,
}
# Not decided on yet, so scored on the tuning commits only.
CANDIDATES: dict[str, Policy] = {"affected": affected}
ORACLE = "coverage-oracle"
PERFECT = "answers-known"
