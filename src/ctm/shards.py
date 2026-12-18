"""Split a build over many jobs: fix the commit list once, then balance it into shards.

The plan is a JSON file that every job reads, so all of them work on the same commits
even if a source repo gets a push while the build runs.
"""

import concurrent.futures as cf
import math
from collections.abc import Mapping, Sequence
from datetime import datetime
from pathlib import Path
from typing import Any

from ctm.build import source_changes
from ctm.config import RepoConfig
from ctm.history import Commit, first_parent_commits, git
from ctm.mutate import file_mutants

INSTALL_SECONDS = 60
CLEAN_RUNS = 4  # two baselines, and one coverage run that takes about twice as long
SELECTED_SHARE = 10  # a mutant run on covering tests only: about a tenth of the suite or less
MAX_JOBS = 256  # GitHub's limit for one matrix

Plan = dict[str, Any]


def count_mutants(clone: Path, cfg: RepoConfig, commit: Commit) -> int:
    """How many mutants the commit will get, without a checkout."""
    total = sum(
        len(file_mutants(git(clone, "show", f"{commit.sha}:{file}"), set(kinds)))
        for file, kinds in source_changes(clone, cfg, commit).items()
    )
    return min(total, cfg.mutant_cap)


def assign(weights: Sequence[int], target: int) -> list[int]:
    """Shard number per item: heaviest first, each into the lightest shard so far."""
    loads = [0] * max(1, math.ceil(sum(weights) / target))
    shard_of = [0] * len(weights)
    for i in sorted(range(len(weights)), key=lambda i: (-weights[i], i)):
        lightest = loads.index(min(loads))
        shard_of[i] = lightest
        loads[lightest] += weights[i]
    used = {s: n for n, s in enumerate(sorted(set(shard_of)))}  # no empty jobs
    return [used[s] for s in shard_of]


def plan_shards(
    repos: Sequence[tuple[RepoConfig, Path]],
    commits: int,
    target: int,
    after: Mapping[str, str] | None = None,
) -> Plan:
    """The latest `commits` of each repo, in shards of about `target` seconds of work.

    With `after`, the last commit an earlier dataset holds per repo, plan the commits that
    follow it instead, oldest first, so a dataset never gets a gap. Repos with nothing new
    are left out.
    """
    plan: Plan = {"repos": {}, "matrix": {"include": []}}
    for cfg, clone in repos:
        history = first_parent_commits(clone, f"origin/{cfg.branch}")
        if after is not None and cfg.name in after:
            known = [c.sha for c in history]
            if after[cfg.name] not in known:
                raise ValueError(f"{cfg.name}: {after[cfg.name]} is no longer on {cfg.branch}")
            chosen = history[known.index(after[cfg.name]) + 1 :][:commits]
            if not chosen:
                continue
        else:
            chosen = history[-commits:]
        with cf.ThreadPoolExecutor(8) as pool:
            jobs = [pool.submit(count_mutants, clone, cfg, c) for c in chosen]
        counts = [j.result() for j in jobs]
        suite = cfg.suite_seconds
        each = max(1, suite // SELECTED_SHARE) if cfg.select_by_coverage else suite
        weights = [INSTALL_SECONDS + CLEAN_RUNS * suite + n * each for n in counts]
        shard_of = assign(weights, target)
        plan["repos"][cfg.name] = [
            {
                "sha": c.sha,
                "parent": c.parent,
                "time": c.time.isoformat(),
                "position": c.position,
                "mutants": n,
                "shard": s,
            }
            for c, n, s in zip(chosen, counts, shard_of, strict=True)
        ]
        plan["matrix"]["include"] += [{"repo": cfg.name, "shard": s} for s in sorted(set(shard_of))]
    size = len(plan["matrix"]["include"])
    if size > MAX_JOBS:
        raise ValueError(f"{size} jobs planned, the limit is {MAX_JOBS}: raise the target")
    return plan


def planned_commits(plan: Plan, repo: str, shard: int | None = None) -> list[Commit]:
    """Commits of one repo in history order, all of them or one shard."""
    return [
        Commit(c["sha"], c["parent"], datetime.fromisoformat(c["time"]), c["position"])
        for c in plan["repos"][repo]
        if shard is None or c["shard"] == shard
    ]
