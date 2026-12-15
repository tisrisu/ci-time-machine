"""Build a working test environment for an old commit.

Python is chosen by the commit date, every package is pinned to that date, and a
chain of install strategies is tried until one can collect the tests.
"""

import configparser
import re
import subprocess
import time
import tomllib
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import cast

from packaging.specifiers import InvalidSpecifier, SpecifierSet

from ctm.config import RepoConfig
from ctm.runner import pytest_command, suite_env

# First release date of each CPython minor version uv can install.
# shortcut: add 3.15 here once its final release is out.
PYTHON_RELEASES: dict[str, date] = {
    "3.8": date(2019, 10, 14),
    "3.9": date(2020, 10, 5),
    "3.10": date(2021, 10, 4),
    "3.11": date(2022, 10, 24),
    "3.12": date(2023, 10, 2),
    "3.13": date(2024, 10, 7),
    "3.14": date(2025, 10, 7),
}
# A brand-new Python has few wheels at first; wait this long before using it.
GRACE = timedelta(days=180)
PYTHONS_TO_TRY = 2

# Packages whose old files were deleted and re-uploaded later, so date pinning finds
# nothing. Each is allowed up to the given upload time instead.
REUPLOADED: dict[str, str] = {
    "atomicwrites": "2022-07-10T00:00:00Z",  # every release re-uploaded on 2022-07-09
}

REQUIREMENT_FILE_NAMES = (
    "requirements/tests.txt",
    "requirements/test.txt",
    "requirements-test.txt",
    "requirements-tests.txt",
    "test-requirements.txt",
    "requirements/dev.txt",
    "requirements-dev.txt",
    "dev-requirements.txt",
)


@dataclass
class ProjectMeta:
    requires_python: str | None = None
    declared: set[str] = field(default_factory=set[str])  # versions from classifiers and tox


_CLASSIFIER = re.compile(r"Programming Language :: Python :: (3\.\d+)\b")
_BRACES = re.compile(r"\{([^{}]*)\}")
_TOX_ENV = re.compile(r"\bpy(3)(\d{1,2})\b")
_SETUP_PY_REQUIRES = re.compile(r"python_requires\s*=\s*['\"]([^'\"]+)['\"]")


def _expand_braces(text: str) -> list[str]:
    m = _BRACES.search(text)
    if m is None:
        return [text]
    out: list[str] = []
    for option in m.group(1).split(","):
        out += _expand_braces(text[: m.start()] + option.strip() + text[m.end() :])
    return out


def tox_versions(tox_ini: str) -> set[str]:
    parser = configparser.ConfigParser(interpolation=None, strict=False)
    try:
        parser.read_string(tox_ini)
    except configparser.Error:
        return set()
    envlist = parser.get("tox", "envlist", fallback="")
    found: set[str] = set()
    for item in re.split(r"[,\s]+(?![^{]*\})", envlist):  # not inside braces
        for name in _expand_braces(item):
            for factor in name.split("-"):
                if m := _TOX_ENV.fullmatch(factor):
                    found.add(f"{m.group(1)}.{m.group(2)}")
    return found


def project_meta(repo: Path) -> ProjectMeta:
    """What the project at its current checkout says about supported Pythons."""
    meta = ProjectMeta()
    texts: list[str] = []
    pyproject = repo / "pyproject.toml"
    if pyproject.exists():
        try:
            project = tomllib.loads(pyproject.read_text(encoding="utf-8")).get("project", {})
        except tomllib.TOMLDecodeError:
            project = {}
        if isinstance(project, dict):
            rp = project.get("requires-python")  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
            if isinstance(rp, str):
                meta.requires_python = rp
            classifiers = project.get("classifiers", [])  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
            if isinstance(classifiers, list):
                texts += [c for c in classifiers if isinstance(c, str)]  # pyright: ignore[reportUnknownVariableType]
    for name in ("setup.cfg", "setup.py"):
        path = repo / name
        if path.exists():
            text = path.read_text(encoding="utf-8", errors="replace")
            texts.append(text)
            if meta.requires_python is None:
                m = re.search(r"python_requires\s*=\s*(.+)", text) if name == "setup.cfg" else None
                m = m or _SETUP_PY_REQUIRES.search(text)
                if m:
                    meta.requires_python = m.group(1).strip().strip("'\"")
    for text in texts:
        meta.declared |= set(_CLASSIFIER.findall(text))
    tox = repo / "tox.ini"
    if tox.exists():
        meta.declared |= tox_versions(tox.read_text(encoding="utf-8", errors="replace"))
    return meta


def _version_key(v: str) -> tuple[int, int]:
    major, minor = v.split(".")
    return int(major), int(minor)


def python_candidates(commit_date: date, meta: ProjectMeta) -> list[str]:
    """Pythons to try for a commit, best first."""
    released = sorted(
        (v for v, d in PYTHON_RELEASES.items() if d + GRACE <= commit_date),
        key=_version_key,
        reverse=True,
    ) or [min(PYTHON_RELEASES, key=_version_key)]
    allowed = released
    if meta.requires_python:
        try:
            spec = SpecifierSet(meta.requires_python)
            allowed = [v for v in released if spec.contains(f"{v}.0", prereleases=True)] or released
        except InvalidSpecifier:
            pass
    declared = [v for v in allowed if v in meta.declared]
    return declared or allowed


def requirement_files(repo: Path, cfg: RepoConfig) -> list[str]:
    if cfg.requirement_files:
        return [f for f in cfg.requirement_files if (repo / f).exists()]
    return [f for f in REQUIREMENT_FILE_NAMES if (repo / f).exists()][:1]


def dependency_groups(repo: Path, cfg: RepoConfig) -> list[str]:
    """Groups from `[dependency-groups]` in pyproject.toml to install for testing."""
    try:
        data = tomllib.loads((repo / "pyproject.toml").read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError):
        return []
    groups = data.get("dependency-groups")
    present = set(cast(dict[str, object], groups)) if isinstance(groups, dict) else set[str]()
    if cfg.groups:
        return [g for g in cfg.groups if g in present]
    return [g for g in ("tests", "test") if g in present][:1]


def _metadata_source(repo: Path) -> str | None:
    """The file uv can read the project's own dependencies from."""
    pyproject = repo / "pyproject.toml"
    if pyproject.exists():
        try:
            if "project" in tomllib.loads(pyproject.read_text(encoding="utf-8")):
                return "pyproject.toml"
        except tomllib.TOMLDecodeError:
            pass
    for name in ("setup.cfg", "setup.py"):
        if (repo / name).exists():
            if name == "setup.cfg" and "install_requires" not in (repo / name).read_text(
                encoding="utf-8", errors="replace"
            ):
                continue
            return name
    return None


@dataclass(frozen=True)
class Strategy:
    name: str
    install_args: list[str]
    pythonpath: str | None


def strategies(repo: Path, cfg: RepoConfig) -> list[Strategy]:
    common: list[str] = []
    for f in requirement_files(repo, cfg):
        common += ["-r", f]
    for group in dependency_groups(repo, cfg):
        common += ["--group", group]
    common += list(cfg.test_deps)
    extras = f"[{','.join(cfg.extras)}]" if cfg.extras else ""
    out = [Strategy("editable", ["-e", f".{extras}", *common], None)]
    source = _metadata_source(repo)
    if source is not None:
        extra_args = [a for e in cfg.extras for a in ("--extra", e)]
        out.append(Strategy("deps-only", ["-r", source, *extra_args, *common], cfg.import_root))
    out.append(Strategy("requirements", common, cfg.import_root))
    return out


@dataclass
class Attempt:
    python: str
    strategy: str
    ok: bool
    seconds: float
    error: str = ""


@dataclass
class Environment:
    python_exe: Path | None = None
    python: str | None = None
    strategy: str | None = None
    pythonpath: str | None = None
    attempts: list[Attempt] = field(default_factory=list[Attempt])

    @property
    def ok(self) -> bool:
        return self.python_exe is not None


Run = Callable[
    [Sequence[str], Path, dict[str, str] | None, float], subprocess.CompletedProcess[str]
]


def _run(
    cmd: Sequence[str], cwd: Path, env: dict[str, str] | None, timeout: float
) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(
            list(cmd),
            cwd=cwd,
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(list(cmd), -1, "", f"timed out after {timeout}s")


def venv_python(venv: Path) -> Path:
    return venv / ("Scripts/python.exe" if (venv / "Scripts").exists() else "bin/python")


def _tail(proc: subprocess.CompletedProcess[str]) -> str:
    return (proc.stderr or proc.stdout).strip()[-600:]


def install_packages(
    environment: Environment,
    repo: Path,
    commit_time: datetime,
    packages: Sequence[str],
    run: Run = _run,
) -> bool:
    """Add packages to a prepared environment, pinned to the commit date like the rest."""
    if environment.python_exe is None:
        return False
    cmd = ["uv", "pip", "install", "-q", "--python", str(environment.python_exe)]
    cmd += ["--exclude-newer", commit_time.isoformat(), *packages]
    return run(cmd, repo, None, 1800).returncode == 0


def prepare(
    repo: Path,
    cfg: RepoConfig,
    commit_time: datetime,
    venv: Path,
    run: Run = _run,
) -> Environment:
    """Try Pythons and install strategies until the tests can be collected."""
    env = Environment()
    stamp = commit_time.isoformat()
    for python in python_candidates(commit_time.date(), project_meta(repo))[:PYTHONS_TO_TRY]:
        for strategy in strategies(repo, cfg):
            t0 = time.perf_counter()
            proc = run(
                ["uv", "venv", "-q", "--clear", "--managed-python", "--python", python, str(venv)],
                repo,
                None,
                600,
            )
            if proc.returncode != 0:
                env.attempts.append(
                    Attempt(python, strategy.name, False, time.perf_counter() - t0, _tail(proc))
                )
                break  # this Python is unavailable; try the next one
            exe = venv_python(venv)
            install = ["uv", "pip", "install", "-q", "--python", str(exe)]
            install += ["--exclude-newer", stamp]
            for package, uploaded in REUPLOADED.items():
                install += ["--exclude-newer-package", f"{package}={uploaded}"]
            install += strategy.install_args
            proc = run(install, repo, None, 1800)
            if proc.returncode == 0:
                collect = pytest_command(exe, cfg, repo, venv / "collect.xml")
                collect += ["--collect-only"]
                proc = run(collect, repo, suite_env(cfg, repo, strategy.pythonpath), 600)
            ok = proc.returncode == 0
            env.attempts.append(
                Attempt(
                    python,
                    strategy.name,
                    ok,
                    round(time.perf_counter() - t0, 1),
                    "" if ok else _tail(proc),
                )
            )
            if ok:
                env.python_exe, env.python = exe, python
                env.strategy, env.pythonpath = strategy.name, strategy.pythonpath
                return env
    return env
