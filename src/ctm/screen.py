"""Screen a candidate repo: does its history install and run reliably?"""

import concurrent.futures as cf
import json
import statistics
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from ctm.config import RepoConfig
from ctm.envs import prepare
from ctm.history import Commit, git, worktree
from ctm.runner import Baseline, run_suite

PASS_RATIO_MIN = 0.95
COUNT_TOLERANCE = 0.20

Record = dict[str, Any]


def screen_commit(clone: Path, cfg: RepoConfig, commit: Commit, slot: Path) -> Record:
    tree = worktree(clone, slot / "tree", commit.sha)
    env = prepare(tree, cfg, commit.time, slot / "venv")
    rec: Record = {
        "repo": cfg.name,
        "commit": commit.sha,
        "time": commit.time.isoformat(),
        "install_ok": env.ok,
        "python": env.python,
        "strategy": env.strategy,
        "attempts": [asdict(a) for a in env.attempts],
    }
    if env.python_exe is None:
        return rec
    junit = slot / "junit.xml"
    base = Baseline(
        run_suite(env.python_exe, cfg, tree, junit, env.pythonpath),
        run_suite(env.python_exe, cfg, tree, junit, env.pythonpath),
    )
    first = base.first
    rec |= {
        "baseline_ok": base.ok,
        "status": [base.first.status, base.second.status],
        "exit_codes": [base.first.exit_code, base.second.exit_code],
        "tests": len(first.results),
        "passed": first.count("passed"),
        "failed": first.count("failed"),
        "errors": first.count("error"),
        "skipped": first.count("skipped"),
        "wall_seconds": round(
            statistics.mean([base.first.wall_seconds, base.second.wall_seconds]), 2
        ),
        "test_seconds": round(first.test_seconds, 2),
        "overhead_seconds": round(first.overhead_seconds, 2),
        "pass_ratio": round(base.pass_ratio(), 4),
        "flaky": sorted(base.flaky()),
        "unstable": sorted(base.unstable()),
        "failing": sorted(base.failing()),
    }
    if not base.ok or rec["pass_ratio"] < PASS_RATIO_MIN:
        rec["output_tail"] = first.output_tail or base.second.output_tail
    return rec


def commit_by_sha(clone: Path, sha: str) -> Commit:
    line = git(clone, "show", "-s", "--format=%H %P %cI", sha).split()
    return Commit(line[0], line[1] if len(line) > 2 else "", datetime.fromisoformat(line[-1]))


def read_records(path: Path) -> list[Record]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def run_screen(
    clone: Path,
    cfg: RepoConfig,
    commits: Sequence[Commit],
    out: Path,
    work: Path,
    workers: int,
    echo: Callable[[str], object] = print,
) -> list[Record]:
    done = {r["commit"] for r in read_records(out)}
    todo = [c for c in commits if c.sha not in done]
    echo(f"{cfg.name}: {len(todo)} commits to screen ({len(done)} already done)")
    out.parent.mkdir(parents=True, exist_ok=True)
    free = [work / cfg.name / f"w{i}" for i in range(workers)]
    for slot in free:
        slot.mkdir(parents=True, exist_ok=True)
    with cf.ThreadPoolExecutor(workers) as pool, out.open("a", encoding="utf-8") as fh:
        pending: dict[cf.Future[Record], tuple[Commit, Path]] = {}
        queue = list(todo)
        while queue or pending:
            while queue and free:
                commit, slot = queue.pop(0), free.pop()
                pending[pool.submit(screen_commit, clone, cfg, commit, slot)] = (commit, slot)
            finished, _ = cf.wait(pending, return_when=cf.FIRST_COMPLETED)
            for fut in finished:
                commit, slot = pending.pop(fut)
                free.append(slot)
                rec: Record
                try:
                    rec = fut.result()
                except Exception as exc:  # record the crash and keep going
                    rec = {
                        "repo": cfg.name,
                        "commit": commit.sha,
                        "time": commit.time.isoformat(),
                        "install_ok": False,
                        "crash": repr(exc),
                    }
                fh.write(json.dumps(rec) + "\n")
                fh.flush()
                echo(
                    f"{rec['commit'][:10]} {rec['time'][:10]} install={rec['install_ok']}"
                    f" py={rec.get('python')} via={rec.get('strategy')}"
                    f" tests={rec.get('tests')} pass={rec.get('pass_ratio')}"
                )
    return read_records(out)


def healthy(records: Sequence[Record]) -> list[bool]:
    """Per record (in time order): installed, ran twice, mostly passing, test count intact."""
    ordered = sorted(records, key=lambda r: datetime.fromisoformat(r["time"]))
    counts = [r["tests"] if r.get("baseline_ok") else None for r in ordered]
    result: list[bool] = []
    for i, r in enumerate(ordered):
        ok = bool(r.get("baseline_ok")) and r.get("pass_ratio", 0) >= PASS_RATIO_MIN
        # Compare with the nearest earlier run (or the next one, for the first sample).
        earlier = [c for c in counts[:i] if c is not None]
        later = [c for c in counts[i + 1 :] if c is not None]
        ref = earlier[-1] if earlier else (later[0] if later else None)
        if ok and ref:
            # Only a drop signals broken collection; suites legitimately grow.
            ok = r["tests"] >= (1 - COUNT_TOLERANCE) * ref
        result.append(ok)
    return result


@dataclass
class Summary:
    repo: str
    commits: int
    install_rate: float
    healthy_rate: float
    earliest_year_healthy_rate: float
    median_tests: float
    median_wall_seconds: float
    median_overhead_seconds: float
    flaky_commits: int
    strategies: dict[str, int]
    pythons: dict[str, int]
    first: str
    last: str


def summarize(records: Sequence[Record]) -> Summary:
    ordered = sorted(records, key=lambda r: datetime.fromisoformat(r["time"]))
    ok = healthy(ordered)
    n = len(ordered)
    start = datetime.fromisoformat(ordered[0]["time"]) if ordered else None
    early = [
        h
        for r, h in zip(ordered, ok, strict=True)
        if start and datetime.fromisoformat(r["time"]) < start + timedelta(days=365)
    ]
    good = [r for r, h in zip(ordered, ok, strict=True) if h]

    def med(key: str) -> float:
        return round(statistics.median([r[key] for r in good]), 1) if good else 0.0

    return Summary(
        repo=ordered[0]["repo"] if ordered else "",
        commits=n,
        install_rate=round(sum(bool(r["install_ok"]) for r in ordered) / n, 3) if n else 0.0,
        healthy_rate=round(sum(ok) / n, 3) if n else 0.0,
        earliest_year_healthy_rate=round(sum(early) / len(early), 3) if early else 0.0,
        median_tests=med("tests"),
        median_wall_seconds=med("wall_seconds"),
        median_overhead_seconds=med("overhead_seconds"),
        flaky_commits=sum(1 for r in ordered if r.get("flaky")),
        strategies=dict(Counter(r["strategy"] for r in ordered if r.get("strategy"))),
        pythons=dict(Counter(r["python"] for r in ordered if r.get("python"))),
        first=ordered[0]["time"][:10] if ordered else "",
        last=ordered[-1]["time"][:10] if ordered else "",
    )


def report(summaries: Sequence[Summary]) -> str:
    head = (
        "| Repo | Commits | Period | Installed | Healthy | Healthy, first year | Tests |"
        " Suite s | Overhead s | Flaky commits | Strategies | Pythons |\n"
        "|---|---|---|---|---|---|---|---|---|---|---|---|\n"
    )
    rows = [
        f"| {s.repo} | {s.commits} | {s.first} to {s.last} | {s.install_rate:.0%} |"
        f" {s.healthy_rate:.0%} | {s.earliest_year_healthy_rate:.0%} | {s.median_tests:g} |"
        f" {s.median_wall_seconds:g} | {s.median_overhead_seconds:g} | {s.flaky_commits} |"
        f" {', '.join(f'{k} {v}' for k, v in sorted(s.strategies.items()))} |"
        f" {', '.join(f'{k} {v}' for k, v in sorted(s.pythons.items()))} |"
        for s in summaries
    ]
    return head + "\n".join(rows) + "\n"
