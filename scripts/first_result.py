"""First result: catch rate versus time budget for three orderings, as an SVG chart.

Usage: uv run --group report python scripts/first_result.py <repo config name>
Reads data/dataset/<repo>/v1 and the clone in .work/clones/<repo>. Holds the thin Phase 2
backtest it was made with; `ctm backtest` has replaced that.
"""

import itertools
import random
import sys
from collections import defaultdict
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path

import matplotlib

matplotlib.use("svg")
import matplotlib.pyplot as plt

from ctm.config import load_config
from ctm.coverage import IMPORT, from_ranges
from ctm.dataset import read
from ctm.history import Hunk, check_hash, diff_text, parse_hunks
from ctm.replay import remap_lines

BUDGETS = tuple(range(0, 101, 5))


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
    kept = [c for c in commits if c["baseline_ok"] and check_hash(c["sha"])]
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


LABELS = {
    "all": "whole suite, usual order",
    "random": "random order",
    "coverage": "last commit's coverage first",
}


def main(repo: str) -> None:
    cfg = load_config(repo)
    commits = load(Path("data/dataset") / cfg.name / "v1")
    clone = Path(".work/clones") / cfg.name
    hunks = git_hunks(clone, cfg.source_dirs)
    # Row 1 follows design.md (fixed startup overhead counts); row 2 counts test time only,
    # because every ordering pays the overhead and on short suites it hides the differences.
    results = {
        "full run time, startup included": run_backtest(commits, hunks),
        "test time only": run_backtest([replace(c, overhead=0.0) for c in commits], hunks),
    }
    mutants = sum(len(c.mutants) for c in commits)

    fig, grid = plt.subplots(2, 2, figsize=(10, 8), sharey=True)  # pyright: ignore[reportUnknownMemberType]
    for axes, (clock, result) in zip(grid, results.items(), strict=True):
        for ax, kind, title in zip(
            axes,
            ("modified", "new"),
            ("Bugs in modified lines", "Bugs in brand-new lines"),
            strict=True,
        ):
            for name, label in LABELS.items():
                curve = result[name][kind]
                ax.plot(BUDGETS, [100 * curve[b] for b in BUDGETS], label=label)  # pyright: ignore[reportUnknownMemberType]
            ax.set_title(title)  # pyright: ignore[reportUnknownMemberType]
            ax.set_xlabel(f"Share of {clock} spent (%)")  # pyright: ignore[reportUnknownMemberType]
            ax.grid(alpha=0.3)  # pyright: ignore[reportUnknownMemberType]
        axes[0].set_ylabel("Planted bugs caught (%)")  # pyright: ignore[reportUnknownMemberType]
    grid[1][0].legend(loc="lower right")  # pyright: ignore[reportUnknownMemberType]
    fig.suptitle(f"{cfg.name}: {len(commits)} commits, {mutants} caught planted bugs")  # pyright: ignore[reportUnknownMemberType]
    fig.tight_layout()
    out = Path("docs/img/first-result.svg")
    out.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out, metadata={"Date": None})  # pyright: ignore[reportUnknownMemberType]
    print(f"wrote {out}")

    for clock, result in results.items():
        print(f"\n{clock}\n")
        print("| Ordering | Lines | 5% | 10% | 20% | 30% | 50% | 80% |")
        print("|---|---|---|---|---|---|---|---|")
        for name, label in LABELS.items():
            for kind in ("modified", "new"):
                cells = " | ".join(
                    f"{100 * result[name][kind][b]:.0f}%" for b in (5, 10, 20, 30, 50, 80)
                )
                print(f"| {label} | {kind} | {cells} |")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "click")
