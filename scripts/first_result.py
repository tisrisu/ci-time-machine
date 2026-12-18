"""First result: catch rate versus time budget for three orderings, as an SVG chart.

Usage: uv run --group report python scripts/first_result.py <repo config name>
Reads data/dataset/<repo>/v1 and the clone in .work/clones/<repo>.
"""

import sys
from dataclasses import replace
from pathlib import Path

import matplotlib

matplotlib.use("svg")
import matplotlib.pyplot as plt

from ctm.backtest import BUDGETS, git_hunks, load, run_backtest
from ctm.config import load_config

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
