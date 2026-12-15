from pathlib import Path

from hypothesis import given
from hypothesis import strategies as st

from ctm.config import RepoConfig
from ctm.coverage import (
    IMPORT,
    context_test,
    coverage_commands,
    files_of_tests,
    from_ranges,
    is_test_path,
    nodeid_to_id,
    parse_coverage_json,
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


def test_parse_coverage_json(tmp_path: Path) -> None:
    data = {
        "files": {
            "src/pkg/core.py": {
                "contexts": {
                    "1": [""],
                    "3": ["tests/test_a.py::test_x|run", "tests/test_a.py::test_y|run"],
                    "4": ["tests/test_a.py::test_x|setup"],
                }
            },
            "tests/test_a.py": {"contexts": {"1": ["tests/test_a.py::test_x|run"]}},
            str(tmp_path / "src" / "pkg" / "util.py"): {
                "contexts": {"2": ["tests/test_a.py::test_y|run"]}
            },
            "/elsewhere/site-packages/x.py": {"contexts": {"1": [""]}},
        }
    }
    assert parse_coverage_json(data, tmp_path) == {
        IMPORT: {"src/pkg/core.py": {1}},
        "tests.test_a::test_x": {"src/pkg/core.py": {3, 4}},
        "tests.test_a::test_y": {"src/pkg/core.py": {3}, "src/pkg/util.py": {2}},
    }
    assert parse_coverage_json({}, tmp_path) == {}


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
    run, export, env = coverage_commands(Path("py"), cfg, tmp_path, tmp_path / "w", "src")
    assert "--cov=src" in run and "--cov=missing" not in run and "--cov-context=test" in run
    assert export[:5] == ["py", "-m", "coverage", "json", "--show-contexts"]
    assert env["COVERAGE_FILE"] == str(tmp_path / "w" / ".coverage")
    assert env["PYTHONPATH"] == str(tmp_path / "src")
    assert env["COVERAGE_CORE"] == "ctrace"


def test_test_files() -> None:
    data = {
        "files": {
            "src/a.py": {
                "contexts": {
                    "1": ["", "tests/test_a.py::TestK::test_y[1]|run"],
                    "2": ["tests/sub/test_b.py::test_z|setup"],
                }
            }
        }
    }
    assert files_of_tests(data) == {
        "tests.test_a.TestK::test_y[1]": "tests/test_a.py",
        "tests.sub.test_b::test_z": "tests/sub/test_b.py",
    }
