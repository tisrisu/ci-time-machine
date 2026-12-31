"""Run a project's pytest suite and read back what happened to each test."""

import os
import signal
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from ctm.config import RepoConfig

# Per test process. Three commits at once must fit a 16 GB runner: a mutant that built an
# endless list used up all memory, and the machine died with the whole shard's work.
# It limits data, not address space: networkx's threads reserve over 4 GB and use 0.5.
MEMORY_LIMIT = 4 * 1024**3
MAX_REPORT = 100_000_000  # bytes

# Worst outcome wins when one test id appears more than once (e.g. a teardown error).
_RANK = {"passed": 0, "skipped": 1, "failed": 2, "error": 3}


@dataclass(frozen=True)
class TestResult:
    __test__ = False  # not a pytest test class

    outcome: str  # passed, failed, error or skipped (xfail counts as skipped)
    seconds: float


@dataclass
class SuiteRun:
    status: str  # ok, timeout or no-report
    exit_code: int | None
    wall_seconds: float
    results: dict[str, TestResult] = field(default_factory=dict[str, TestResult])
    output_tail: str = ""

    def count(self, outcome: str) -> int:
        return sum(1 for r in self.results.values() if r.outcome == outcome)

    @property
    def test_seconds(self) -> float:
        return sum(r.seconds for r in self.results.values())

    @property
    def overhead_seconds(self) -> float:
        """Interpreter start, collection and session fixtures: time no test is charged for."""
        return max(0.0, self.wall_seconds - self.test_seconds)

    def failing(self) -> set[str]:
        return {t for t, r in self.results.items() if r.outcome in ("failed", "error")}


def parse_junit(path: Path) -> dict[str, TestResult]:
    # Tests can change the report of their own run. `run_suite` checks size and kind first.
    results: dict[str, TestResult] = {}
    for case in ET.parse(path).getroot().iter("testcase"):
        test_id = f"{case.get('classname', '')}::{case.get('name', '')}"
        if case.find("error") is not None:
            outcome = "error"
        elif case.find("failure") is not None:
            outcome = "failed"
        elif case.find("skipped") is not None:
            outcome = "skipped"
        else:
            outcome = "passed"
        seconds = float(case.get("time") or 0.0)
        old = results.get(test_id)
        if old is not None:
            if _RANK[old.outcome] > _RANK[outcome]:
                outcome = old.outcome
            seconds += old.seconds
        results[test_id] = TestResult(outcome, seconds)
    return results


def pytest_command(python: Path, cfg: RepoConfig, workdir: Path, junit: Path) -> list[str]:
    # shortcut: no limit outside Linux, add one if big builds ever run elsewhere
    cmd: list[str] = ["prlimit", f"--data={MEMORY_LIMIT}"] if sys.platform == "linux" else []
    cmd += [str(python), "-m", "pytest", "-q", "-p", "no:cacheprovider", "-p", "no:randomly"]
    # Formatting thousands of tracebacks made mutants that break everything time out.
    # Test ids are relative to the root: the project, wherever its work tree lies.
    cmd += ["--tb=no", f"--rootdir={workdir}", f"--junitxml={junit}", *cfg.pytest_args]
    for test in cfg.deselect:
        cmd += ["--deselect", test]
    cmd += [d for d in cfg.test_dirs if (workdir / d).exists()]
    return cmd


def suite_env(cfg: RepoConfig, workdir: Path, pythonpath: str | None) -> dict[str, str]:
    env = {**os.environ, **cfg.env, "PYTHONHASHSEED": "0", "PYTHONDONTWRITEBYTECODE": "1"}
    env.pop("VIRTUAL_ENV", None)
    if pythonpath is not None:
        env["PYTHONPATH"] = str(workdir / pythonpath)
    else:
        env.pop("PYTHONPATH", None)
    return env


def _kill_tree(proc: subprocess.Popen[bytes]) -> None:
    if os.name == "nt":
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True)
    else:
        os.killpg(proc.pid, signal.SIGKILL)
    proc.kill()


def run_tree(
    cmd: Sequence[str], cwd: Path, env: Mapping[str, str] | None, timeout: float
) -> subprocess.CompletedProcess[str]:
    """`subprocess.run` with captured text output that kills the whole process tree on timeout.

    On Windows a venv's python.exe is a launcher that starts the real interpreter as a
    child, and tests start processes of their own. Anything left alive that holds an
    output pipe makes the call wait for it: a mutant with a 30 s timeout once ran for
    4.3 hours. So the tree is killed, and output goes to files, not pipes, because
    `taskkill /T` misses orphans whose parent has already exited.
    """
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
        proc = subprocess.Popen(
            list(cmd),
            cwd=cwd,
            env=dict(env) if env is not None else None,
            stdout=out,
            stderr=err,
            start_new_session=os.name != "nt",  # own process group, for killpg
        )
        try:
            proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            _kill_tree(proc)
            proc.wait()
            raise
        texts: list[str] = []
        for fh in (out, err):
            fh.seek(0)
            texts.append(fh.read().decode("utf-8", errors="replace"))
    return subprocess.CompletedProcess(list(cmd), proc.returncode, texts[0], texts[1])


def run_suite(
    python: Path,
    cfg: RepoConfig,
    workdir: Path,
    junit: Path,
    pythonpath: str | None = None,
    extra_args: Sequence[str] = (),
    env: Mapping[str, str] | None = None,
    wrap: Callable[[Sequence[str]], list[str]] = list,
) -> SuiteRun:
    """`wrap` can put the command inside another one, such as a container."""
    junit.unlink(missing_ok=True)
    cmd = wrap(pytest_command(python, cfg, workdir, junit) + list(extra_args))
    t0 = time.perf_counter()
    try:
        proc = run_tree(
            cmd,
            workdir,
            env if env is not None else suite_env(cfg, workdir, pythonpath),
            cfg.timeout,
        )
    except subprocess.TimeoutExpired:
        return SuiteRun("timeout", None, time.perf_counter() - t0)
    wall = time.perf_counter() - t0
    tail = (proc.stdout + proc.stderr)[-2000:]
    try:
        # Not a pipe, which would block, or a link to something else.
        usable = junit.is_file() and not junit.is_symlink() and junit.stat().st_size <= MAX_REPORT
        results = parse_junit(junit) if usable else None
    except (ET.ParseError, ValueError, LookupError, OSError):
        results = None  # e.g. pytest died at the memory limit while it wrote the report
    if results is None:
        return SuiteRun("no-report", proc.returncode, wall, output_tail=tail)
    return SuiteRun("ok", proc.returncode, wall, results, tail)


@dataclass
class Baseline:
    """Two clean runs of the same commit."""

    first: SuiteRun
    second: SuiteRun

    @property
    def ok(self) -> bool:
        return self.first.status == "ok" and self.second.status == "ok"

    def flaky(self) -> set[str]:
        """Tests whose outcome differs between the two runs."""
        a, b = self.first.results, self.second.results
        return {t for t in a.keys() & b.keys() if a[t].outcome != b[t].outcome}

    def unstable(self) -> set[str]:
        """Test ids seen in only one run, e.g. a parameter holding the clock time."""
        return self.first.results.keys() ^ self.second.results.keys()

    def catchers(self) -> set[str]:
        """Tests that may count as catching a mutant: passed in both runs."""
        a, b = self.first.results, self.second.results
        return {t for t in a.keys() & b.keys() if a[t].outcome == b[t].outcome == "passed"}

    def failing(self) -> set[str]:
        """Tests that fail in both runs: broken on the clean commit."""
        return self.first.failing() & self.second.failing()

    def pass_ratio(self) -> float:
        """Share of tests that ran (not skipped) and passed in both runs."""
        a, b = self.first.results, self.second.results
        ran = [t for t in a.keys() & b.keys() if a[t].outcome != "skipped"]
        if not ran:
            return 0.0
        ok = sum(1 for t in ran if a[t].outcome == "passed" and b[t].outcome == "passed")
        return ok / len(ran)
