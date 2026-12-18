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
from typing import Any

from ctm.config import RepoConfig
from ctm.coverage import (
    COVERAGE_PACKAGES,
    coverage_commands,
    is_test_path,
    read_coverage,
    to_ranges,
)
from ctm.dataset import Row, merge, read, shard_done, write_shard
from ctm.envs import install_packages, prepare
from ctm.history import Commit, changed_lines, git, worktree
from ctm.label import (
    LABEL_VERSION,
    TIMEOUT_FACTOR,
    TIMEOUT_MIN,
    Cache,
    PlannedMutant,
    covering_test_files,
    label_mutants,
    plan_mutants,
)
from ctm.runner import Baseline, SuiteRun, run_suite, run_tree


class ShardError(RuntimeError):
    pass


def config_hash(cfg: RepoConfig) -> str:
    return hashlib.sha256(json.dumps(asdict(cfg), sort_keys=True).encode()).hexdigest()[:16]


def _run_quiet(cmd: list[str], cwd: Path, env: dict[str, str], timeout: int) -> bool:
    try:
        proc = run_tree(cmd, cwd, env, timeout)
    except subprocess.TimeoutExpired:
        return False
    return proc.returncode == 0


def source_changes(repo: Path, cfg: RepoConfig, commit: Commit) -> dict[str, dict[int, str]]:
    """Changed source lines of a commit, tests left out: the lines that get mutants."""
    changed = changed_lines(repo, commit.sha, commit.parent, cfg.source_dirs)
    return {f: k for f, k in changed.items() if not is_test_path(f)}


def build_commit(
    clone: Path, cfg: RepoConfig, commit: Commit, slot: Path, cache: Cache
) -> dict[str, list[Row]]:
    """All dataset rows for one commit."""
    tree = worktree(clone, slot / "tree", commit.sha)
    kinds = source_changes(tree, cfg, commit)
    env = prepare(tree, cfg, commit.time, slot / "venv")
    row: Row = {
        "repo": cfg.name,
        "sha": commit.sha,
        "parent": commit.parent,
        "position": commit.position,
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

    cov_run, cov_env = coverage_commands(exe, cfg, tree, slot, env.pythonpath)
    (slot / ".coverage").unlink(missing_ok=True)
    _run_quiet(cov_run, tree, cov_env, cfg.timeout)  # a failing test still leaves data
    coverage, files_of = read_coverage(slot, tree)
    cov_rows = [
        {"repo": cfg.name, "sha": commit.sha, "test_id": t, "file": f, "lines": to_ranges(lines)}
        for t, by_file in sorted(coverage.items())
        for f, lines in sorted(by_file.items())
    ]

    mutants_rows: list[Row] = []
    kills: list[Row] = []
    if base.ok:
        planned = plan_mutants(tree, cfg.name, commit.sha, kinds, cfg.mutant_cap)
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


def build_shards(
    clone: Path,
    cfg: RepoConfig,
    commits: Sequence[Commit],
    shards: Path,
    cache: Cache,
    work: Path,
    workers: int,
    echo: Callable[[str], object] = print,
) -> None:
    """Build the missing commits into `<shards>/<sha>` with `workers` isolated slots."""
    queue = [c for c in commits if not shard_done(shards / c.sha)]
    echo(f"{cfg.name}: {len(queue)} commits to build ({len(commits) - len(queue)} already done)")
    free = [work / cfg.name / f"b{i}" for i in range(workers)]
    for slot in free:
        slot.mkdir(parents=True, exist_ok=True)
    with cf.ThreadPoolExecutor(workers) as pool:
        pending: dict[cf.Future[dict[str, list[Row]]], tuple[Commit, Path]] = {}
        while queue or pending:
            while queue and free:
                commit, slot = queue.pop(0), free.pop()
                fut = pool.submit(build_commit, clone, cfg, commit, slot, cache)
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


def check_shard(folder: Path, repo: str, commit: Commit) -> None:
    """A shard may only hold rows of its own commit, described as planned. Shards come from
    jobs that ran old third-party code, so nothing in them is trusted."""
    rows = read(folder, "commits").to_pylist()
    found = [(r["repo"], r["sha"], r["parent"], r["position"], r["committed_at"]) for r in rows]
    time = commit.time.isoformat()
    ok = found == [(repo, commit.sha, commit.parent, commit.position, time)]
    for name in ("tests", "mutants", "kills", "coverage"):
        table = read(folder, name)
        ok = ok and set(table["repo"].unique().to_pylist()) <= {repo}
        ok = ok and set(table["sha"].unique().to_pylist()) <= {commit.sha}
    if not ok:
        raise ShardError(f"{folder}: rows of another commit than {repo} {commit.sha}")


def merge_repos(
    parts: Sequence[tuple[RepoConfig, Sequence[Commit], Sequence[Path]]],
    out: Path,
    base: Path | None = None,
) -> dict[str, object]:
    """Merge finished shards into one dataset: per repo its commits and each one's folder.

    With `base`, an earlier dataset, the result is its rows unchanged plus the new commits.
    """
    shards = [
        (cfg.name, c, at) for cfg, cs, folders in parts for c, at in zip(cs, folders, strict=True)
    ]
    missing = [f"{name} {c.sha}" for name, c, at in shards if not shard_done(at)]
    if missing:
        raise ShardError(f"{len(missing)} commits not built: {', '.join(missing[:5])}")
    for name, c, at in shards:
        check_shard(at, name, c)
    old: dict[str, Any] = {"repos": {}}
    repo_rows: dict[str, Row] = {}
    if base is not None:
        old = json.loads((base / "manifest.json").read_text(encoding="utf-8"))
        if old["label_version"] != LABEL_VERSION:
            raise ShardError("the earlier dataset was labelled by another version; rebuild it")
        repo_rows = {r["repo"]: r for r in read(base, "repos").to_pylist()}
    ranges: dict[str, Any] = dict(old["repos"])
    for cfg, commits, _ in parts:
        repo_rows[cfg.name] = {
            "repo": cfg.name,
            "url": cfg.url,
            "branch": cfg.branch,
            "config_hash": config_hash(cfg),
        }
        before = ranges.get(cfg.name)
        ranges[cfg.name] = {
            "commits": len(commits) + (before["commits"] if before else 0),
            "first_commit": before["first_commit"] if before else commits[0].sha,
            "last_commit": commits[-1].sha,
            "mutant_cap": cfg.mutant_cap,
        }
    extra = {
        "repos": ranges,
        "label_version": LABEL_VERSION,
        "mutant_sample_seed": "random.Random(commit sha)",
        "mutant_timeout": f"max({TIMEOUT_MIN} s, {TIMEOUT_FACTOR} x baseline wall time)",
    }
    return merge([at for _, _, at in shards], list(repo_rows.values()), out, extra, base)


def build(
    clone: Path,
    cfg: RepoConfig,
    commits: Sequence[Commit],
    out: Path,
    work: Path,
    workers: int,
    echo: Callable[[str], object] = print,
) -> dict[str, object]:
    """Build one repo on this machine: missing shards, then the merged dataset."""
    cache = Cache(work / "cache" / cfg.name)
    build_shards(clone, cfg, commits, out / "shards", cache, work, workers, echo)
    return merge_repos([(cfg, commits, [out / "shards" / c.sha for c in commits])], out / "v1")
