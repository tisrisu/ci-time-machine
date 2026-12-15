import subprocess
from collections.abc import Sequence
from datetime import UTC, date, datetime
from pathlib import Path

import pytest

from ctm.config import RepoConfig
from ctm.envs import (
    ProjectMeta,
    dependency_groups,
    prepare,
    project_meta,
    python_candidates,
    requirement_files,
    strategies,
    tox_versions,
)

CFG = RepoConfig(name="x", url="u")


@pytest.mark.parametrize(
    ("day", "meta", "expected"),
    [
        (date(2018, 1, 1), ProjectMeta(), ["3.8"]),  # before any Python we can install
        (date(2020, 6, 23), ProjectMeta(), ["3.8"]),
        (date(2021, 3, 1), ProjectMeta(), ["3.8"]),  # 3.9 is not yet 180 days old
        (date(2021, 4, 5), ProjectMeta(), ["3.9", "3.8"]),
        (date(2026, 12, 1), ProjectMeta(), ["3.14", "3.13", "3.12", "3.11", "3.10", "3.9", "3.8"]),
        (date(2024, 6, 1), ProjectMeta(requires_python=">=3.10"), ["3.12", "3.11", "3.10"]),
        (date(2024, 6, 1), ProjectMeta(declared={"3.10", "3.11"}), ["3.11", "3.10"]),
        (
            date(2024, 6, 1),
            ProjectMeta(requires_python=">=3.13"),
            ["3.12", "3.11", "3.10", "3.9", "3.8"],
        ),
        (
            date(2024, 6, 1),
            ProjectMeta(requires_python="nonsense"),
            ["3.12", "3.11", "3.10", "3.9", "3.8"],
        ),
        (date(2024, 6, 1), ProjectMeta(declared={"3.7"}), ["3.12", "3.11", "3.10", "3.9", "3.8"]),
    ],
)
def test_python_candidates(day: date, meta: ProjectMeta, expected: list[str]) -> None:
    assert python_candidates(day, meta) == expected


def test_tox_versions() -> None:
    ini = "[tox]\nenvlist = py3{8,9,10}, py311-lint, pypy3, docs\n  py312\n"
    assert tox_versions(ini) == {"3.8", "3.9", "3.10", "3.11", "3.12"}
    assert tox_versions("not ini [") == set()


def test_project_meta_pyproject(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nrequires-python = ">=3.9"\n'
        'classifiers = ["Programming Language :: Python :: 3.10", "Other :: X"]\n'
    )
    (tmp_path / "tox.ini").write_text("[tox]\nenvlist = py311\n")
    meta = project_meta(tmp_path)
    assert meta.requires_python == ">=3.9"
    assert meta.declared == {"3.10", "3.11"}


def test_project_meta_setup_files(tmp_path: Path) -> None:
    (tmp_path / "setup.cfg").write_text("[options]\npython_requires = >= 3.6\n")
    (tmp_path / "setup.py").write_text(
        'setup(python_requires=">=3.5", classifiers=["Programming Language :: Python :: 3.8"])\n'
    )
    meta = project_meta(tmp_path)
    assert meta.requires_python == ">= 3.6"
    assert meta.declared == {"3.8"}
    (tmp_path / "setup.cfg").unlink()
    assert project_meta(tmp_path).requires_python == ">=3.5"


def test_project_meta_broken_pyproject(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text("[project\n")
    assert project_meta(tmp_path) == ProjectMeta()


def test_requirement_files(tmp_path: Path) -> None:
    (tmp_path / "requirements").mkdir()
    (tmp_path / "requirements" / "tests.txt").write_text("pytest\n")
    (tmp_path / "requirements-dev.txt").write_text("x\n")
    assert requirement_files(tmp_path, CFG) == ["requirements/tests.txt"]
    own = RepoConfig(name="x", url="u", requirement_files=("requirements-dev.txt", "gone.txt"))
    assert requirement_files(tmp_path, own) == ["requirements-dev.txt"]


def test_dependency_groups(tmp_path: Path) -> None:
    assert dependency_groups(tmp_path, CFG) == []
    (tmp_path / "pyproject.toml").write_text(
        '[dependency-groups]\ntest = ["pytest"]\ntests = ["pytest"]\ndev = []\n'
    )
    assert dependency_groups(tmp_path, CFG) == ["tests"]
    own = RepoConfig(name="x", url="u", groups=("dev", "missing"))
    assert dependency_groups(tmp_path, own) == ["dev"]


def test_strategies(tmp_path: Path) -> None:
    (tmp_path / "setup.py").write_text("")
    (tmp_path / "requirements-test.txt").write_text("")
    cfg = RepoConfig(name="x", url="u", extras=("t",), import_root="src")
    got = {s.name: (s.install_args, s.pythonpath) for s in strategies(tmp_path, cfg)}
    common = ["-r", "requirements-test.txt", "pytest"]
    assert got == {
        "editable": (["-e", ".[t]", *common], None),
        "deps-only": (["-r", "setup.py", "--extra", "t", *common], "src"),
        "requirements": (common, "src"),
    }


def test_strategies_metadata_source(tmp_path: Path) -> None:
    (tmp_path / "setup.cfg").write_text("[metadata]\nname = x\n")  # no install_requires
    assert [s.name for s in strategies(tmp_path, CFG)] == ["editable", "requirements"]
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "x"\n')
    deps = [s for s in strategies(tmp_path, CFG) if s.name == "deps-only"]
    assert deps[0].install_args[:2] == ["-r", "pyproject.toml"]


class FakeRun:
    """Records commands; fails the ones whose text contains a listed marker."""

    def __init__(self, fail: Sequence[str]) -> None:
        self.fail = list(fail)
        self.calls: list[list[str]] = []

    def __call__(
        self, cmd: Sequence[str], cwd: Path, env: dict[str, str] | None, timeout: float
    ) -> subprocess.CompletedProcess[str]:
        cmd = list(cmd)
        self.calls.append(cmd)
        text = " ".join(cmd)
        bad = any(marker in text for marker in self.fail)
        return subprocess.CompletedProcess(cmd, 1 if bad else 0, "", "boom" if bad else "")


WHEN = datetime(2020, 6, 23, 17, 0, tzinfo=UTC)


def make_project(tmp_path: Path) -> Path:
    (tmp_path / "setup.py").write_text("")
    return tmp_path


def test_prepare_falls_back_to_deps_only(tmp_path: Path) -> None:
    run = FakeRun(fail=["-e ."])
    env = prepare(make_project(tmp_path), CFG, WHEN, tmp_path / "venv", run)
    assert env.ok and env.strategy == "deps-only" and env.python == "3.8"
    assert env.pythonpath == "src"
    assert [(a.strategy, a.ok) for a in env.attempts] == [("editable", False), ("deps-only", True)]
    install = next(c for c in run.calls if c[:3] == ["uv", "pip", "install"])
    assert "--exclude-newer" in install and WHEN.isoformat() in install
    assert "atomicwrites=2022-07-10T00:00:00Z" in install


def test_prepare_all_fail(tmp_path: Path) -> None:
    run = FakeRun(fail=["pip install"])
    env = prepare(make_project(tmp_path), CFG, WHEN, tmp_path / "venv", run)
    assert not env.ok and len(env.attempts) == 3
    assert all(a.error == "boom" for a in env.attempts)


def test_prepare_collect_failure_moves_on(tmp_path: Path) -> None:
    run = FakeRun(fail=["--collect-only"])
    env = prepare(make_project(tmp_path), CFG, WHEN, tmp_path / "venv", run)
    assert not env.ok and [a.strategy for a in env.attempts] == [
        "editable",
        "deps-only",
        "requirements",
    ]


def test_prepare_tries_second_python(tmp_path: Path) -> None:
    run = FakeRun(fail=["--python 3.9 "])
    later = datetime(2021, 6, 1, tzinfo=UTC)
    env = prepare(make_project(tmp_path), CFG, later, tmp_path / "venv", run)
    assert env.ok and env.python == "3.8" and env.strategy == "editable"
    assert [(a.python, a.ok) for a in env.attempts] == [("3.9", False), ("3.8", True)]
