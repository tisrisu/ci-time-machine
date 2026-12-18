"""Demo: query the dataset with DuckDB.

Usage: uv run python scripts/demo_query.py [data/dataset/click/v1]
"""

import sys
from pathlib import Path

import duckdb

QUERIES = {
    "Mutants by operator and line kind": """
        SELECT operator, kind, count(*) AS mutants,
               round(100 * avg(CASE WHEN status = 'caught' THEN 1 ELSE 0 END), 1) AS caught_pct
        FROM '{d}/mutants.parquet'
        GROUP BY operator, kind ORDER BY operator, kind
    """,
    "Caught mutants by difficulty band (number of catching tests)": """
        SELECT CASE WHEN catchers <= 5 THEN '1-5' WHEN catchers <= 20 THEN '6-20'
                    WHEN catchers <= 100 THEN '21-100' ELSE 'over 100' END AS band,
               count(*) AS mutants
        FROM '{d}/mutants.parquet' WHERE status = 'caught'
        GROUP BY band ORDER BY min(catchers)
    """,
    "Status of all mutants": """
        SELECT status, count(*) AS mutants FROM '{d}/mutants.parquet'
        GROUP BY status ORDER BY mutants DESC
    """,
}


def main(folder: Path) -> None:
    # DuckDB draws tables with box characters, which a Windows console code page cannot print.
    sys.stdout.reconfigure(encoding="utf-8")  # pyright: ignore[reportAttributeAccessIssue, reportUnknownMemberType]
    d = folder.as_posix()
    for title, sql in QUERIES.items():
        print(f"\n## {title}\n")
        print(duckdb.sql(sql.format(d=d)))


if __name__ == "__main__":
    main(Path(sys.argv[1] if len(sys.argv) > 1 else "data/dataset/click/v1"))
