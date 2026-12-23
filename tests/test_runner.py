import subprocess
import sys
import time
from pathlib import Path

import pytest

from ctm.config import RepoConfig
from ctm.history import worktree
from ctm.runner import (
    Baseline,
    SuiteRun,
    TestResult,
    parse_junit,
    pytest_command,
    run_suite,
    run_tree,
    suite_env,
)

FIXTURE = Path(__file__).parent / "fixtures" / "junit.xml"


def test_parse_junit_outcomes() -> None:
    r = parse_junit(FIXTURE)
    assert {k: v.outcome for k, v in r.items()} == {
        "tests.test_a::test_pass": "passed",
        "tests.test_a::test_fail": "failed",
        "tests.test_a::test_skip": "skipped",
        "tests.test_a::test_xfail": "skipped",
        "tests.test_a::test_param[1-x]": "passed",
        "tests.test_b::test_teardown": "error",
        "tests.test_c::test_xpass_strict": "failed",
    }
    assert r["tests.test_b::test_teardown"].seconds == pytest.approx(0.45)


def test_suite_run_numbers() -> None:
    run = SuiteRun("ok", 1, 2.0, parse_junit(FIXTURE))
    assert run.count("passed") == 2
    assert run.test_seconds == pytest.approx(1.08)
    assert run.overhead_seconds == pytest.approx(0.92)
    assert run.failing() == {
        "tests.test_a::test_fail",
        "tests.test_b::test_teardown",
        "tests.test_c::test_xpass_strict",
    }
    assert SuiteRun("ok", 0, 0.5, {"t": TestResult("passed", 1.0)}).overhead_seconds == 0.0


def make_run(**outcomes: str) -> SuiteRun:
    return SuiteRun("ok", 0, 1.0, {k: TestResult(v, 0.1) for k, v in outcomes.items()})


def test_baseline_flaky_and_failing() -> None:
    b = Baseline(
        make_run(a="passed", b="failed", c="failed", d="passed", e="skipped"),
        make_run(a="passed", b="passed", c="failed", e="skipped", f="passed"),
    )
    assert b.ok
    assert b.flaky() == {"b"}
    assert b.unstable() == {"d", "f"}
    assert b.catchers() == {"a"}
    assert b.failing() == {"c"}
    assert b.pass_ratio() == pytest.approx(1 / 3)  # a, out of a, b and c


def test_baseline_not_ok_on_timeout() -> None:
    assert not Baseline(make_run(a="passed"), SuiteRun("timeout", None, 9.0)).ok
    assert Baseline(make_run(), make_run()).pass_ratio() == 0.0


def test_pytest_command(tmp_path: Path) -> None:
    (tmp_path / "tests").mkdir()
    cfg = RepoConfig(
        name="x", url="u", test_dirs=("tests", "missing"), pytest_args=("-x",), deselect=("t::a",)
    )
    cmd = pytest_command(Path("py"), cfg, tmp_path, tmp_path / "j.xml")
    i = cmd.index("py")
    assert cmd[i : i + 3] == ["py", "-m", "pytest"]
    assert "no:randomly" in cmd and "no:cacheprovider" in cmd
    assert cmd[-4:] == ["-x", "--deselect", "t::a", "tests"]


def test_suite_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("VIRTUAL_ENV", "x")
    monkeypatch.setenv("PYTHONPATH", "stale")
    cfg = RepoConfig(name="x", url="u", env={"A": "1"})
    env = suite_env(cfg, tmp_path, "src")
    assert env["A"] == "1" and env["PYTHONHASHSEED"] == "0"
    assert env["PYTHONPATH"] == str(tmp_path / "src")
    assert "VIRTUAL_ENV" not in env
    assert "PYTHONPATH" not in suite_env(cfg, tmp_path, None)


def write_suite(root: Path, body: str) -> None:
    (root / "tests").mkdir()
    (root / "tests" / "test_s.py").write_text(body)


def test_run_suite_real(tmp_path: Path) -> None:
    write_suite(tmp_path, "def test_ok():\n    pass\n\ndef test_bad():\n    assert False\n")
    cfg = RepoConfig(name="x", url="u")
    run = run_suite(Path(sys.executable), cfg, tmp_path, tmp_path / "j.xml")
    assert run.status == "ok" and run.exit_code == 1
    assert {k.split("::")[1]: v.outcome for k, v in run.results.items()} == {
        "test_ok": "passed",
        "test_bad": "failed",
    }
    assert not (tmp_path / ".pytest_cache").exists()


def test_pytest_settings_above_the_work_tree_are_ignored(tmp_path: Path) -> None:
    """A project without pytest settings once took this repo's, and its ids and paths with it."""
    repo = tmp_path / "repo"
    repo.mkdir()
    write_suite(repo, "def test_ok():\n    pass\n")
    who = ["-c", "user.name=t", "-c", "user.email=t@example.com"]
    for args in (["init", "-q"], ["add", "."], [*who, "commit", "-qm", "one"]):
        subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)
    (tmp_path / "pyproject.toml").write_text(
        '[tool.pytest.ini_options]\naddopts = "--not-an-option"\n'
    )
    tree = worktree(repo, tmp_path / "work" / "b0" / "tree", "HEAD")
    run = run_suite(Path(sys.executable), RepoConfig(name="x", url="u"), tree, tmp_path / "j.xml")
    assert run.status == "ok"
    assert list(run.results) == ["tests.test_s::test_ok"]


def test_run_suite_timeout(tmp_path: Path) -> None:
    write_suite(tmp_path, "import time\n\ndef test_slow():\n    time.sleep(30)\n")
    cfg = RepoConfig(name="x", url="u", timeout=3)
    run = run_suite(Path(sys.executable), cfg, tmp_path, tmp_path / "j.xml")
    assert run.status == "timeout" and run.results == {}


def test_run_suite_no_report(tmp_path: Path) -> None:
    cfg = RepoConfig(name="x", url="u")
    run = run_suite(Path(sys.executable), cfg, tmp_path, tmp_path / "j.xml", extra_args=["--bad"])
    assert run.status == "no-report" and "--bad" in run.output_tail


def test_run_suite_report_cut_off(tmp_path: Path) -> None:
    """pytest ran out of memory while it wrote the report, and the whole shard stopped."""
    write_suite(tmp_path, "def test_ok():\n    pass\n")
    (tmp_path / "conftest.py").write_text(
        "from pathlib import Path\n"
        "def pytest_unconfigure(config):\n"
        '    Path(config.option.xmlpath).write_text(\'<?xml version="1.0" encoding="utf-8"?>\')\n'
    )
    cfg = RepoConfig(name="x", url="u")
    run = run_suite(Path(sys.executable), cfg, tmp_path, tmp_path / "j.xml")
    assert run.status == "no-report" and run.results == {}


@pytest.mark.skipif(sys.platform != "linux", reason="the memory limit is Linux only")
def test_endless_list_fails_its_test_only(tmp_path: Path) -> None:
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_m.py").write_text(
        "from itertools import repeat\n"
        "def test_endless():\n    list(repeat(None))\n"
        "def test_after():\n    pass\n"
    )
    run = run_suite(
        Path(sys.executable), RepoConfig(name="x", url="u"), tmp_path, tmp_path / "j.xml"
    )
    assert run.status == "ok"
    assert (run.count("failed"), run.count("passed")) == (1, 1)


def test_run_tree_kills_grandchildren_on_timeout() -> None:
    # The child's own child holds the output pipes, as the real interpreter does under
    # a Windows venv launcher; a plain subprocess.run would wait the full 60 s for it.
    child = "import time; time.sleep(60)"
    parent = f"import subprocess, sys; subprocess.run([sys.executable, '-c', {child!r}])"
    t0 = time.perf_counter()
    with pytest.raises(subprocess.TimeoutExpired):
        run_tree([sys.executable, "-c", parent], cwd=Path.cwd(), env=None, timeout=2)
    assert time.perf_counter() - t0 < 20


def test_run_tree_does_not_wait_for_orphans() -> None:
    # The middle process exits at once, so its child is an orphan that `taskkill /T`
    # cannot find; it inherits the output handles and lives for 60 s.
    grand = "import time; time.sleep(60)"
    mid = f"import subprocess, sys; subprocess.Popen([sys.executable, '-c', {grand!r}])"
    top = "import subprocess, sys, time; "
    top += f"subprocess.run([sys.executable, '-c', {mid!r}]); time.sleep(60)"
    t0 = time.perf_counter()
    with pytest.raises(subprocess.TimeoutExpired):
        run_tree([sys.executable, "-c", top], cwd=Path.cwd(), env=None, timeout=3)
    assert time.perf_counter() - t0 < 20


def test_run_tree_returns_output() -> None:
    proc = run_tree([sys.executable, "-c", "print('hi')"], cwd=Path.cwd(), env=None, timeout=30)
    assert (proc.returncode, proc.stdout.strip()) == (0, "hi")
