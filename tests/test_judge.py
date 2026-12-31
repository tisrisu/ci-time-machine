"""A written test is good only if it passes, fails, passes, fails: real code, bug, twice."""

import os
import shutil
import sys
from dataclasses import replace
from pathlib import Path

import pytest
from test_build import make_repo

from ctm import judge as module
from ctm.config import RepoConfig
from ctm.dataset import Row
from ctm.envs import Environment
from ctm.history import git
from ctm.judge import MAX_CODE, Room, judge, refuse, set_up
from ctm.screen import commit_by_sha

CFG = RepoConfig(name="tiny", url="u", source_dirs=("src",), timeout=60)
FILE = "src/tiny/__init__.py"
BUG: Row = {
    "file": FILE,
    "line": 6,
    "before": "    return n < 100",
    "after": "    return n < 101",
}
IMPORT = "from tiny import is_small\n\n\n"
GOOD = IMPORT + "def test_edge():\n    assert not is_small(100)\n"


@pytest.fixture
def room(tmp_path: Path) -> Room:
    make_repo(tmp_path / "proj")
    clean = tmp_path / "slot" / "clean"
    shutil.copytree(tmp_path / "proj", clean, ignore=shutil.ignore_patterns(".git"))
    # Without the container: these tests are ours.
    return Room(CFG, Path(sys.executable), "src", tmp_path / "slot", list)


def test_a_good_test(room: Room) -> None:
    verdict = judge(room, BUG, GOOD, "tests")
    assert (verdict.good, verdict.reason) == (True, "good")


@pytest.mark.parametrize(
    ("code", "reason", "shown"),
    [
        ("def test_a():\n    assert 1 == 2\n", "fails on the real code", "assert 1 == 2"),
        ("def test_a():\n    assert True\n", "passes with the bug", "1 passed"),
        ("import nowhere\n\ndef test_a(): pass\n", "cannot be loaded", "nowhere"),
        (
            "import pytest\n@pytest.fixture\ndef x(): raise OSError('disk')\ndef test_a(x): pass\n",
            "fails on the real code",
            "disk",
        ),
        (
            "import pytest\n@pytest.mark.skip\ndef test_a(): pass\n",
            "fails on the real code",
            "1 skipped",
        ),
        # With the bug these break before the test itself runs.
        (IMPORT + "assert not is_small(100)\ndef test_a(): pass\n", "breaks with the bug", ""),
        (
            "import pytest\n" + IMPORT + "@pytest.fixture\ndef x():\n    assert not is_small(100)\n"
            "def test_a(x): pass\n",
            "breaks with the bug",
            "",
        ),
        # One test that fails on the real code spoils a file with a good one.
        (GOOD + "def test_b():\n    assert False\n", "fails on the real code", "test_b"),
    ],
)
def test_refused(room: Room, code: str, reason: str, shown: str) -> None:
    verdict = judge(room, BUG, code, "tests")
    assert (verdict.good, verdict.reason) == (False, reason)
    assert shown in verdict.output


@pytest.mark.parametrize(
    ("order", "reason"),
    [
        ("11", "passes with the bug"),
        ("100", "is not the same every time"),
        ("1011", "is not the same every time"),
    ],
)
def test_a_test_that_changes_its_mind(room: Room, tmp_path: Path, order: str, reason: str) -> None:
    left = tmp_path / "left"  # passes or fails in this order, whatever the code does
    left.write_text(order)
    code = (
        f"from pathlib import Path\n\ndef test_a():\n    p = Path({str(left)!r})\n"
        "    text = p.read_text()\n    p.write_text(text[1:])\n    assert text[0] == '1'\n"
    )
    verdict = judge(room, BUG, code, "tests")
    assert (verdict.good, verdict.reason) == (False, reason)
    assert left.read_text() == ""


def test_a_test_that_hangs(room: Room) -> None:
    quick = Room(RepoConfig(name="tiny", url="u", timeout=8), room.python, "src", room.slot, list)
    verdict = judge(quick, BUG, "def test_a():\n    while True: pass\n", "tests")
    assert (verdict.good, verdict.reason) == (False, "does not finish")


@pytest.mark.parametrize(
    "spoil",
    [
        "p.write_text('<testsuites><testcase time=\\'x\\'/></testsuites>')",
        "p.write_text('<?xml version=\\'1.0\\' encoding=\\'nope\\'?><a/>')",
        "p.unlink(); p.mkdir()",
        pytest.param(
            "p.unlink(); os.mkfifo(p)",
            marks=pytest.mark.skipif(os.name == "nt", reason="no pipes in folders"),
        ),
        "p.unlink(); d = p.parent / 'locked'; d.mkdir(); (d / 'a').touch(); d.chmod(0)",
    ],
)
def test_a_spoiled_report_stops_nothing(room: Room, spoil: str) -> None:
    # pytest writes its report before `atexit` runs.
    code = (
        "import atexit, os\nfrom pathlib import Path\np = Path('../junit.xml').resolve()\n\n"
        f"def spoil():\n    {spoil}\n\natexit.register(spoil)\n\ndef test_a(): pass\n"
    )
    verdict = judge(room, BUG, code, "tests")
    assert (verdict.good, verdict.reason) == (False, "does not finish")
    assert judge(room, BUG, GOOD, "tests").good


def test_every_run_gets_a_fresh_copy(room: Room) -> None:
    code = (
        "from pathlib import Path\n" + IMPORT + "def test_edge():\n    right = not is_small(100)\n"
        "    Path('src/tiny/__init__.py').write_text('broken(')\n"
        "    Path('../pytest.ini').write_text('broken(')\n    assert right\n"
    )
    assert judge(room, BUG, code, "tests").good
    assert judge(room, BUG, GOOD, "tests").good
    assert "n < 100\n" in (room.slot / "clean" / FILE).read_text()


@pytest.mark.parametrize(
    ("code", "reason"),
    [
        ("def test_a(:", "is not Python"),
        ("x = 1", "holds no test"),
        (
            "import inspect\ndef test_a(): inspect.getsource(1)",
            "inspects the code instead of using it",
        ),
        (
            "from inspect import signature as s\ndef test_a(): s(1)",
            "inspects the code instead of using it",
        ),
        ("from ast import parse\ndef test_a(): pass", "inspects the code instead of using it"),
        ("import tiny\ndef test_a(): open(tiny.__file__)", "inspects the code instead of using it"),
        ("import tiny\ndef test_a(): tiny.add.__code__", "inspects the code instead of using it"),
        ("def test_a(): pass\n#" + "x" * MAX_CODE, "is too long"),
        ("def test_a(): pass\0", "is not Python"),
        ("def test_a(): " + "-" * 15_000 + "1", "is not Python"),
    ],
)
def test_refused_without_running(room: Room, code: str, reason: str) -> None:
    assert refuse(code) == reason
    assert judge(room, BUG, code, "tests").reason == reason
    assert not (room.slot / "run").exists()


def test_a_test_may_ask_for_its_own_place() -> None:
    assert refuse("def test_a(): assert warning.filename == __file__") is None
    assert refuse("import inspect\ndef test_a(): inspect.currentframe().f_lineno") is None


def test_methods_count_as_tests() -> None:
    assert refuse("class TestA:\n    def test_a(self): pass") is None


def test_set_up_uses_the_container(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    make_repo(tmp_path / "proj")

    def ready(*args: object) -> Environment:
        return Environment(python_exe=Path(sys.executable), pythonpath="src")

    monkeypatch.setattr(module, "prepare", ready)
    head = git(tmp_path / "proj", "rev-parse", "HEAD").strip()
    commit = commit_by_sha(tmp_path / "proj", head)
    room = set_up(tmp_path / "proj", CFG, commit, tmp_path / "slot")
    assert room is not None
    assert room.wrap(["python"])[:2] == ["docker", "run"]
    assert (room.slot / "clean" / FILE).exists()
    assert not (room.slot / "clean" / ".git").exists()  # it points out of the container
    # The next commit in the same place, after a run has replaced the work tree.
    judge(replace(room, wrap=list), BUG, GOOD, "tests")
    assert not (room.slot / "run" / "tree" / ".git").exists()
    before = commit_by_sha(tmp_path / "proj", commit.parent)
    room = set_up(tmp_path / "proj", CFG, before, tmp_path / "slot")
    assert room is not None
    assert "n < 10\n" in (room.slot / "clean" / FILE).read_text()
