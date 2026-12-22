"""Check a dataset folder: files, schema, counts, and that the tables agree with each other."""

import json
from pathlib import Path
from typing import Any

import duckdb
import pyarrow.parquet as pq

from ctm.dataset import SCHEMA_VERSION, SCHEMAS, TABLES, sha256_file

KEYS = {
    "repos": "repo",
    "commits": "repo, sha",
    "tests": "repo, sha, test_id",
    "mutants": "mutant_id",
    "kills": "mutant_id, test_id",
    "coverage": "repo, sha, test_id, file",
}

# Each query returns the number of bad rows.
RULES = {
    "commit of an unknown repo": "SELECT count(*) FROM commits ANTI JOIN repos USING (repo)",
    "repo without commits": "SELECT count(*) FROM repos ANTI JOIN commits USING (repo)",
    "commit missing inside a repo's range": """
        SELECT count(*) FROM (SELECT repo FROM commits GROUP BY repo
        HAVING max(position) - min(position) + 1 <> count(DISTINCT position))""",
    "mutant left in a source file": "SELECT count(*) FROM commits WHERE NOT tree_clean",
    "test of an unknown commit": "SELECT count(*) FROM tests ANTI JOIN commits USING (repo, sha)",
    "mutant of an unknown commit": """
        SELECT count(*) FROM mutants ANTI JOIN commits USING (repo, sha)""",
    "coverage of an unknown commit": """
        SELECT count(*) FROM coverage ANTI JOIN commits USING (repo, sha)""",
    "kill of an unknown mutant": """
        SELECT count(*) FROM kills ANTI JOIN mutants USING (repo, sha, mutant_id)""",
    "kill by a test that did not pass both clean runs": """
        SELECT count(*) FROM kills ANTI JOIN
        (SELECT * FROM tests WHERE outcome_1 = 'passed' AND outcome_2 = 'passed')
        USING (repo, sha, test_id)""",
    "catchers differs from the kills table": """
        SELECT count(*) FROM mutants LEFT JOIN
        (SELECT mutant_id, count(*) AS n FROM kills GROUP BY mutant_id) USING (mutant_id)
        WHERE catchers <> coalesce(n, 0)""",
    "status does not match catchers": """
        SELECT count(*) FROM mutants WHERE (status = 'caught') <> (catchers > 0)""",
    "unknown status or line kind": """
        SELECT count(*) FROM mutants
        WHERE status NOT IN ('caught', 'survived', 'timeout', 'no-report')
        OR kind NOT IN ('new', 'modified')""",
    "test id with a build folder in it": """
        SELECT count(*) FROM tests WHERE test_id LIKE '.%' OR test_id LIKE '::.%'""",
    "survived without a run, but a test covers the line": """
        WITH unrun AS (SELECT * FROM mutants WHERE status = 'survived' AND tests_run = 0),
        covered AS (SELECT DISTINCT repo, sha, file, lines FROM coverage
        SEMI JOIN unrun USING (repo, sha, file) WHERE test_id <> ''),
        ranges AS (SELECT DISTINCT repo, sha, file,
        string_split(unnest(string_split(lines, ',')), '-') AS ends FROM covered)
        SELECT count(DISTINCT mutant_id) FROM unrun JOIN ranges USING (repo, sha, file)
        WHERE line BETWEEN ends[1]::BIGINT AND ends[-1]::BIGINT""",
    "commit's mutant count is wrong": """
        SELECT count(*) FROM commits c WHERE c.mutants <>
        (SELECT count(*) FROM mutants m WHERE m.repo = c.repo AND m.sha = c.sha)""",
    "commit's test count is wrong": """
        SELECT count(*) FROM commits c WHERE c.tests <> (SELECT count(*) FROM tests t
        WHERE t.repo = c.repo AND t.sha = c.sha AND t.outcome_1 IS NOT NULL)""",
}


def _check_files(folder: Path, manifest: dict[str, Any]) -> list[str]:
    problems: list[str] = []
    if manifest.get("schema_version") != SCHEMA_VERSION:
        problems.append(f"schema version {manifest.get('schema_version')}, not {SCHEMA_VERSION}")
    for name in TABLES:
        path = folder / f"{name}.parquet"
        if not path.exists():
            problems.append(f"{path.name}: missing")
            continue
        if sha256_file(path) != manifest.get("sha256", {}).get(path.name):
            problems.append(f"{path.name}: hash differs from the manifest")
        try:
            file = pq.ParquetFile(path)
        except ValueError as exc:
            problems.append(f"{path.name}: not readable: {exc}")
            continue
        with file:
            if not file.schema_arrow.equals(SCHEMAS[name]):
                problems.append(f"{path.name}: wrong columns")
            rows, expected = file.metadata.num_rows, manifest.get("rows", {}).get(name)
            if rows != expected:
                problems.append(f"{path.name}: {rows} rows, manifest says {expected}")
    return problems


def check_rules(folder: Path) -> list[str]:
    """Problems inside and between the tables. Expects files with the right columns."""
    problems: list[str] = []
    with duckdb.connect() as con:
        for name in TABLES:
            path = (folder / f"{name}.parquet").as_posix().replace("'", "''")
            con.execute(f"CREATE VIEW {name} AS SELECT * FROM read_parquet('{path}')")
        repeated = {
            f"repeated {name} row": f"SELECT count(*) FROM (SELECT 1 FROM {name}"
            f" GROUP BY {key} HAVING count(*) > 1)"
            for name, key in KEYS.items()
        }
        for rule, sql in {**repeated, **RULES}.items():
            row = con.execute(sql).fetchone()
            if row and row[0]:
                problems.append(f"{rule}: {row[0]}")
    return problems


def _check_repos(folder: Path, manifest: dict[str, Any]) -> list[str]:
    commits = pq.read_table(folder / "commits.parquet").to_pylist()  # pyright: ignore[reportUnknownMemberType]
    actual: dict[str, list[str]] = {}
    for c in sorted(commits, key=lambda c: c["position"]):
        actual.setdefault(c["repo"], []).append(c["sha"])
    expected = {
        name: (r["commits"], r["first_commit"], r["last_commit"])
        for name, r in manifest.get("repos", {}).items()
    }
    if expected != {name: (len(s), s[0], s[-1]) for name, s in actual.items()}:
        return ["commit ranges differ from the manifest"]
    return []


def validate(folder: Path) -> list[str]:
    """Every problem found; an empty list means the dataset is good."""
    try:
        manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return [f"manifest.json: {exc}"]
    problems = _check_files(folder, manifest)
    if problems:  # the rules below need readable tables with the right columns
        return problems
    return check_rules(folder) + _check_repos(folder, manifest)
