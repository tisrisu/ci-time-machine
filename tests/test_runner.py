import sys
from pathlib import Path

import pytest

from ctm.config import RepoConfig
from ctm.runner import (
    Baseline,
    SuiteRun,
    TestResult,
    parse_junit,
    pytest_command,
    run_suite,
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
    assert cmd[:3] == ["py", "-m", "pytest"]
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


def test_run_suite_timeout(tmp_path: Path) -> None:
    write_suite(tmp_path, "import time\n\ndef test_slow():\n    time.sleep(30)\n")
    cfg = RepoConfig(name="x", url="u", timeout=3)
    run = run_suite(Path(sys.executable), cfg, tmp_path, tmp_path / "j.xml")
    assert run.status == "timeout" and run.results == {}


def test_run_suite_no_report(tmp_path: Path) -> None:
    cfg = RepoConfig(name="x", url="u")
    run = run_suite(Path(sys.executable), cfg, tmp_path, tmp_path / "j.xml", extra_args=["--bad"])
    assert run.status == "no-report" and "--bad" in run.output_tail
