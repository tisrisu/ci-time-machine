"""Draw planted bugs that no test caught, for a model to write the missing test.

One bug per function, in an order fixed by a seed. Each is run against the whole suite again
before it is used: on networkx the dataset only has the test files that cover the line.
"""

import ast
import random
from collections.abc import Callable, Iterable, Iterator, Sequence
from functools import cache
from pathlib import Path
from typing import Any

import duckdb

from ctm.backtest import dataset_version
from ctm.config import RepoConfig
from ctm.dataset import Row, read
from ctm.envs import prepare
from ctm.history import check_hash, git, worktree
from ctm.label import PlannedMutant, mutant_id, run_mutant
from ctm.runner import SuiteRun, run_suite
from ctm.screen import commit_by_sha

SEED = 6
SCORE, PRACTICE = 15, 3  # bugs per project: scored, and only used to write the prompt
# The models saw these in the feasibility check, so they must not be scored.
TRIED = {
    ("src/click/termui.py", "_format_default"),
    ("more_itertools/more.py", "nth_prime"),
    ("networkx/algorithms/bipartite/community.py", "lpawb_plus_communities"),
}

Check = Callable[[Row], tuple[str, list[str]]]
Function = ast.FunctionDef | ast.AsyncFunctionDef


def first_line(node: Function | ast.ClassDef) -> int:
    return min([node.lineno, *(d.lineno for d in node.decorator_list)])


def find_function(source: str, line: int) -> tuple[list[ast.ClassDef], Function] | None:
    """The outermost function or method around a line and its classes; None for an overload."""

    def search(
        body: Iterable[ast.AST], classes: list[ast.ClassDef]
    ) -> tuple[list[ast.ClassDef], Function] | None:
        for node in body:
            if not isinstance(node, ast.stmt) or node.end_lineno is None:
                continue
            named = isinstance(node, Function | ast.ClassDef)
            if not (first_line(node) if named else node.lineno) <= line <= node.end_lineno:
                continue
            if isinstance(node, Function):
                overload = any("overload" in ast.unparse(d) for d in node.decorator_list)
                return None if overload else (classes, node)
            inner = [*classes, node] if isinstance(node, ast.ClassDef) else classes
            return search(ast.iter_child_nodes(node), inner)
        return None

    return search(ast.parse(source).body, [])


def function_at(source: str, line: int) -> str | None:
    """Name of the function that `find_function` finds, such as `Class.method`."""
    found = find_function(source, line)
    return ".".join(node.name for node in [*found[0], found[1]]) if found else None


def plant(source: str, row: Row) -> str:
    """The file with the bug of a dataset row in it."""
    lines = source.splitlines(keepends=True)
    number: int = row["line"]
    old = lines[number - 1]
    if old.splitlines()[0] != row["before"]:
        raise ValueError(f"{row['file']}:{number} holds another line than the dataset")
    lines[number - 1] = row["after"] + old[len(row["before"]) :]
    return "".join(lines)


class _WithoutTypes(ast.NodeTransformer):
    def visit_arg(self, node: ast.arg) -> ast.arg:
        node.annotation = None
        return node

    def visit_FunctionDef(self, node: ast.FunctionDef) -> ast.AST:
        node.returns = None
        return self.generic_visit(node)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> ast.AST:
        node.returns = None
        return self.generic_visit(node)

    def visit_AnnAssign(self, node: ast.AnnAssign) -> ast.AST:
        node.annotation = ast.Constant(None)
        return self.generic_visit(node)


def types_only(source: str, mutated: str) -> bool:
    """Whether a bug sits in a type hint, where no test can see it."""
    a, b = (ast.dump(_WithoutTypes().visit(ast.parse(s))) for s in (source, mutated))
    return a == b


def candidates(
    rows: Iterable[Row], read_file: Callable[[str, str], str], seed: int, skip: set[tuple[str, str]]
) -> Iterator[Row]:
    """Bugs inside functions, in random order, the first one of every function."""
    order = sorted(rows, key=lambda r: r["mutant_id"])
    random.Random(seed).shuffle(order)
    seen = set(skip)
    for row in order:
        source = read_file(row["sha"], row["file"])
        name = function_at(source, row["line"])
        if name is None or (row["file"], name) in seen or types_only(source, plant(source, row)):
            continue
        seen.add((row["file"], name))
        yield {**row, "function": name}


def pick(drawn: Iterator[Row], check: Check, score: int, practice: int) -> dict[str, list[Row]]:
    """The first bugs that the whole suite misses, and those left out on the way."""
    kept: list[Row] = []
    left_out: list[Row] = []
    while len(kept) < score + practice:
        row = next(drawn, None)
        if row is None:
            raise ValueError(f"only {len(kept)} of {score + practice} bugs found")
        status, tests = check(row)
        if status == "survived":
            kept.append(row)
        else:
            left_out.append({**row, "status": status, "caught_by": tests})
    return {"score": kept[:score], "practice": kept[score:], "left_out": left_out}


def recheck(
    clone: Path, cfg: RepoConfig, row: Row, stable: set[str], slot: Path
) -> tuple[str, list[str]]:
    """Run a bug against the whole suite. `stable` are the tests that count as catching it."""
    key = (cfg.name, row["sha"], row["file"], row["line"], row["operator"], row["after"])
    if mutant_id(*key) != row["mutant_id"]:
        raise ValueError(f"bug {row['mutant_id']} does not match its id")
    commit = commit_by_sha(clone, check_hash(row["sha"]))
    tree = worktree(clone, slot / "tree", commit.sha)
    env = prepare(tree, cfg, commit.time, slot / "venv")
    exe = env.python_exe
    if exe is None:
        return "no environment", []

    def run(c: RepoConfig, select: Sequence[str]) -> SuiteRun:
        return run_suite(exe, c, tree, slot / "junit.xml", env.pythonpath, extra_args=select)

    clean = run(cfg, [])
    passed = stable & {t for t, r in clean.results.items() if r.outcome == "passed"}
    if clean.status != "ok" or not passed:
        return "no clean run", []
    mutant = PlannedMutant(
        row["mutant_id"],
        row["file"],
        row["line"],
        row["kind"],
        row["operator"],
        row["before"],
        row["after"],
        plant((tree / row["file"]).read_bytes().decode("utf-8", "replace"), row),
    )
    result = run_mutant(tree, cfg, mutant, passed, run, clean.wall_seconds)
    return result.status, result.catchers


def draw(
    dataset: Path, cfg: RepoConfig, clone: Path, slot: Path, echo: Callable[[str], None]
) -> dict[str, Any]:
    """The bugs of one project, as stored in `docs/eval-data/gaps.json`."""
    keep = ["repo", "sha", "mutant_id", "file", "line", "kind", "operator", "before", "after"]
    rows = [
        {k: r[k] for k in keep}
        for r in read(dataset, "mutants").to_pylist()
        if r["repo"] == cfg.name and r["status"] == "survived"
    ]

    @cache
    def read_file(sha: str, file: str) -> str:
        return git(clone, "show", f"{check_hash(sha)}:{file}")

    def check(row: Row) -> tuple[str, list[str]]:
        stable = duckdb.execute(
            "select test_id from read_parquet(?) where repo = ? and sha = ?"
            " and outcome_1 = 'passed' and outcome_2 = 'passed'",
            [str(dataset / "tests.parquet"), cfg.name, row["sha"]],
        ).fetchall()
        status, tests = recheck(clone, cfg, row, {t for (t,) in stable}, slot)
        echo(f"{cfg.name} {row['file']}:{row['line']} {row['function']}: {status}")
        return status, tests

    found = pick(candidates(rows, read_file, SEED, TRIED), check, SCORE, PRACTICE)
    return {"dataset": dataset_version(dataset), "seed": SEED, "repos": {cfg.name: found}}
