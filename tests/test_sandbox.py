"""Code written by a model runs in a container without network, secrets or the owner's rights."""

import os
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path

import pytest

from ctm.config import RepoConfig
from ctm.runner import run_suite
from ctm.sandbox import IMAGE, in_container


def words(tmp_path: Path) -> list[str]:
    tree, venv = tmp_path / "tree", tmp_path / "venv"
    wrap = in_container(tmp_path, tree, venv, Path("/pythons"), {"PYTHONPATH": "/x"}, 30)
    return wrap(["python", "-m", "pytest"])


def test_the_container_has_no_network_and_no_rights(tmp_path: Path) -> None:
    cmd = words(tmp_path)
    joined = " ".join(cmd)
    for limit in (
        "--network none",
        "--read-only",
        "--cap-drop ALL",
        "--security-opt no-new-privileges",
        "--pids-limit",
        "--memory",
        "--ulimit fsize=",
        "--log-driver none",
        "--user",
    ):
        assert limit in joined
    assert "@sha256:" in IMAGE  # a tag can be moved to another image
    assert cmd[cmd.index(IMAGE) + 1 :][-3:] == ["python", "-m", "pytest"]


def test_only_the_work_folder_can_be_written(tmp_path: Path) -> None:
    cmd = words(tmp_path)
    mounts = [cmd[i + 1] for i, word in enumerate(cmd) if word == "--volume"]
    assert [m for m in mounts if not m.endswith(":ro")] == [f"{tmp_path}:{tmp_path}"]
    assert f"{tmp_path / 'venv'}:{tmp_path / 'venv'}:ro" in mounts


def test_it_starts_in_the_work_tree(tmp_path: Path) -> None:
    # The test folders are given relative to it: one folder up, pytest finds no tests.
    cmd = words(tmp_path)
    assert cmd[cmd.index("--workdir") + 1] == str(tmp_path / "tree")


def test_only_named_variables_get_in(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LLM_API_KEY", "secret-value")
    cmd = words(tmp_path)
    given = [cmd[i + 1] for i, word in enumerate(cmd) if word == "--env"]
    assert "PYTHONPATH=/x" in given
    assert "secret-value" not in " ".join(cmd)
    assert not any("LLM_API_KEY" in g for g in given)


def test_the_time_limit_also_holds_inside(tmp_path: Path) -> None:
    # Killing the docker command on the outside leaves the container running.
    cmd = words(tmp_path)
    assert cmd[cmd.index(IMAGE) + 1 :][:3] == ["timeout", "--signal=KILL", "30"]


@pytest.mark.skipif(os.name == "nt", reason="needs sh and tail")
def test_only_the_end_of_the_output_comes_out(tmp_path: Path) -> None:
    code = "import sys; print('x' * 200_000, flush=True); print('end', file=sys.stderr)"
    cmd = in_container(tmp_path, tmp_path, tmp_path, tmp_path, {}, 30)([sys.executable, "-c", code])
    inside = cmd[cmd.index(IMAGE) + 1 :]
    done = subprocess.run(inside, capture_output=True, text=True, check=True)
    assert len(done.stdout) == 100_000 and done.stdout.endswith("end\n")


def test_a_suite_runs_through_the_wrapper(tmp_path: Path) -> None:
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_a.py").write_text("def test_a():\n    assert True\n")
    seen: list[list[str]] = []

    def wrap(cmd: Sequence[str]) -> list[str]:
        seen.append(list(cmd))
        return list(cmd)

    cfg = RepoConfig(name="x", url="u")
    run = run_suite(Path(sys.executable), cfg, tmp_path, tmp_path / "junit.xml", wrap=wrap)
    assert run.count("passed") == 1
    assert len(seen) == 1 and "pytest" in seen[0]
