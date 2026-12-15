import json
import subprocess
from pathlib import Path

import pytest
from typer.testing import CliRunner

from ctm import __version__
from ctm.cli import app
from ctm.config import RepoConfig
from ctm.history import Commit


def test_version() -> None:
    result = CliRunner().invoke(app, ["--version"])
    assert result.exit_code == 0
    assert result.output.strip() == f"ctm {__version__}"


def test_no_args_shows_help() -> None:
    result = CliRunner().invoke(app, [])
    assert "Usage" in result.output


def test_screen_report(tmp_path: Path) -> None:
    out = tmp_path / "r.jsonl"
    rows = [
        {"repo": "r", "commit": "a", "time": "2024-01-01T00:00:00+00:00", "install_ok": False},
    ]
    out.write_text("\n".join(json.dumps(r) for r in rows) + "\n")
    result = CliRunner().invoke(app, ["screen-report", str(out)])
    assert result.exit_code == 0, result.output
    assert "| r | 1 | 2024-01-01 to 2024-01-01 | 0% |" in result.output


def test_screen_command(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Clone, sample and report; the expensive per-commit work is replaced."""
    src = tmp_path / "src"
    src.mkdir()
    for args in (
        ["init", "-q", "-b", "main"],
        ["config", "user.email", "t@example.com"],
        ["config", "user.name", "t"],
    ):
        subprocess.run(["git", *args], cwd=src, check=True)
    for i in range(5):
        (src / "f.txt").write_text(str(i))
        subprocess.run(["git", "add", "."], cwd=src, check=True)
        subprocess.run(["git", "commit", "-qm", f"c{i}"], cwd=src, check=True)
    cfg = tmp_path / "src.toml"
    cfg.write_text(f'name = "src"\nurl = "{src.as_posix()}"\n')
    seen: list[list[str]] = []

    def fake_run_screen(
        clone: Path,
        config: RepoConfig,
        commits: list[Commit],
        out: Path,
        work: Path,
        workers: int,
        echo: object,
    ) -> list[dict[str, object]]:
        seen.append([c.sha for c in commits])
        return [
            {"repo": "src", "commit": c.sha, "time": c.time.isoformat(), "install_ok": True}
            for c in commits
        ]

    monkeypatch.setattr("ctm.cli.run_screen", fake_run_screen)
    work = tmp_path / "work"
    result = CliRunner().invoke(
        app, ["screen", str(cfg), "--sample", "2", "--work", str(work), "--out", "o.jsonl"]
    )
    assert result.exit_code == 0, result.output
    assert len(seen[0]) == 2 and "| src | 2 |" in result.output
    first = seen[0][0]
    result = CliRunner().invoke(
        app, ["screen", str(cfg), "--commits", first[:10], "--work", str(work)]
    )
    assert result.exit_code == 0, result.output
    assert seen[1] == [first]
