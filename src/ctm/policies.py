"""Test orderings. Each policy sees earlier commits and the change, never the commit's results.

Except for the two plain orders, every policy puts tests that are new since the previous
commit first, then the tests it has a reason for (best reason first, quicker test first
when equal), then the rest in the usual order.
"""

import random
import re
from collections.abc import Callable, Mapping
from pathlib import PurePosixPath

from ctm.replay import Change, Lines, Past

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


def name_match(past: Past, change: Change) -> list[str]:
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
    return _ranked(past, change, scores)


def import_graph(past: Past, change: Change) -> list[str]:
    """Tests whose file imports a changed file, fewest import steps first."""
    steps = change.import_distances()
    scores: dict[str, float] = {}
    for test in change.tests:
        module = test.partition("::")[0]
        while module and module not in steps:  # drop class names
            module = module.rpartition(".")[0]
        if module:
            scores[test] = 1 / (1 + steps[module])
    return _ranked(past, change, scores)


def history(past: Past, change: Change) -> list[str]:
    """Tests that caught bugs in the changed files before; recent catches count more."""
    scores: dict[str, float] = {}
    for catch in past.catches:
        if catch.file in change.lines:
            weight = 0.5 ** ((change.position - catch.position) / HALF_LIFE)
            for test, share in catch.shares.items():
                scores[test] = scores.get(test, 0.0) + weight * share
    return _ranked(past, change, scores)


def _touching(ran: Lines, change: Change) -> dict[str, float]:
    """How many changed lines each test ran."""
    return {
        test: sum(len(lines & change.lines.get(file, set())) for file, lines in by_file.items())
        for test, by_file in ran.items()
    }


def coverage(past: Past, change: Change) -> list[str]:
    """Tests that ran the changed lines on the previous commit, most lines first."""
    return _ranked(past, change, _touching(past.coverage, change))


def coverage_oracle(past: Past, change: Change, own_coverage: Lines) -> list[str]:
    """Not usable in practice: `coverage`, but with what the commit's own run covered."""
    return _ranked(past, change, _touching(own_coverage, change))


POLICIES: dict[str, Policy] = {
    "all": suite_order,
    "random": random_order,
    "fastest-first": fastest_first,
    "name-match": name_match,
    "import-graph": import_graph,
    "history": history,
    "coverage": coverage,
}
ORACLE = "coverage-oracle"
