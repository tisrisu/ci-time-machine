"""Does an old commit's suite give the same results in the container without network?

    uv run python scripts/check_sandbox.py <repo> <sha>

Linux with Docker only. Fails if the container can reach the network or runs no tests.
"""

import subprocess
import sys
from dataclasses import replace
from pathlib import Path

from ctm.config import load_config
from ctm.envs import prepare
from ctm.history import check_hash, ensure_clone, worktree
from ctm.runner import SuiteRun, run_suite
from ctm.sandbox import in_container
from ctm.screen import commit_by_sha

CONNECT = "import socket; socket.create_connection(('1.1.1.1', 443), 5)"


def describe(name: str, run: SuiteRun) -> str:
    counts = ", ".join(f"{run.count(o)} {o}" for o in ("passed", "failed", "error", "skipped"))
    return f"{name}: {run.status}, {counts}, {run.wall_seconds:.0f} s"


def main(repo: str, sha: str) -> int:
    work = Path(".work").resolve()
    cfg = load_config(repo)
    clone = ensure_clone(cfg.url, work / "clones" / cfg.name)
    slot = work / "sandbox" / cfg.name
    commit = commit_by_sha(clone, check_hash(sha))
    tree = worktree(clone, slot / "tree", commit.sha)
    env = prepare(tree, cfg, commit.time, slot / "venv")
    if env.python_exe is None:
        print("the environment could not be built")
        return 1
    pythons = env.python_exe.resolve().parents[2]
    known = {**cfg.env, "PYTHONHASHSEED": "0", "PYTHONDONTWRITEBYTECODE": "1"}
    if env.pythonpath is not None:
        known["PYTHONPATH"] = str(tree / env.pythonpath)
    wrap = in_container(slot, tree, slot / "venv", pythons, known, cfg.timeout)

    exe = str(env.python_exe)
    works = subprocess.run(wrap([exe, "-c", "print('python works')"]), text=True).returncode == 0
    probe = subprocess.run(wrap([exe, "-c", CONNECT]), capture_output=True, text=True)
    blocked = works and probe.returncode != 0 and "Network is unreachable" in probe.stderr
    print(
        "network blocked" if blocked else f"NOT blocked: {probe.returncode} {probe.stderr[-300:]}"
    )

    junit = slot / "junit.xml"
    outside = run_suite(env.python_exe, cfg, tree, junit, env.pythonpath)
    worktree(clone, tree, commit.sha)
    slower = replace(cfg, timeout=cfg.timeout + 30)  # the limit inside should strike first
    inside = run_suite(env.python_exe, slower, tree, junit, env.pythonpath, wrap=wrap)
    print(describe("outside", outside))
    print(describe("inside", inside))
    if not inside.count("passed"):
        print(inside.output_tail)
    before = {t: r.outcome for t, r in outside.results.items()}
    after = {t: r.outcome for t, r in inside.results.items()}
    other = sorted(t for t in before.keys() | after.keys() if before.get(t) != after.get(t))
    print(f"{len(other)} tests with another result")
    for test in other[:20]:
        print(f"  {test}: {before.get(test)} -> {after.get(test)}")
    return 0 if blocked and inside.count("passed") else 1


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:]))
