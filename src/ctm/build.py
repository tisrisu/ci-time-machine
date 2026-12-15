"""Build the labelled dataset for a repo: one shard per commit, then one merged dataset.

Per commit: check out, install as of its date (plus coverage tools), run the clean
suite twice, record per-test coverage once, then plant and run every mutant on the
changed lines. Finished shards and finished mutants are never redone.
"""

import concurrent.futures as cf
import hashlib
import json
import subprocess
from collections.abc import Callable, Sequence
from dataclasses import asdict, replace
from pathlib import Path

from ctm.config import RepoConfig
from ctm.coverage import (
    COVERAGE_PACKAGES,
    coverage_commands,
    is_test_path,
    read_coverage,
    to_ranges,
)
from ctm.dataset import Row, merge, shard_done, write_shard
from ctm.envs import install_packages, prepare
from ctm.history import Commit, changed_lines, git, worktree
from ctm.label import (
    LABEL_VERSION,
    MUTANT_CAP,
    TIMEOUT_FACTOR,
    TIMEOUT_MIN,
    Cache,
    PlannedMutant,
    covering_test_files,
    label_mutants,
    plan_mutants,
)
from ctm.runner import Baseline, SuiteRun, run_suite


def config_hash(cfg: RepoConfig) -> str:
    return hashlib.sha256(json.dumps(asdict(cfg), sort_keys=True).encode()).hexdigest()[:16]


def _run_quiet(cmd: list[str], cwd: Path, env: dict[str, str], timeout: int) -> bool:
    try:
        proc = subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return False
    return proc.returncode == 0


def build_commit(
    clone: Path, cfg: RepoConfig, commit: Commit, position: int, slot: Path, cache: Cache
) -> dict[str, list[Row]]:
    """All dataset rows for one commit."""
    tree = worktree(clone, slot / "tree", commit.sha)
    kinds = {
        f: k
        for f, k in changed_lines(tree, commit.sha, commit.parent, cfg.source_dirs).items()
        if not is_test_path(f)
    }
    env = prepare(tree, cfg, commit.time, slot / "venv")
    row: Row = {
        "repo": cfg.name,
        "sha": commit.sha,
        "parent": commit.parent,
        "position": position,
        "committed_at": commit.time.isoformat(),
        "changed_files": len(kinds),
        "changed_lines": sum(len(k) for k in kinds.values()),
        "python": env.python,
        "strategy": env.strategy,
        "install_ok": env.ok,
        "baseline_ok": False,
        "tests": 0,
        "mutants": 0,
        "tree_clean": True,
        "baseline_seconds": None,
        "overhead_seconds": None,
    }
    exe = env.python_exe
    if exe is None or not install_packages(env, tree, commit.time, COVERAGE_PACKAGES):
        row["install_ok"] = False
        return {"commits": [row]}

    junit = slot / "junit.xml"

    def run(c: RepoConfig, select: Sequence[str]) -> SuiteRun:
        if select:  # run only these test files instead of the configured test dirs
            c = replace(c, test_dirs=())
        return run_suite(exe, c, tree, junit, env.pythonpath, extra_args=select)

    base = Baseline(run(cfg, []), run(cfg, []))
    wall = (base.first.wall_seconds + base.second.wall_seconds) / 2
    a, b = base.first.results, base.second.results
    flaky = base.flaky()
    tests = [
        {
            "repo": cfg.name,
            "sha": commit.sha,
            "test_id": t,
            "outcome_1": a[t].outcome if t in a else None,
            "outcome_2": b[t].outcome if t in b else None,
            "flaky": t in flaky,
            "seconds": (a.get(t) or b[t]).seconds,
        }
        for t in sorted(a.keys() | b.keys())
    ]
    row |= {
        "baseline_ok": base.ok,
        "tests": len(a),
        "baseline_seconds": round(wall, 3),
        "overhead_seconds": round(base.first.overhead_seconds, 3),
    }

    cov_run, cov_export, cov_env = coverage_commands(exe, cfg, tree, slot, env.pythonpath)
    (slot / "coverage.json").unlink(missing_ok=True)
    _run_quiet(cov_run, tree, cov_env, cfg.timeout)  # a failing test still leaves data
    _run_quiet(cov_export, tree, cov_env, 600)
    coverage, files_of = read_coverage(slot, tree)
    cov_rows = [
        {"repo": cfg.name, "sha": commit.sha, "test_id": t, "file": f, "lines": to_ranges(lines)}
        for t, by_file in sorted(coverage.items())
        for f, lines in sorted(by_file.items())
    ]

    mutants_rows: list[Row] = []
    kills: list[Row] = []
    if base.ok:
        planned = plan_mutants(tree, cfg.name, commit.sha, kinds)
        selector: Callable[[PlannedMutant], list[str] | None] | None = None
        if cfg.select_by_coverage and coverage:
            selector = lambda m: covering_test_files(coverage, files_of, m.file, m.line)  # noqa: E731
        results = label_mutants(
            tree, cfg, commit.sha, planned, base.catchers(), run, wall, cache, selector
        )
        for r in results:
            mutants_rows.append(
                {
                    "repo": cfg.name,
                    "sha": commit.sha,
                    "mutant_id": r.mutant_id,
                    "file": r.file,
                    "line": r.line,
                    "kind": r.kind,
                    "operator": r.operator,
                    "before": r.before,
                    "after": r.after,
                    "status": r.status,
                    "tests_run": r.tests_run,
                    "catchers": len(r.catchers),
                    "seconds": r.seconds,
                }
            )
            kills += [
                {"repo": cfg.name, "sha": commit.sha, "mutant_id": r.mutant_id, "test_id": t}
                for t in r.catchers
            ]
    row["mutants"] = len(mutants_rows)
    row["tree_clean"] = git(tree, "status", "--porcelain", "--untracked-files=no").strip() == ""
    return {
        "commits": [row],
        "tests": tests,
        "mutants": mutants_rows,
        "kills": kills,
        "coverage": cov_rows,
    }


def build(
    clone: Path,
    cfg: RepoConfig,
    commits: Sequence[Commit],
    out: Path,
    work: Path,
    workers: int,
    echo: Callable[[str], object] = print,
) -> dict[str, object]:
    """Build missing shards with `workers` isolated slots, then merge everything."""
    shards = out / "shards"
    cache = Cache(work / "cache" / cfg.name)
    todo = [(i, c) for i, c in enumerate(commits) if not shard_done(shards / c.sha)]
    echo(f"{cfg.name}: {len(todo)} commits to build ({len(commits) - len(todo)} already done)")
    free = [work / cfg.name / f"b{i}" for i in range(workers)]
    for slot in free:
        slot.mkdir(parents=True, exist_ok=True)
    with cf.ThreadPoolExecutor(workers) as pool:
        pending: dict[cf.Future[dict[str, list[Row]]], tuple[Commit, Path]] = {}
        queue = list(todo)
        while queue or pending:
            while queue and free:
                (position, commit), slot = queue.pop(0), free.pop()
                fut = pool.submit(build_commit, clone, cfg, commit, position, slot, cache)
                pending[fut] = (commit, slot)
            finished, _ = cf.wait(pending, return_when=cf.FIRST_COMPLETED)
            for fut in finished:
                commit, slot = pending.pop(fut)
                free.append(slot)
                tables = fut.result()  # a crash stops the build; finished work is kept
                write_shard(shards / commit.sha, tables)
                [row] = tables["commits"]
                echo(
                    f"{commit.sha[:10]} {commit.time.date()} install={row['install_ok']}"
                    f" baseline={row['baseline_ok']} tests={row['tests']}"
                    f" mutants={row['mutants']} clean={row['tree_clean']}"
                )
    repos = [
        {"repo": cfg.name, "url": cfg.url, "branch": cfg.branch, "config_hash": config_hash(cfg)}
    ]
    extra = {
        "repo": cfg.name,
        "commits": len(commits),
        "first_commit": commits[0].sha if commits else None,
        "last_commit": commits[-1].sha if commits else None,
        "label_version": LABEL_VERSION,
        "mutant_cap": MUTANT_CAP,
        "mutant_sample_seed": "random.Random(commit sha)",
        "mutant_timeout": f"max({TIMEOUT_MIN} s, {TIMEOUT_FACTOR} x baseline wall time)",
    }
    return merge([shards / c.sha for c in commits], repos, out / "v1", extra)
