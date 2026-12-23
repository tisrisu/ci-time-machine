import itertools
from pathlib import Path

import pytest
from coverage import CoverageData
from hypothesis import given
from hypothesis import strategies as st

from ctm.config import RepoConfig
from ctm.coverage import (
    IMPORT,
    context_test,
    coverage_commands,
    from_ranges,
    is_test_path,
    nodeid_to_id,
    numbits_lines,
    read_coverage,
    to_ranges,
)


def test_nodeid_to_id() -> None:
    assert nodeid_to_id("tests/test_a.py::test_x") == "tests.test_a::test_x"
    assert (
        nodeid_to_id("tests/test_a.py::TestK::test_y[a::b]") == "tests.test_a.TestK::test_y[a::b]"
    )
    assert nodeid_to_id("tests/test_a.py::TestK::test_y[1]") == "tests.test_a.TestK::test_y[1]"


def test_context_test() -> None:
    assert context_test("") == IMPORT
    assert context_test("tests/test_a.py::test_x|setup") == "tests.test_a::test_x"


def test_is_test_path() -> None:
    assert is_test_path("tests/helpers.py")
    assert is_test_path("networkx/algorithms/tests/test_core.py")
    assert is_test_path("src/conftest.py")
    assert not is_test_path("src/pkg/core.py")
    assert not is_test_path("src/pkg/testing_utils.py")


def _write(work: Path, by_context: dict[str, dict[str, set[int]]], arcs: bool) -> None:
    """A real `.coverage` file, written by coverage.py itself."""
    work.mkdir(exist_ok=True)
    data = CoverageData(basename=str(work / ".coverage"))
    for context, by_file in by_context.items():
        data.set_context(context)
        if arcs:  # entry (-1, first) and exit (last, -1) arcs, as coverage records them
            data.add_arcs(
                {
                    f: {(-1, min(ls)), *itertools.pairwise(sorted(ls)), (max(ls), -1)}
                    for f, ls in by_file.items()
                }
            )
        else:
            data.add_lines(by_file)
    data.write()


def test_read_coverage(tmp_path: Path) -> None:
    tree = tmp_path / "tree"
    core, util = str(tree / "src" / "pkg" / "core.py"), str(tree / "src" / "pkg" / "util.py")
    recorded = {
        "": {core: {1}},
        "tests/test_a.py::test_x|run": {core: {3}, str(tree / "tests" / "test_a.py"): {1}},
        "tests/test_a.py::test_x|setup": {core: {4}},
        "tests/test_a.py::test_y|run": {core: {3}, util: {2}},
        "tests/sub/test_b.py::TestK::test_z[a::b]|run": {"/elsewhere/site-packages/x.py": {1}},
    }
    expected = {
        IMPORT: {"src/pkg/core.py": {1}},
        "tests.test_a::test_x": {"src/pkg/core.py": {3, 4}},
        "tests.test_a::test_y": {"src/pkg/core.py": {3}, "src/pkg/util.py": {2}},
    }
    files_of = {
        "tests.test_a::test_x": "tests/test_a.py",
        "tests.test_a::test_y": "tests/test_a.py",
        "tests.sub.test_b.TestK::test_z[a::b]": "tests/sub/test_b.py",
    }
    for arcs in (False, True):
        work = tmp_path / f"w{arcs}"
        _write(work, recorded, arcs)
        assert read_coverage(work, tree) == (expected, files_of)
    assert read_coverage(tmp_path / "none", tree) == ({}, {})


def test_numbits_lines() -> None:
    assert numbits_lines(bytes([0b10, 0, 0b1])) == {1, 16}
    assert numbits_lines(b"") == set()


def test_ranges_examples() -> None:
    assert to_ranges({1, 2, 3, 7, 9, 10}) == "1-3,7,9-10"
    assert to_ranges(set()) == ""
    assert from_ranges("") == set()


@given(st.sets(st.integers(min_value=1, max_value=500)))
def test_ranges_round_trip(lines: set[int]) -> None:
    assert from_ranges(to_ranges(lines)) == lines


def test_coverage_commands(tmp_path: Path) -> None:
    (tmp_path / "src").mkdir()
    cfg = RepoConfig(name="r", url="u", source_dirs=("src", "missing"))
    run, env = coverage_commands(Path("py"), cfg, tmp_path, tmp_path / "w", "src")
    assert "--cov=src" in run and "--cov=missing" not in run and "--cov-context=test" in run
    assert env["COVERAGE_FILE"] == str(tmp_path / "w" / ".coverage")
    assert env["PYTHONPATH"] == str(tmp_path / "src")
    assert env["COVERAGE_CORE"] == "ctrace"


def test_absurd_line_numbers_are_refused() -> None:
    with pytest.raises(ValueError, match="line number"):
        from_ranges("9999998-9999999")
