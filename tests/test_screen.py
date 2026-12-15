import os
import subprocess
from pathlib import Path
from typing import Any

import pytest

from ctm.config import RepoConfig
from ctm.history import first_parent_commits
from ctm.screen import Record, healthy, read_records, report, run_screen, summarize


def rec(day: str, tests: int = 100, ok: bool = True, ratio: float = 1.0, **extra: Any) -> Record:
    return {
        "repo": "r",
        "commit": day,
        "time": f"{day}T12:00:00+00:00",
        "install_ok": ok,
        "baseline_ok": ok,
        "tests": tests,
        "pass_ratio": ratio,
        "wall_seconds": 10.0,
        "overhead_seconds": 2.0,
        "strategy": "editable" if ok else None,
        "python": "3.12" if ok else None,
        "flaky": [],
        **extra,
    }


def test_healthy_rules() -> None:
    records = [
        rec("2024-01-01"),
        rec("2024-02-01", ratio=0.9),  # too many failures
        rec("2024-03-01", tests=5),  # collection mostly broken: far below neighbours
        rec("2024-04-01", ok=False),
        rec("2024-05-01", tests=110),
        rec("2024-06-01", tests=200),  # growth is fine
    ]
    assert healthy(list(reversed(records))) == [True, False, False, False, True, True]


def test_summarize_and_report() -> None:
    records = [
        rec("2024-01-01"),
        rec("2024-06-01", ok=False),
        rec("2025-06-01", flaky=["t"]),
        rec("2026-01-01"),
    ]
    s = summarize(records)
    assert (s.commits, s.install_rate, s.healthy_rate) == (4, 0.75, 0.75)
    assert s.earliest_year_healthy_rate == 0.5
    assert (s.median_tests, s.median_wall_seconds, s.median_overhead_seconds) == (100, 10, 2)
    assert s.flaky_commits == 1 and s.strategies == {"editable": 3} and s.pythons == {"3.12": 3}
    assert (s.first, s.last) == ("2024-01-01", "2026-01-01")
    table = report([s])
    assert "| r | 4 | 2024-01-01 to 2026-01-01 | 75% | 75% | 50% | 100 |" in table
    assert summarize([]).commits == 0


def test_read_records_missing(tmp_path: Path) -> None:
    assert read_records(tmp_path / "none.jsonl") == []


def git(repo: Path, *args: str, when: str = "2025-06-01T12:00:00+00:00") -> None:
    env = {**os.environ, "GIT_AUTHOR_DATE": when, "GIT_COMMITTER_DATE": when}
    subprocess.run(["git", *args], cwd=repo, env=env, check=True, capture_output=True)


@pytest.mark.network
def test_screen_end_to_end(tmp_path: Path) -> None:
    """A tiny project screened for real: uv builds the environment, pytest runs twice."""
    repo = tmp_path / "proj"
    (repo / "src" / "tiny").mkdir(parents=True)
    (repo / "tests").mkdir()
    (repo / "pyproject.toml").write_text(
        '[project]\nname = "tiny"\nversion = "0"\nrequires-python = ">=3.9"\n'
        '[build-system]\nrequires = ["setuptools>=61"]\nbuild-backend = "setuptools.build_meta"\n'
    )
    (repo / "src" / "tiny" / "__init__.py").write_text("def add(a, b):\n    return a + b\n")
    (repo / "tests" / "test_tiny.py").write_text(
        "from tiny import add\n\n\ndef test_add():\n    assert add(1, 2) == 3\n"
    )
    git(repo, "init", "-q", "-b", "main")
    git(repo, "config", "user.email", "t@example.com")
    git(repo, "config", "user.name", "t")
    git(repo, "commit", "-q", "--allow-empty", "-m", "root")
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "add tiny", when="2025-06-02T12:00:00+00:00")

    cfg = RepoConfig(name="tiny", url=str(repo))
    commits = first_parent_commits(repo, "main")
    out = tmp_path / "out.jsonl"
    records = run_screen(repo, cfg, commits, out, tmp_path / "work", 1, lambda _: None)

    [r] = records
    assert r["install_ok"], r["attempts"]
    assert r["python"] == "3.13" and r["strategy"] == "editable"
    assert (r["tests"], r["passed"], r["pass_ratio"], r["flaky"]) == (1, 1, 1.0, [])
    # resuming skips finished commits
    assert run_screen(repo, cfg, commits, out, tmp_path / "work", 1, lambda _: None) == records
