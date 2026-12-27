"""Draw the charts of docs/eval.md and print its tables, from the results files only.

    uv run --group report python scripts/eval_charts.py docs/eval-data

The folder holds `results.json` from `ctm backtest` and the `testmon-<repo>.json` files
from scripts/compare_testmon.py. `ranker.json` is the `results.json` of the one scoring run of
the learned ranker, on the last 70% of the commits.
"""

import json
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import matplotlib

matplotlib.use("svg")
import matplotlib.pyplot as plt
from compare_testmon import summary_table

from ctm.backtest import OVERALL, SPLITS, main_table
from ctm.metrics import BLOCK, BUDGETS
from ctm.policies import ORACLE, PERFECT, POLICIES

IMAGES = Path("docs/img")
INK, MUTED, GRID = "#191919", "#666666", "#e7e7e7"
BLUE, ORANGE, AQUA, GREY = "#257de0", "#f47230", "#00b894", "#b5b5b5"
# The policies with a role in the story get a colour; the rest stay grey context.
COLOURS = {"coverage": BLUE, "fastest-first": ORANGE, "random": AQUA, "all": INK}
NAMES = [*POLICIES, ORACLE]
RANKERS = ["affected", "ranker", "ranker-own", "ranker-own-history"]

Results = Mapping[str, Any]
Scores = dict[tuple[str, str, str, str], Mapping[str, Any]]


def scores_by_key(results: Results) -> Scores:
    """{(repo, policy, clock, split): scores}."""
    return {(s["repo"], s["policy"], s["clock"], s["split"]): s for s in results["scores"]}


def _value(metric: Mapping[str, float]) -> str:
    return f"{metric['value']:.1%} ({metric['low']:.1%} to {metric['high']:.1%})"


def _table(head: Sequence[str], rows: Sequence[Sequence[str]]) -> str:
    lines = [head, ["---"] * len(head), *rows]
    return "\n".join(f"| {' | '.join(cells)} |" for cells in lines)


def tables(results: Results, testmon: Sequence[Mapping[str, Any]]) -> dict[str, str]:
    """Every table of docs/eval.md."""
    scores = scores_by_key(results)
    repos = list(results["repos"])
    against = [
        d
        for d in results["differences"]
        if d["block"] == BLOCK and d["clock"] == "test" and d["metric"] == "catch_20"
    ]
    gaps = {
        (d["a"], d["repo"]): f"{round(-100 * d['value'], 1) + 0.0:.1f} ({-100 * d['high']:.1f} to"
        f" {-100 * d['low']:.1f})"
        for d in against
        if d["b"] == "coverage"
    }
    others = [p for p in POLICIES if p != "coverage"]
    splits = [s for s in SPLITS if s != "all"]
    return {
        "overall": main_table(results),
        "repos": _table(
            ["Policy", *repos],
            [[p, *(_value(scores[r, p, "test", "all"]["catch_20"]) for r in repos)] for p in NAMES],
        ),
        "gaps": _table(
            ["`coverage` minus", OVERALL, *repos],
            [[p, *(gaps[p, r] for r in [OVERALL, *repos])] for p in others],
        ),
        "budgets": _table(
            ["Policy", *(f"{b}%" for b in BUDGETS), "No bug caught at 20%", "By bug at 20%"],
            [
                [
                    p,
                    *(f"{s[f'catch_{b}']['value']:.1%}" for b in BUDGETS),
                    f"{s['missed_20']['value']:.1%}",
                    f"{s['by_bug']['catch_20']:.1%}",
                ]
                for p in NAMES
                for s in [scores[OVERALL, p, "test", "all"]]
            ],
        ),
        "splits": _table(
            ["Policy", *(f"{s} ({scores[OVERALL, 'all', 'test', s]['bugs']:,})" for s in splits)],
            [
                [p, *(f"{scores[OVERALL, p, 'test', s]['catch_20']['value']:.1%}" for s in splits)]
                for p in NAMES
            ],
        ),
        "testmon": summary_table(testmon),
    }


def _gains(ranker: Results, metric: str, over: str = "coverage") -> dict[str, Mapping[str, float]]:
    """How far each policy is ahead of `over` on the mean of the repos, in points."""
    return {
        d["b"]: {"value": -100 * d["value"], "low": -100 * d["high"], "high": -100 * d["low"]}
        for d in ranker["differences"]
        if (d["a"], d["repo"], d["clock"], d["metric"], d["block"])
        == (over, OVERALL, "test", metric, BLOCK)
    }


def ranker_tables(ranker: Results) -> dict[str, str]:
    """The tables of docs/eval.md about the learned ranker."""
    scores = scores_by_key(ranker)
    repos = list(ranker["repos"])

    def cells(policy: str) -> list[str]:
        each = {r: scores[r, policy, "test", "all"]["catch_20"]["value"] for r in repos}
        three = [v for r, v in each.items() if r != "networkx"]
        overall = scores[OVERALL, policy, "test", "all"]["catch_20"]["value"]
        return [f"{v:.1%}" for v in (overall, *each.values(), sum(three) / len(three))]

    def gain(name: str, metric: str, over: str) -> str:
        g = _gains(ranker, metric, over)[name]
        return f"{g['value']:+.2f} ({g['low']:.2f} to {g['high']:.2f})"

    head = [OVERALL, *repos, "without networkx"]
    pairs = [*((p, "coverage") for p in RANKERS), ("ranker", "affected")]
    names = ["coverage", *RANKERS, ORACLE, PERFECT]
    left_out = sorted({p for _, p, *_ in scores if " without " in p})
    return {
        "candidates": _table(
            ["", "Caught at 20% of test time (decides)", "APFD-c, test time"],
            [
                [f"{p} against {over}", gain(p, "catch_20", over), gain(p, "apfdc", over)]
                for p, over in pairs
            ],
        ),
        "held-out": _table(["Policy", *head], [[p, *cells(p)] for p in names]),
        "without": _table(["Model", *head], [[p, *cells(p)] for p in ["ranker", *left_out]]),
    }


def ranker_chart(ranker: Results) -> None:
    """How far each candidate is ahead of `coverage`, with intervals."""
    fig, axes = _figure(2, (10, 3.2), sharey=True, sharex=True)
    names = [*RANKERS, ORACLE, PERFECT][::-1]
    for ax, metric, title in zip(
        axes, ("catch_20", "apfdc"), ("Caught at 20% of test time (decides)", "APFD-c"), strict=True
    ):
        gains = _gains(ranker, metric)
        for y, policy in enumerate(names):
            g = gains[policy]
            colour = BLUE if policy in ("affected", "ranker") else MUTED
            ax.plot([g["low"], g["high"]], [y, y], color=colour, linewidth=2, alpha=0.5)
            ax.plot(g["value"], y, "o", color=colour, markersize=8, markeredgecolor="white")
        ax.axvline(0, color=INK, linewidth=1)
        ax.set_title(title, loc="left", color=INK, fontsize=11)
        _style(ax)
    axes[0].set_yticks(range(len(names)), names, color=INK)
    fig.supxlabel(
        "Percentage points ahead of coverage, with 95% intervals. Blue: could have shipped.",
        color=MUTED,
        fontsize=10,
    )
    fig.tight_layout()
    _save(fig, "eval-ranker.svg")


def _style(ax: Any) -> None:
    ax.grid(color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)
    ax.tick_params(colors=MUTED, length=0)
    for side in ("top", "right", "left"):
        ax.spines[side].set_visible(False)
    ax.spines["bottom"].set_color("#c2c2c2")


def _figure(columns: int, size: tuple[float, float], **shared: Any) -> tuple[Any, Any]:
    return plt.subplots(1, columns, figsize=size, **shared)  # pyright: ignore[reportUnknownMemberType]


def _save(fig: Any, name: str) -> None:
    fig.savefig(IMAGES / name, metadata={"Date": None}, facecolor="white", bbox_inches="tight")
    plt.close(fig)
    print(f"wrote {IMAGES / name}")


def budget_chart(scores: Scores) -> None:
    """Share of the bugs caught against the budget, on both clocks."""
    fig, axes = _figure(2, (10, 4.6), sharey=True)
    for ax, clock, title in zip(
        axes, ("test", "full"), ("Test time only", "Full run, start-up included"), strict=True
    ):
        for policy in sorted(NAMES, key=lambda p: p in COLOURS):  # grey ones underneath
            own = scores[OVERALL, policy, clock, "all"]
            style: dict[str, Any] = {"color": COLOURS.get(policy, GREY), "linewidth": 2}
            label = policy if policy in COLOURS else None
            if policy == ORACLE:
                style = {"color": MUTED, "linewidth": 1.5, "linestyle": (0, (4, 3))}
                label = ORACLE
            elif policy == "name-match":
                label = "name-match, import-graph, history"
            values = [100 * own[f"catch_{b}"]["value"] for b in BUDGETS]
            ax.plot(BUDGETS, values, label=label, solid_capstyle="round", **style)
        ax.set_title(title, loc="left", color=INK, fontsize=11)
        ax.set_xlabel("Share of the time spent (%)", color=MUTED)
        ax.set_xticks(BUDGETS)
        ax.set_ylim(0, 102)
        _style(ax)
    axes[0].set_ylabel("Planted bugs caught (%)", color=MUTED)
    for policy, label in (("random", "random order"), ("all", "usual order (all)")):
        at = 100 * scores[OVERALL, policy, "test", "all"]["catch_20"]["value"]
        axes[0].annotate(
            label, (20, at), xytext=(6, -14), textcoords="offset points", color=INK, fontsize=9
        )
    handles, labels = axes[0].get_legend_handles_labels()
    order = [labels.index(x) for x in (ORACLE, "coverage", "fastest-first") if x in labels]
    order += [i for i in range(len(labels)) if i not in order]
    fig.legend(
        [handles[i] for i in order],
        [labels[i] for i in order],
        loc="upper center",
        bbox_to_anchor=(0.5, 0.02),
        ncols=3,
        frameon=False,
        labelcolor=INK,
    )
    fig.tight_layout()
    _save(fig, "eval-budget.svg")


def repo_chart(scores: Scores, repos: Sequence[str]) -> None:
    """Catch rate at 20% of test time per repo, with intervals."""
    fig, axes = _figure(len(repos), (11, 3.6), sharey=True, sharex=True)
    names = list(POLICIES)[::-1]
    for ax, repo in zip(axes, repos, strict=True):
        for y, policy in enumerate(names):
            m = scores[repo, policy, "test", "all"]["catch_20"]
            colour = BLUE if policy == "coverage" else MUTED
            ax.plot([100 * m["low"], 100 * m["high"]], [y, y], color=colour, linewidth=2, alpha=0.5)
            ax.plot(100 * m["value"], y, "o", color=colour, markersize=8, markeredgecolor="white")
        oracle = 100 * scores[repo, ORACLE, "test", "all"]["catch_20"]["value"]
        ax.axvline(oracle, color=MUTED, linewidth=1.5, linestyle=(0, (4, 3)))
        ax.set_title(repo, loc="left", color=INK, fontsize=11)
        ax.set_xlim(20, 102)
        _style(ax)
    axes[0].set_yticks(range(len(names)), names, color=INK)
    fig.supxlabel(
        "Planted bugs caught in the first 20% of test time (%), with 95% intervals."
        " Dashed: coverage-oracle.",
        color=MUTED,
        fontsize=10,
    )
    fig.tight_layout()
    _save(fig, "eval-repos.svg")


def line_kind_chart(scores: Scores) -> None:
    """Catch rate on brand-new against modified lines."""
    fig, ax = _figure(1, (8, 3.8))
    names = NAMES[::-1]
    for y, policy in enumerate(names):
        new, modified = (
            100 * scores[OVERALL, policy, "test", kind]["catch_20"]["value"]
            for kind in ("new", "modified")
        )
        ax.plot([new, modified], [y, y], color="#c2c2c2", linewidth=2, zorder=1)
        for value, colour, label in (
            (new, ORANGE, "bugs in brand-new lines"),
            (modified, BLUE, "bugs in modified lines"),
        ):
            ax.plot(
                value,
                y,
                "o",
                color=colour,
                markersize=9,
                markeredgecolor="white",
                label=label if y == 0 else None,
            )
    ax.set_yticks(range(len(names)), names, color=INK)
    ax.set_xlim(40, 101)
    ax.set_xlabel("Planted bugs caught in the first 20% of test time (%)", color=MUTED)
    _style(ax)
    fig.legend(
        loc="upper center", bbox_to_anchor=(0.55, 0.02), ncols=2, frameon=False, labelcolor=INK
    )
    fig.tight_layout()
    _save(fig, "eval-line-kind.svg")


def read(folder: Path) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    results = json.loads((folder / "results.json").read_text("utf-8"))
    testmon: list[dict[str, Any]] = []
    for repo in results["repos"]:
        testmon += json.loads((folder / f"testmon-{repo}.json").read_text("utf-8"))
    return results, testmon


def main() -> None:
    plt.rcParams |= {"svg.hashsalt": "ctm", "font.size": 10}  # same input, same file
    results, testmon = read(Path(sys.argv[1]))
    scores = scores_by_key(results)
    budget_chart(scores)
    repo_chart(scores, list(results["repos"]))
    line_kind_chart(scores)
    ranker = json.loads((Path(sys.argv[1]) / "ranker.json").read_text("utf-8"))
    ranker_chart(ranker)
    for name, table in (tables(results, testmon) | ranker_tables(ranker)).items():
        print(f"\n{name}\n\n{table}")


if __name__ == "__main__":
    main()
