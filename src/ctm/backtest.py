"""A first, thin backtest: replay three test orderings through the labelled history.

Phase 4 replaces this with the full engine. Here: `all` (suite order), `random`
(seeded per commit) and `coverage` (the previous commit's per-test coverage, line
numbers carried through the diff, puts tests that run a changed line first).
For each commit, a budget is a share of the full run time (tests plus fixed
overhead); a mutant counts as caught if one of its catching tests fits in the budget.
"""

import itertools
import random
from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from ctm.coverage import IMPORT, from_ranges
from ctm.dataset import read
from ctm.history import Hunk, diff_text, parse_hunks

BUDGETS = tuple(range(0, 101, 5))


def remap_lines(lines: Iterable[int], hunks: Sequence[Hunk]) -> set[int]:
    """Carry old line numbers through a diff.

    A line inside a rewritten hunk maps onto all the hunk's new lines (a deleted
    hunk has none), and the line just before a pure insertion also maps onto the
    inserted lines: a test that ran the old code is the best guess for the new code.
    """
    out: set[int] = set()
    for line in lines:
        shift, gone = 0, False
        for h in hunks:
            old_end = h.old_start + h.old_count  # first old line after the hunk
            new_lines = range(h.new_start, h.new_start + h.new_count)
            if h.old_count and h.old_start <= line < old_end:
                out.update(new_lines)
                gone = True
                break
            if not h.old_count and line == h.old_start:
                out.update(new_lines)
            # A pure insertion "-a,0" sits after old line a; a rewrite ends at old_end - 1.
            after = h.old_start if h.old_count == 0 else old_end - 1
            if line > after:
                shift += h.new_count - h.old_count
        if not gone:
            out.add(line + shift)
    return out


@dataclass
class CommitData:
    sha: str
    position: int
    overhead: float
    tests: dict[str, float]  # test id -> seconds, in suite order
    mutants: dict[str, str]  # mutant id -> line kind, only mutants some test caught
    killers: dict[str, set[str]]  # mutant id -> catching tests
    changed: dict[str, set[int]]  # file -> lines of its mutants (changed lines)
    coverage: dict[str, dict[str, set[int]]] = field(default_factory=dict[str, dict[str, set[int]]])


def load(dataset: Path) -> list[CommitData]:
    """Commits with a clean baseline, in history order.

    A commit's coverage is only read to order the next commit's tests, so only its rows
    for files that next commit changed are kept; the full table does not fit in memory.
    """
    commits = sorted(read(dataset, "commits").to_pylist(), key=lambda r: r["position"])
    tests: dict[str, dict[str, float]] = defaultdict(dict)
    for r in sorted(read(dataset, "tests").to_pylist(), key=lambda r: r["test_id"]):
        if r["outcome_1"] == "passed" and r["outcome_2"] == "passed":
            tests[r["sha"]][r["test_id"]] = r["seconds"] or 0.0
    killers: dict[str, dict[str, set[str]]] = defaultdict(lambda: defaultdict(set))
    for r in read(dataset, "kills").to_pylist():
        killers[r["sha"]][r["mutant_id"]].add(r["test_id"])
    kinds: dict[str, dict[str, str]] = defaultdict(dict)
    changed: dict[str, dict[str, set[int]]] = defaultdict(lambda: defaultdict(set))
    for r in read(dataset, "mutants").to_pylist():
        changed[r["sha"]][r["file"]].add(r["line"])
        if r["catchers"]:
            kinds[r["sha"]][r["mutant_id"]] = r["kind"]
    kept = [c for c in commits if c["baseline_ok"]]
    needed = {a["sha"]: set(changed[b["sha"]]) for a, b in itertools.pairwise(kept)}
    coverage: dict[str, dict[str, dict[str, set[int]]]] = defaultdict(lambda: defaultdict(dict))
    for batch in read(dataset, "coverage").to_batches():
        for r in batch.to_pylist():
            if r["file"] in needed.get(r["sha"], ()):
                coverage[r["sha"]][r["test_id"]][r["file"]] = from_ranges(r["lines"])
    out: list[CommitData] = []
    for c in kept:
        sha = c["sha"]
        out.append(
            CommitData(
                sha,
                c["position"],
                c["overhead_seconds"] or 0.0,
                tests[sha],
                kinds[sha],
                dict(killers[sha]),
                dict(changed[sha]),
                dict(coverage[sha]),
            )
        )
    return out


Policy = Callable[[CommitData, CommitData | None, Sequence[Hunk] | None], list[str]]


def policy_all(c: CommitData, prev: CommitData | None, hunks: object) -> list[str]:
    return list(c.tests)


def policy_random(c: CommitData, prev: CommitData | None, hunks: object) -> list[str]:
    order = list(c.tests)
    random.Random(c.sha).shuffle(order)
    return order


def coverage_order(
    c: CommitData, prev: CommitData | None, hunks_by_file: Mapping[str, Sequence[Hunk]] | None
) -> list[str]:
    """Tests whose (remapped) previous coverage touches a changed line first, most lines first."""
    if prev is None:
        return list(c.tests)
    hits: dict[str, int] = {}
    for test, by_file in prev.coverage.items():
        if test == IMPORT or test not in c.tests:
            continue
        n = 0
        for file, lines in by_file.items():
            if file in c.changed:
                moved = remap_lines(lines, (hunks_by_file or {}).get(file, []))
                n += len(moved & c.changed[file])
        if n:
            hits[test] = n
    first = sorted(hits, key=lambda t: (-hits[t], c.tests[t], t))
    return first + [t for t in c.tests if t not in hits]


def catch_curve(
    c: CommitData, order: Sequence[str], budgets: Sequence[int] = BUDGETS
) -> dict[int, dict[str, int]]:
    """{budget %: {"new"/"modified": mutants caught}} for one ordering of one commit."""
    total = c.overhead + sum(c.tests.values())
    elapsed, first_catch = c.overhead, dict[str, float]()
    for test in order:
        elapsed += c.tests.get(test, 0.0)
        for mid, tests in c.killers.items():
            if mid in c.mutants and mid not in first_catch and test in tests:
                first_catch[mid] = elapsed
    curve: dict[int, dict[str, int]] = {}
    for b in budgets:
        limit = total * b / 100
        counts = {"new": 0, "modified": 0}
        for mid, t in first_catch.items():
            if t <= limit + 1e-9:
                counts[c.mutants[mid]] += 1
        curve[b] = counts
    return curve


def run_backtest(
    commits: Sequence[CommitData],
    hunks: Callable[[CommitData, CommitData], Mapping[str, Sequence[Hunk]]] | None = None,
    budgets: Sequence[int] = BUDGETS,
) -> dict[str, dict[str, dict[int, float]]]:
    """{policy: {"all"/"new"/"modified": {budget: share of caught mutants}}}, pooled."""
    policies = {"all": policy_all, "random": policy_random, "coverage": coverage_order}
    totals = {"new": 0, "modified": 0}
    caught = {p: {b: {"new": 0, "modified": 0} for b in budgets} for p in policies}
    prev: CommitData | None = None
    for c in commits:
        for kind in c.mutants.values():
            totals[kind] += 1
        moved = hunks(prev, c) if hunks is not None and prev is not None else None
        for name, policy in policies.items():
            curve = catch_curve(c, policy(c, prev, moved), budgets)  # pyright: ignore[reportArgumentType]
            for b in budgets:
                for kind in totals:
                    caught[name][b][kind] += curve[b][kind]
        prev = c
    result: dict[str, dict[str, dict[int, float]]] = {}
    for name in policies:
        split: dict[str, dict[int, float]] = {}
        for kind in ("all", "new", "modified"):
            kinds = ("new", "modified") if kind == "all" else (kind,)
            denominator = sum(totals[k] for k in kinds)
            split[kind] = {
                b: sum(caught[name][b][k] for k in kinds) / denominator if denominator else 0.0
                for b in budgets
            }
        result[name] = split
    return result


def git_hunks(
    clone: Path, source_dirs: tuple[str, ...]
) -> Callable[[CommitData, CommitData], dict[str, list[Hunk]]]:
    """Diff hunks between two dataset commits, read from the repo clone."""

    def hunks(prev: CommitData, c: CommitData) -> dict[str, list[Hunk]]:
        return parse_hunks(diff_text(clone, c.sha, prev.sha, source_dirs))

    return hunks
