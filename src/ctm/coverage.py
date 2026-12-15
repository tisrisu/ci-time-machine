"""Per-test line coverage of a commit.

coverage.py and pytest-cov are installed into the commit's own environment, pinned
to its date. The suite runs once with `--cov-context=test`, and the data is exported
with `coverage json --show-contexts` (coverage 5.0 and later), so this module reads
plain JSON whatever coverage version the commit uses.
"""

import json
from collections.abc import Iterable, Mapping
from pathlib import Path, PurePosixPath

from ctm.config import RepoConfig
from ctm.runner import pytest_command, suite_env

IMPORT = ""  # context of lines run outside any test, mostly at import time
COVERAGE_PACKAGES = ("coverage", "pytest-cov")

Coverage = dict[str, dict[str, set[int]]]  # test id -> file -> lines


def is_test_path(path: str) -> bool:
    p = PurePosixPath(path)
    return (
        p.name.startswith("test_")
        or p.name.endswith("_test.py")
        or p.name == "conftest.py"
        or any(part in ("tests", "test", "testing") for part in p.parts[:-1])
    )


def nodeid_to_id(nodeid: str) -> str:
    """pytest node id -> the JUnit id used everywhere else.

    `tests/test_a.py::TestK::test_y[1]` -> `tests.test_a.TestK::test_y[1]`.
    """
    base, bracket, params = nodeid.partition("[")  # parameters may contain "::"
    parts = base.split("::")
    module = parts[0].removesuffix(".py").replace("/", ".")
    return ".".join([module, *parts[1:-1]]) + "::" + parts[-1] + bracket + params


def context_test(context: str) -> str:
    """`tests/test_a.py::test_x|run` -> test id; the empty context stays empty."""
    if not context:
        return IMPORT
    return nodeid_to_id(context.rsplit("|", 1)[0])


def parse_coverage_json(data: Mapping[str, object], tree: Path) -> Coverage:
    """Read `coverage json --show-contexts` output into per-test lines of source files."""
    out: Coverage = {}
    files = data.get("files")
    if not isinstance(files, dict):
        return out
    for raw_path, info in files.items():  # pyright: ignore[reportUnknownVariableType]
        path = Path(str(raw_path))  # pyright: ignore[reportUnknownArgumentType]
        if path.is_absolute() or str(raw_path).startswith("/"):  # pyright: ignore[reportUnknownArgumentType]
            try:
                path = path.relative_to(tree)
            except ValueError:
                continue  # outside the work tree: an installed package
        rel = path.as_posix()
        if is_test_path(rel) or not isinstance(info, dict):
            continue
        contexts = info.get("contexts")  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
        if not isinstance(contexts, dict):
            continue
        for line, names in contexts.items():  # pyright: ignore[reportUnknownVariableType]
            for name in names if isinstance(names, list) else []:  # pyright: ignore[reportUnknownVariableType]
                test = context_test(str(name))  # pyright: ignore[reportUnknownArgumentType]
                out.setdefault(test, {}).setdefault(rel, set()).add(int(str(line)))  # pyright: ignore[reportUnknownArgumentType]
    return out


def files_of_tests(data: Mapping[str, object]) -> dict[str, str]:
    """{test id: its test file}, from the contexts in `coverage json --show-contexts` output."""
    out: dict[str, str] = {}
    files = data.get("files")
    for info in files.values() if isinstance(files, dict) else []:  # pyright: ignore[reportUnknownVariableType]
        contexts = info.get("contexts") if isinstance(info, dict) else None  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
        for names in contexts.values() if isinstance(contexts, dict) else []:  # pyright: ignore[reportUnknownVariableType]
            for name in names if isinstance(names, list) else []:  # pyright: ignore[reportUnknownVariableType]
                nodeid = str(name).rsplit("|", 1)[0]  # pyright: ignore[reportUnknownArgumentType]
                if nodeid:
                    out[nodeid_to_id(nodeid)] = nodeid.split("::", 1)[0]
    return out


def to_ranges(lines: Iterable[int]) -> str:
    """{1, 2, 3, 7} -> "1-3,7"."""
    parts: list[str] = []
    ordered = sorted(set(lines))
    i = 0
    while i < len(ordered):
        j = i
        while j + 1 < len(ordered) and ordered[j + 1] == ordered[j] + 1:
            j += 1
        parts.append(str(ordered[i]) if i == j else f"{ordered[i]}-{ordered[j]}")
        i = j + 1
    return ",".join(parts)


def from_ranges(text: str) -> set[int]:
    out: set[int] = set()
    for part in filter(None, text.split(",")):
        lo, _, hi = part.partition("-")
        out.update(range(int(lo), int(hi or lo) + 1))
    return out


def coverage_commands(
    python: Path, cfg: RepoConfig, tree: Path, work: Path, pythonpath: str | None = None
) -> tuple[list[str], list[str], dict[str, str]]:
    """The pytest run with contexts, the JSON export, and their environment."""
    run = pytest_command(python, cfg, tree, work / "coverage-junit.xml")
    run += [f"--cov={d}" for d in cfg.source_dirs if (tree / d).exists()]
    run += ["--cov-context=test", "--cov-report="]
    export = [str(python), "-m", "coverage", "json", "--show-contexts", "-q"]
    export += ["-o", str(work / "coverage.json")]
    env = suite_env(cfg, tree, pythonpath)
    env["COVERAGE_FILE"] = str(work / ".coverage")  # keep data out of the work tree
    # Python 3.14 defaults to the sys.monitoring core, which drops per-test contexts.
    env["COVERAGE_CORE"] = "ctrace"
    return run, export, env


def read_coverage(work: Path, tree: Path) -> tuple[Coverage, dict[str, str]]:
    """Per-test coverage and each test's file; empty when the export is missing."""
    path = work / "coverage.json"
    if not path.exists():
        return {}, {}
    data = json.loads(path.read_text(encoding="utf-8"))
    return parse_coverage_json(data, tree), files_of_tests(data)
