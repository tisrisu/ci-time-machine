"""A small git project with a labelled dataset, for replaying history in tests."""

import copy
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ctm.config import RepoConfig
from ctm.dataset import merge, write_shard

Rows = dict[str, list[dict[str, Any]]]

CORE = "src/pkg/core.py"
UTIL = "src/pkg/util.py"
CORE_TEXT = (
    "import os\n\n\ndef add(a, b):\n    return a + b\n\n\ndef sub(a, b):\n    return a - b\n"
)
UTIL_TEXT = "from pkg.core import add\n\n\ndef twice(a):\n    return add(a, a)\n"
# Files written by each commit; None deletes.
COMMITS: list[dict[str, str | None]] = [
    {
        "src/pkg/__init__.py": "",
        CORE: CORE_TEXT,
        UTIL: UTIL_TEXT,
        "tests/test_core.py": "from pkg.core import add, sub\n",
        "tests/test_util.py": "from pkg.util import twice\n",
        "tests/test_misc.py": "import pkg\n",
    },
    {CORE: CORE_TEXT.replace("a - b", "a - b - 0")},
    # Two lines go in at the top, so everything in core.py moves down.
    {CORE: "import re\nimport sys\n" + CORE_TEXT.replace("a - b", "a - b + 0")},
    {
        UTIL: UTIL_TEXT.replace("add(a, a)", "add(a, a) + 0"),
        "tests/test_util.py": None,
        "tests/test_tools.py": "from pkg.util import twice\n",
    },
    {
        CORE: "import re\nimport sys\n"
        + CORE_TEXT.replace("a - b", "a - b + 0").replace("a + b", "a + b + 0")
    },
]
ADD, SUB, MISC = "tests.test_core::test_add", "tests.test_core::test_sub", "tests.test_misc::test_m"
OLD_TWICE, TWICE = "tests.test_util::test_twice", "tests.test_tools::test_twice"
NEW = "tests.test_misc::test_new"  # first exists in the last commit


@dataclass
class Sample:
    folder: Path
    clone: Path
    cfg: RepoConfig
    shas: list[str]
    rows: list[Rows]  # one per commit, to change before `write`

    def write(self, name: str = "d") -> Path:
        """Write the rows as a dataset and return its folder."""
        shards = [self.folder / name / "shards" / s for s in self.shas]
        for shard, rows in zip(shards, self.rows, strict=True):
            write_shard(shard, rows)
        repos = [{"repo": "pkg", "url": "u", "branch": "main", "config_hash": "h"}]
        out = self.folder / name / "dataset"
        merge(shards, repos, out, {"label_version": 3})
        return out

    def copy(self, folder: Path) -> "Sample":
        return Sample(folder, self.clone, self.cfg, self.shas, copy.deepcopy(self.rows))


def _git(clone: Path, *args: str) -> str:
    cmd = ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args]
    done = subprocess.run(cmd, cwd=clone, check=True, capture_output=True, text=True)
    return done.stdout.strip()


def _commit_rows(sha: str, parent: str, position: int, tests: dict[str, float]) -> Rows:
    commit = {
        "repo": "pkg", "sha": sha, "parent": parent, "position": position,
        "committed_at": f"2024-01-0{position + 1}T00:00:00+00:00", "changed_files": 1,
        "changed_lines": 1, "python": "3.13", "strategy": "editable", "install_ok": True,
        "baseline_ok": True, "tests": len(tests), "mutants": 0, "tree_clean": True,
        "baseline_seconds": 3.0, "overhead_seconds": 2.0,
    }  # fmt: skip
    rows: Rows = {"commits": [commit], "tests": [], "mutants": [], "kills": [], "coverage": []}
    for test, seconds in tests.items():
        add_test(rows, test, seconds)
    return rows


def add_test(rows: Rows, test: str, seconds: float) -> None:
    rows["tests"].append(
        {
            "repo": "pkg", "sha": rows["commits"][0]["sha"], "test_id": test,
            "outcome_1": "passed", "outcome_2": "passed", "flaky": False, "seconds": seconds,
        }
    )  # fmt: skip


def add_bug(rows: Rows, name: str, file: str, line: int, kind: str, catchers: list[str]) -> None:
    sha = rows["commits"][0]["sha"]
    rows["mutants"].append(
        {
            "repo": "pkg", "sha": sha, "mutant_id": name, "file": file, "line": line, "kind": kind,
            "operator": "binop", "before": "a", "after": "b", "tests_run": 4, "seconds": 1.0,
            "status": "caught" if catchers else "survived", "catchers": len(catchers),
        }
    )  # fmt: skip
    rows["commits"][0]["mutants"] += 1
    rows["kills"] += [
        {"repo": "pkg", "sha": sha, "mutant_id": name, "test_id": t} for t in catchers
    ]


def add_coverage(rows: Rows, covered: dict[tuple[str, str], str]) -> None:
    sha = rows["commits"][0]["sha"]
    rows["coverage"] += [
        {"repo": "pkg", "sha": sha, "test_id": t, "file": f, "lines": lines}
        for (t, f), lines in covered.items()
    ]


def make_sample(folder: Path) -> Sample:
    clone = folder / "clone"
    clone.mkdir()
    _git(clone, "init", "-q", "-b", "main")
    _git(clone, "config", "core.autocrlf", "false")
    _git(clone, "commit", "-q", "--allow-empty", "-m", "root")
    shas = [_git(clone, "rev-parse", "HEAD")]
    for files in COMMITS:
        for name, text in files.items():
            path = clone / name
            if text is None:
                path.unlink()
            else:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text, newline="\n")
        _git(clone, "add", "-A")
        _git(clone, "commit", "-qm", "change")
        shas.append(_git(clone, "rev-parse", "HEAD"))

    old = {ADD: 1.0, SUB: 2.0, MISC: 0.5, OLD_TWICE: 0.5}
    renamed = {ADD: 1.0, SUB: 2.0, MISC: 0.5, TWICE: 0.5}
    tests = [old, old, old, renamed, {**renamed, NEW: 0.25}]
    rows = [
        _commit_rows(sha, parent, i, t)
        for i, (parent, sha, t) in enumerate(zip(shas, shas[1:], tests, strict=False))
    ]
    first = {(ADD, CORE): "5", (SUB, CORE): "9", (OLD_TWICE, CORE): "5", (OLD_TWICE, UTIL): "5"}
    add_coverage(rows[0], first)
    add_coverage(rows[1], first)
    moved = {(ADD, CORE): "7", (SUB, CORE): "11", (OLD_TWICE, CORE): "7", (OLD_TWICE, UTIL): "5"}
    add_coverage(rows[2], moved)
    now = {(ADD, CORE): "7", (SUB, CORE): "11", (TWICE, CORE): "7", (TWICE, UTIL): "5"}
    add_coverage(rows[3], now)
    add_coverage(rows[4], now)
    add_bug(rows[1], "m1", CORE, 9, "modified", [SUB])
    add_bug(rows[2], "m2", CORE, 11, "modified", [SUB])
    add_bug(rows[2], "m3", CORE, 1, "new", [])
    add_bug(rows[3], "m4", UTIL, 5, "modified", [TWICE])
    add_bug(rows[4], "m5", CORE, 7, "modified", [ADD, TWICE])
    add_bug(rows[4], "m6", CORE, 7, "new", [NEW])
    return Sample(folder, clone, RepoConfig(name="pkg", url="u"), shas[1:], rows)
