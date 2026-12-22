"""Plant mutants in a commit's changed lines and record which tests catch each one.

A test catches a mutant when it fails on the mutant and passed in both clean
baseline runs. Every mutated file is put back byte for byte and checked by hash.
Results are cached per mutant, so a stopped build never reruns finished work.
"""

import hashlib
import json
import random
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path

from ctm.config import RepoConfig
from ctm.coverage import IMPORT, Coverage
from ctm.mutate import file_mutants
from ctm.runner import SuiteRun

LABEL_VERSION = 3  # bump when labelling changes meaning; old cache entries are then ignored
TIMEOUT_FACTOR = 3
TIMEOUT_MIN = 60


@dataclass(frozen=True)
class PlannedMutant:
    mutant_id: str
    file: str
    line: int
    kind: str  # new or modified
    operator: str
    before: str
    after: str
    source: str  # the whole mutated file


@dataclass
class MutantResult:
    mutant_id: str
    file: str
    line: int
    kind: str
    operator: str
    before: str
    after: str
    status: str  # caught, survived, timeout or no-report
    seconds: float
    tests_run: int
    catchers: list[str] = field(default_factory=list[str])


def mutant_id(repo: str, sha: str, file: str, line: int, operator: str, after: str) -> str:
    key = f"{LABEL_VERSION}\0{repo}\0{sha}\0{file}\0{line}\0{operator}\0{after}"
    return hashlib.sha256(key.encode("utf-8")).hexdigest()[:16]


def plan_mutants(
    tree: Path, repo: str, sha: str, kinds: Mapping[str, Mapping[int, str]], cap: int
) -> list[PlannedMutant]:
    """All mutants on the changed lines, at most `cap` of them, by a sample seeded with the sha."""
    planned: list[PlannedMutant] = []
    for file in sorted(kinds):
        path = tree / file
        if not path.exists():
            continue
        text = path.read_bytes().decode("utf-8", "replace")
        lines = text.splitlines()
        for m in file_mutants(text, set(kinds[file])):
            after = m.source.splitlines()[m.line - 1]
            planned.append(
                PlannedMutant(
                    mutant_id(repo, sha, file, m.line, m.operator, after),
                    file,
                    m.line,
                    kinds[file][m.line],
                    m.operator,
                    lines[m.line - 1],
                    after,
                    m.source,
                )
            )
    if len(planned) > cap:
        keep = set(random.Random(sha).sample(range(len(planned)), cap))
        planned = [p for i, p in enumerate(planned) if i in keep]
    return planned


def mutant_timeout(baseline_wall: float) -> int:
    return max(TIMEOUT_MIN, round(TIMEOUT_FACTOR * baseline_wall))


def covering_test_files(
    coverage: Coverage, test_files: Mapping[str, str], file: str, line: int
) -> list[str] | None:
    """Test files to run for a mutant on the long-suite repo; None means the whole suite.

    A test that never runs the line cannot catch a mutant in it. A line run at import
    time can affect any test, so it gets the whole suite.
    """
    if line in coverage.get(IMPORT, {}).get(file, set()):
        return None
    return sorted(
        {test_files[t] for t, files in coverage.items() if line in files.get(file, set())}
        & set(test_files.values())
    )


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class RestoreError(RuntimeError):
    pass


SuiteRunner = Callable[[RepoConfig, Sequence[str]], SuiteRun]


def run_mutant(
    tree: Path,
    cfg: RepoConfig,
    mutant: PlannedMutant,
    catchers: set[str],
    run: SuiteRunner,
    baseline_wall: float,
    select: Sequence[str] | None = None,
) -> MutantResult:
    """Write the mutant, run the tests, and always put the original file back."""
    if select is not None and not select:
        return _result(mutant, "survived", 0.0, 0, [])  # no test runs the line
    path = tree / mutant.file
    original = path.read_bytes()
    digest = _sha256(original)
    timed = replace(cfg, timeout=mutant_timeout(baseline_wall))
    t0 = time.perf_counter()
    try:
        path.write_bytes(mutant.source.encode("utf-8"))
        result = run(timed, list(select or []))
    finally:
        path.write_bytes(original)
        if _sha256(path.read_bytes()) != digest:
            raise RestoreError(f"{mutant.file} not restored after mutant {mutant.mutant_id}")
    seconds = round(time.perf_counter() - t0, 2)
    if result.status == "ok" and not result.results:
        return _result(mutant, "no-report", seconds, 0, [])  # nothing ran, so nothing survived
    if result.status != "ok":
        return _result(mutant, result.status, seconds, len(result.results), [])
    caught = sorted(result.failing() & catchers)
    status = "caught" if caught else "survived"
    return _result(mutant, status, seconds, len(result.results), caught)


def _result(
    m: PlannedMutant, status: str, seconds: float, tests_run: int, catchers: list[str]
) -> MutantResult:
    return MutantResult(
        m.mutant_id,
        m.file,
        m.line,
        m.kind,
        m.operator,
        m.before,
        m.after,
        status,
        seconds,
        tests_run,
        catchers,
    )


class Cache:
    """One JSON file per finished mutant: `<root>/<sha>/<mutant id>.json`."""

    def __init__(self, root: Path) -> None:
        self.root = root

    def _path(self, sha: str, mid: str) -> Path:
        return self.root / sha / f"{mid}.json"

    def get(self, sha: str, mid: str) -> MutantResult | None:
        path = self._path(sha, mid)
        if not path.exists():
            return None
        return MutantResult(**json.loads(path.read_text(encoding="utf-8")))

    def put(self, sha: str, result: MutantResult) -> None:
        path = self._path(sha, result.mutant_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(asdict(result)), encoding="utf-8")
        tmp.replace(path)  # never leave half a file behind


def label_mutants(
    tree: Path,
    cfg: RepoConfig,
    sha: str,
    mutants: Sequence[PlannedMutant],
    catchers: set[str],
    run: SuiteRunner,
    baseline_wall: float,
    cache: Cache,
    selector: Callable[[PlannedMutant], list[str] | None] | None = None,
) -> list[MutantResult]:
    results: list[MutantResult] = []
    for m in mutants:
        hit = cache.get(sha, m.mutant_id)
        if hit is None:
            select = selector(m) if selector is not None else None
            hit = run_mutant(tree, cfg, m, catchers, run, baseline_wall, select)
            cache.put(sha, hit)
        results.append(hit)
    return results
