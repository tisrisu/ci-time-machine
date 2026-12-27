"""Walk through a repo's history, commit by commit, showing only what was known at the time.

Each step has three parts. `Past` holds results of earlier commits, `Change` holds what a
CI system sees when the commit arrives: the diff, the source tree and the list of tests.
Policies get these two. `Truth` holds the commit's own results and is only for scoring.
"""

import ast
import functools
import itertools
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import duckdb
import pyarrow as pa

from ctm.config import RepoConfig
from ctm.coverage import IMPORT, from_ranges, is_test_path
from ctm.history import Hunk, check_hash, diff_many, parse_hunks
from ctm.identity import module_name, parse_renames, remap_ids
from ctm.imports import ImportReader, distances, import_edges, parse, read_files

# pytest reports milliseconds, and half or more of the tests are recorded as 0. That is not
# free: count the middle of what is rounded to 0.
ZERO_SECONDS = 0.00025

TUNING_SHARE = 0.3  # of the scored commits of each repo

Lines = dict[str, dict[str, set[int]]]  # test id -> file -> lines


def remap_lines(lines: Iterable[int], hunks: Sequence[Hunk]) -> set[int]:
    """Carry old line numbers through a diff.

    A line inside a rewritten hunk maps onto all the hunk's new lines (a deleted
    hunk has none), and the line just before a pure insertion also maps onto the
    inserted lines: a test that ran the old code is the best guess for the new code.
    """
    todo = sorted(set(lines), reverse=True)
    out: set[int] = set()
    shift = 0
    for h in hunks:  # in file order, as git prints them
        # A pure insertion "-a,0" sits after old line a.
        start = h.old_start if h.old_count else h.old_start + 1
        touched = False
        while todo and todo[-1] < start:
            line = todo.pop()
            out.add(line + shift)
            touched = not h.old_count and line == h.old_start
        while todo and todo[-1] < start + h.old_count:
            todo.pop()
            touched = True
        if touched:
            out.update(range(h.new_start, h.new_start + h.new_count))
        shift += h.new_count - h.old_count
    out.update(line + shift for line in todo)
    return out


@dataclass(frozen=True)
class Catch:
    """Which tests caught an earlier commit's bugs in one file."""

    position: int
    file: str
    shares: Mapping[str, float]  # test id -> share of the file's caught bugs it caught


@dataclass(frozen=True)
class Past:
    """Earlier commits only. File names, test ids and line numbers are the current ones."""

    seconds: Mapping[str, float]  # every test of the previous commit, passing or not
    coverage: Lines  # the previous commit's, for the files that changed
    catches: tuple[Catch, ...]  # oldest first


@dataclass(frozen=True)
class Change:
    sha: str
    position: int
    tests: tuple[str, ...]  # sorted by id, which is close to pytest's file order
    lines: Mapping[str, set[int]]  # changed source file -> lines added or rewritten
    new_lines: int  # how many of those did not replace an old line
    import_distances: Callable[[], dict[str, int]]  # test module -> import steps to the change
    functions: Callable[[], dict[str, set[int]]]  # changed file -> lines of its changed functions


@dataclass(frozen=True)
class Bug:
    kind: str  # new or modified
    file: str
    catchers: frozenset[str]


@dataclass(frozen=True)
class Truth:
    seconds: Mapping[str, float]
    overhead: float
    bugs: tuple[Bug, ...]  # those at least one test caught
    coverage: Lines


@dataclass(frozen=True)
class Step:
    past: Past
    change: Change
    truth: Truth
    tuning: bool  # one of the first commits, which settings may be picked on


@dataclass(frozen=True)
class _Diff:
    hunks: dict[str, list[Hunk]]
    renames: dict[str, str]  # old path -> new path

    @property
    def lines(self) -> dict[str, set[int]]:
        added = {f: {n for h in hunks for n in h.kinds()} for f, hunks in self.hunks.items()}
        return {f: lines for f, lines in added.items() if lines and not is_test_path(f)}

    @property
    def old_names(self) -> dict[str, str]:
        """{changed file: its name before the change}."""
        before = {new: old for old, new in self.renames.items()}
        return {f: before.get(f, f) for f in self.lines}


def changed_functions(source: str, lines: Iterable[int]) -> set[int]:
    """All lines of the innermost functions, decorators included, that hold one of `lines`."""
    spans = [
        (min([n.lineno, *(d.lineno for d in n.decorator_list)]), n.end_lineno or n.lineno)
        for n in ast.walk(parse(source))
        if isinstance(n, ast.FunctionDef | ast.AsyncFunctionDef)
    ]
    out: set[int] = set()
    for line in lines:
        # Functions around one line are nested, so the innermost is the last to start.
        if around := [span for span in spans if span[0] <= line <= span[1]]:
            first, last = max(around)
            out.update(range(first, last + 1))
    return out


def _rename_catch(catch: Catch, renames: Mapping[str, str]) -> Catch:
    ids = remap_ids(catch.shares, renames)
    shares = {ids[t]: s for t, s in catch.shares.items()}
    return replace(catch, file=renames.get(catch.file, catch.file), shares=shares)


def _catches(position: int, bugs: Sequence[Bug]) -> list[Catch]:
    out: list[Catch] = []
    for file in sorted({b.file for b in bugs}):
        here = [b for b in bugs if b.file == file]
        counts: dict[str, int] = {}
        for bug in here:
            for test in bug.catchers:
                counts[test] = counts.get(test, 0) + 1
        out.append(Catch(position, file, {t: n / len(here) for t, n in counts.items()}))
    return out


class _Tables:
    """The rows of one repo, read in history order so that they never all sit in memory."""

    def __init__(self, dataset: Path, repo: str) -> None:
        self.con = duckdb.connect()
        for name in ("commits", "tests", "mutants", "kills", "coverage"):
            path = (dataset / f"{name}.parquet").as_posix().replace("'", "''")
            own = repo.replace("'", "''")
            self.con.execute(
                f"CREATE VIEW {name} AS SELECT * FROM read_parquet('{path}') WHERE repo = '{own}'"
            )

    def rows(self, sql: str) -> list[tuple[Any, ...]]:
        return self.con.execute(sql).fetchall()

    def commits(self) -> list[tuple[str, str, int, float]]:
        rows = self.rows(
            "SELECT sha, parent, position, coalesce(overhead_seconds, 0) FROM commits"
            " WHERE baseline_ok ORDER BY position"
        )
        return [(check_hash(sha), check_hash(parent), n, s) for sha, parent, n, s in rows]

    def tests(self) -> Iterator[tuple[str, list[tuple[str, float, bool]]]]:
        """Per commit: (test id, seconds, passed both clean runs)."""
        cursor = self.con.cursor()
        cursor.execute(
            "SELECT sha, test_id, seconds,"
            " outcome_1 = 'passed' AND coalesce(outcome_2, '') = 'passed'"
            " FROM tests JOIN commits USING (repo, sha) WHERE baseline_ok"
            " ORDER BY position, test_id"
        )
        rows = itertools.chain.from_iterable(iter(lambda: cursor.fetchmany(50_000), []))
        for sha, group in itertools.groupby(rows, key=lambda r: r[0]):
            yield sha, [(t, s or ZERO_SECONDS, bool(ok)) for _, t, s, ok in group]

    def bugs(self) -> dict[str, tuple[Bug, ...]]:
        out: dict[str, list[Bug]] = {}
        for sha, kind, file, catchers in self.rows(
            "SELECT m.sha, m.kind, m.file, list(k.test_id) FROM mutants m"
            " JOIN kills k USING (repo, sha, mutant_id) WHERE m.status = 'caught'"
            " GROUP BY m.sha, m.mutant_id, m.kind, m.file ORDER BY m.sha, m.mutant_id"
        ):
            out.setdefault(sha, []).append(Bug(kind, file, frozenset(catchers)))
        return {sha: tuple(bugs) for sha, bugs in out.items()}

    def keep_coverage(self, wanted: Iterable[tuple[str, str]]) -> None:
        """Pick out the (commit, file) pairs that will be read: a small part of the table."""
        pairs = sorted(set(wanted))
        self.con.register(
            "wanted",
            pa.table({"sha": [s for s, _ in pairs], "file": [f for _, f in pairs]}),  # pyright: ignore[reportUnknownMemberType]
        )
        self.con.execute(
            "CREATE TEMP TABLE kept AS SELECT sha, file, test_id, lines FROM coverage"
            f" SEMI JOIN wanted USING (sha, file) WHERE test_id <> '{IMPORT}'"
        )

    def coverage(self, sha: str) -> list[tuple[str, str, str]]:
        return self.con.execute(  # pyright: ignore[reportReturnType]
            "SELECT test_id, file, lines FROM kept WHERE sha = ? ORDER BY test_id, file", [sha]
        ).fetchall()


def _previous_coverage(
    rows: Iterable[tuple[str, str, str]], diff: _Diff, ids: Mapping[str, str]
) -> Lines:
    new_names = {old: new for new, old in diff.old_names.items()}

    @functools.cache  # many tests run exactly the same lines of a file
    def moved(file: str, lines: str) -> set[int]:
        return remap_lines(from_ranges(lines), diff.hunks[file])

    out: Lines = {}
    for test, old, lines in rows:
        if old in new_names:
            file = new_names[old]
            out.setdefault(ids.get(test, test), {})[file] = moved(file, lines)
    return out


def _own_coverage(rows: Iterable[tuple[str, str, str]], files: Iterable[str]) -> Lines:
    changed = set(files)
    ran = functools.cache(from_ranges)
    out: Lines = {}
    for test, file, lines in rows:
        if file in changed:
            out.setdefault(test, {})[file] = ran(lines)
    return out


def replay(dataset: Path, cfg: RepoConfig, clone: Path) -> Iterator[Step]:
    """One step for each commit with a caught bug, in the order the commits were made."""
    tables = _Tables(dataset, cfg.name)
    commits = tables.commits()
    bugs = tables.bugs()

    # A commit's change is everything since the last commit the dataset knows.
    bases = [parent for _, parent, _, _ in commits[:1]] + [sha for sha, *_ in commits[:-1]]

    shas = [sha for sha, *_ in commits]
    pairs = tuple(zip(bases, shas, strict=True))
    # Commits that are not scored only matter for the files they renamed.
    scored = tuple(pair for pair in pairs if pair[1] in bugs)
    texts = dict(zip(scored, diff_many(clone, scored, ("-p", "-U0"), cfg.source_dirs), strict=True))
    diffs = [
        _Diff(parse_hunks(texts.get(pair, "")), parse_renames(names))
        for pair, names in zip(pairs, diff_many(clone, pairs, ("--name-status",)), strict=True)
    ]

    wanted: list[tuple[str, str]] = []
    for base, sha, diff in zip(bases, shas, diffs, strict=True):
        if sha in bugs:
            wanted += [
                pair for new, old in diff.old_names.items() for pair in ((base, old), (sha, new))
            ]
    tables.keep_coverage(wanted)

    reader = ImportReader(clone, [*cfg.source_dirs, *cfg.test_dirs])
    reader.fetch([sha for sha in shas if sha in bugs])

    def import_distances(sha: str, files: Iterable[str]) -> dict[str, int]:
        found = distances(import_edges(reader.at(sha), cfg.import_root), files)
        return {module_name(f): d for f, d in found.items() if is_test_path(f)}

    def functions(sha: str, lines: Mapping[str, set[int]]) -> dict[str, set[int]]:
        texts = read_files(clone, [f"{sha}:{file}" for file in lines])
        return {f: changed_functions(text, lines[f]) for f, text in zip(lines, texts, strict=True)}

    tuning = set([sha for sha in shas if sha in bugs][: int(len(scored) * TUNING_SHARE)])
    seconds: dict[str, float] = {}
    catches: list[Catch] = []
    rows = tables.tests()
    for (sha, _, position, overhead), base, diff in zip(commits, bases, diffs, strict=True):
        found, tests = next(rows, (None, list[tuple[str, float, bool]]()))
        if found != sha:
            raise ValueError(f"{cfg.name}: no tests recorded for commit {sha}")
        if seconds and diff.renames:
            ids = remap_ids(seconds, diff.renames)
            catches = [_rename_catch(c, diff.renames) for c in catches]
        else:
            ids = {}
        if sha in bugs:
            past = Past(
                {ids.get(t, t): s for t, s in seconds.items()},
                _previous_coverage(tables.coverage(base), diff, ids),
                tuple(catches),
            )
            offered = {t: s for t, s, ok in tests if ok}
            lines = diff.lines
            change = Change(
                sha,
                position,
                tuple(offered),
                lines,
                sum(k == "new" for f in lines for h in diff.hunks[f] for k in h.kinds().values()),
                functools.partial(import_distances, sha, tuple(lines)),
                functools.partial(functions, sha, lines),
            )
            own = _own_coverage(tables.coverage(sha), lines)
            yield Step(past, change, Truth(offered, overhead, bugs[sha], own), sha in tuning)
            catches += _catches(position, bugs[sha])
        seconds = {t: s for t, s, _ in tests}
