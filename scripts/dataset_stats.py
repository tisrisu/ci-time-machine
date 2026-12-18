"""Print a dataset's numbers per repo as Markdown tables.

Usage: uv run python scripts/dataset_stats.py <dataset folder>
"""

import sys
from pathlib import Path

import duckdb
import pyarrow.parquet as pq

# "Labelled" mutants ran to the end: caught or survived. Timeouts and crashes carry no label.
SIZE = """
    WITH m AS (
        SELECT repo, count(*) AS mutants, count(DISTINCT sha) AS with_mutants,
               count(*) FILTER (status IN ('caught', 'survived')) AS labelled,
               count(*) FILTER (status = 'caught') AS caught,
               count(*) FILTER (status = 'timeout') AS timeouts
        FROM mutants GROUP BY repo)
    SELECT repo, count(*) AS commits,
           min(committed_at)[:10] AS first, max(committed_at)[:10] AS last,
           count(*) FILTER (install_ok) AS installed, count(*) FILTER (baseline_ok) AS healthy,
           any_value(with_mutants) AS "with mutants", any_value(m.mutants) AS mutants,
           any_value(labelled) AS labelled, any_value(caught) AS caught,
           any_value(timeouts) AS timeouts
    FROM commits LEFT JOIN m USING (repo) GROUP BY repo ORDER BY repo
"""
COST = """
    WITH m AS (SELECT repo, sum(seconds) / 3600 AS hours FROM mutants GROUP BY repo),
         v AS (SELECT repo, count(*) AS n FROM coverage GROUP BY repo)
    SELECT repo, median(tests)::INT AS tests, round(median(baseline_seconds), 1) AS "suite s",
           round(median(overhead_seconds), 1) AS "overhead s",
           round(sum(baseline_seconds) * 2 / 3600, 1) AS "baseline hours",
           round(any_value(hours), 1) AS "mutant hours",
           (any_value(n) * 100 / count(*))::BIGINT AS "coverage rows per 100 commits"
    FROM commits LEFT JOIN m USING (repo) LEFT JOIN v USING (repo) GROUP BY repo ORDER BY repo
"""


def markdown(con: duckdb.DuckDBPyConnection, sql: str) -> str:
    result = con.execute(sql)
    rows = [[str(d[0]) for d in result.description or []]]
    rows += [["" if v is None else str(v) for v in row] for row in result.fetchall()]
    lines = ["| " + " | ".join(r) + " |" for r in rows]
    return "\n".join([lines[0], "|" + "---|" * len(rows[0]), *lines[1:]])


def main(folder: Path) -> None:
    with duckdb.connect() as con:
        for name in ("commits", "mutants", "coverage"):
            path = (folder / f"{name}.parquet").as_posix().replace("'", "''")
            con.execute(f"CREATE VIEW {name} AS SELECT * FROM read_parquet('{path}')")
        print(markdown(con, SIZE), "\n")
        print(markdown(con, COST), "\n")
    coverage = folder / "coverage.parquet"
    commits = pq.ParquetFile(folder / "commits.parquet").metadata.num_rows
    size = coverage.stat().st_size / 1e6
    print(f"Coverage table: {size:.1f} MB, {size * 100 / commits:.1f} MB per 100 commits.")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
