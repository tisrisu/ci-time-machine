"""First result: catch rate versus time budget for three orderings, as an SVG chart.

Usage: uv run --group report python scripts/first_result.py <repo config name>
Reads data/dataset/<repo>/v1 and the clone in .work/clones/<repo>.
"""

import sys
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
    result = run_backtest(commits, git_hunks(clone, cfg.source_dirs))
    mutants = sum(len(c.mutants) for c in commits)

    fig, axes = plt.subplots(1, 2, figsize=(10, 4), sharey=True)  # pyright: ignore[reportUnknownMemberType]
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
        ax.set_xlabel("Share of full test time spent (%)")  # pyright: ignore[reportUnknownMemberType]
        ax.grid(alpha=0.3)  # pyright: ignore[reportUnknownMemberType]
    axes[0].set_ylabel("Planted bugs caught (%)")  # pyright: ignore[reportUnknownMemberType]
    axes[0].legend(loc="lower right")  # pyright: ignore[reportUnknownMemberType]
    fig.suptitle(f"{cfg.name}: {len(commits)} commits, {mutants} caught planted bugs")  # pyright: ignore[reportUnknownMemberType]
    fig.tight_layout()
    out = Path("docs/img/first-result.svg")
    out.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out, metadata={"Date": None})  # pyright: ignore[reportUnknownMemberType]
    print(f"wrote {out}")

    print("| Ordering | Lines | 5% | 10% | 20% | 30% | 50% |")
    print("|---|---|---|---|---|---|---|")
    for name, label in LABELS.items():
        for kind in ("modified", "new"):
            cells = " | ".join(f"{100 * result[name][kind][b]:.0f}%" for b in (5, 10, 20, 30, 50))
            print(f"| {label} | {kind} | {cells} |")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "click")
