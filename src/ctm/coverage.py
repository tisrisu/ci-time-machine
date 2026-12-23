"""Per-test line coverage of a commit.

coverage.py and pytest-cov are installed into the commit's own environment, pinned
to its date. The suite runs once with `--cov-context=test`, and this module reads the
`.coverage` SQLite file directly (schema 7, coverage 5.0 and later). The JSON export
is not used: with branch coverage and per-test contexts it reached 5 GB on click.
"""

import sqlite3
from collections.abc import Iterable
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


MAX_LINE = 1_000_000  # a damaged dataset must not fill the memory


def from_ranges(text: str) -> set[int]:
    out: set[int] = set()
    for part in filter(None, text.split(",")):
        lo, _, hi = part.partition("-")
        last = int(hi or lo)
        if last > MAX_LINE:
            raise ValueError(f"line number too large: {last}")
        out.update(range(int(lo), last + 1))
    return out


def coverage_commands(
    python: Path, cfg: RepoConfig, tree: Path, work: Path, pythonpath: str | None = None
) -> tuple[list[str], dict[str, str]]:
    """The pytest run with contexts, and its environment."""
    run = pytest_command(python, cfg, tree, work / "coverage-junit.xml")
    run += [f"--cov={d}" for d in cfg.source_dirs if (tree / d).exists()]
    run += ["--cov-context=test", "--cov-report="]
    env = suite_env(cfg, tree, pythonpath)
    env["COVERAGE_FILE"] = str(work / ".coverage")  # keep data out of the work tree
    # Python 3.14 defaults to the sys.monitoring core, which drops per-test contexts.
    env["COVERAGE_CORE"] = "ctrace"
    return run, env


def numbits_lines(numbits: bytes) -> set[int]:
    """coverage.py's numbits: bit j of byte i marks line i * 8 + j."""
    return {i * 8 + j for i, byte in enumerate(numbits) for j in range(8) if byte >> j & 1}


def _tree_path(raw: str, tree: Path) -> str | None:
    """Path relative to the tree, or None for files outside it (installed packages)."""
    path = Path(raw)
    if path.is_absolute() or raw.startswith("/"):
        try:
            path = path.relative_to(tree)
        except ValueError:
            return None
    return path.as_posix()


def read_coverage(work: Path, tree: Path) -> tuple[Coverage, dict[str, str]]:
    """Per-test lines of source files, and each test's file; empty when there is no data.

    Lines come from `line_bits` (line coverage) or `arc` (branch coverage), whichever
    the run recorded; negative arc ends mark function entry and exit, not lines.
    """
    path = work / ".coverage"
    if not path.exists():
        return {}, {}
    con = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
    try:
        files = {i: _tree_path(p, tree) for i, p in con.execute("select id, path from file")}
        contexts = dict(con.execute("select id, context from context").fetchall())
        pairs: list[tuple[int, int, set[int]]] = [
            (f, c, numbits_lines(bits))
            for f, c, bits in con.execute("select file_id, context_id, numbits from line_bits")
        ]
        for f, c, a, b in con.execute("select file_id, context_id, fromno, tono from arc"):
            pairs.append((f, c, {n for n in (a, b) if n > 0}))
    finally:
        con.close()
    out: Coverage = {}
    files_of: dict[str, str] = {}
    for f, c, lines in pairs:
        rel, context = files[f], contexts[c]
        nodeid = context.rsplit("|", 1)[0]
        if nodeid:
            files_of[nodeid_to_id(nodeid)] = nodeid.split("::", 1)[0]
        if rel is None or is_test_path(rel) or not lines:
            continue
        out.setdefault(context_test(context), {}).setdefault(rel, set()).update(lines)
    return out, files_of
