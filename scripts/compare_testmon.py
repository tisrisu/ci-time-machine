"""Compare the `coverage` policy with real pytest-testmon.

    uv run python scripts/compare_testmon.py <dataset> --repo click

For evenly spread commits with a caught bug: record the previous commit's suite with
testmon, check out the commit, and let testmon choose what to run. The `coverage` policy
has no cut-off, so its choice is every test it has a reason to put first: the new ones and
those that ran a changed line. Results go to <out>/testmon-<repo>.json after every commit,
and a second run continues from there.

Both runs use the commit's environment. testmon runs everything again when a package
changes, which would say nothing about how it chooses.

The dataset was built on Linux. Tests that are skipped on the machine this runs on are left
out of both choices, and so are bugs that only those tests catch.
"""

import argparse
import json
import re
import subprocess
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from typing import Any

from ctm.config import RepoConfig, load_config
from ctm.envs import prepare
from ctm.history import ensure_clone, git, sample_evenly, worktree
from ctm.identity import module_name
from ctm.replay import Change, Past, Step, Truth, replay
from ctm.runner import SuiteRun, run_suite, suite_env

TESTMON = "pytest-testmon==2.4.2"
XDIST = "pytest-xdist==3.9.0"
NEWEST_PACKAGE = "2026-12-24T00:00:00Z"

Row = dict[str, Any]


def chosen_by_coverage(past: Past, change: Change) -> set[str]:
    def ran_a_change(test: str) -> bool:
        by_file = past.coverage.get(test, {})
        return any(lines & change.lines.get(file, set()) for file, lines in by_file.items())

    return {t for t in change.tests if t not in past.seconds or ran_a_change(t)}


def _caught(chosen: Collection[str], truth: Truth) -> float:
    return sum(not bug.catchers.isdisjoint(chosen) for bug in truth.bugs) / len(truth.bugs)


def compare(
    testmon: set[str], past: Past, change: Change, truth: Truth, changed_files: Iterable[str]
) -> Row:
    """Both choices, among the tests the dataset offers for this commit."""
    testmon = testmon & set(change.tests)
    coverage = chosen_by_coverage(past, change)
    either = testmon | coverage
    only = testmon - coverage
    modules = tuple(module_name(f) for f in changed_files if f.endswith(".py"))
    in_changed = [t for t in only if any(t.startswith((f"{m}::", f"{m}.")) for m in modules)]
    total = sum(truth.seconds.values())
    return {
        "sha": change.sha,
        "position": change.position,
        "tests": len(change.tests),
        "testmon": len(testmon),
        "coverage": len(coverage),
        "both": len(testmon & coverage),
        "jaccard": len(testmon & coverage) / len(either) if either else 1.0,
        "only_testmon": len(only),
        "only_testmon_in_changed_test_files": len(in_changed),
        "testmon_time": sum(truth.seconds[t] for t in testmon) / total,
        "coverage_time": sum(truth.seconds[t] for t in coverage) / total,
        "testmon_caught": _caught(testmon, truth),
        "coverage_caught": _caught(coverage, truth),
    }


def runnable(step: Step, skipped: Collection[str]) -> Step:
    """The commit without the tests that this machine skips."""
    bugs = (replace(b, catchers=b.catchers.difference(skipped)) for b in step.truth.bugs)
    return replace(
        step,
        change=replace(step.change, tests=tuple(t for t in step.change.tests if t not in skipped)),
        truth=replace(
            step.truth,
            seconds={t: s for t, s in step.truth.seconds.items() if t not in skipped},
            bugs=tuple(b for b in bugs if b.catchers),
        ),
    )


def check_on_branch(clone: Path, branch: str, sha: str) -> None:
    """GitHub also serves commits that exist only in forks; running one would run its code."""
    git(clone, "merge-base", "--is-ancestor", sha, f"origin/{branch}")


def without_secrets(env: Mapping[str, str]) -> dict[str, str]:
    return {k: v for k, v in env.items() if not re.search("TOKEN|SECRET|PASSWORD|KEY", k.upper())}


def why_unusable(run: SuiteRun, known: Collection[str] = ()) -> str | None:
    """Why a run says nothing about testmon; with `known`, those tests must have run."""
    seen = f"{run.status}, exit code {run.exit_code}: {run.output_tail[-300:]}"
    if run.status != "ok" or run.exit_code not in (0, 1, 5):  # 5: no test to run
        return seen
    if any(r.outcome == "error" for r in run.results.values()):
        return f"error outside a test, {seen}"
    ran = sum(t in run.results for t in known)
    if ran < 0.9 * len(known):
        return f"only {ran} of {len(known)} known tests ran, {seen}"
    return None


def run_testmon(
    clone: Path,
    cfg: RepoConfig,
    sha: str,
    slot: Path,
    workers: int,
    known: Collection[str],
) -> tuple[set[str], set[str], str | None]:
    """The tests testmon runs on a commit after a full run on the one before it.

    Then the tests that were skipped in either run, and why there is no answer, if so.
    """
    check_on_branch(clone, cfg.branch, sha)
    when = datetime.fromisoformat(git(clone, "show", "-s", "--format=%cI", sha).strip())
    tree = worktree(clone, slot / "tree", sha)
    env = prepare(tree, cfg, when, slot / "venv")
    python = env.python_exe
    if python is None:
        return set(), set(), "no environment"
    install = ["uv", "pip", "install", "-q", "--python", str(python), TESTMON]
    install += ["--exclude-newer", NEWEST_PACKAGE]
    install += [XDIST] if workers else []
    added = subprocess.run(install, capture_output=True, text=True)
    if added.returncode:
        return set(), set(), f"testmon not installed: {added.stderr.strip()[-300:]}"

    data = slot / "testmondata"
    for old in slot.glob("testmondata*"):
        old.unlink()
    variables = without_secrets(suite_env(cfg, tree, env.pythonpath))
    variables["TESTMON_DATAFILE"] = str(data)

    # Without the second option testmon runs everything as soon as the project's own settings
    # contain `-m`, as click's do.
    options = ["--testmon", "--testmon-forceselect", *(["-n", str(workers)] if workers else [])]

    def run() -> SuiteRun:
        junit = slot / "junit.xml"
        return run_suite(python, cfg, tree, junit, extra_args=options, env=variables)

    # Not `worktree`: it would delete files an editable install has put into the tree.
    git(tree, "checkout", "-q", "--force", "--detach", f"{sha}^1")
    recorded = run()
    if why := why_unusable(recorded, known):
        return set(), set(), f"recording failed: {why}"
    git(tree, "checkout", "-q", "--force", "--detach", sha)
    chosen = run()
    if why := why_unusable(chosen):
        return set(), set(), f"choosing failed: {why}"
    results = [*recorded.results.items(), *chosen.results.items()]
    skipped = {test for test, result in results if result.outcome == "skipped"}
    return set(chosen.results), skipped, None


def summary_table(rows: Sequence[Mapping[str, Any]]) -> str:
    """Means over the commits that ran, per repo."""
    lines = [
        "| Repo | Commits | Same choice (Jaccard) | Tests chosen: testmon | coverage"
        " | Test time: testmon | coverage | Bugs caught: testmon | coverage |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for repo in dict.fromkeys(r["repo"] for r in rows):
        own = [r for r in rows if r["repo"] == repo]
        ran = [r for r in own if not r["error"]]
        cells = [repo, f"{len(ran)} of {len(own)}"]
        if ran:
            shares = [
                [r["jaccard"] for r in ran],
                *([r[k] / r["tests"] for r in ran] for k in ("testmon", "coverage")),
                *([r[f"{k}_time"] for r in ran] for k in ("testmon", "coverage")),
                *([r[f"{k}_caught"] for r in ran] for k in ("testmon", "coverage")),
            ]
            cells += [f"{sum(s) / len(s):.0%}" for s in shares]
        else:
            cells += ["-"] * 7
        lines.append(f"| {' | '.join(cells)} |")
    return "\n".join(lines)


def compare_repo(
    dataset: Path, name: str, commits: int, work: Path, out: Path, workers: int
) -> list[Row]:
    cfg = load_config(name)
    clone = ensure_clone(cfg.url, work.resolve() / "clones" / cfg.name)
    file = out / f"testmon-{cfg.name}.json"
    rows: list[Row] = json.loads(file.read_text("utf-8")) if file.exists() else []
    done = {r["sha"] for r in rows}
    steps: list[Step] = sample_evenly(
        [s for s in replay(dataset, cfg, clone) if s.past.seconds], commits
    )
    slot = work.resolve() / "testmon" / cfg.name
    slot.mkdir(parents=True, exist_ok=True)
    out.mkdir(parents=True, exist_ok=True)
    for step in steps:
        sha = step.change.sha
        if sha in done:
            continue
        known = [t for t in step.change.tests if t in step.past.seconds]
        tests, skipped, error = run_testmon(clone, cfg, sha, slot, workers, known)
        raw = {"error": error, "chosen": sorted(tests), "skipped": sorted(skipped)}
        (slot / f"choice-{sha[:10]}.json").write_text(json.dumps(raw), encoding="utf-8")
        step = runnable(step, skipped)
        if error is None and not step.truth.bugs:
            error = "every bug needs a test that is skipped here"
        row: Row = {"repo": cfg.name, "sha": sha, "position": step.change.position, "error": error}
        if error is None:
            changed = git(clone, "diff", "--name-only", f"{sha}^1", sha).splitlines()
            row |= compare(tests, step.past, step.change, step.truth, changed)
            row["skipped"] = len(skipped)
        rows.append(row)
        file.write_text(json.dumps(rows, indent=1) + "\n", encoding="utf-8", newline="\n")
        print(cfg.name, sha[:10], error or f"overlap {row['jaccard']:.0%}", flush=True)
    return rows


def main() -> None:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("dataset", type=Path)
    parser.add_argument("--repo", action="append", required=True)
    parser.add_argument("--commits", type=int, default=15)
    parser.add_argument("--workers", type=int, default=0, help="run the tests in parallel")
    parser.add_argument("--work", type=Path, default=Path(".work"))
    parser.add_argument("--out", type=Path, default=Path("data/backtest"))
    args = parser.parse_args()
    rows: list[Row] = []
    for name in args.repo:
        rows += compare_repo(args.dataset, name, args.commits, args.work, args.out, args.workers)
    print(summary_table(rows))


if __name__ == "__main__":
    main()
