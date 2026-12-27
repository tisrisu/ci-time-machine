"""Replay every policy through the labelled history and score it.

Two clocks. "test" counts the tests' own time and compares orderings; "full" adds pytest's
start-up, which every ordering pays, and says what a user would save.

Each commit weighs the same within a repo and each repo the same in "overall", so a few
commits with very many bugs do not decide a result. The pooled view is kept as `by_bug`.
"""

import itertools
import json
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, Literal

import pyarrow as pa
import pyarrow.parquet as pq

from ctm.config import RepoConfig
from ctm.metrics import BLOCK, BUDGETS, commit_metrics, first_catches, interval, resampled_means
from ctm.policies import (
    CANDIDATES,
    ORACLE,
    PERFECT,
    POLICIES,
    answers_known,
    coverage_oracle,
)
from ctm.replay import Bug, replay

Row = dict[str, Any]
Part = Literal["all", "tuning", "held-out"]
Orders = Mapping[str, Mapping[str, list[str]]]  # commit -> policy -> its tests in order

CLOCKS = ("test", "full")
SPLITS: dict[str, Callable[[Bug], bool]] = {
    "all": lambda b: True,
    "new": lambda b: b.kind == "new",
    "modified": lambda b: b.kind == "modified",
    "1-5 tests": lambda b: len(b.catchers) <= 5,
    "6-20 tests": lambda b: 6 <= len(b.catchers) <= 20,
    "21-100 tests": lambda b: 21 <= len(b.catchers) <= 100,
    "over 100 tests": lambda b: len(b.catchers) > 100,
}
METRICS = (*(f"catch_{b}" for b in BUDGETS), *(f"missed_{b}" for b in BUDGETS), "apfdc", "first")
MAIN_METRICS = ("catch_20", "apfdc")  # these get intervals and comparisons
BLOCKS = (10, BLOCK, 40)
OVERALL = "overall"


def score_repo(
    dataset: Path, cfg: RepoConfig, clone: Path, part: Part = "all", more: Orders | None = None
) -> list[Row]:
    """One row per commit, policy, clock and split. `more` holds orders made elsewhere."""
    # Once the ranker is there to be scored, nothing is left to pick, so candidates may be seen.
    policies = POLICIES | CANDIDATES if part == "tuning" or more else POLICIES
    rows: list[Row] = []
    for step in replay(dataset, cfg, clone):
        if part != "all" and step.tuning != (part == "tuning"):
            continue
        truth = step.truth
        orders = {name: policy(step.past, step.change) for name, policy in policies.items()}
        orders |= (more or {}).get(step.change.sha, {})
        orders[ORACLE] = coverage_oracle(step.past, step.change, truth.coverage)
        orders[PERFECT] = answers_known(truth)
        total = sum(truth.seconds.values())
        for policy, order in orders.items():
            catches = first_catches(order, truth.seconds, truth.bugs)
            for split, belongs in SPLITS.items():
                chosen = [c for c, bug in zip(catches, truth.bugs, strict=True) if belongs(bug)]
                if not chosen:
                    continue
                for clock in CLOCKS:
                    rows.append(
                        {
                            "repo": cfg.name,
                            "sha": step.change.sha,
                            "position": step.change.position,
                            "policy": policy,
                            "clock": clock,
                            "split": split,
                            "bugs": len(chosen),
                            **commit_metrics(
                                chosen, total, truth.overhead if clock == "full" else 0.0
                            ),
                        }
                    )
    return rows


def _mean(values: Sequence[float]) -> float:
    return sum(values) / len(values)


def _mean_of_repos(per_repo: Sequence[Sequence[float]]) -> list[float]:
    return [_mean(together) for together in zip(*per_repo, strict=True)]


def summarize(rows: Sequence[Row]) -> dict[str, list[Row]]:
    """Mean scores with 95% intervals, and paired differences between all policies."""
    groups: dict[tuple[str, str, str, str], list[Row]] = {}
    for r in sorted(rows, key=lambda r: (r["repo"], r["position"])):
        groups.setdefault((r["split"], r["clock"], r["policy"], r["repo"]), []).append(r)
    repos = sorted({r["repo"] for r in rows})
    policies = list(
        dict.fromkeys(
            p
            for p in [*POLICIES, *CANDIDATES, ORACLE, PERFECT]
            if any(r["policy"] == p for r in rows)
        )
    )
    policies += sorted({r["policy"] for r in rows} - set(policies))
    compared = [p for p in policies if " without " not in p]  # those only describe the ranker

    def resampled(
        split: str, clock: str, policy: str, repo: str, metric: str, block: int
    ) -> list[float]:
        values = [r[metric] for r in groups[split, clock, policy, repo]]
        return resampled_means(values, block, repo)

    scores: list[Row] = []
    differences: list[Row] = []
    for split, clock in itertools.product(SPLITS, CLOCKS):
        present = [r for r in repos if (split, clock, policies[0], r) in groups]
        if not present:
            continue
        # {(policy, metric, block): {repo: means of the resamples}}
        means: dict[tuple[str, str, int], dict[str, list[float]]] = {}
        values: dict[tuple[str, str], dict[str, float]] = {}
        for policy in policies:
            for metric in METRICS:
                values[policy, metric] = {
                    r: _mean([row[metric] for row in groups[split, clock, policy, r]])
                    for r in present
                }
            for metric in MAIN_METRICS:
                for block in BLOCKS if split == "all" else (BLOCK,):
                    means[policy, metric, block] = {
                        r: resampled(split, clock, policy, r, metric, block) for r in present
                    }
        for policy, repo in itertools.product(policies, [*present, OVERALL]):
            members = present if repo == OVERALL else [repo]
            own = [r for m in members for r in groups[split, clock, policy, m]]
            bugs = sum(r["bugs"] for r in own)
            entry: Row = {"repo": repo, "policy": policy, "clock": clock, "split": split}
            entry |= {"commits": len(own), "bugs": bugs}
            for metric in METRICS:
                entry[metric] = {"value": _mean([values[policy, metric][m] for m in members])}
            for metric in MAIN_METRICS:
                low, high = interval(
                    _mean_of_repos([means[policy, metric, BLOCK][m] for m in members])
                )
                entry[metric] |= {"low": low, "high": high}
            entry["by_bug"] = {
                m: sum(r[m] * r["bugs"] for r in own) / bugs
                for m in METRICS
                if m.startswith("catch") or m == "apfdc"
            }
            scores.append(entry)
        if split != "all":
            continue
        for (a, b), repo, metric, block in itertools.product(
            itertools.combinations(compared, 2), [*present, OVERALL], MAIN_METRICS, BLOCKS
        ):
            members = present if repo == OVERALL else [repo]
            # Both sides drew the same blocks, so this resamples the per-commit differences.
            left = _mean_of_repos([means[a, metric, block][m] for m in members])
            right = _mean_of_repos([means[b, metric, block][m] for m in members])
            low, high = interval([x - y for x, y in zip(left, right, strict=True)])
            gap = [values[a, metric][m] - values[b, metric][m] for m in members]
            differences.append(
                {
                    "repo": repo,
                    "clock": clock,
                    "metric": metric,
                    "a": a,
                    "b": b,
                    "block": block,
                    "value": _mean(gap),
                    "low": low,
                    "high": high,
                }
            )
    return {"scores": scores, "differences": differences}


def _rounded(value: Any) -> Any:
    if isinstance(value, float):
        return round(value, 6)
    if isinstance(value, dict):
        return {k: _rounded(v) for k, v in value.items()}  # pyright: ignore[reportUnknownVariableType]
    if isinstance(value, list):
        return [_rounded(v) for v in value]  # pyright: ignore[reportUnknownVariableType]
    return value


def dataset_version(dataset: Path) -> dict[str, Any]:
    manifest = json.loads((dataset / "manifest.json").read_text(encoding="utf-8"))
    return {k: manifest.get(k) for k in ("label_version", "sha256")}


def backtest(
    dataset: Path,
    repos: Sequence[tuple[RepoConfig, Path]],
    out: Path,
    part: Part = "all",
    more: Orders | None = None,
) -> dict[str, Any]:
    """Score all policies; write `results.json` and the per-commit `scores.parquet`."""
    rows: list[Row] = []
    counts: dict[str, dict[str, int]] = {}
    for cfg, clone in repos:
        own = score_repo(dataset, cfg, clone, part, more)
        if not own:
            raise ValueError(f"{cfg.name}: no caught bugs in the dataset")
        whole = [r for r in own if (r["policy"], r["clock"], r["split"]) == ("all", "test", "all")]
        counts[cfg.name] = {"commits": len(whole), "bugs": sum(r["bugs"] for r in whole)}
        rows += own
    results: dict[str, Any] = {
        "dataset": dataset_version(dataset),
        "part": part,
        "repos": counts,
        **_rounded(summarize(rows)),
    }
    out.mkdir(parents=True, exist_ok=True)
    pq.write_table(pa.Table.from_pylist(rows), out / "scores.parquet")  # pyright: ignore[reportUnknownMemberType]
    text = json.dumps(results, indent=1) + "\n"
    (out / "results.json").write_text(text, encoding="utf-8", newline="\n")
    return results


def main_table(results: Mapping[str, Any]) -> str:
    """The overall scores as a Markdown table."""
    lines = [
        "| Policy | Caught at 20% of test time | APFD-c, test time"
        " | Caught at 20% of full time | APFD-c, full time |",
        "|---|---|---|---|---|",
    ]
    cells: dict[str, list[str]] = {}
    for clock in CLOCKS:
        for s in results["scores"]:
            if (s["repo"], s["clock"], s["split"]) == (OVERALL, clock, "all"):
                for metric in MAIN_METRICS:
                    m = s[metric]
                    cells.setdefault(s["policy"], []).append(
                        f"{m['value']:.1%} ({m['low']:.1%} to {m['high']:.1%})"
                    )
    lines += [f"| {policy} | {' | '.join(values)} |" for policy, values in cells.items()]
    return "\n".join(lines)
