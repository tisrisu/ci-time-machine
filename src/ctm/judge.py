"""Decide whether a test written by a model catches a planted bug.

The test runs on the real code, with the bug, on the real code and with the bug again. It has to
pass, fail, pass and fail. Every run gets a new container and a new copy of the project, so a
test cannot change what the next one sees.
"""

import ast
import os
import shutil
from collections.abc import Mapping
from dataclasses import dataclass, replace
from pathlib import Path

from ctm.config import RepoConfig
from ctm.dataset import Row
from ctm.envs import prepare
from ctm.gaps import plant
from ctm.history import Commit, git, worktree
from ctm.runner import SuiteRun, run_suite
from ctm.sandbox import Wrap, in_container

NAME = "test_missing_ctm.py"
SECONDS = 120  # for one run, inside the container
MAX_CODE = 20_000
# Ways to look at the code under test instead of using it. Only the obvious ones: a person reads
# every test that works.
# `inspect` itself and a test's own `__file__` are fine: a test of a warning needs its own place.
INSPECTS = {
    "ast",
    "dis",
    "tokenize",
    "linecache",
    "__file__",
    "__code__",
    "__defaults__",
    "__kwdefaults__",
    "getsource",
    "getsourcelines",
    "getsourcefile",
    "findsource",
    "getfile",
    "signature",
    "getfullargspec",
}


@dataclass(frozen=True)
class Room:
    """One commit, installed and ready to try tests on.

    `slot` holds `clean`, the project as installed, and `run`, which is made anew for each run.
    """

    cfg: RepoConfig
    python: Path
    pythonpath: str | None
    slot: Path
    wrap: Wrap


@dataclass(frozen=True)
class Verdict:
    good: bool
    reason: str
    output: str = ""  # the end of what pytest printed


def _remove(folder: Path) -> None:
    """Delete a folder that a test could write to, even if it took away the rights to do so."""
    if not folder.exists():
        return
    folder.chmod(0o700)
    for parent, names, _ in os.walk(folder):
        for name in names:
            if not (Path(parent) / name).is_symlink():
                (Path(parent) / name).chmod(0o700)
    shutil.rmtree(folder)


def set_up(clone: Path, cfg: RepoConfig, commit: Commit, slot: Path) -> Room | None:
    """Install a commit; needs the network. None if that fails."""
    run, clean = slot / "run", slot / "clean"
    _remove(run)  # a copy without `.git` from an earlier run
    git(clone, "worktree", "prune")
    # Installed where the tests will run: an editable install remembers the path.
    tree = worktree(clone, run / "tree", commit.sha)
    env = prepare(tree, cfg, commit.time, slot / "venv")
    if env.python_exe is None:
        return None
    if clean.exists():
        shutil.rmtree(clean)
    shutil.copytree(tree, clean, symlinks=True, ignore=shutil.ignore_patterns(".git"))
    known: Mapping[str, str] = {
        **cfg.env,
        "PYTHONHASHSEED": "0",
        "PYTHONDONTWRITEBYTECODE": "1",
        **({"PYTHONPATH": str(tree / env.pythonpath)} if env.pythonpath is not None else {}),
    }
    pythons = env.python_exe.resolve().parents[2]
    wrap = in_container(run, tree, slot / "venv", pythons, known, SECONDS)
    # The limit inside should strike first: killing `docker run` leaves the container running.
    return Room(replace(cfg, timeout=SECONDS + 30), env.python_exe, env.pythonpath, slot, wrap)


def refuse(code: str) -> str | None:
    """Why a test is turned down without running it."""
    if len(code) > MAX_CODE:
        return "is too long"
    try:
        nodes = list(ast.walk(ast.parse(code)))
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return "is not Python"
    if not any(isinstance(n, ast.FunctionDef) and n.name.startswith("test") for n in nodes):
        return "holds no test"
    used: set[str] = set()
    for node in nodes:
        if isinstance(node, ast.Name) and node.id != "__file__":
            used.add(node.id)
        elif isinstance(node, ast.Attribute):
            used.add(node.attr)
        elif isinstance(node, ast.Import):
            used |= {a.name.split(".")[0] for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            used |= {(node.module or "").split(".")[0], *(a.name for a in node.names)}
    return "inspects the code instead of using it" if used & INSPECTS else None


def _run(room: Room, row: Row, code: str, folder: str, bug: bool) -> SuiteRun:
    run = room.slot / "run"
    _remove(run)
    tree = run / "tree"
    shutil.copytree(room.slot / "clean", tree, symlinks=True)
    (run / "pytest.ini").touch()  # as in `worktree`: stops the search for settings here
    if bug:
        path = tree / row["file"]
        text = path.read_bytes().decode("utf-8", "replace")
        path.write_bytes(plant(text, row).encode("utf-8"))
    (tree / folder / NAME).write_text(code, encoding="utf-8")
    cfg = replace(room.cfg, test_dirs=())
    select = [f"{folder}/{NAME}", "--tb=short"]
    junit = run / "junit.xml"
    return run_suite(
        room.python, cfg, tree, junit, room.pythonpath, extra_args=select, wrap=room.wrap
    )


def judge(room: Room, row: Row, code: str, folder: str) -> Verdict:
    """Try a test in the project's test folder `folder`; stops at the first wrong outcome."""
    refused = refuse(code)
    if refused:
        return Verdict(False, refused)
    caught: set[str] = set()
    for again in (False, True):
        real = _run(room, row, code, folder, bug=False)
        if real.status != "ok":
            return Verdict(False, "does not finish", real.output_tail)
        passed = real.count("passed")
        if not passed or passed < len(real.results):
            # A file that cannot be loaded is reported without a module: "::tests.test_x".
            loaded = any(not t.startswith("::") for t in real.results)
            reason = "fails on the real code" if loaded else "cannot be loaded"
            return Verdict(
                False, "is not the same every time" if again else reason, real.output_tail
            )
        bug = _run(room, row, code, folder, bug=True)
        if bug.status != "ok":
            return Verdict(False, "does not finish with the bug", bug.output_tail)
        failed = {t for t, r in bug.results.items() if r.outcome == "failed"} & real.results.keys()
        if again and not failed & caught:
            return Verdict(False, "is not the same every time", bug.output_tail)
        if not failed:
            reason = "breaks with the bug" if bug.count("error") else "passes with the bug"
            return Verdict(False, reason, bug.output_tail)
        caught = failed
    return Verdict(True, "good", bug.output_tail)
